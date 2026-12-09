"""The MLLP listener's connection details as a sender must be set up with them.

Read from the `hl7:` settings: `public_address` (`mllp://hl7.example.org:2575`,
`mllps://` for TLS, or a bare `host:port`) names what senders connect to; without
it only the port is known and the web app shows its own host name. A domain is
resolved to its IP addresses (devices often take an IP), cached for a few minutes.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import socket
import time
from typing import Optional
from urllib.parse import urlsplit

from smartai.core.settings import Hl7Settings
from smartai.server.connections.schemas import Hl7Endpoint

logger = logging.getLogger(__name__)

TLS_SCHEMES = {"mllps", "tls", "ssl"}
RESOLVE_TIMEOUT_SECONDS = 2.0
CACHE_SECONDS = 300.0

_resolved: dict[str, tuple[float, list[str]]] = {}


def _split(address: str) -> tuple[str, Optional[str], Optional[int]]:
    """Scheme, host and port of `mllp://host:port`, `host:port` or `host`."""
    parts = urlsplit(address if "://" in address else f"mllp://{address}")
    try:
        port = parts.port
    except ValueError:
        port = None
    return parts.scheme.lower(), parts.hostname, port


def _ip(host: str) -> Optional[str]:
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return None


def _lookup(host: str) -> list[str]:
    found: list[str] = []
    for *_, sockaddr in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM):
        if sockaddr[0] not in found:
            found.append(sockaddr[0])
    return found


async def _resolve(host: str) -> list[str]:
    cached = _resolved.get(host)
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    try:
        found = await asyncio.wait_for(asyncio.to_thread(_lookup, host), RESOLVE_TIMEOUT_SECONDS)
    except (OSError, asyncio.TimeoutError) as exc:
        logger.info("could not resolve the HL7 listener host %s: %s", host, exc)
        found = []
    _resolved[host] = (time.monotonic(), found)
    return found


async def hl7_endpoint(settings: Hl7Settings) -> Hl7Endpoint:
    scheme, host, port = _split(settings.public_address) if settings.public_address else ("", None, None)
    domain = ip = None
    if host:
        ip = _ip(host)
        domain = None if ip else host
    return Hl7Endpoint(
        address=settings.public_address,
        domain=domain,
        ip_addresses=[ip] if ip else (await _resolve(domain) if domain else []),
        port=port or settings.port,
        tls=bool(settings.tls_cert) or scheme in TLS_SCHEMES,
        charset=settings.charset,
        max_message_bytes=settings.max_message_bytes,
        idle_timeout_seconds=settings.idle_timeout_seconds,
    )
