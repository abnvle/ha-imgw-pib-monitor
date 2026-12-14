# IMGW-PIB Monitor - architecture

*[Wersja polska](ARCHITECTURE.md)*

This document describes how the integration is built: where it gets data, how often it fetches it and what happens when a source is down. The user-facing feature description is in [README_EN.md](README_EN.md).

## Files

```
custom_components/imgw_pib_monitor/
├── __init__.py       entry setup and unload, config migrations
├── config_flow.py    setup (automatic and manual mode) and options
├── coordinator.py    coordinators: global, per entry, forecast and maps
├── api.py            IMGW API client (danepubliczne, hydro-back, meteo.imgw.pl)
├── proxy.py          shared handling of requests to IMGW API Proxy
├── sensor.py         station and warning sensors
├── binary_sensor.py  binary sensors for detailed warnings
├── weather.py        weather entity
├── camera.py         map cameras
├── utils.py          geocoding, distance (haversine)
├── const.py          constants, API addresses, intervals, synop station coordinates
├── strings.json, translations/pl.json, translations/en.json
└── brand/            integration icons
```

## Data flow

```
                 IMGW (danepubliczne, hydro-back, meteo.imgw.pl)
                                  │
                    ImgwGlobalDataCoordinator      one per HA installation
                                  │
          ┌───────────────────────┼───────────────────────┐
  ImgwDataUpdateCoordinator   (entry 2)              (entry N)   one per entry
          │
   sensor, binary_sensor

                 IMGW API Proxy (imgw-api-proxy.evtlab.pl)
                                  │
          ┌───────────────────────┼────────────────────────┐
  ImgwForecastCoordinator  ImgwRadarCoordinator   ImgwRadarAnimCoordinator
          │                (one per map)          (one per animation)
       weather                  camera                  camera
```

Station data and warnings come straight from IMGW. The forecast, maps, town search and synop station coordinates go through IMGW API Proxy, a separate service that renders the map images and prepares the forecast.

## Entry setup (`async_setup_entry`)

1. If there is no global coordinator yet, one is created. If there is, its interval is set to the shortest interval among all entries.
2. The entry coordinator is created and runs its first refresh.
3. If the forecast is enabled, the forecast coordinator is created. If not, leftovers of the weather entity are removed from the registry.
4. Each selected map gets a map or animation coordinator. Cameras for maps that are no longer selected are removed from the registry.
5. The platforms (`sensor`, `binary_sensor`, `weather`, `camera`) get their coordinators.
6. Changing the options reloads the entry.

All coordinators do their first refresh with `async_refresh()` rather than `async_config_entry_first_refresh()`. The latter raises on failure, and then HA either retries the whole entry setup or (for the forecast and maps, where the exception used to be caught) the platform wasn't set up until a reload. Now an IMGW or proxy outage at startup gives unavailable entities, and the coordinator retries on its normal interval.

When the last entry is unloaded, the global coordinator is removed. When one of several entries is unloaded, its interval is recalculated.

## Global coordinator (`ImgwGlobalDataCoordinator`)

Fetches the full lists from every source the sensors use. Each source has its own minimum gap (TTL). A cycle fetches only the sources whose TTL has expired. The rest comes from memory.

| Source | API method | TTL |
|---|---|---|
| Synop | `get_all_synop_data` | 30 min |
| Hydro | `get_all_hydro_data` | 15 min |
| Meteo | `get_all_meteo_data` | 10 min |
| Meteo warnings | `get_warnings_meteo` | 30 min |
| Hydro warnings | `get_warnings_hydro` | 30 min |
| Detailed warnings | `get_enhanced_warnings_meteo` | 60 min, only if some entry uses them |

Requests run in parallel, at most two at a time (a semaphore). Entry coordinators call `async_fetch_data()`, which, under a lock, returns data younger than 30 seconds instead of fetching again. Several entries refreshing at the same moment therefore cause a single fetch.

When fetching a source fails, the last good data stays in memory and the fetch time is not updated, so the source is retried on the next cycle rather than after its TTL. A failure is an API exception or an empty station list (synop, hydro, meteo), since those lists are never empty. An empty warning list is a valid answer and replaces the previous one. A source that never had any data gets its default (an empty list or dict). `UpdateFailed` is raised only when every source is empty.

Synop station coordinates (the IMGW API doesn't provide them) are fetched once from the proxy (`/stations/synop`). If the proxy doesn't answer, the list in `const.py` (62 stations) is used.

## Hydrological data: two sources

`ImgwApiClient.get_all_hydro_data()` asks hydro-back (`/list/hydro`) first. The result is used if it is a non-empty list.

Otherwise the client fetches `danepubliczne.imgw.pl/api/data/hydro` and maps each record to the hydro-back shape with `convert_public_hydro()`:

| hydro-back field | From danepubliczne |
|---|---|
| `code`, `name`, `river`, `province`, `latitude`, `longitude` | station ID, name, river, voivodeship, coordinates |
| `currentState` | water level and measurement date |
| `alarmValue`, `warningValue` | alarm and warning levels |
| `statusCode` | `alarm` or `warning` when the level is above the threshold, otherwise none |
| `flow`, `waterTemperature` | discharge and water temperature with dates |

The record also gets `_source = "danepubliczne"`, which the entry coordinator stores in the station data as `data_source`. Station codes are the same in both sources, so configured stations keep working. The backup data has no trend. danepubliczne dates have no time zone and are passed on without one.

The client remembers which source served the last fetch and logs only when the source changes, not on every fetch.

With hydro-back data, the entry coordinator also fetches discharge (`/station/hydro/discharge`) and water temperature (`/station/hydro/water-temperature`) for each selected station. With backup data these requests are skipped, because both values are already in the record.

## Entry coordinator (`ImgwDataUpdateCoordinator`)

The interval is set by the user (5-120 minutes, default 30). On each cycle the coordinator:

1. takes the data from the global coordinator,
2. in automatic mode, checks whether the HA location has changed and, if so, picks the new nearest stations and voivodeship,
3. picks its stations' records and parses them (`_parse_synop`, `_parse_hydro`, `_parse_meteo`, with safe number conversion),
4. calculates the distance to each station,
5. adds discharge and water temperature to hydro data,
6. filters warnings by voivodeship or county.

Meteo warnings carry TERYT codes and are filtered by code prefix. Hydro warnings only have area descriptions, so with county filtering the coordinator looks for the county name in the description.

## Requests to IMGW API Proxy (`proxy.py`)

Every request to the proxy goes through one module:

- a `User-Agent: HomeAssistant-IMGW-PIB-Monitor/<version>` header (lets the server tell integration versions apart),
- coordinates rounded to 3 decimal places, about 110 m (the proxy splits maps into 0.01° and 0.05° grid cells anyway),
- `If-None-Match` with the ETag from the previous answer. A 304 answer has no body, and the coordinator keeps what it has,
- no parameters or headers that bypass caches,
- on 429 and 503, the next attempt after the `Retry-After` time, clamped to 30 seconds-30 minutes (120 seconds by default),
- intervals shifted at random by ±10%.

## Forecast (`ImgwForecastCoordinator`)

Fetches `/forecast`. The interval is the larger of the entry interval and 10 minutes. After two answers in a row without changes (304 or identical content) it grows to 6 times that, up to an hour. The first change brings back the base interval. On a network error or a status other than 200 the last forecast stays. `UpdateFailed` is raised only if there has never been a forecast.

## Maps (`ImgwRadarCoordinator`, `ImgwRadarAnimCoordinator`)

Both inherit from `_ProxyImageCoordinator`, which fetches the image from `/radar` and keeps the ETag, the image bytes, its type (`image/png`, `image/webp`, `image/gif`) and the image time from the `X-Radar-Timestamp` header.

| Maps | Base interval | Longest |
|---|---|---|
| Radar | 5 min | 10 min |
| Satellite | 10 min | 10 min |
| Renewables (still image) | 30 min | 30 min |
| Renewables (24 h animation) | 30 min | 30 min |

The interval grows to the longest after two unchanged images in a row. Radar and satellite maps are fetched as WebP (`format=webp`) unless the user chose PNG. An older proxy that doesn't know WebP returns PNG, and the camera's image type follows the answer.

When the proxy returns a stand-in image (`X-Cache: STALE`, because it couldn't render the current one in time), its ETag is not stored. Otherwise the next request would get 304 and the camera would stay on the old image.

On an error the last image stays. Without any image, an error, 429 or 503 raises `UpdateFailed`, so the camera is unavailable rather than blank.

## Entities

### Sensors (`sensor.py`)

`ImgwSensorEntity` reads its station's data from the entry coordinator through `ImgwSensorEntityDescription` (`value_fn`, `extra_attrs_fn`). The unique ID is `<entry_id>_<station>_<key>`, and `<entry_id>_<key>` for warnings.

A sensor is created when the platform starts if any of these holds:
- it has a value right now,
- it has the `always_create` flag (for a station, only when the station has data),
- it was already in the entity registry.

The last rule keeps sensors from disappearing when a source is down while HA starts, or when a value is temporarily empty (for example the trend with the hydro backup). Without it HA would list them as "no longer provided" until a reload. A new installation doesn't get sensors that never had data.

A station sensor is available when the coordinator has data and its station is in it. Warning texts are cut to 255 characters in the state and 500 in attributes, to keep the HA database small.

### Binary sensors (`binary_sensor.py`)

38 sensors for detailed warnings: 3 levels and 16 phenomena (`PHENOMENON_CODES` in `const.py`), each in a "present" and an "active" version. They are always created when detailed warnings are enabled. Without data they are off.

### Weather (`weather.py`)

`ImgwWeatherEntity` maps the IMGW icon to an HA condition (`ICON_TO_CONDITION`). The daily forecast merges the day and night entries into one day. Every property copes with missing data.

### Cameras (`camera.py`)

`ImgwRadarCamera` and `ImgwRadarAnimCamera` return the image bytes from their coordinator. HA's `Camera` class sets `self.content_type` in its constructor and reads it right after `async_camera_image()`, so the camera copies the type from the coordinator with every image. HA doesn't use the `_attr_content_type` attribute.

## Setup flow (`config_flow.py`)

Automatic mode: coordinates from HA, the town name from OpenStreetMap Nominatim, and from that, through the proxy search (`/search`), the county with its TERYT code and the voivodeship. If that fails, the voivodeship is taken from the nearest voivodeship capital (`VOIVODESHIP_CAPITALS`). Stations: the nearest of each type within 50 km, using the haversine formula.

Manual mode: the user types a name, and the proxy returns up to 50 suggestions with municipality, county, voivodeship, TERYT code and the town's rank (higher rank sorts first). The rest is as in automatic mode, starting from the chosen point.

The config entry version is 12. `async_migrate_entry` upgrades older entries step by step. The latest steps: 9 adds detailed warnings, 10 adds county filtering (detecting the county once), 11 and 12 move from a single map (`radar_type`) to a list of maps (`radar_products`). The map format (`radar_webp`) needs no migration: a missing key means WebP.

## Error handling at a glance

| Situation | What happens |
|---|---|
| One IMGW source doesn't answer | Last data stays, retried on the next cycle |
| All sources empty | `UpdateFailed`, sensors unavailable, the coordinator retries |
| hydro-back is down | Hydro data comes from danepubliczne |
| Outage while HA starts | Entities are created unavailable and fill in by themselves |
| Proxy error or timeout | The last forecast or image stays |
| Proxy 429 or 503 | Pause according to `Retry-After` |
| Station missing from the data | Its sensors are unavailable |

## Addresses

| Data | Address |
|---|---|
| Synop | `https://danepubliczne.imgw.pl/api/data/synop` |
| Meteo | `https://danepubliczne.imgw.pl/api/data/meteo` |
| Meteo warnings | `https://danepubliczne.imgw.pl/api/data/warningsmeteo` |
| Hydro warnings | `https://danepubliczne.imgw.pl/api/data/warningshydro` |
| Hydro, backup | `https://danepubliczne.imgw.pl/api/data/hydro` |
| Hydro, station list | `https://hydro-back.imgw.pl/list/hydro` |
| Hydro, discharge | `https://hydro-back.imgw.pl/station/hydro/discharge?id=...` |
| Hydro, water temperature | `https://hydro-back.imgw.pl/station/hydro/water-temperature?id=...` |
| Detailed warnings | `https://meteo.imgw.pl/api/meteo/messages/v1/osmet/latest/osmet-teryt` |
| Forecast | `https://imgw-api-proxy.evtlab.pl/forecast?lat=...&lon=...` |
| Maps | `https://imgw-api-proxy.evtlab.pl/radar?lat=...&lon=...&product=...[&format=webp][&animate=24]` |
| Town search | `https://imgw-api-proxy.evtlab.pl/search?name=...` |
| Synop station coordinates | `https://imgw-api-proxy.evtlab.pl/stations/synop` |
| Town name (setup only) | `https://nominatim.openstreetmap.org/reverse` |

## Requirements and tests

Home Assistant 2024.1 or newer. The integration has no dependencies of its own: it uses `aiohttp` and `voluptuous`, which ship with HA.

Tests live in `tests/` (pytest, pytest-asyncio) and run in CI on Python 3.13 (the last Home Assistant for it, 2026.2) and 3.14 (current Home Assistant). `test_contract.py` checks live that IMGW API answers have the expected shape. The other tests need no network. See [tests/README_EN.md](tests/README_EN.md).
