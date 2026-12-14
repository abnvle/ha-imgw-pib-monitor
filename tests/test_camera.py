"""Camera entities built on Home Assistant's real Camera class."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from custom_components.imgw_pib_monitor.camera import ImgwRadarAnimCamera, ImgwRadarCamera


def _coordinator(content_type: str, image: bytes | None):
    coordinator = MagicMock()
    coordinator.content_type = content_type
    coordinator.image_bytes = image
    coordinator.image_timestamp = None
    return coordinator


def _entry():
    entry = MagicMock()
    entry.entry_id = "e1"
    entry.data = {}
    entry.title = "Test"
    return entry


@pytest.mark.asyncio
@pytest.mark.parametrize(("cls", "product", "content_type"), [
    (ImgwRadarCamera, "cmax", "image/webp"),
    (ImgwRadarCamera, "infrared", "image/png"),
    (ImgwRadarAnimCamera, "oze_pv_anim", "image/gif"),
])
async def test_camera_builds_and_serves_image(cls, product, content_type):
    """Camera.__init__ assigns content_type - our entity must accept that."""
    coordinator = _coordinator(content_type, b"IMG")
    camera = cls(coordinator, _entry(), product)
    assert camera.content_type == content_type

    assert await camera.async_camera_image() == b"IMG"
    assert camera.content_type == content_type


@pytest.mark.asyncio
async def test_camera_content_type_follows_response():
    """Proxy without WebP support answers PNG - the camera reports PNG."""
    coordinator = _coordinator("image/webp", None)
    camera = ImgwRadarCamera(coordinator, _entry(), "cmax")
    coordinator.content_type = "image/png"
    coordinator.image_bytes = b"PNG"
    assert await camera.async_camera_image() == b"PNG"
    assert camera.content_type == "image/png"


@pytest.mark.parametrize("cls", [ImgwRadarCamera, ImgwRadarAnimCamera])
def test_camera_device_info_is_device_info(cls):
    from homeassistant.helpers.device_registry import DeviceEntryType

    info = cls(_coordinator("image/png", None), _entry(), "cmax").device_info
    get = (lambda k: info[k]) if isinstance(info, dict) else (lambda k: getattr(info, k))
    assert get("identifiers") == {("imgw_pib_monitor", "radar_e1")}
    assert get("entry_type") == DeviceEntryType.SERVICE
    assert get("name").startswith("IMGW Radar - ")
