"""Shared HTTP behaviour for requests to the IMGW API Proxy.

Everything that talks to FORECAST_API_URL goes through here so that all of it:
- identifies itself with a versioned User-Agent (lets the server tell
  integration versions apart),
- sends coordinates rounded to ~110 m (the server shares renders per grid
  cell anyway; full GPS precision only identifies a home),
- uses conditional requests (ETag / If-None-Match → 304, no body),
- never busts caches (no `t=` timestamp, no `Cache-Control: no-cache`),
- backs off on 429 / 503 using Retry-After instead of retrying at full rate.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import random
from typing import Any

import aiohttp

from .const import FORECAST_API_URL, USER_AGENT

# 3 decimals ≈ 110 m. The proxy snaps radar maps to 0.01° and satellite/OZE
# to 0.05° cells, so this loses nothing visible.
COORD_DECIMALS = 3

# Bounds for honouring Retry-After (seconds)
MIN_RETRY_AFTER = 30
MAX_RETRY_AFTER = 30 * 60
DEFAULT_RETRY_AFTER = 120


def round_coord(value: float | str | None) -> float | None:
    """Round a coordinate for sending to the proxy."""
    if value is None:
        return None
    return round(float(value), COORD_DECIMALS)


def proxy_url(path: str) -> str:
    """Absolute proxy URL for a path like '/radar'."""
    return f"{FORECAST_API_URL}{path}"


def jittered(seconds: float, spread: float = 0.1) -> float:
    """seconds ± spread (default ±10%) so installs don't poll in lockstep."""
    return seconds * (1 + random.uniform(-spread, spread))


def retry_after_seconds(headers: Any) -> int:
    """Seconds from a Retry-After header (delta form), clamped; default if absent."""
    raw = headers.get("Retry-After") if headers else None
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_RETRY_AFTER
    return max(MIN_RETRY_AFTER, min(MAX_RETRY_AFTER, value))


@dataclass
class ProxyResponse:
    """Result of a conditional GET."""

    status: int
    body: bytes | None = None
    etag: str | None = None
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def not_modified(self) -> bool:
        return self.status == 304

    @property
    def throttled(self) -> bool:
        return self.status in (429, 503)


async def conditional_get(
    session: aiohttp.ClientSession,
    path: str,
    params: dict[str, Any],
    etag: str | None = None,
    timeout: float = 30,
) -> ProxyResponse:
    """GET from the proxy with If-None-Match; body only on 200.

    Raises aiohttp.ClientError / asyncio.TimeoutError on network errors.
    """
    headers = {"User-Agent": USER_AGENT}
    if etag:
        headers["If-None-Match"] = etag
    async with session.get(
        proxy_url(path),
        params={k: v for k, v in params.items() if v is not None},
        headers=headers,
        timeout=aiohttp.ClientTimeout(total=timeout),
    ) as resp:
        resp_headers = {k: v for k, v in resp.headers.items()}
        if resp.status == 200:
            return ProxyResponse(200, await resp.read(), resp.headers.get("ETag"), resp_headers)
        return ProxyResponse(resp.status, None, etag if resp.status == 304 else None, resp_headers)
