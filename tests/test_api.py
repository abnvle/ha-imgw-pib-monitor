"""Tests for the IMGW API client."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from custom_components.imgw_pib_monitor.api import (
    ImgwApiClient,
    ImgwApiConnectionError,
    ImgwApiError,
)

from .conftest import SAMPLE_HYDRO_DATA, SAMPLE_SYNOP_DATA, SAMPLE_METEO_DATA


def _make_mock_session(response_data, status=200):
    """Create a mock aiohttp session with a given response."""
    mock_response = AsyncMock()
    mock_response.status = status
    mock_response.json = AsyncMock(return_value=response_data)
    mock_response.__aenter__ = AsyncMock(return_value=mock_response)
    mock_response.__aexit__ = AsyncMock(return_value=False)

    session = MagicMock(spec=aiohttp.ClientSession)
    session.get = MagicMock(return_value=mock_response)
    return session


class TestImgwApiClientFetch:
    """Tests for the low-level _fetch method."""

    @pytest.mark.asyncio
    async def test_raises_on_non_200(self):
        session = _make_mock_session({}, status=500)
        client = ImgwApiClient(session)

        with pytest.raises(ImgwApiError, match="status 500"):
            await client._fetch("https://example.com/api")

    @pytest.mark.asyncio
    async def test_raises_connection_error_on_client_error(self):
        session = MagicMock(spec=aiohttp.ClientSession)
        mock_cm = AsyncMock()
        mock_cm.__aenter__ = AsyncMock(side_effect=aiohttp.ClientError("timeout"))
        mock_cm.__aexit__ = AsyncMock(return_value=False)
        session.get = MagicMock(return_value=mock_cm)

        client = ImgwApiClient(session)
        with pytest.raises(ImgwApiConnectionError, match="Connection error"):
            await client._fetch("https://example.com/api")


class TestImgwApiClientSynop:
    """Tests for synoptic data methods."""

    @pytest.mark.asyncio
    async def test_get_all_synop_data(self):
        session = _make_mock_session(SAMPLE_SYNOP_DATA)
        client = ImgwApiClient(session)

        result = await client.get_all_synop_data()
        assert isinstance(result, list)
        assert len(result) == 2
        assert result[0]["stacja"] == "Warszawa"

    @pytest.mark.asyncio
    async def test_get_all_synop_data_returns_empty_on_dict(self):
        """If API returns a dict instead of list, return empty list."""
        session = _make_mock_session({"error": "not found"})
        client = ImgwApiClient(session)

        result = await client.get_all_synop_data()
        assert result == []

    @pytest.mark.asyncio
    async def test_get_synop_stations(self):
        session = _make_mock_session(SAMPLE_SYNOP_DATA)
        client = ImgwApiClient(session)

        result = await client.get_synop_stations()
        assert isinstance(result, dict)
        assert result["12375"] == "Warszawa"
        assert result["12566"] == "Kraków"


class TestImgwApiClientHydro:
    """Tests for hydrological data methods (hydro-back API)."""

    @pytest.mark.asyncio
    async def test_get_all_hydro_data(self):
        """Hydro data is fetched via main session with User-Agent header."""
        session = _make_mock_session(SAMPLE_HYDRO_DATA)
        client = ImgwApiClient(session)

        result = await client.get_all_hydro_data()
        assert len(result) == 1
        assert result[0]["name"] == "WARSZAWA"

    @pytest.mark.asyncio
    async def test_get_hydro_stations_includes_river(self):
        session = _make_mock_session(SAMPLE_HYDRO_DATA)
        client = ImgwApiClient(session)

        result = await client.get_hydro_stations()
        assert "150190370" in result
        assert "Wisła" in result["150190370"]
        assert "WARSZAWA" in result["150190370"]


class TestImgwApiClientMeteo:
    """Tests for meteorological data methods."""

    @pytest.mark.asyncio
    async def test_get_all_meteo_data(self):
        session = _make_mock_session(SAMPLE_METEO_DATA)
        client = ImgwApiClient(session)

        result = await client.get_all_meteo_data()
        assert len(result) == 1
        assert result[0]["nazwa_stacji"] == "Warszawa"

    @pytest.mark.asyncio
    async def test_get_meteo_stations(self):
        session = _make_mock_session(SAMPLE_METEO_DATA)
        client = ImgwApiClient(session)

        result = await client.get_meteo_stations()
        assert result["249200080"] == "Warszawa"


class TestImgwApiClientWarnings:
    """Tests for warning data methods."""

    @pytest.mark.asyncio
    async def test_get_warnings_meteo(self):
        session = _make_mock_session([{"test": "data"}])
        client = ImgwApiClient(session)

        result = await client.get_warnings_meteo()
        assert isinstance(result, list)
        assert len(result) == 1

    @pytest.mark.asyncio
    async def test_get_warnings_hydro(self):
        session = _make_mock_session([{"test": "data"}])
        client = ImgwApiClient(session)

        result = await client.get_warnings_hydro()
        assert isinstance(result, list)

    @pytest.mark.asyncio
    async def test_warnings_returns_empty_on_dict_response(self):
        session = _make_mock_session({"status": "no warnings"})
        client = ImgwApiClient(session)

        result = await client.get_warnings_meteo()
        assert result == []


# ── Hydro backup source (danepubliczne) ───────────────────────

SAMPLE_PUBLIC_HYDRO = [
    {
        "id_stacji": "150190370", "stacja": "Warszawa-Bulwary", "rzeka": "Wisła",
        "wojewodztwo": "mazowieckie", "lon": "21.0306", "lat": "52.2386",
        "stan_alarmowy": "650", "stan_ostrzegawczy": "600",
        "stan_wody": "612", "stan_wody_data_pomiaru": "2026-12-14 12:50:00",
        "temperatura_wody": "3.4", "temperatura_wody_data_pomiaru": "2026-12-14 12:00:00",
        "przeplyw": "310.5", "przeplyw_data": "2026-12-14 11:50:00",
    },
    {"id_stacji": None, "stacja": "bez kodu"},
]


def _make_routed_session(routes):
    """Mock session answering per URL prefix: {prefix: (status, json) | Exception}."""
    def _get(url, **kwargs):
        for prefix, answer in routes.items():
            if url.startswith(prefix):
                if isinstance(answer, Exception):
                    raise answer
                status, data = answer
                resp = AsyncMock()
                resp.status = status
                resp.json = AsyncMock(return_value=data)
                resp.__aenter__ = AsyncMock(return_value=resp)
                resp.__aexit__ = AsyncMock(return_value=False)
                return resp
        raise AssertionError(f"unexpected URL {url}")

    session = MagicMock(spec=aiohttp.ClientSession)
    session.get = MagicMock(side_effect=_get)
    return session


HYDRO_BACK = "https://hydro-back.imgw.pl/list/hydro"
PUBLIC = "https://danepubliczne.imgw.pl/api/data/hydro"


class TestHydroBackup:
    """hydro-back stays primary; danepubliczne is used only when it fails."""

    @pytest.mark.asyncio
    async def test_hydro_back_is_primary(self):
        session = _make_routed_session({HYDRO_BACK: (200, SAMPLE_HYDRO_DATA), PUBLIC: (200, SAMPLE_PUBLIC_HYDRO)})
        client = ImgwApiClient(session)
        result = await client.get_all_hydro_data()
        assert result == SAMPLE_HYDRO_DATA
        assert client.hydro_source == "hydro-back"
        assert all(c.args[0].startswith(HYDRO_BACK) for c in session.get.call_args_list)

    @pytest.mark.asyncio
    async def test_backup_when_hydro_back_unreachable(self):
        session = _make_routed_session({
            HYDRO_BACK: aiohttp.ClientConnectorError(MagicMock(), OSError("Name or service not known")),
            PUBLIC: (200, SAMPLE_PUBLIC_HYDRO),
        })
        client = ImgwApiClient(session)
        result = await client.get_all_hydro_data()
        assert client.hydro_source == "danepubliczne"
        assert len(result) == 1  # record without id_stacji dropped
        r = result[0]
        assert r["code"] == "150190370"
        assert r["_source"] == "danepubliczne"
        assert r["currentState"] == {"value": "612", "date": "2026-12-14T12:50:00"}
        assert r["statusCode"] == "warning"
        assert r["flow"]["value"] == "310.5"

    @pytest.mark.asyncio
    async def test_backup_when_hydro_back_returns_empty_or_error(self):
        for answer in [(200, []), (503, {})]:
            session = _make_routed_session({HYDRO_BACK: answer, PUBLIC: (200, SAMPLE_PUBLIC_HYDRO)})
            client = ImgwApiClient(session)
            assert (await client.get_all_hydro_data())[0]["code"] == "150190370"

    @pytest.mark.asyncio
    async def test_both_sources_down_returns_empty(self):
        session = _make_routed_session({HYDRO_BACK: (503, {}), PUBLIC: (500, {})})
        client = ImgwApiClient(session)
        assert await client.get_all_hydro_data() == []

    @pytest.mark.asyncio
    async def test_station_list_works_from_backup(self):
        session = _make_routed_session({HYDRO_BACK: (503, {}), PUBLIC: (200, SAMPLE_PUBLIC_HYDRO)})
        client = ImgwApiClient(session)
        stations = await client.get_hydro_stations()
        assert stations == {"150190370": "Warszawa-Bulwary (Wisła)"}

    def test_status_thresholds(self):
        from custom_components.imgw_pib_monitor.api import convert_public_hydro
        base = {"id_stacji": "1", "stan_ostrzegawczy": "600", "stan_alarmowy": "650"}
        assert convert_public_hydro({**base, "stan_wody": "650"})["statusCode"] == "alarm"
        assert convert_public_hydro({**base, "stan_wody": "599"})["statusCode"] is None
        assert convert_public_hydro({**base, "stan_wody": None})["statusCode"] is None


class TestNoActiveWarnings:
    """Issue #12: danepubliczne answers 404 when no warnings are in force."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("method", ["get_warnings_meteo", "get_warnings_hydro"])
    async def test_404_is_empty_list_without_warning_log(self, method, caplog):
        client = ImgwApiClient(_make_mock_session({}, status=404))
        with caplog.at_level("WARNING"):
            assert await getattr(client, method)() == []
        assert not [r for r in caplog.records if r.levelname == "WARNING"]

    @pytest.mark.asyncio
    async def test_no_products_message_is_empty_list(self, caplog):
        data = {"status": False, "message": "No products were found"}
        client = ImgwApiClient(_make_mock_session(data))
        with caplog.at_level("WARNING"):
            assert await client.get_warnings_hydro() == []
        assert not [r for r in caplog.records if r.levelname == "WARNING"]

    @pytest.mark.asyncio
    async def test_other_errors_still_raise(self):
        client = ImgwApiClient(_make_mock_session({}, status=500))
        with pytest.raises(ImgwApiError, match="status 500"):
            await client.get_warnings_meteo()

    @pytest.mark.asyncio
    async def test_404_on_station_list_is_still_an_error(self):
        client = ImgwApiClient(_make_mock_session({}, status=404))
        with pytest.raises(ImgwApiError):
            await client.get_all_synop_data()
