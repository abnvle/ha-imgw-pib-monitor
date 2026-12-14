"""API client for IMGW-PIB public data."""

from __future__ import annotations

import logging
from typing import Any

import aiohttp

from .const import (
    API_ENDPOINT_METEO,
    API_ENDPOINT_SYNOP,
    FORECAST_API_URL,
    USER_AGENT,
    API_ENDPOINT_HYDRO_PUBLIC,
    API_ENDPOINT_WARNINGS_HYDRO,
    API_ENDPOINT_WARNINGS_METEO,
    API_HYDRO_BACK_DISCHARGE_URL,
    API_HYDRO_BACK_LIST_URL,
    API_HYDRO_BACK_STATION_URL,
    API_HYDRO_BACK_WATER_TEMP_URL,
    API_METEO_IMGW_OSMET_URL,
)

_LOGGER = logging.getLogger(__name__)

# Marks hydro records converted from the public API (backup source)
HYDRO_SOURCE_KEY = "_source"
HYDRO_SOURCE_BACKUP = "danepubliczne"


def _iso_or_none(value: Any) -> str | None:
    """'2026-12-14 12:50:00' → '2026-12-14T12:50:00' (public API date format)."""
    if not value or not isinstance(value, str):
        return None
    return value.strip().replace(" ", "T", 1)


def convert_public_hydro(item: dict[str, Any]) -> dict[str, Any] | None:
    """Convert a danepubliczne /hydro record to the hydro-back /list/hydro shape.

    Fields hydro-back has and the public API doesn't (trend, statusCode) are
    left out; flow and water temperature, which hydro-back serves from
    separate per-station endpoints, are carried along in the record.
    """
    code = item.get("id_stacji")
    if not code:
        return None
    river = item.get("rzeka") or ""
    level = item.get("stan_wody")

    # hydro-back's statusCode also has low/medium/high (relative to long-term
    # characteristic levels), which the public API can't provide. Only the
    # threshold states can be derived; otherwise the status stays unknown.
    status = None
    try:
        lvl = float(level)
        alarm = item.get("stan_alarmowy")
        warning = item.get("stan_ostrzegawczy")
        if alarm is not None and lvl >= float(alarm):
            status = "alarm"
        elif warning is not None and lvl >= float(warning):
            status = "warning"
    except (TypeError, ValueError):
        pass

    return {
        HYDRO_SOURCE_KEY: HYDRO_SOURCE_BACKUP,
        "code": str(code),
        "name": item.get("stacja"),
        "river": river,
        "province": item.get("wojewodztwo"),
        "latitude": item.get("lat"),
        "longitude": item.get("lon"),
        "currentState": (
            {"value": level, "date": _iso_or_none(item.get("stan_wody_data_pomiaru"))}
            if level is not None else {}
        ),
        "statusCode": status,
        "alarmValue": item.get("stan_alarmowy"),
        "warningValue": item.get("stan_ostrzegawczy"),
        "flow": {"value": item.get("przeplyw"), "date": _iso_or_none(item.get("przeplyw_data"))}
        if item.get("przeplyw") is not None else None,
        "waterTemperature": {
            "value": item.get("temperatura_wody"),
            "date": _iso_or_none(item.get("temperatura_wody_data_pomiaru")),
        } if item.get("temperatura_wody") is not None else None,
    }

class ImgwApiError(Exception):
    """Base exception for IMGW API errors."""

class ImgwApiConnectionError(ImgwApiError):
    """Exception for connection errors."""

class ImgwApiNotFoundError(ImgwApiError):
    """The API answered 404."""


# danepubliczne answers this (or a 404) when there are no active warnings
_NO_PRODUCTS_MESSAGE = "No products were found"


class ImgwApiClient:
    """Client for the IMGW-PIB public API."""

    def __init__(self, session: aiohttp.ClientSession) -> None:
        """Initialize the API client."""
        self._session = session
        # Which source served hydro data last time - logs only on a switch
        self._hydro_source: str | None = None

    async def _fetch(self, url: str) -> list[dict[str, Any]] | dict[str, Any]:
        """Fetch data from the API."""
        try:
            async with self._session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status == 404:
                    raise ImgwApiNotFoundError("API returned status 404")
                if resp.status != 200:
                    raise ImgwApiError(f"API returned status {resp.status}")
                return await resp.json()
        except ImgwApiError:
            raise
        except aiohttp.ClientError as err:
            raise ImgwApiConnectionError(f"Connection error: {err}") from err
        except Exception as err:
            raise ImgwApiError(f"Unexpected error: {err}") from err

    async def _fetch_list(self, url: str, endpoint_name: str) -> list[dict[str, Any]]:
        """Fetch data and validate it is a list."""
        data = await self._fetch(url)
        if not isinstance(data, list):
            _LOGGER.warning(
                "IMGW %s returned unexpected type %s, expected list",
                endpoint_name,
                type(data).__name__,
            )
            return []
        return data

    async def _fetch_hydro_back(self, url: str, endpoint_name: str) -> list[dict[str, Any]] | dict[str, Any]:
        """Fetch data from hydro-back API with User-Agent header."""
        try:
            async with self._session.get(
                url,
                headers={"User-Agent": USER_AGENT},
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                if resp.status != 200:
                    _LOGGER.warning(
                        "Hydro-back %s returned status %s",
                        endpoint_name,
                        resp.status,
                    )
                    return []
                return await resp.json()
        except Exception as err:
            _LOGGER.warning(
                "Hydro-back %s unavailable: %s",
                endpoint_name,
                err,
            )
            return []

    async def get_all_synop_data(self) -> list[dict[str, Any]]:
        """Get synoptic data for all stations."""
        return await self._fetch_list(API_ENDPOINT_SYNOP, "synop")

    async def get_all_hydro_data(self) -> list[dict[str, Any]]:
        """Get hydrological data for all stations.

        hydro-back is the primary source (status, trend, separate flow and
        water temperature series). Only when it fails or returns nothing, the
        public danepubliczne /hydro list is used instead, converted to the
        hydro-back shape and marked with HYDRO_SOURCE_KEY.
        """
        data = await self._fetch_hydro_back(API_HYDRO_BACK_LIST_URL, "hydro_list")
        if isinstance(data, list) and data:
            if self._hydro_source == HYDRO_SOURCE_BACKUP:
                _LOGGER.info("Hydro-back is available again - using it as the hydro data source")
            self._hydro_source = "hydro-back"
            return data

        try:
            public = await self._fetch_list(API_ENDPOINT_HYDRO_PUBLIC, "hydro_public")
        except ImgwApiError as err:
            _LOGGER.warning("Hydro backup source (danepubliczne) unavailable too: %s", err)
            return []
        converted = [c for c in (convert_public_hydro(i) for i in public) if c]
        if converted and self._hydro_source != HYDRO_SOURCE_BACKUP:
            _LOGGER.warning(
                "Hydro-back unavailable - using danepubliczne.imgw.pl as a backup "
                "(until hydro-back is back: no water level trend, status only warning/alarm)"
            )
        if converted:
            self._hydro_source = HYDRO_SOURCE_BACKUP
        return converted

    @property
    def hydro_source(self) -> str | None:
        """'hydro-back', 'danepubliczne' or None before the first fetch."""
        return self._hydro_source

    async def get_all_meteo_data(self) -> list[dict[str, Any]]:
        """Get meteorological data for all stations."""
        return await self._fetch_list(API_ENDPOINT_METEO, "meteo")

    async def _fetch_warnings(self, url: str, endpoint_name: str) -> list[dict[str, Any]]:
        """Fetch a warning list; "no warnings right now" is an empty list, not an error.

        When nothing is in force, danepubliczne answers 404 or
        {"status": false, "message": "No products were found"}. Treating that as
        an error logged a warning on every update (issue #12) and kept the last
        warnings on screen after they had ended.
        """
        try:
            data = await self._fetch(url)
        except ImgwApiNotFoundError:
            _LOGGER.debug("IMGW %s: no active warnings (404)", endpoint_name)
            return []
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and data.get("message") == _NO_PRODUCTS_MESSAGE:
            _LOGGER.debug("IMGW %s: no active warnings", endpoint_name)
            return []
        # Any other shape: no warnings as before, but worth a log line
        _LOGGER.warning(
            "IMGW %s returned unexpected %s, treating as no warnings",
            endpoint_name,
            type(data).__name__,
        )
        return []

    async def get_warnings_meteo(self) -> list[dict[str, Any]]:
        """Get all meteorological warnings."""
        return await self._fetch_warnings(API_ENDPOINT_WARNINGS_METEO, "warnings_meteo")

    async def get_warnings_hydro(self) -> list[dict[str, Any]]:
        """Get all hydrological warnings."""
        return await self._fetch_warnings(API_ENDPOINT_WARNINGS_HYDRO, "warnings_hydro")

    async def get_enhanced_warnings_meteo(self) -> dict[str, Any]:
        """Get enhanced meteorological warnings from meteo.imgw.pl."""
        data = await self._fetch(API_METEO_IMGW_OSMET_URL)
        if not isinstance(data, dict):
            _LOGGER.warning(
                "Enhanced warnings returned unexpected type %s, expected dict",
                type(data).__name__,
            )
            return {}
        return data

    async def get_synop_stations(self) -> dict[str, str]:
        """Return {id: name} for all synoptic stations."""
        data = await self.get_all_synop_data()
        return {
            item["id_stacji"]: item["stacja"]
            for item in data
            if item.get("id_stacji") and item.get("stacja")
        }

    async def get_synop_station_coords(self) -> dict[str, tuple[float, float]]:
        """Return {station_id: (lat, lon)} for synoptic stations from IMGW API Proxy.

        Falls back to empty dict on failure - callers should use SYNOP_STATIONS as fallback.
        """
        url = f"{FORECAST_API_URL}/stations/synop"
        try:
            async with self._session.get(
                url, headers={"User-Agent": USER_AGENT}, timeout=aiohttp.ClientTimeout(total=10)
            ) as resp:
                if resp.status != 200:
                    _LOGGER.warning("Station coords API returned %s", resp.status)
                    return {}
                data = await resp.json()
                return {
                    sid: (s["lat"], s["lon"])
                    for sid, s in data.items()
                    if s.get("lat") and s.get("lon")
                }
        except Exception as err:
            _LOGGER.debug("Station coords unavailable: %s", err)
            return {}

    async def get_hydro_stations(self) -> dict[str, str]:
        """Return {code: 'name (river)'} for all hydro stations."""
        data = await self.get_all_hydro_data()
        stations: dict[str, str] = {}
        for item in data:
            sid = item.get("code")
            name = item.get("name")
            river_raw = item.get("river", "")
            # River field contains code in parentheses, e.g. "Dunajec (214)" - strip it
            river = river_raw.split("(")[0].strip() if river_raw else ""
            if sid and name:
                label = f"{name} ({river})" if river else name
                stations[sid] = label
        return stations

    async def close(self) -> None:
        """Clean up (no-op, HA manages the shared session)."""

    async def get_hydro_station_details(self, station_id: str) -> dict[str, Any]:
        """Get extended hydro data (alarm levels, trend) from hydro-back API."""
        url = f"{API_HYDRO_BACK_STATION_URL}?id={station_id}"
        data = await self._fetch_hydro_back(url, f"station_details/{station_id}")
        return data if isinstance(data, dict) else {}

    async def get_hydro_discharge(self, station_id: str) -> dict[str, Any] | None:
        """Get current discharge (flow) for a hydro station.

        Returns the latest operational measurement as {date, value} or None.
        """
        url = f"{API_HYDRO_BACK_DISCHARGE_URL}?id={station_id}&hoursInterval=6"
        data = await self._fetch_hydro_back(url, f"discharge/{station_id}")
        if not isinstance(data, dict):
            return None
        operational = data.get("operational")
        if operational and isinstance(operational, list):
            return operational[-1]  # Latest measurement
        return None

    async def get_hydro_water_temperature(self, station_id: str) -> dict[str, Any] | None:
        """Get current water temperature for a hydro station.

        Returns the latest operational measurement as {date, value} or None.
        """
        url = f"{API_HYDRO_BACK_WATER_TEMP_URL}?id={station_id}&hoursInterval=6"
        data = await self._fetch_hydro_back(url, f"water_temp/{station_id}")
        if not isinstance(data, dict):
            return None
        operational = data.get("operational")
        if operational and isinstance(operational, list):
            return operational[-1]  # Latest measurement
        return None

    async def get_meteo_stations(self) -> dict[str, str]:
        """Return {code: name} for all meteo stations."""
        data = await self.get_all_meteo_data()
        return {
            item["kod_stacji"]: item["nazwa_stacji"]
            for item in data
            if item.get("kod_stacji") and item.get("nazwa_stacji")
        }
