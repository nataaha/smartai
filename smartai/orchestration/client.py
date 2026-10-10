"""Temporal client, built from the `temporal:` config section."""

from __future__ import annotations

import asyncio
from typing import Optional

from temporalio.client import Client
from temporalio.contrib.pydantic import pydantic_data_converter

from smartai.core.settings import Settings, get_base_settings

_client: Optional[Client] = None
_lock = asyncio.Lock()


async def connect(settings: Optional[Settings] = None) -> Client:
    temporal = (settings or get_base_settings()).temporal
    return await Client.connect(
        temporal.address,
        namespace=temporal.namespace,
        tls=temporal.tls or bool(temporal.api_key),
        api_key=temporal.api_key,
        # Workflow inputs/outputs are Pydantic models.
        data_converter=pydantic_data_converter,
    )


async def get_temporal_client() -> Client:
    """Process-wide client, connected on first use."""
    global _client
    if _client is None:
        async with _lock:
            if _client is None:
                _client = await connect()
    return _client
