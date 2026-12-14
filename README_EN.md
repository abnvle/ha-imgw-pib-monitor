# IMGW-PIB Monitor for Home Assistant

[![hacs_badge](https://img.shields.io/badge/HACS-Default-41BDF5.svg?style=popout&logo=homeassistantcommunitystore)](https://github.com/hacs/integration)
[![GitHub Release](https://img.shields.io/github/v/release/abnvle/ha-imgw-pib-monitor?style=popout&logo=github)](https://github.com/abnvle/ha-imgw-pib-monitor/releases)
[![Downloads](https://img.shields.io/github/downloads/abnvle/ha-imgw-pib-monitor/total?style=popout&logo=github)](https://github.com/abnvle/ha-imgw-pib-monitor/releases)
[![License: MIT](https://img.shields.io/github/license/abnvle/ha-imgw-pib-monitor?style=popout&logo=opensourceinitiative)](https://github.com/abnvle/ha-imgw-pib-monitor/blob/main/LICENSE)
[![HACS Validation](https://img.shields.io/github/actions/workflow/status/abnvle/ha-imgw-pib-monitor/hacs-validation.yml?label=HACS%20Validation&logo=github&style=popout)](https://github.com/abnvle/ha-imgw-pib-monitor/actions/workflows/hacs-validation.yml)
[![Hassfest](https://img.shields.io/github/actions/workflow/status/abnvle/ha-imgw-pib-monitor/hassfest.yml?label=Hassfest&logo=github&style=popout)](https://github.com/abnvle/ha-imgw-pib-monitor/actions/workflows/hassfest.yml)
[![Tests](https://img.shields.io/github/actions/workflow/status/abnvle/ha-imgw-pib-monitor/tests.yml?label=Tests&logo=github&style=popout)](https://github.com/abnvle/ha-imgw-pib-monitor/actions/workflows/tests.yml)
[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20Me%20A%20Coffee-support-yellow?style=popout&logo=buymeacoffee&logoColor=white)](https://buymeacoffee.com/abnvle)

*[Wersja polska](README.md)*

This integration brings data from the Polish Institute of Meteorology and Water Management (IMGW-PIB) into Home Assistant as sensors, a weather entity and map cameras. It works for any location in Poland and needs no API key.

[![Open the repository in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=abnvle&repository=ha-imgw-pib-monitor&category=integration)

## What you get

- Readings from the nearest IMGW stations: synoptic (weather), meteorological (10-minute readings) and river gauge (water level).
- Meteorological and hydrological warnings for your voivodeship or county.
- Optionally, detailed warnings from meteo.imgw.pl with a binary sensor for each phenomenon.
- Optionally, a weather entity with daily and hourly forecasts.
- Optionally, map cameras: rain radar, satellite images, and solar and wind power forecasts.

You can add the integration more than once, for example for your home and a holiday cottage. Each entry has its own stations and settings, while IMGW data is fetched once for all of them.

## Screenshots

Each location creates its own devices: measuring stations, warnings and the forecast.

![Integration entries](docs/integration_entries.png)

<table>
<tr>
<td width="50%">

**Weather forecast**

![Weather forecast](docs/weather_forecast.png)

</td>
<td width="50%">

**Meteorological warnings**

![Meteo warnings](docs/meteo_warnings.png)

</td>
</tr>
</table>

**Hydrological data**

![Hydrological data](docs/hydro_data.png)

## Installation

### HACS

1. Open HACS and search for **IMGW-PIB Monitor** (or use the button above).
2. Install it and restart Home Assistant.

If the integration doesn't show up in the search, add `https://github.com/abnvle/ha-imgw-pib-monitor` as a custom repository in HACS (**⋮ - Custom repositories**, category **Integration**).

### Manual

Copy `custom_components/imgw_pib_monitor` into the `custom_components/` folder of your Home Assistant configuration and restart HA.

## Setup

**Settings - Devices & services - Add integration - IMGW-PIB Monitor.** There are two modes.

**Automatic** uses the coordinates from your Home Assistant settings and looks for the nearest station of each type within 50 km. It works out the voivodeship and county by itself. If you change the HA location, the integration moves to the new nearest stations on its next update.

**Manual** is for a place other than your HA location. You type a town name, pick it from the suggestions (shown with municipality, county and voivodeship), and the integration looks for stations around that point.

Either way, the last step is choosing what to enable: synoptic, meteorological and hydrological data, warnings, detailed warnings, the forecast and maps.

### Options

The **Configure** button on the integration entry lets you change:

- the update interval for station data (5-120 minutes, default 30),
- filtering warnings down to your county (available when the county was detected),
- the weather forecast and detailed warnings (on/off),
- the list of maps,
- the map format: WebP (default, files about 4 times smaller) or PNG. PNG is useful if an automation saves the camera image to a `.png` file.

With several entries, station data is fetched at the shortest interval among them.

## Sensors

### Synoptic station (8)

Temperature (°C), wind speed (m/s), wind direction (°), humidity (%), precipitation total (mm), pressure (hPa). Plus two diagnostic sensors: station ID and distance from the location (km).

Attributes: station name and ID, measurement date and hour, coordinates, distance.

### Meteorological station (10)

Air and ground temperature (°C), average and maximum wind speed and the gust over the last 10 minutes (m/s), wind direction (°), humidity (%), 10-minute precipitation (mm). Diagnostic: station ID and distance.

### Hydrological station (10)

| Sensor | Unit / values |
|---|---|
| Water level | cm |
| Discharge | m³/s |
| Water temperature | °C |
| Water level state | low, medium, high, warning, alarm and more |
| Water level trend | strongly_falling to strongly_rising |
| Remaining to warning level | cm |
| Remaining to alarm level | cm |
| Alarm status | none, warning, alarm |
| Station ID, distance | diagnostic |

The water level sensor carries both thresholds as attributes: `warning_level` and `alarm_level`.

The main source is hydro-back.imgw.pl, the backend of the hydro.imgw.pl website. When hydro-back doesn't respond, the integration switches to the public danepubliczne.imgw.pl API and goes back to hydro-back once it works again. In backup mode water level, thresholds, discharge and water temperature work as usual. The trend is unknown, and the level state only shows "warning" and "alarm", worked out from the thresholds. The station data shows which source was used as `data_source` (`hydro-back` or `danepubliczne`).

### Meteorological and hydrological warnings (8 each)

Number of active warnings, the highest level, and for the most severe warning: event name, level, probability, start and end of validity, and text (up to 255 characters). The full list of active warnings is in the `warnings` attribute of the count sensor.

Meteo warnings are filtered by the TERYT code of your voivodeship or county. Hydro warnings have no TERYT codes, so with county filtering the integration looks for the county name in the area description. If the name isn't there, the warning won't match.

### Detailed warnings from meteo.imgw.pl (6 sensors and 38 binary sensors)

A separate, more detailed source than the standard warnings. It tells apart **present** warnings (issued, including ones starting later) and **active** ones (in force right now).

Sensors: warning count, highest level and the list of phenomenon codes, each in a "present" and an "active" version.

Binary sensors: one for each level (1, 2, 3) and each of the 16 phenomena, again in "present" and "active" versions. Attributes include level, probability, validity dates and the SMS text.

| Code | Phenomenon | Code | Phenomenon |
|---|---|---|---|
| BU | Thunderstorms | PR | Ground frost |
| BG | Thunderstorms with hail | RO | Thaw |
| IS | Heavy snowfall | DB | Heavy rain with thunderstorms |
| ID | Heavy rainfall | MG | Dense fog |
| MS | Freezing fog (rime) | MR | Severe frost |
| OB | Icing | SW | Strong wind |
| OM | Freezing precipitation | UP | Heat |
| OS | Snowfall | ZZ | Blowing and drifting snow |

## Weather forecast

A `weather.*` entity with current conditions (temperature, feels-like, humidity, pressure, wind and gusts, cloud cover) plus hourly and daily forecasts. The daily forecast merges the day and night entries into one day with high and low temperatures. Attributes include precipitation, sunrise and sunset, and the forecast model.

The forecast comes from IMGW API Proxy and is refreshed at most every 10 minutes, even if the entry interval is shorter. The IMGW model only changes once an hour anyway.

## Maps (cameras)

Each selected map is its own `camera.*` entity: an 800×800 px image with an OpenStreetMap base layer, IMGW data, a legend, the time and a location marker. Images are rendered by IMGW API Proxy.

| Group | Maps | Refresh |
|---|---|---|
| Radar | Reflectivity (CMAX), rain rate (SRI), 1-hour precipitation total (PAC) | every 5 min |
| Satellite | Natural colour, infrared clouds (works at night too), water vapour, cloud types | every 10 min |
| Renewables | Solar and wind power output forecast (% of rated capacity) | every 30 min |
| Renewables, animated | The same forecasts as a GIF covering the next 24 hours | every 30 min |

The renewables forecasts come from the ECMWF IFS model (9 km), match meteo.imgw.pl and change on the hour.

<table>
<tr>
<td width="50%">

**Solar power forecast (24 h)**

![PV animation](docs/pv_animation.gif)

</td>
<td width="50%">

**Wind power forecast (24 h)**

![Wind animation](docs/wind_animation.gif)

</td>
</tr>
</table>

Camera attributes: location coordinates, product and image time.

## What is fetched and how often

Station data (synop, meteo, hydro, warnings) is fetched by one shared coordinator for all entries. Each source has a minimum gap between fetches that matches how often IMGW updates it. A shorter interval in the options won't make requests more frequent:

| Source | At most every |
|---|---|
| Meteorological data | 10 min |
| Hydrological data | 15 min |
| Synoptic data, warnings | 30 min |
| Detailed warnings | 60 min |

With hydro-back data, the integration also fetches discharge and water temperature separately for each selected station.

Maps and the forecast use conditional requests: if the image or forecast hasn't changed, the server answers "not modified" and nothing is transferred. When an image stays the same several times in a row, the camera polls less often. Intervals are shifted by a few percent at random so installations don't hit the server in the same second. If the server is overloaded and answers 429 or 503, the integration waits as long as the server asks (30 seconds to 30 minutes).

## When IMGW or the server is down

- Sensors, the weather entity and cameras don't disappear. If a source is down when Home Assistant starts, the entities show up as unavailable and fill in by themselves once data is back. No reload needed.
- A failed fetch doesn't wipe data. The last good values stay, and the integration tries again on the next cycle.
- On an error, a camera keeps showing the last image it got.
- A station sensor is unavailable when the data has no reading for its station.

## What is sent where

- To IMGW: plain requests for station and warning lists, without your location.
- To IMGW API Proxy (`imgw-api-proxy.evtlab.pl`), for the forecast and maps: coordinates rounded to three decimal places (about 110 m) and a `User-Agent` header with the integration version. During setup the proxy also handles the town search.
- To OpenStreetMap Nominatim: your HA coordinates, only during setup in automatic mode (and once when migrating old entries), to find the town name and county.

## Automation examples

Entity IDs depend on the device name, so replace them with yours (Settings - Entities).

Notify about a meteorological warning:

```yaml
automation:
  - alias: "IMGW warning"
    trigger:
      - platform: numeric_state
        entity_id: sensor.imgw_auto_discovery_warnings_meteo_count
        above: 0
    action:
      - service: notify.mobile_app
        data:
          title: "Weather warning"
          message: >
            {{ states('sensor.imgw_auto_discovery_warnings_meteo_latest_event') }},
            level {{ states('sensor.imgw_auto_discovery_warnings_meteo_latest_level') }}
```

High river level:

```yaml
automation:
  - alias: "High water level"
    trigger:
      - platform: state
        entity_id: sensor.imgw_auto_discovery_water_level_alarm
        to: "alarm"
    action:
      - service: notify.mobile_app
        data:
          title: "River at alarm level"
          message: "Water level: {{ states('sensor.imgw_auto_discovery_water_level') }} cm"
```

## Troubleshooting

**No stations found nearby.** Check the coordinates in your HA settings, or use manual mode and enter the nearest larger town. Hydrological stations aren't available everywhere.

**A sensor is unavailable or has no value.** Not every station measures every parameter, and IMGW sometimes returns empty fields. If all sensors of one type are unavailable, that IMGW source is most likely down: the HA log will have a warning naming it.

**Hydro warnings aren't filtered by county.** This only works when the county name appears in the warning's area description. You can turn county filtering off and stay with the voivodeship.

**A camera shows an old image.** Most likely IMGW hasn't published a newer one. The image time is in the `image_timestamp` attribute.

## Data sources

| Data | Address |
|---|---|
| Synop, meteo, warnings | `danepubliczne.imgw.pl/api/data/{synop, meteo, warningsmeteo, warningshydro}` |
| Hydro (main) | `hydro-back.imgw.pl/list/hydro`, `/station/hydro/discharge`, `/station/hydro/water-temperature` |
| Hydro (backup) | `danepubliczne.imgw.pl/api/data/hydro` |
| Detailed warnings | `meteo.imgw.pl/api/meteo/messages/v1/osmet/latest/osmet-teryt` |
| Forecast, maps, search, synop station coordinates | `imgw-api-proxy.evtlab.pl` |

> Data source: Institute of Meteorology and Water Management - National Research Institute (IMGW-PIB).

Technical details are in [ARCHITECTURE_EN.md](ARCHITECTURE_EN.md).

## Author

Łukasz Kozik - [lkozik@evilit.pl](mailto:lkozik@evilit.pl)

Thanks to [Allon](https://github.com/AllonGit/) for help with building the integration.

## License

[MIT](https://github.com/abnvle/ha-imgw-pib-monitor/blob/main/LICENSE)
