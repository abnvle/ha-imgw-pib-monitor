"""Tests for config entry setup."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.imgw_pib_monitor import async_setup_entry
from custom_components.imgw_pib_monitor.const import (
    CONF_ENABLE_WEATHER_FORECAST,
    DOMAIN,
)

MODULE = "custom_components.imgw_pib_monitor"


def _make_forecast_coordinator(success: bool) -> MagicMock:
    """Forecast coordinator mock behaving like DataUpdateCoordinator."""
    coordinator = MagicMock()
    error = UpdateFailed("IMGW forecast API returned 502")

    async def _refresh() -> None:
        coordinator.last_update_success = success
        coordinator.last_exception = None if success else error

    coordinator.async_refresh = AsyncMock(side_effect=_refresh)
    coordinator.async_config_entry_first_refresh = AsyncMock(
        side_effect=None if success else error
    )
    return coordinator


async def _setup_with_forecast(forecast_coordinator: MagicMock):
    hass = MagicMock()
    hass.data = {DOMAIN: {"global_coordinator": MagicMock()}}
    hass.config_entries.async_entries.return_value = []
    hass.config_entries.async_forward_entry_setups = AsyncMock()

    entry = MagicMock()
    entry.entry_id = "test_entry_123"
    entry.data = {CONF_ENABLE_WEATHER_FORECAST: True}

    data_coordinator = MagicMock()
    data_coordinator.async_refresh = AsyncMock()
    data_coordinator.last_update_success = True
    integration = MagicMock()
    integration.async_get_platforms = AsyncMock()

    with (
        patch(f"{MODULE}.ImgwDataUpdateCoordinator", return_value=data_coordinator),
        patch(f"{MODULE}.ImgwForecastCoordinator", return_value=forecast_coordinator),
        patch(f"{MODULE}.async_get_loaded_integration", return_value=integration),
        patch(f"{MODULE}._async_cleanup_enhanced_warnings"),
        patch(f"{MODULE}._async_cleanup_radar"),
    ):
        assert await async_setup_entry(hass, entry) is True

    platforms = hass.config_entries.async_forward_entry_setups.call_args.args[1]
    return hass, platforms


@pytest.mark.asyncio
async def test_weather_set_up_when_forecast_api_down_at_startup():
    """A forecast API outage at startup must not drop the weather entity."""
    forecast_coordinator = _make_forecast_coordinator(success=False)

    hass, platforms = await _setup_with_forecast(forecast_coordinator)

    assert "weather" in platforms
    assert hass.data[DOMAIN]["test_entry_123_forecast"] is forecast_coordinator


@pytest.mark.asyncio
async def test_weather_set_up_when_forecast_api_up():
    forecast_coordinator = _make_forecast_coordinator(success=True)

    hass, platforms = await _setup_with_forecast(forecast_coordinator)

    assert "weather" in platforms
    assert hass.data[DOMAIN]["test_entry_123_forecast"] is forecast_coordinator


@pytest.mark.asyncio
async def test_radar_camera_set_up_when_api_down_at_startup():
    """An API outage at startup must not drop the radar camera either."""
    from custom_components.imgw_pib_monitor.const import (
        CONF_ENABLE_RADAR_CAMERA,
        CONF_RADAR_PRODUCTS,
    )

    radar = _make_forecast_coordinator(success=False)

    hass = MagicMock()
    hass.data = {DOMAIN: {"global_coordinator": MagicMock()}}
    hass.config_entries.async_entries.return_value = []
    hass.config_entries.async_forward_entry_setups = AsyncMock()

    entry = MagicMock()
    entry.entry_id = "test_entry_123"
    entry.data = {CONF_ENABLE_RADAR_CAMERA: True, CONF_RADAR_PRODUCTS: ["cmax"]}

    data_coordinator = MagicMock()
    data_coordinator.async_refresh = AsyncMock()
    data_coordinator.last_update_success = True
    integration = MagicMock()
    integration.async_get_platforms = AsyncMock()

    with (
        patch(f"{MODULE}.ImgwDataUpdateCoordinator", return_value=data_coordinator),
        patch(f"{MODULE}.ImgwRadarCoordinator", return_value=radar),
        patch(f"{MODULE}.async_get_loaded_integration", return_value=integration),
        patch(f"{MODULE}._async_cleanup_enhanced_warnings"),
        patch(f"{MODULE}._async_cleanup_forecast"),
        patch(f"{MODULE}.er.async_get"),
    ):
        assert await async_setup_entry(hass, entry) is True

    platforms = hass.config_entries.async_forward_entry_setups.call_args.args[1]
    assert "camera" in platforms
    assert hass.data[DOMAIN]["test_entry_123_radar_cmax"] is radar
    radar.async_config_entry_first_refresh.assert_not_called()


@pytest.mark.asyncio
async def test_entry_loads_when_station_data_down_at_startup():
    """IMGW station data outage at startup: entry still loads (no ConfigEntryNotReady)."""
    data_coordinator = _make_forecast_coordinator(success=False)

    hass = MagicMock()
    hass.data = {DOMAIN: {"global_coordinator": MagicMock()}}
    hass.config_entries.async_entries.return_value = []
    hass.config_entries.async_forward_entry_setups = AsyncMock()

    entry = MagicMock()
    entry.entry_id = "test_entry_123"
    entry.data = {}

    integration = MagicMock()
    integration.async_get_platforms = AsyncMock()

    with (
        patch(f"{MODULE}.ImgwDataUpdateCoordinator", return_value=data_coordinator),
        patch(f"{MODULE}.async_get_loaded_integration", return_value=integration),
        patch(f"{MODULE}._async_cleanup_enhanced_warnings"),
        patch(f"{MODULE}._async_cleanup_forecast"),
        patch(f"{MODULE}._async_cleanup_radar"),
    ):
        assert await async_setup_entry(hass, entry) is True

    data_coordinator.async_config_entry_first_refresh.assert_not_called()
    assert hass.data[DOMAIN]["test_entry_123"] is data_coordinator
    assert "sensor" in hass.config_entries.async_forward_entry_setups.call_args.args[1]


# ── device registry cleanup (issue #15) ───────────────────────

def _device(device_id: str, identifier: str) -> MagicMock:
    device = MagicMock()
    device.id = device_id
    device.name = device_id
    device.identifiers = {(DOMAIN, identifier)}
    return device


@pytest.mark.parametrize(
    ("cleanup", "identifier"),
    [("_async_cleanup_forecast", "forecast_e1"), ("_async_cleanup_radar", "radar_e1")],
)
def test_cleanup_finds_device_without_deprecated_lookup(cleanup, identifier):
    """Device is found among the entry's own devices, never via async_get_device()."""
    import custom_components.imgw_pib_monitor as integration

    entry = MagicMock()
    entry.entry_id = "e1"
    dev_reg = MagicMock()
    dev_reg.async_get_device.side_effect = AssertionError("deprecated API used")
    devices = [_device("other", "synop_123"), _device("target", identifier)]

    with (
        patch(f"{MODULE}.er.async_get"),
        patch(f"{MODULE}.dr.async_get", return_value=dev_reg),
        patch(f"{MODULE}.dr.async_entries_for_config_entry", return_value=devices) as entries,
    ):
        getattr(integration, cleanup)(MagicMock(), entry)

    entries.assert_called_with(dev_reg, "e1")
    dev_reg.async_remove_device.assert_called_once_with("target")
    dev_reg.async_get_device.assert_not_called()


def test_cleanup_without_device_removes_nothing():
    import custom_components.imgw_pib_monitor as integration

    entry = MagicMock()
    entry.entry_id = "e1"
    dev_reg = MagicMock()
    with (
        patch(f"{MODULE}.er.async_get"),
        patch(f"{MODULE}.dr.async_get", return_value=dev_reg),
        patch(f"{MODULE}.dr.async_entries_for_config_entry", return_value=[]),
    ):
        integration._async_cleanup_forecast(MagicMock(), entry)
    dev_reg.async_remove_device.assert_not_called()
