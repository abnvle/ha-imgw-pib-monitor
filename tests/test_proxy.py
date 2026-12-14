"""Tests for proxy request behaviour (conditional GET, backoff, coordinators)."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest

from custom_components.imgw_pib_monitor import coordinator as coord_mod
from custom_components.imgw_pib_monitor.const import USER_AGENT
from custom_components.imgw_pib_monitor.coordinator import (
    ImgwForecastCoordinator,
    ImgwRadarAnimCoordinator,
    ImgwRadarCoordinator,
)
from custom_components.imgw_pib_monitor.proxy import (
    ProxyResponse,
    conditional_get,
    jittered,
    retry_after_seconds,
    round_coord,
)


# ── helpers ───────────────────────────────────────────────────

def _session(status=200, body=b"x", headers=None):
    resp = AsyncMock()
    resp.status = status
    resp.headers = headers or {}
    resp.read = AsyncMock(return_value=body)
    resp.__aenter__ = AsyncMock(return_value=resp)
    resp.__aexit__ = AsyncMock(return_value=False)
    session = MagicMock(spec=aiohttp.ClientSession)
    session.get = MagicMock(return_value=resp)
    return session


def _bare(cls, **attrs):
    """Coordinator instance without HA runtime (skips DataUpdateCoordinator.__init__)."""
    obj = cls.__new__(cls)
    obj.hass = MagicMock()
    obj.data = None
    for k, v in attrs.items():
        setattr(obj, k, v)
    return obj


def _radar(**attrs):
    base = dict(
        lat=52.229676, lon=21.012229, product="cmax", image_format="webp",
        image_bytes=None, image_timestamp=None, content_type="image/webp",
        _etag=None, _base_interval=300, _max_interval=600, _unchanged_count=0,
        update_interval=timedelta(seconds=300),
    )
    base.update(attrs)
    return _bare(ImgwRadarCoordinator, **base)


async def _run(coord, response):
    with patch.object(coord_mod, "async_get_clientsession"), \
         patch.object(coord_mod, "conditional_get", AsyncMock(return_value=response)) as cg:
        result = await coord._async_update_data()
    return result, cg


# ── proxy helpers ─────────────────────────────────────────────

def test_round_coord():
    assert round_coord(52.229676123) == 52.23
    assert round_coord("21.0122291") == 21.012
    assert round_coord(None) is None


def test_jitter_bounds():
    for _ in range(200):
        assert 270 <= jittered(300) <= 330


def test_retry_after():
    assert retry_after_seconds({"Retry-After": "10"}) == 30       # clamped up
    assert retry_after_seconds({"Retry-After": "300"}) == 300
    assert retry_after_seconds({"Retry-After": "99999"}) == 1800  # clamped down
    assert retry_after_seconds({}) == 120
    assert retry_after_seconds({"Retry-After": "Wed, 21 Oct"}) == 120


@pytest.mark.asyncio
async def test_conditional_get_headers_and_no_cache_busting():
    session = _session(200, b"img", {"ETag": '"v1"'})
    r = await conditional_get(session, "/radar", {"lat": 52.23, "lon": 21.012, "product": "cmax", "format": None}, etag='"v0"')
    args, kwargs = session.get.call_args
    assert args[0].endswith("/radar")
    assert kwargs["params"] == {"lat": 52.23, "lon": 21.012, "product": "cmax"}
    assert "t" not in kwargs["params"]
    assert kwargs["headers"] == {"User-Agent": USER_AGENT, "If-None-Match": '"v0"'}
    assert "Cache-Control" not in kwargs["headers"]
    assert r.status == 200 and r.body == b"img" and r.etag == '"v1"'


@pytest.mark.asyncio
async def test_conditional_get_304_keeps_etag():
    r = await conditional_get(_session(304, b""), "/radar", {}, etag='"v1"')
    assert r.not_modified and r.body is None and r.etag == '"v1"'


# ── radar coordinator ─────────────────────────────────────────

@pytest.mark.asyncio
async def test_radar_params_rounded_webp():
    c = _radar()
    assert c._params() == {"lat": 52.23, "lon": 21.012, "product": "cmax", "format": "webp"}
    assert _radar(image_format="png")._params()["format"] is None


@pytest.mark.asyncio
async def test_radar_200_stores_image_etag_and_type():
    c = _radar()
    resp = ProxyResponse(200, b"WEBP", '"e1"', {"X-Radar-Timestamp": "100", "Content-Type": "image/webp", "X-Cache": "HIT"})
    result, cg = await _run(c, resp)
    assert result == {"timestamp": "100"}
    assert c.image_bytes == b"WEBP" and c._etag == '"e1"' and c.content_type == "image/webp"
    assert cg.call_args.kwargs["etag"] is None  # no image yet → no If-None-Match


@pytest.mark.asyncio
async def test_radar_304_keeps_image_and_sends_etag():
    c = _radar(image_bytes=b"OLD", image_timestamp="100", _etag='"e1"')
    result, cg = await _run(c, ProxyResponse(304, None, '"e1"', {}))
    assert cg.call_args.kwargs["etag"] == '"e1"'
    assert c.image_bytes == b"OLD" and result == {"timestamp": "100"}
    assert c._unchanged_count == 1


@pytest.mark.asyncio
async def test_radar_unchanged_twice_extends_interval():
    c = _radar(image_bytes=b"OLD", image_timestamp="100", _etag='"e1"', _unchanged_count=1)
    await _run(c, ProxyResponse(304, None, '"e1"', {}))
    assert 540 <= c.update_interval.total_seconds() <= 660


@pytest.mark.asyncio
async def test_radar_throttled_honours_retry_after():
    c = _radar(image_bytes=b"OLD", image_timestamp="100")
    await _run(c, ProxyResponse(503, None, None, {"Retry-After": "900"}))
    assert c.image_bytes == b"OLD"
    assert 810 <= c.update_interval.total_seconds() <= 990


@pytest.mark.asyncio
async def test_radar_stale_answer_does_not_store_etag():
    c = _radar()
    await _run(c, ProxyResponse(200, b"STALE", '"old"', {"X-Cache": "STALE", "X-Radar-Timestamp": "90"}))
    assert c.image_bytes == b"STALE" and c._etag is None


@pytest.mark.asyncio
async def test_radar_network_error_keeps_image():
    c = _radar(image_bytes=b"OLD", image_timestamp="100")
    with patch.object(coord_mod, "async_get_clientsession"), \
         patch.object(coord_mod, "conditional_get", AsyncMock(side_effect=aiohttp.ClientError("boom"))):
        assert await c._async_update_data() == {"timestamp": "100"}


@pytest.mark.asyncio
async def test_anim_params_and_result():
    c = _bare(
        ImgwRadarAnimCoordinator, lat=50.1, lon=19.9, product="oze_pv", hours=24,
        image_bytes=None, image_timestamp=None, content_type="image/gif", _etag=None,
        _base_interval=1800, _max_interval=1800, _unchanged_count=0,
        update_interval=timedelta(seconds=1800),
    )
    assert c._params() == {"lat": 50.1, "lon": 19.9, "product": "oze_pv", "animate": 24}
    result, _ = await _run(c, ProxyResponse(200, b"GIF89a", '"g"', {"Content-Type": "image/gif"}))
    assert result == {"hours": 24} and c.image_bytes == b"GIF89a"


# ── forecast coordinator ──────────────────────────────────────

def _forecast(**attrs):
    base = dict(
        lat=52.229676, lon=21.012229, _etag=None, _payload_hash=None,
        _base_interval=600, _max_interval=3600, _unchanged_count=0,
        update_interval=timedelta(seconds=600),
    )
    base.update(attrs)
    return _bare(ImgwForecastCoordinator, **base)


@pytest.mark.asyncio
async def test_forecast_200_then_304():
    c = _forecast()
    result, cg = await _run(c, ProxyResponse(200, b'{"current": {"temp": 3}}', 'W/"f1"', {}))
    assert result == {"current": {"temp": 3}} and c._etag == 'W/"f1"'
    assert cg.call_args.args[2] == {"lat": 52.23, "lon": 21.012}

    c.data = result
    result2, cg2 = await _run(c, ProxyResponse(304, None, 'W/"f1"', {}))
    assert cg2.call_args.kwargs["etag"] == 'W/"f1"'
    assert result2 is result


@pytest.mark.asyncio
async def test_forecast_error_keeps_previous_data():
    c = _forecast(data={"current": {"temp": 1}})
    result, _ = await _run(c, ProxyResponse(502, None, None, {}))
    assert result == {"current": {"temp": 1}}


def test_forecast_interval_floor():
    """General update interval of 5 min must not make forecast poll faster than 10 min."""
    with patch.object(coord_mod.DataUpdateCoordinator, "__init__", return_value=None):
        c = ImgwForecastCoordinator(MagicMock(), 52.0, 21.0, update_interval_minutes=5)
    assert c._base_interval == 600


@pytest.mark.asyncio
@pytest.mark.parametrize("resp", [
    ProxyResponse(502, None, None, {}),
    ProxyResponse(503, None, None, {"Retry-After": "60"}),
])
async def test_radar_failure_without_image_marks_unavailable(resp):
    """No image yet + error → UpdateFailed, so the camera shows unavailable."""
    from homeassistant.helpers.update_coordinator import UpdateFailed

    with pytest.raises(UpdateFailed):
        await _run(_radar(), resp)
