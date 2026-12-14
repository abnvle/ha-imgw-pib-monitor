"""DataUpdateCoordinator for IMGW-PIB Monitor."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

import aiohttp

from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import HYDRO_SOURCE_BACKUP, HYDRO_SOURCE_KEY, ImgwApiClient, ImgwApiError
from .const import (
    CONF_AUTO_DETECT,
    CONF_ENABLE_ENHANCED_WARNINGS_METEO,
    CONF_ENABLE_WARNINGS_HYDRO,
    CONF_ENABLE_WARNINGS_METEO,
    CONF_POWIAT,
    CONF_POWIAT_NAME,
    CONF_SELECTED_HYDRO,
    CONF_SELECTED_METEO,
    CONF_SELECTED_SYNOP,
    CONF_USE_POWIAT_FOR_WARNINGS,
    CONF_VOIVODESHIP,
    DATA_TYPE_HYDRO,
    DATA_TYPE_METEO,
    DATA_TYPE_SYNOP,
    DATA_TYPE_WARNINGS_HYDRO,
    DATA_TYPE_WARNINGS_METEO,
    DATA_TYPE_WARNINGS_METEO_ENHANCED,
    DEFAULT_MAX_DISTANCE,
    DOMAIN,
    FORECAST_UPDATE_INTERVAL,
    HYDRO_TREND_MAP,
    RADAR_ANIM_UPDATE_INTERVAL,
    RADAR_UPDATE_INTERVAL,
    SYNOP_STATIONS,
    VOIVODESHIP_CAPITALS,
    VOIVODESHIPS,
)
from .proxy import ProxyResponse, conditional_get, jittered, retry_after_seconds, round_coord
from .utils import haversine

_LOGGER = logging.getLogger(__name__)

_FETCH_FAILED = object()
_STATION_LISTS = frozenset({DATA_TYPE_SYNOP, DATA_TYPE_HYDRO, DATA_TYPE_METEO})


class ImgwGlobalDataCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Global coordinator to fetch all IMGW-PIB data with rate limiting."""

    # Per-endpoint freshness TTLs (seconds). An endpoint that was fetched within
    # its TTL is served from cache instead of issuing a new request — this
    # decouples user-configured polling cadence from IMGW's actual update
    # frequency and is the main source of request reduction.
    ENDPOINT_TTLS: dict[str, int] = {
        DATA_TYPE_SYNOP: 1800,                     # IMGW updates ~hourly
        DATA_TYPE_HYDRO: 900,                      # hydro-back updates ~15 min
        DATA_TYPE_METEO: 600,                      # meteo updates every 10 min
        DATA_TYPE_WARNINGS_METEO: 1800,            # warnings change rarely
        DATA_TYPE_WARNINGS_HYDRO: 1800,
        DATA_TYPE_WARNINGS_METEO_ENHANCED: 3600,   # heaviest payload, slowest cadence
    }

    def __init__(self, hass: HomeAssistant, api: ImgwApiClient, update_interval_minutes: int | None = None) -> None:
        """Initialize the global coordinator."""
        interval = timedelta(minutes=update_interval_minutes) if update_interval_minutes else timedelta(minutes=15)
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_global",
            update_interval=interval,
        )
        self.api = api
        self._semaphore = asyncio.Semaphore(2)
        self._fetch_lock = asyncio.Lock()
        self._last_fetch_time: float = 0
        self.synop_coords: dict[str, tuple[float, float]] = {}
        self._synop_coords_loaded = False
        self._endpoint_cache: dict[str, Any] = {}
        self._endpoint_last_fetch: dict[str, float] = {}

    async def get_synop_station_coords(self) -> dict[str, tuple[float, float]]:
        """Return synop station coordinates — fetched from API, fallback to hardcoded."""
        if not self._synop_coords_loaded:
            live = await self.api.get_synop_station_coords()
            if live:
                self.synop_coords = live
                _LOGGER.debug("Loaded %d synop coords from API", len(live))
            else:
                self.synop_coords = dict(SYNOP_STATIONS)
                _LOGGER.debug("Using %d hardcoded synop coords (API unavailable)", len(SYNOP_STATIONS))
            self._synop_coords_loaded = True
        return self.synop_coords

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch all data from IMGW API without blocking the loop."""
        _LOGGER.debug("Fetching all IMGW-PIB data with rate limiting")

        # Load synop station coordinates once
        await self.get_synop_station_coords()

        async def _fetch_with_limit(coro, endpoint_name: str, default):
            async with self._semaphore:
                try:
                    res = await coro
                    _LOGGER.debug(
                        "IMGW endpoint %s returned %d items",
                        endpoint_name,
                        len(res) if isinstance(res, (list, dict)) else 0,
                    )
                    return res
                except (ImgwApiError, asyncio.TimeoutError) as err:
                    _LOGGER.warning("Error fetching IMGW endpoint %s: %s", endpoint_name, err)
                    return _FETCH_FAILED

        # Only fetch enhanced warnings if any entry has them enabled
        fetch_enhanced = any(
            e.data.get(CONF_ENABLE_ENHANCED_WARNINGS_METEO)
            for e in self.hass.config_entries.async_entries(DOMAIN)
        )

        endpoint_specs: list[tuple[str, Any, Any, str]] = [
            (DATA_TYPE_SYNOP, self.api.get_all_synop_data, [], "synop"),
            (DATA_TYPE_HYDRO, self.api.get_all_hydro_data, [], "hydro"),
            (DATA_TYPE_METEO, self.api.get_all_meteo_data, [], "meteo"),
            (DATA_TYPE_WARNINGS_METEO, self.api.get_warnings_meteo, [], "warnings_meteo"),
            (DATA_TYPE_WARNINGS_HYDRO, self.api.get_warnings_hydro, [], "warnings_hydro"),
        ]
        if fetch_enhanced:
            endpoint_specs.append(
                (DATA_TYPE_WARNINGS_METEO_ENHANCED, self.api.get_enhanced_warnings_meteo, {}, "enhanced_warnings_meteo")
            )

        # Fetch only endpoints whose per-endpoint TTL has expired; reuse cache otherwise.
        now = time.monotonic()
        keys_to_fetch: list[str] = []
        coros_to_run: list[Any] = []
        for key, factory, default, name in endpoint_specs:
            ttl = self.ENDPOINT_TTLS.get(key, 0)
            cached_age = now - self._endpoint_last_fetch.get(key, 0.0)
            if key in self._endpoint_cache and cached_age < ttl:
                _LOGGER.debug(
                    "Skipping %s fetch — cached %.0fs ago (ttl %ds)",
                    name, cached_age, ttl,
                )
                continue
            keys_to_fetch.append(key)
            coros_to_run.append(_fetch_with_limit(factory(), name, default))

        defaults = {key: default for key, _, default, _ in endpoint_specs}
        if coros_to_run:
            results = await asyncio.gather(*coros_to_run)
            for key, value in zip(keys_to_fetch, results):
                # Station lists are never legitimately empty: [] means the
                # source failed (hydro returns [] when both hydro sources are
                # down). Warning lists can be empty — only errors count there.
                failed = value is _FETCH_FAILED or (key in _STATION_LISTS and not value)
                if failed:
                    # Keep the last good data (if any) and retry next cycle
                    # instead of wiping the stations for a whole TTL.
                    if key not in self._endpoint_cache:
                        self._endpoint_cache[key] = defaults[key]
                    continue
                self._endpoint_cache[key] = value
                self._endpoint_last_fetch[key] = now

        data: dict[str, Any] = dict(self._endpoint_cache)
        data.setdefault(DATA_TYPE_WARNINGS_METEO_ENHANCED, {})

        if not data or all(not v for v in data.values()):
            raise UpdateFailed("Failed to fetch any data from IMGW API")

        self._last_fetch_time = now
        return data

    async def async_fetch_data(self) -> dict[str, Any]:
        """Fetch fresh data with deduplication for concurrent callers.

        Multiple entry coordinators may call this at roughly the same time.
        The lock ensures only one actual API call is made; subsequent callers
        within a short window reuse the same result.
        """
        async with self._fetch_lock:
            now = time.monotonic()
            # If data was fetched less than 30 seconds ago, reuse it
            if self.data and now - self._last_fetch_time < 30:
                _LOGGER.debug(
                    "Reusing global data fetched %.1fs ago",
                    now - self._last_fetch_time,
                )
                return self.data

            data = await self._async_update_data()
            self.data = data
            return data


_STATUS_CODE_MAP: dict[str, str] = {
    "lowOutdated": "low_outdated",
    "mediumOutdated": "medium_outdated",
    "highOutdated": "high_outdated",
    "no-char-states": "no_data",
    "no-water-state-data": "no_data",
}


def _normalize_status_code(code: str | None) -> str | None:
    """Map API statusCode to HA-compatible enum value (lowercase, no camelCase/hyphens)."""
    if code is None:
        return None
    return _STATUS_CODE_MAP.get(code, code)


class ImgwDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator for a specific config entry serving sensors."""

    def __init__(
        self,
        hass: HomeAssistant,
        global_coordinator: ImgwGlobalDataCoordinator,
        entry: ConfigEntry,
        update_interval: int,
    ) -> None:
        """Initialize the entry coordinator."""
        self.global_coordinator = global_coordinator
        self.config_entry = entry
        self.config_data = dict(entry.data)

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.title}",
            update_interval=timedelta(minutes=update_interval),
        )

    async def _async_update_data(self) -> dict[str, Any]:
        """Prepare specific slice of data for this entry."""
        # Fetch fresh data directly from the global coordinator.
        # We bypass async_refresh() because it silently swallows errors
        # and keeps stale self.data, making sensors show old values
        # without any indication of a problem.
        try:
            global_data = await self.global_coordinator.async_fetch_data()
        except UpdateFailed:
            raise
        except Exception as err:
            raise UpdateFailed(f"Failed to fetch IMGW data: {err}") from err

        if not global_data:
            raise UpdateFailed("Global IMGW data is unavailable")

        ha_lat = self.hass.config.latitude
        ha_lon = self.hass.config.longitude

        if self.config_data.get(CONF_AUTO_DETECT):
            self._update_auto_config(global_data, ha_lat, ha_lon)

        result: dict[str, Any] = {
            DATA_TYPE_SYNOP: {},
            DATA_TYPE_HYDRO: {},
            DATA_TYPE_METEO: {},
            DATA_TYPE_WARNINGS_METEO: {},
            DATA_TYPE_WARNINGS_HYDRO: {},
            DATA_TYPE_WARNINGS_METEO_ENHANCED: {},
        }

        # 1. Synop
        for sid in self.config_data.get(CONF_SELECTED_SYNOP, []):
            for item in global_data.get(DATA_TYPE_SYNOP, []):
                if str(item.get("id_stacji")) == str(sid):
                    parsed = self._parse_synop(item)
                    # Coordinates for distance calculation
                    s_coords = self.global_coordinator.synop_coords.get(str(sid))
                    s_lat = parsed.get("latitude") or (s_coords[0] if s_coords else None)
                    s_lon = parsed.get("longitude") or (s_coords[1] if s_coords else None)
                    if ha_lat and ha_lon and s_lat and s_lon:
                        parsed["distance"] = round(haversine(ha_lat, ha_lon, s_lat, s_lon), 1)
                        parsed["latitude"] = s_lat
                        parsed["longitude"] = s_lon
                    result[DATA_TYPE_SYNOP][sid] = parsed
                    break

        # 2. Hydro (from hydro-back.imgw.pl/list/hydro)
        for sid in self.config_data.get(CONF_SELECTED_HYDRO, []):
            for item in global_data.get(DATA_TYPE_HYDRO, []):
                if str(item.get("code")) == str(sid):
                    parsed = self._parse_hydro(item)
                    if ha_lat and ha_lon and parsed.get("latitude") and parsed.get("longitude"):
                        parsed["distance"] = round(haversine(ha_lat, ha_lon, parsed["latitude"], parsed["longitude"]), 1)
                    result[DATA_TYPE_HYDRO][sid] = parsed
                    break

        # 2b. Enrich hydro with discharge and water temperature (parallel per station).
        # Stations served from the backup source already carry both — skip the
        # per-station hydro-back calls for them (hydro-back is down anyway).
        if result[DATA_TYPE_HYDRO]:
            api = self.global_coordinator.api
            sids = [
                sid for sid, parsed in result[DATA_TYPE_HYDRO].items()
                if parsed.get("data_source") != HYDRO_SOURCE_BACKUP
            ]

            async def _enrich_hydro(sid: str) -> tuple[str, dict | None, dict | None]:
                discharge = await api.get_hydro_discharge(str(sid))
                water_temp = await api.get_hydro_water_temperature(str(sid))
                return sid, discharge, water_temp

            enrichments = await asyncio.gather(
                *[_enrich_hydro(sid) for sid in sids],
                return_exceptions=True,
            )
            for item in enrichments:
                if isinstance(item, BaseException):
                    _LOGGER.debug("Hydro enrichment error: %s", item)
                    continue
                sid, discharge, water_temp = item
                parsed = result[DATA_TYPE_HYDRO][sid]
                if discharge:
                    parsed["flow"] = self._safe_float(discharge.get("value"))
                    parsed["flow_date"] = discharge.get("date")
                if water_temp:
                    parsed["water_temperature"] = self._safe_float(water_temp.get("value"))
                    parsed["water_temperature_date"] = water_temp.get("date")
                _LOGGER.debug(
                    "Hydro-back: station %s — state=%s, flow=%s, water_temp=%s",
                    sid, parsed.get("water_level_state"),
                    parsed.get("flow"), parsed.get("water_temperature"),
                )

        # 3. Meteo
        for sid in self.config_data.get(CONF_SELECTED_METEO, []):
            for item in global_data.get(DATA_TYPE_METEO, []):
                if str(item.get("kod_stacji")) == str(sid):
                    parsed = self._parse_meteo(item)
                    if ha_lat and ha_lon and parsed.get("latitude") and parsed.get("longitude"):
                        parsed["distance"] = round(haversine(ha_lat, ha_lon, parsed["latitude"], parsed["longitude"]), 1)
                    result[DATA_TYPE_METEO][sid] = parsed
                    break

        # 4. Warnings Meteo
        if self.config_data.get(CONF_ENABLE_WARNINGS_METEO):
            voivodeship = self.config_data.get(CONF_VOIVODESHIP)
            powiat = self.config_data.get(CONF_POWIAT)
            use_powiat = self.config_data.get(CONF_USE_POWIAT_FOR_WARNINGS, False)
            teryt_filter = powiat if (use_powiat and powiat and powiat != "all") else voivodeship
            warnings = global_data.get(DATA_TYPE_WARNINGS_METEO, [])
            filtered = [
                w for w in warnings
                if any(t.startswith(teryt_filter) for t in w.get("teryt", []))
            ] if teryt_filter else warnings
            result[DATA_TYPE_WARNINGS_METEO] = self._parse_warnings_meteo(filtered)

        # 5. Warnings Hydro
        if self.config_data.get(CONF_ENABLE_WARNINGS_HYDRO):
            voivodeship = self.config_data.get(CONF_VOIVODESHIP)
            powiat = self.config_data.get(CONF_POWIAT)
            use_powiat = self.config_data.get(CONF_USE_POWIAT_FOR_WARNINGS, False)

            warnings = global_data.get(DATA_TYPE_WARNINGS_HYDRO, [])

            # If powiat filtering is enabled and powiat is set
            if use_powiat and powiat and powiat != "all":
                powiat_name = self.config_data.get(CONF_POWIAT_NAME, "")
                if powiat_name:
                    filtered = [
                        w for w in warnings
                        if any(
                            powiat_name.lower() in area.get("opis", "").lower()
                            for area in w.get("obszary", [])
                        )
                    ]
                else:
                    filtered = warnings
            else:
                # Filter by voivodeship
                voiv_name = VOIVODESHIPS.get(voivodeship, "")
                filtered = [
                    w for w in warnings
                    if any(voiv_name.lower() in area.get("wojewodztwo", "").lower() for area in w.get("obszary", []))
                ] if voiv_name else warnings

            result[DATA_TYPE_WARNINGS_HYDRO] = self._parse_warnings_hydro(filtered)

        # 6. Enhanced Warnings Meteo (meteo.imgw.pl)
        if self.config_data.get(CONF_ENABLE_ENHANCED_WARNINGS_METEO):
            voivodeship = self.config_data.get(CONF_VOIVODESHIP)
            powiat = self.config_data.get(CONF_POWIAT)
            use_powiat = self.config_data.get(CONF_USE_POWIAT_FOR_WARNINGS, False)
            teryt_filter = powiat if (use_powiat and powiat and powiat != "all") else voivodeship

            enhanced_raw = global_data.get(DATA_TYPE_WARNINGS_METEO_ENHANCED, {})
            result[DATA_TYPE_WARNINGS_METEO_ENHANCED] = self._parse_enhanced_warnings_meteo(
                enhanced_raw, teryt_filter
            )

        return result

    def _update_auto_config(self, global_data: dict[str, Any], lat: float, lon: float) -> None:
        """Update selected stations dynamically if HA moved."""
        if lat is None or lon is None:
            return

        def find_nearest_synop(stations):
            # Use coordinates from global coordinator (fetched from API, fallback to hardcoded)
            nearest, d_min = None, DEFAULT_MAX_DISTANCE
            synop_coords = self.global_coordinator.synop_coords
            for s in stations:
                sid = str(s.get("id_stacji"))
                coords = synop_coords.get(sid)
                if not coords:
                    continue
                d = haversine(lat, lon, coords[0], coords[1])
                if d < d_min:
                    d_min, nearest = d, sid
            if nearest:
                _LOGGER.debug(
                    "Auto-selected SYNOP station ID %s at %.2f km",
                    nearest, d_min
                )
            return nearest

        def find_nearest(stations, lat_key, lon_key, id_key, station_type=""):
            nearest, d_min = None, DEFAULT_MAX_DISTANCE
            nearest_station = None
            for s in stations:
                try:
                    s_lat = float(s.get(lat_key) or s.get("szerokosc") or 0)
                    s_lon = float(s.get(lon_key) or s.get("dlugosc") or 0)
                    if not s_lat or not s_lon:
                        continue
                    d = haversine(lat, lon, s_lat, s_lon)
                    if d < d_min:
                        d_min, nearest, nearest_station = d, s.get(id_key), s
                except (ValueError, TypeError):
                    continue
            if nearest and nearest_station:
                station_name = nearest_station.get("stacja") or nearest_station.get("nazwa_stacji") or nearest_station.get("name") or "Unknown"
                river = nearest_station.get("rzeka") or nearest_station.get("river", "")
                river_info = f" ({river})" if river else ""
                _LOGGER.debug(
                    "Auto-selected %s station '%s'%s (ID: %s) at %.2f km",
                    station_type, station_name, river_info, nearest, d_min
                )
            return nearest

        ns = find_nearest_synop(global_data.get(DATA_TYPE_SYNOP, []))
        nh = find_nearest(global_data.get(DATA_TYPE_HYDRO, []), "latitude", "longitude", "code", "HYDRO")
        nm = find_nearest(global_data.get(DATA_TYPE_METEO, []), "lat", "lon", "kod_stacji", "METEO")

        # Only update station types that were originally selected by the user
        original_data = self.config_entry.data
        if ns and CONF_SELECTED_SYNOP in original_data:
            self.config_data[CONF_SELECTED_SYNOP] = [ns]
        if nh and CONF_SELECTED_HYDRO in original_data:
            self.config_data[CONF_SELECTED_HYDRO] = [nh]
        if nm and CONF_SELECTED_METEO in original_data:
            self.config_data[CONF_SELECTED_METEO] = [nm]

        # Region inference
        min_dist_v = float("inf")
        best_voiv = None
        for code, coords in VOIVODESHIP_CAPITALS.items():
            dist = haversine(lat, lon, coords[0], coords[1])
            if dist < min_dist_v:
                min_dist_v, best_voiv = dist, code
        if best_voiv:
            self.config_data[CONF_VOIVODESHIP] = best_voiv

    def _parse_synop(self, data: dict[str, Any]) -> dict[str, Any]:
        """Safely parse synoptic data."""
        return {
            "station_name": data.get("stacja"),
            "station_id": data.get("id_stacji"),
            "measurement_date": data.get("data_pomiaru"),
            "measurement_hour": data.get("godzina_pomiaru"),
            "temperature": self._safe_float(data.get("temperatura")),
            "wind_speed": self._safe_float(data.get("predkosc_wiatru")),
            "wind_direction": self._safe_int(data.get("kierunek_wiatru")),
            "humidity": self._safe_float(data.get("wilgotnosc_wzgledna")),
            "precipitation": self._safe_float(data.get("suma_opadu")),
            "pressure": self._safe_float(data.get("cisnienie")),
            "latitude": self._safe_float(data.get("lat") or data.get("szerokosc")),
            "longitude": self._safe_float(data.get("lon") or data.get("dlugosc")),
        }

    def _parse_hydro(self, data: dict[str, Any]) -> dict[str, Any]:
        """Safely parse hydrological data from hydro-back API."""
        current_state = data.get("currentState") or {}
        river_raw = data.get("river", "")
        # Strip code suffix, e.g. "Dunajec (214)" → "Dunajec"
        river = river_raw.split("(")[0].strip() if river_raw else ""

        alarm_val = self._safe_float(data.get("alarmValue"))
        warning_val = self._safe_float(data.get("warningValue"))
        water_level = self._safe_float(current_state.get("value"))

        trend_code = data.get("trend")
        water_level_trend = HYDRO_TREND_MAP.get(trend_code) if trend_code is not None else None

        alarm_remaining = None
        warning_remaining = None
        if water_level is not None and alarm_val is not None:
            alarm_remaining = alarm_val - water_level
        if water_level is not None and warning_val is not None:
            warning_remaining = warning_val - water_level

        flow = data.get("flow") if isinstance(data.get("flow"), dict) else {}
        water_temp = data.get("waterTemperature") if isinstance(data.get("waterTemperature"), dict) else {}

        return {
            # "danepubliczne" when served from the backup source, else "hydro-back"
            "data_source": data.get(HYDRO_SOURCE_KEY) or "hydro-back",
            "station_name": data.get("name"),
            "station_id": data.get("code"),
            "river": river,
            "voivodeship": data.get("province"),
            "longitude": self._safe_float(data.get("longitude")),
            "latitude": self._safe_float(data.get("latitude")),
            "water_level": round(self._safe_float(current_state.get("value"))) if current_state.get("value") is not None else None,
            "water_level_date": current_state.get("date"),
            "water_level_state": _normalize_status_code(data.get("statusCode")),
            "water_level_trend": water_level_trend,
            "alarm_level": alarm_val,
            "warning_level": warning_val,
            "alarm_remaining": alarm_remaining,
            "warning_remaining": warning_remaining,
            # hydro-back: populated later from per-station endpoints;
            # backup source: already in the record
            "water_temperature": self._safe_float(water_temp.get("value")),
            "water_temperature_date": water_temp.get("date"),
            "flow": self._safe_float(flow.get("value")),
            "flow_date": flow.get("date"),
        }

    def _parse_meteo(self, data: dict[str, Any]) -> dict[str, Any]:
        """Safely parse meteorological data."""
        return {
            "station_name": data.get("nazwa_stacji"),
            "station_code": data.get("kod_stacji"),
            "longitude": self._safe_float(data.get("lon")),
            "latitude": self._safe_float(data.get("lat")),
            "ground_temperature": self._safe_float(data.get("temperatura_gruntu")),
            "air_temperature": self._safe_float(data.get("temperatura_powietrza")),
            "wind_direction": self._safe_int(data.get("wiatr_kierunek")),
            "wind_avg_speed": self._safe_float(data.get("wiatr_srednia_predkosc")),
            "wind_max_speed": self._safe_float(data.get("wiatr_predkosc_maksymalna")),
            "humidity": self._safe_float(data.get("wilgotnosc_wzgledna")),
            "wind_gust_10min": self._safe_float(data.get("wiatr_poryw_10min")),
            "precipitation_10min": self._safe_float(data.get("opad_10min")),
        }

    def _parse_warnings_meteo(self, data: list[dict[str, Any]]) -> dict[str, Any]:
        """Safely parse meteorological warnings."""
        if not data:
            return {"active_warnings_count": 0, "max_level": 0, "warnings": []}
        w_list = []
        max_lvl = 0
        for w in data:
            try:
                lvl = int(w.get("stopien", 0))
            except (ValueError, TypeError):
                lvl = 0
            max_lvl = max(max_lvl, lvl)
            try:
                prob = int(w.get("prawdopodobienstwo", 0))
            except (ValueError, TypeError):
                prob = 0
            w_list.append({
                "event": w.get("nazwa_zdarzenia"),
                "level": lvl,
                "probability": prob,
                "valid_from": w.get("obowiazuje_od"),
                "valid_to": w.get("obowiazuje_do"),
                "content": w.get("tresc"),
                "comment": w.get("komentarz"),
            })
        w_list.sort(key=lambda x: (-x["level"], x.get("valid_from", "")))
        return {
            "active_warnings_count": len(w_list),
            "max_level": max_lvl,
            "warnings": w_list,
            "latest_warning": w_list[0] if w_list else None,
        }

    def _parse_warnings_hydro(self, data: list[dict[str, Any]]) -> dict[str, Any]:
        """Safely parse hydrological warnings."""
        if not data:
            return {"active_warnings_count": 0, "max_level": 0, "warnings": []}
        w_list = []
        max_lvl = 0
        for w in data:
            level_raw = w.get("stopień", w.get("stopien", "0"))
            try:
                lvl = abs(int(level_raw))
            except (ValueError, TypeError):
                lvl = 0
            max_lvl = max(max_lvl, lvl)
            areas = [a.get("opis", "") for a in w.get("obszary", [])]
            w_list.append({
                "number": w.get("numer"),
                "event": w.get("zdarzenie"),
                "level": lvl,
                "probability": int(w.get("prawdopodobienstwo", 0)),
                "valid_from": w.get("data_od"),
                "valid_to": w.get("data_do"),
                "description": w.get("przebieg"),
                "areas": areas,
            })
        w_list.sort(key=lambda x: (-x["level"], x.get("number", "")))
        latest = w_list[0] if w_list else None
        if latest:
            _LOGGER.debug(
                "Hydro warnings: count=%d, max_level=%d, latest_event='%s', latest_desc='%s'",
                len(w_list), max_lvl, latest.get("event"),
                latest.get("description", "")[:50] if latest.get("description") else ""
            )
        return {
            "active_warnings_count": len(w_list),
            "max_level": max_lvl,
            "warnings": w_list,
            "latest_warning": latest,
        }

    def _parse_enhanced_warnings_meteo(
        self, raw_data: dict[str, Any], teryt_filter: str | None
    ) -> dict[str, Any]:
        """Parse enhanced meteorological warnings from meteo.imgw.pl."""
        if not raw_data:
            return self._empty_enhanced_warnings()

        teryt_map = raw_data.get("teryt", {})
        all_warnings = raw_data.get("warnings", {})

        # Collect unique warning IDs for the region
        warning_ids: set[str] = set()
        if teryt_filter:
            for teryt_code, ids in teryt_map.items():
                if teryt_code.startswith(teryt_filter):
                    warning_ids.update(ids if isinstance(ids, list) else [])
        else:
            for ids in teryt_map.values():
                warning_ids.update(ids if isinstance(ids, list) else [])

        # Parse warnings
        now = datetime.now(timezone.utc)
        warnings: list[dict[str, Any]] = []
        for wid in warning_ids:
            w = all_warnings.get(wid)
            if not w:
                continue

            start_at = self._parse_iso_datetime(w.get("LxValidFrom"))
            end_at = self._parse_iso_datetime(w.get("LxValidTo"))
            is_active = bool(start_at and end_at and start_at <= now <= end_at)

            try:
                level = int(w.get("Level", 0))
            except (ValueError, TypeError):
                level = 0

            try:
                probability = int(w.get("Probability", 0))
            except (ValueError, TypeError):
                probability = 0

            warnings.append({
                "id": wid,
                "phenomenon_code": w.get("PhenomenonCode", ""),
                "phenomenon_name": w.get("PhenomenonName", ""),
                "phenomenon_name_en": w.get("EnPhenomenonName", ""),
                "level": level,
                "probability": probability,
                "valid_from": w.get("LxValidFrom"),
                "valid_to": w.get("LxValidTo"),
                "released_at": w.get("LxReleaseDateTime"),
                "content": w.get("Content", ""),
                "content_en": w.get("EnContent", ""),
                "sms": w.get("SMS", ""),
                "comments": w.get("Comments", ""),
                "is_active": is_active,
            })

        warnings.sort(key=lambda x: (-x["level"], x.get("valid_from", "")))

        # Compute aggregates
        present = warnings
        active = [w for w in warnings if w["is_active"]]

        by_phenomenon_present: dict[str, list[dict[str, Any]]] = {}
        by_phenomenon_active: dict[str, list[dict[str, Any]]] = {}
        for w in present:
            code = w["phenomenon_code"]
            by_phenomenon_present.setdefault(code, []).append(w)
        for w in active:
            code = w["phenomenon_code"]
            by_phenomenon_active.setdefault(code, []).append(w)

        return {
            "present_count": len(present),
            "active_count": len(active),
            "present_max_level": max((w["level"] for w in present), default=0),
            "active_max_level": max((w["level"] for w in active), default=0),
            "present_phenomena": list(by_phenomenon_present.keys()),
            "active_phenomena": list(by_phenomenon_active.keys()),
            "warnings": warnings,
            "by_phenomenon_present": by_phenomenon_present,
            "by_phenomenon_active": by_phenomenon_active,
        }

    @staticmethod
    def _empty_enhanced_warnings() -> dict[str, Any]:
        """Return empty enhanced warnings structure."""
        return {
            "present_count": 0,
            "active_count": 0,
            "present_max_level": 0,
            "active_max_level": 0,
            "present_phenomena": [],
            "active_phenomena": [],
            "warnings": [],
            "by_phenomenon_present": {},
            "by_phenomenon_active": {},
        }

    @staticmethod
    def _parse_iso_datetime(dt_str: str | None) -> datetime | None:
        """Parse ISO 8601 datetime string."""
        if not dt_str:
            return None
        try:
            return datetime.fromisoformat(dt_str)
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _safe_float(v: Any) -> float | None:
        if v is None or v == "":
            return None
        try:
            return float(v)
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _safe_int(v: Any) -> int | None:
        if v is None or v == "":
            return None
        try:
            return int(v)
        except (ValueError, TypeError):
            return None


class ImgwForecastCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Fetch weather forecast data from IMGW API Proxy.

    Conditional requests: the proxy answers 304 when the forecast hasn't
    changed, so most polls transfer no body. The IMGW model updates hourly,
    so polling is never faster than FORECAST_UPDATE_INTERVAL (10 min), even
    when the entry's general update interval is lower.
    """

    def __init__(self, hass: HomeAssistant, lat: float, lon: float, update_interval_minutes: int | None = None) -> None:
        """Initialize the forecast coordinator."""
        base_seconds = FORECAST_UPDATE_INTERVAL
        if update_interval_minutes is not None:
            base_seconds = max(update_interval_minutes * 60, FORECAST_UPDATE_INTERVAL)
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_forecast",
            update_interval=timedelta(seconds=jittered(base_seconds)),
        )
        self.lat = lat
        self.lon = lon
        self._base_interval = base_seconds
        # IMGW forecast data refreshes ~hourly; cap backoff at 1h or 6× base.
        self._max_interval = max(min(base_seconds * 6, 3600), base_seconds)
        self._unchanged_count = 0
        self._etag: str | None = None
        self._payload_hash: str | None = None

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch forecast data from IMGW API Proxy."""
        session = async_get_clientsession(self.hass)
        try:
            resp = await conditional_get(
                session, "/forecast",
                {"lat": round_coord(self.lat), "lon": round_coord(self.lon)},
                etag=self._etag if self.data else None,
                timeout=15,
            )
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            if self.data:
                _LOGGER.debug("Forecast fetch failed, keeping previous data: %s", err)
                return self.data
            raise UpdateFailed(f"Error communicating with IMGW forecast API: {err}") from err

        if resp.not_modified and self.data:
            self._unchanged_count += 1
            self._adapt_interval()
            return self.data
        if resp.throttled:
            self._throttle(resp)
            if self.data:
                return self.data
            raise UpdateFailed(f"IMGW forecast API busy ({resp.status})")
        if resp.status != 200 or resp.body is None:
            if self.data:
                _LOGGER.debug("Forecast API returned %s, keeping previous data", resp.status)
                return self.data
            raise UpdateFailed(f"IMGW forecast API returned {resp.status}")

        new_hash = hashlib.md5(resp.body).hexdigest()
        self._unchanged_count = self._unchanged_count + 1 if new_hash == self._payload_hash else 0
        self._payload_hash = new_hash
        self._etag = resp.etag
        self._adapt_interval()

        data = json.loads(resp.body)
        if "data" in data and isinstance(data["data"], dict):
            return data["data"]
        return data

    def _throttle(self, resp: ProxyResponse) -> None:
        wait = retry_after_seconds(resp.headers)
        _LOGGER.debug("Forecast API returned %s, next try in %ds", resp.status, wait)
        self.update_interval = timedelta(seconds=jittered(max(wait, self._base_interval)))

    def _adapt_interval(self) -> None:
        """Extend polling interval after consecutive unchanged payloads."""
        target = self._max_interval if self._unchanged_count >= 2 else self._base_interval
        self.update_interval = timedelta(seconds=jittered(target))


class _ProxyImageCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Common logic for radar/satellite/OZE images from the proxy.

    - conditional GET (If-None-Match → 304 keeps the current image),
    - no cache busting, versioned User-Agent, rounded coordinates,
    - jittered interval, Retry-After on 429/503,
    - errors never drop the last good image.
    """

    _timeout: float = 30

    def __init__(self, hass: HomeAssistant, name: str, lat: float, lon: float, product: str, interval: int, max_interval: int) -> None:
        super().__init__(hass, _LOGGER, name=name, update_interval=timedelta(seconds=jittered(interval)))
        self.lat = lat
        self.lon = lon
        self.product = product
        self.image_bytes: bytes | None = None
        self.image_timestamp: str | None = None
        self.content_type: str = "image/png"
        self._etag: str | None = None
        self._base_interval = interval
        self._max_interval = max(max_interval, interval)
        self._unchanged_count = 0

    def _params(self) -> dict[str, Any]:
        raise NotImplementedError

    def _result(self) -> dict[str, Any]:
        return {"timestamp": self.image_timestamp}

    async def _async_update_data(self) -> dict[str, Any]:
        session = async_get_clientsession(self.hass)
        try:
            resp = await conditional_get(
                session, "/radar", self._params(),
                etag=self._etag if self.image_bytes else None,
                timeout=self._timeout,
            )
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            # Network error — keep old image, don't trigger exponential backoff
            _LOGGER.debug("Radar %s fetch failed: %s, keeping previous image", self.product, err)
            if self.image_bytes:
                return self._result()
            raise UpdateFailed(f"Radar {self.product} unavailable: {err}") from err

        if resp.not_modified and self.image_bytes:
            self._unchanged_count += 1
            self._adapt_interval()
            return self._result()

        if resp.throttled:
            wait = retry_after_seconds(resp.headers)
            _LOGGER.debug("Radar %s: proxy returned %s, next try in %ds", self.product, resp.status, wait)
            self.update_interval = timedelta(seconds=jittered(max(wait, self._base_interval)))
            if not self.image_bytes:
                raise UpdateFailed(f"Radar {self.product}: proxy busy ({resp.status})")
            return self._result()

        if resp.status != 200 or not resp.body:
            if not self.image_bytes:
                raise UpdateFailed(f"Radar {self.product}: proxy returned {resp.status}")
            # Non-200 but not a fatal error — keep old image, don't trigger backoff
            _LOGGER.debug("Radar %s returned %s, keeping previous image", self.product, resp.status)
            return self._result()

        prev_ts = self.image_timestamp
        new_ts = resp.headers.get("X-Radar-Timestamp") or None
        if resp.headers.get("X-Cache") == "STALE":
            _LOGGER.debug("Radar %s got stale image (ts=%s)", self.product, new_ts)
        unchanged = (new_ts is not None and new_ts == prev_ts) or resp.body == self.image_bytes
        self._unchanged_count = self._unchanged_count + 1 if unchanged else 0

        self.image_bytes = resp.body
        self.image_timestamp = new_ts
        self.content_type = (resp.headers.get("Content-Type") or self.content_type).split(";")[0].strip()
        # A STALE answer is a stand-in: don't let its ETag suppress the real image
        self._etag = resp.etag if resp.headers.get("X-Cache") != "STALE" else None
        self._adapt_interval()
        return self._result()

    def _adapt_interval(self) -> None:
        """Extend polling interval after consecutive unchanged frames."""
        target = self._max_interval if self._unchanged_count >= 2 else self._base_interval
        self.update_interval = timedelta(seconds=jittered(target))


class ImgwRadarCoordinator(_ProxyImageCoordinator):
    """Fetch a radar / satellite / OZE map image from IMGW API Proxy."""

    def __init__(
        self,
        hass: HomeAssistant,
        lat: float,
        lon: float,
        product: str = "cmax",
        update_interval_seconds: int | None = None,
        image_format: str = "png",
    ) -> None:
        """Initialize the radar coordinator."""
        interval = update_interval_seconds or RADAR_UPDATE_INTERVAL
        # IMGW publishes a new radar frame every ~5–10 min. Don't extend past
        # 2× base or 600 s — beyond that we'd routinely miss updates.
        super().__init__(
            hass, f"{DOMAIN}_radar_{product}", lat, lon, product,
            interval, min(interval * 2, 600),
        )
        self.image_format = "webp" if image_format == "webp" else "png"
        self.content_type = f"image/{self.image_format}"

    def _params(self) -> dict[str, Any]:
        return {
            "lat": round_coord(self.lat),
            "lon": round_coord(self.lon),
            "product": self.product,
            # Older proxies ignore it and send PNG; content_type follows the response
            "format": self.image_format if self.image_format != "png" else None,
        }


class ImgwRadarAnimCoordinator(_ProxyImageCoordinator):
    """Fetch animated GIF from IMGW API Proxy for OZE products."""

    _timeout = 60

    def __init__(self, hass: HomeAssistant, lat: float, lon: float, product: str, hours: int = 24) -> None:
        """Initialize the animated radar coordinator."""
        # The animation is the next N hours of an hourly forecast: it changes
        # once an hour, and the proxy pre-renders it right after the full hour.
        super().__init__(
            hass, f"{DOMAIN}_radar_anim_{product}", lat, lon, product,
            RADAR_ANIM_UPDATE_INTERVAL, RADAR_ANIM_UPDATE_INTERVAL,
        )
        self.hours = hours
        self.content_type = "image/gif"

    def _params(self) -> dict[str, Any]:
        return {
            "lat": round_coord(self.lat),
            "lon": round_coord(self.lon),
            "product": self.product,
            "animate": self.hours,
        }

    def _result(self) -> dict[str, Any]:
        return {"hours": self.hours}
