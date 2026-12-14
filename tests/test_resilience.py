"""Station data survives IMGW outages: last good data kept, sensors kept."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.imgw_pib_monitor import sensor as sensor_mod
from custom_components.imgw_pib_monitor.api import ImgwApiError
from custom_components.imgw_pib_monitor.const import (
    CONF_SELECTED_HYDRO,
    DATA_TYPE_HYDRO,
    DATA_TYPE_METEO,
    DATA_TYPE_SYNOP,
    DATA_TYPE_WARNINGS_HYDRO,
    DATA_TYPE_WARNINGS_METEO,
    DOMAIN,
)
from custom_components.imgw_pib_monitor.coordinator import ImgwGlobalDataCoordinator
from custom_components.imgw_pib_monitor.sensor import (
    HYDRO_SENSORS,
    ImgwSensorEntity,
    sensor_unique_id,
)

SYNOP = [{"id_stacji": "12375", "temperatura": "3.1"}]
HYDRO = [{"code": "152210170", "name": "WARSZAWA-BULWARY"}]


def _global(api) -> ImgwGlobalDataCoordinator:
    c = ImgwGlobalDataCoordinator.__new__(ImgwGlobalDataCoordinator)
    c.hass = MagicMock()
    c.hass.config_entries.async_entries.return_value = []
    c.api = api
    c._semaphore = asyncio.Semaphore(2)
    c._synop_coords_loaded = True
    c.synop_coords = {}
    c._endpoint_cache = {}
    c._endpoint_last_fetch = {}
    c._last_fetch_time = 0
    return c


def _api(synop=SYNOP, hydro=HYDRO):
    api = MagicMock()
    api.get_all_synop_data = AsyncMock(return_value=synop)
    api.get_all_hydro_data = AsyncMock(return_value=hydro)
    api.get_all_meteo_data = AsyncMock(return_value=[{"kod_stacji": "1"}])
    api.get_warnings_meteo = AsyncMock(return_value=[])
    api.get_warnings_hydro = AsyncMock(return_value=[])
    return api


def _expire(c):
    for k in c._endpoint_last_fetch:
        c._endpoint_last_fetch[k] = -1e9


@pytest.mark.asyncio
async def test_failed_endpoints_keep_last_good_data():
    api = _api()
    c = _global(api)
    first = await c._async_update_data()
    assert first[DATA_TYPE_HYDRO] == HYDRO and first[DATA_TYPE_SYNOP] == SYNOP

    _expire(c)
    api.get_all_hydro_data = AsyncMock(return_value=[])          # both hydro sources down
    api.get_all_synop_data = AsyncMock(side_effect=ImgwApiError("502"))
    second = await c._async_update_data()

    assert second[DATA_TYPE_HYDRO] == HYDRO
    assert second[DATA_TYPE_SYNOP] == SYNOP
    # Not marked as fetched → retried on the next cycle, not after a full TTL
    assert c._endpoint_last_fetch[DATA_TYPE_HYDRO] == -1e9
    assert c._endpoint_last_fetch[DATA_TYPE_SYNOP] == -1e9


@pytest.mark.asyncio
async def test_empty_warning_list_is_valid_data():
    api = _api()
    c = _global(api)
    api.get_warnings_meteo = AsyncMock(return_value=[{"id": 1}])
    await c._async_update_data()

    _expire(c)
    api.get_warnings_meteo = AsyncMock(return_value=[])  # warnings ended
    data = await c._async_update_data()
    assert data[DATA_TYPE_WARNINGS_METEO] == []


@pytest.mark.asyncio
async def test_failed_endpoint_without_previous_data_uses_default():
    api = _api(hydro=[])
    c = _global(api)
    data = await c._async_update_data()
    assert data[DATA_TYPE_HYDRO] == []
    assert DATA_TYPE_HYDRO not in c._endpoint_last_fetch
    assert data[DATA_TYPE_METEO] and data[DATA_TYPE_WARNINGS_HYDRO] == []


# ── sensors ───────────────────────────────────────────────────

def _coordinator(data):
    coordinator = MagicMock()
    coordinator.data = data
    coordinator.last_update_success = data is not None
    coordinator.config_entry.entry_id = "e1"
    coordinator.config_data = {}
    return coordinator


async def _setup_sensors(data, registered_keys):
    coordinator = _coordinator(data)
    hass = MagicMock()
    hass.data = {DOMAIN: {"e1": coordinator}}
    entry = MagicMock()
    entry.entry_id = "e1"
    entry.data = {CONF_SELECTED_HYDRO: ["152210170"]}

    registered = {sensor_unique_id("e1", k, "152210170") for k in registered_keys}
    registry = MagicMock()
    registry.async_get_entity_id.side_effect = (
        lambda domain, platform, uid: "sensor.x" if uid in registered else None
    )
    added = []
    with patch.object(sensor_mod.er, "async_get", return_value=registry):
        await sensor_mod.async_setup_entry(hass, entry, added.extend)
    return added


@pytest.mark.asyncio
async def test_registered_station_sensors_kept_without_data():
    keys = [HYDRO_SENSORS[0].key, HYDRO_SENSORS[1].key]
    added = await _setup_sensors(None, keys)
    assert sorted(e.entity_description.key for e in added) == sorted(keys)
    assert all(not e.available for e in added)


@pytest.mark.asyncio
async def test_new_install_without_data_creates_no_station_sensors():
    assert await _setup_sensors(None, []) == []


@pytest.mark.asyncio
async def test_station_missing_from_data_is_unavailable():
    data = {DATA_TYPE_HYDRO: {}}
    added = await _setup_sensors(data, [HYDRO_SENSORS[0].key])
    assert len(added) == 1 and not added[0].available


def test_station_with_data_is_available():
    data = {DATA_TYPE_HYDRO: {"152210170": {"water_level": 100}}}
    entity = ImgwSensorEntity(_coordinator(data), HYDRO_SENSORS[0], DATA_TYPE_HYDRO, "152210170")
    assert entity.available



@pytest.mark.asyncio
async def test_ended_warnings_are_cleared_when_api_answers_404():
    """Warnings must not stay on screen after IMGW stops publishing them."""
    from custom_components.imgw_pib_monitor.api import ImgwApiClient, ImgwApiNotFoundError

    api = _api()
    api.get_warnings_meteo = AsyncMock(return_value=[{"id": "w1"}])
    c = _global(api)
    assert (await c._async_update_data())[DATA_TYPE_WARNINGS_METEO] == [{"id": "w1"}]

    # Real client method, 404 from the API ("no warnings in force")
    client = ImgwApiClient(MagicMock())
    client._fetch = AsyncMock(side_effect=ImgwApiNotFoundError("404"))
    api.get_warnings_meteo = client.get_warnings_meteo
    _expire(c)
    assert (await c._async_update_data())[DATA_TYPE_WARNINGS_METEO] == []
