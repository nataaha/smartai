"""Strongly consistent bookkeeping shared by the API workers (Valkey/Redis).

Used by the mobile sync endpoints and by mobile auth (sessions, rate limits).

For sync: the observation data itself travels FastAPI -> Kafka -> Iceberg -> ClickHouse and
is read back from ClickHouse. That path is asynchronous, so it cannot answer the
questions a write has to settle *before* it returns: has this `Idempotency-Key`
been seen, what is the next `seq`, which version of a `pid` is the latest (for the
vector-clock check), how far has an upload got, has a capture been reviewed.
Those live here, in Valkey/Redis.

Two backends share one small interface: :class:`ValkeyStateStore` for production
and :class:`MemoryStateStore` for tests and single-process development.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Optional

logger = logging.getLogger(__name__)

__all__ = (
    "MemoryStateStore",
    "StateStore",
    "StateUnavailable",
    "ValkeyStateStore",
)


class StateUnavailable(RuntimeError):
    """The state store could not be reached, or a lock could not be taken in time."""


class StateStore:
    """Primitives the sync service needs; subclasses provide the storage."""

    async def get(self, key: str) -> Optional[str]:
        raise NotImplementedError

    async def set(
        self, key: str, value: str, *, ttl: Optional[float] = None, nx: bool = False
    ) -> bool:
        """Store `value`; with `nx`, only if the key is absent. Returns whether it was stored."""
        raise NotImplementedError

    async def delete(self, *keys: str) -> None:
        raise NotImplementedError

    async def incr(self, key: str) -> int:
        raise NotImplementedError

    async def reserve_seq(self, counter: str, pending: str, score: float) -> int:
        """Increment `counter` and add the new value to the `pending` sorted set, atomically."""
        raise NotImplementedError

    async def hit(self, key: str, window: float) -> int:
        """Count one event in a fixed window starting at the first hit; returns the count."""
        raise NotImplementedError

    async def ttl(self, key: str) -> float:
        """Seconds until `key` expires (0 when absent or persistent)."""
        raise NotImplementedError

    async def srem(self, key: str, *members: str) -> None:
        raise NotImplementedError

    async def sadd(self, key: str, *members: str) -> None:
        raise NotImplementedError

    async def smembers(self, key: str) -> set[str]:
        raise NotImplementedError

    async def zadd(self, key: str, mapping: dict[str, float]) -> None:
        raise NotImplementedError

    async def zitems(self, key: str) -> list[tuple[str, float]]:
        raise NotImplementedError

    async def zrem(self, key: str, *members: str) -> None:
        raise NotImplementedError

    def lock(self, name: str, timeout: float = 30.0):
        """Async context manager holding a mutex named `name` across workers."""
        raise NotImplementedError

    async def close(self) -> None:
        return None

    # ── JSON helpers ──────────────────────────────────────────────────────────

    async def get_json(self, key: str) -> Any:
        raw = await self.get(key)
        return None if raw is None else json.loads(raw)

    async def set_json(
        self, key: str, value: Any, *, ttl: Optional[float] = None, nx: bool = False
    ) -> bool:
        return await self.set(key, json.dumps(value, default=str), ttl=ttl, nx=nx)


class MemoryStateStore(StateStore):
    """In-process store. Only correct with a single worker process."""

    def __init__(self) -> None:
        self._values: dict[str, tuple[Any, Optional[float]]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _live(self, key: str) -> Any:
        entry = self._values.get(key)
        if entry is None:
            return None
        value, expires = entry
        if expires is not None and expires <= time.monotonic():
            del self._values[key]
            return None
        return value

    def _put(self, key: str, value: Any, ttl: Optional[float] = None) -> None:
        self._values[key] = (value, None if ttl is None else time.monotonic() + ttl)

    async def get(self, key: str) -> Optional[str]:
        value = self._live(key)
        return value if isinstance(value, str) else None

    async def set(self, key, value, *, ttl=None, nx=False) -> bool:
        if nx and self._live(key) is not None:
            return False
        self._put(key, value, ttl)
        return True

    async def delete(self, *keys: str) -> None:
        for key in keys:
            self._values.pop(key, None)

    async def incr(self, key: str) -> int:
        value = int(self._live(key) or 0) + 1
        self._put(key, str(value))
        return value

    async def reserve_seq(self, counter: str, pending: str, score: float) -> int:
        # No await in between, so nothing else runs on the loop meanwhile.
        seq = int(self._live(counter) or 0) + 1
        self._put(counter, str(seq))
        self._put(pending, {**(self._live(pending) or {}), str(seq): score})
        return seq

    async def hit(self, key: str, window: float) -> int:
        entry = self._values.get(key)
        if self._live(key) is None or entry is None:
            self._put(key, "1", window)
            return 1
        value, expires = entry
        count = int(value) + 1
        self._values[key] = (str(count), expires)
        return count

    async def ttl(self, key: str) -> float:
        entry = self._values.get(key)
        if self._live(key) is None or entry is None or entry[1] is None:
            return 0.0
        return max(0.0, entry[1] - time.monotonic())

    async def srem(self, key: str, *members: str) -> None:
        self._put(key, (self._live(key) or set()) - set(members))

    async def sadd(self, key: str, *members: str) -> None:
        current = self._live(key) or set()
        self._put(key, current | set(members))

    async def smembers(self, key: str) -> set[str]:
        return set(self._live(key) or set())

    async def zadd(self, key: str, mapping: dict[str, float]) -> None:
        current = dict(self._live(key) or {})
        current.update(mapping)
        self._put(key, current)

    async def zitems(self, key: str) -> list[tuple[str, float]]:
        return sorted((self._live(key) or {}).items(), key=lambda item: item[1])

    async def zrem(self, key: str, *members: str) -> None:
        current = dict(self._live(key) or {})
        for member in members:
            current.pop(member, None)
        self._put(key, current)

    @asynccontextmanager
    async def lock(self, name: str, timeout: float = 30.0) -> AsyncIterator[None]:
        lock = self._locks.setdefault(name, asyncio.Lock())
        try:
            await asyncio.wait_for(lock.acquire(), timeout)
        except asyncio.TimeoutError as exc:
            raise StateUnavailable(f"timed out waiting for lock {name}") from exc
        try:
            yield
        finally:
            lock.release()


_RESERVE_SEQ = """
local seq = redis.call('INCR', KEYS[1])
redis.call('ZADD', KEYS[2], ARGV[1], seq)
return seq
"""


_HIT = """
local n = redis.call('INCR', KEYS[1])
if n == 1 then redis.call('PEXPIRE', KEYS[1], ARGV[1]) end
return n
"""


class ValkeyStateStore(StateStore):
    """Valkey/Redis-backed store, shared by every worker. Connects lazily."""

    def __init__(self, url: str, *, prefix: str = "smartai:obs:") -> None:
        self._url = url
        self._prefix = prefix
        self._client = None

    @classmethod
    def from_config(cls, prefix: str = "smartai:obs:") -> "ValkeyStateStore":
        """Built from the `cache:` section of the YAML config."""
        from smartai.connection.cache_manager import ValkeyManager

        manager = ValkeyManager()
        manager.get_init_cache()
        url = manager.url
        if not url.startswith(("redis://", "rediss://", "valkey://", "valkeys://", "unix://")):
            # `cache.type` other than redis/valkey yields an amqp URL; fall back
            # to a Redis URL on the same host.
            url = f"redis://{manager.host}:{manager.port}/0"
        return cls(url, prefix=prefix)

    @property
    def client(self):
        if self._client is None:
            from valkey.asyncio import Valkey

            self._client = Valkey.from_url(self._url, decode_responses=True)
        return self._client

    def _k(self, key: str) -> str:
        return f"{self._prefix}{key}"

    async def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        from valkey.exceptions import ValkeyError

        try:
            return await getattr(self.client, method)(*args, **kwargs)
        except ValkeyError as exc:
            raise StateUnavailable(f"state store unavailable: {exc}") from exc

    async def get(self, key: str) -> Optional[str]:
        return await self._call("get", self._k(key))

    async def set(self, key, value, *, ttl=None, nx=False) -> bool:
        px = None if ttl is None else max(1, int(ttl * 1000))
        return bool(await self._call("set", self._k(key), value, px=px, nx=nx))

    async def delete(self, *keys: str) -> None:
        if keys:
            await self._call("delete", *(self._k(k) for k in keys))

    async def incr(self, key: str) -> int:
        return int(await self._call("incr", self._k(key)))

    async def reserve_seq(self, counter: str, pending: str, score: float) -> int:
        return int(
            await self._call("eval", _RESERVE_SEQ, 2, self._k(counter), self._k(pending), score)
        )

    async def hit(self, key: str, window: float) -> int:
        return int(
            await self._call("eval", _HIT, 1, self._k(key), max(1, int(window * 1000)))
        )

    async def ttl(self, key: str) -> float:
        remaining = await self._call("pttl", self._k(key))
        return max(0.0, (remaining or 0) / 1000)

    async def srem(self, key: str, *members: str) -> None:
        if members:
            await self._call("srem", self._k(key), *members)

    async def sadd(self, key: str, *members: str) -> None:
        if members:
            await self._call("sadd", self._k(key), *members)

    async def smembers(self, key: str) -> set[str]:
        return set(await self._call("smembers", self._k(key)) or ())

    async def zadd(self, key: str, mapping: dict[str, float]) -> None:
        if mapping:
            await self._call("zadd", self._k(key), mapping)

    async def zitems(self, key: str) -> list[tuple[str, float]]:
        items = await self._call("zrange", self._k(key), 0, -1, withscores=True)
        return [(str(member), float(score)) for member, score in items or ()]

    async def zrem(self, key: str, *members: str) -> None:
        if members:
            await self._call("zrem", self._k(key), *members)

    @asynccontextmanager
    async def lock(self, name: str, timeout: float = 30.0) -> AsyncIterator[None]:
        from valkey.exceptions import LockError, ValkeyError

        lock = self.client.lock(self._k(f"lock:{name}"), timeout=timeout, blocking_timeout=timeout)
        try:
            acquired = await lock.acquire()
        except ValkeyError as exc:
            raise StateUnavailable(f"state store unavailable: {exc}") from exc
        if not acquired:
            raise StateUnavailable(f"timed out waiting for lock {name}")
        try:
            yield
        finally:
            try:
                await lock.release()
            except (LockError, ValkeyError):
                # Expired while held; the work is done, and the next holder
                # re-reads state under its own lock.
                logger.warning("lock %s expired before release", name)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
