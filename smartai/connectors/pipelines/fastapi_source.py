"""Push-based QuixStreams source fed from FastAPI request handlers.

QuixStreams runs every `Source` in its own **spawned subprocess**, so a plain
`queue.Queue` would never be visible to the web process that produces the items.
The buffer is therefore a `multiprocessing.Queue` created with the same spawn
context QuixStreams uses; it is pickled into the child when the source starts, so
`push()` in the API process and `run()` in the source process share one queue.
"""

from __future__ import annotations

import logging
import queue
from typing import Any, Iterable, Mapping, Optional, Union

from pydantic import BaseModel
from quixstreams.models.topics import Topic
from quixstreams.sources.base import Source
from quixstreams.sources.base.multiprocessing import multiprocessing

logger = logging.getLogger(__name__)

Pushable = Union[Mapping[str, Any], BaseModel]

#: Sentinel telling `run()` to drain and exit.
_SHUTDOWN = "__fastapi_source_shutdown__"


def new_push_queue(maxsize: int = 10_000) -> "multiprocessing.Queue":
    """Create a buffer that survives being handed to a spawned source process."""
    return multiprocessing.Queue(maxsize=maxsize)


def to_record_dict(record: Pushable) -> dict[str, Any]:
    """Normalise a pushed record into a JSON-serialisable dict."""
    if isinstance(record, BaseModel):
        # mode="json" keeps datetimes/enums serialisable over the queue and Kafka.
        return record.model_dump(mode="json")
    if isinstance(record, Mapping):
        return dict(record)
    raise TypeError(f"cannot push {type(record).__name__}; expected a dict or BaseModel")


class FastAPISource(Source):
    """A `Source` whose records are pushed in from outside the pipeline.

    :param name: unique source name (also used to derive the default topic).
    :param push_queue: shared buffer. Create it with :func:`new_push_queue` in the
        process that will call :meth:`push`, then hand the same object to the
        source so both sides talk to one queue.
    :param key_field: record field used as the Kafka message key (keeps records
        for the same device/asset in one partition, and therefore ordered).
    :param flush_every: flush the producer after this many records.
    """

    def __init__(
        self,
        name: str = "fastapi-source",
        push_queue: Optional["multiprocessing.Queue"] = None,
        key_field: Optional[str] = None,
        flush_every: int = 50,
        poll_timeout: float = 1.0,
        **kwargs: Any,
    ) -> None:
        super().__init__(name=name, **kwargs)
        self._queue = push_queue if push_queue is not None else new_push_queue()
        self._key_field = key_field
        self._flush_every = max(1, flush_every)
        self._poll_timeout = poll_timeout

    # ── producer side (FastAPI process) ──────────────────────────────────────

    @property
    def push_queue(self) -> "multiprocessing.Queue":
        return self._queue

    def push(self, item: Union[Pushable, Iterable[Pushable]]) -> int:
        """Enqueue one record or an iterable of records. Returns the count queued.

        Raises `queue.Full` if the buffer is saturated so callers can surface
        backpressure instead of blocking the event loop.
        """
        items = item if isinstance(item, (list, tuple)) else [item]
        for record in items:
            self._queue.put_nowait(to_record_dict(record))
        return len(items)

    # ── consumer side (source subprocess) ────────────────────────────────────

    def run(self) -> None:
        """Drain the queue and produce to Kafka until the source is stopped."""
        pending = 0
        while self.running:
            try:
                item = self._queue.get(timeout=self._poll_timeout)
            except queue.Empty:
                if pending:
                    self.flush()
                    pending = 0
                continue

            if item == _SHUTDOWN:
                break

            try:
                self._produce_one(item)
            except Exception:
                # A single malformed record must not take the pipeline down.
                logger.exception("failed to produce record from %s", self.name)
                continue

            pending += 1
            if pending >= self._flush_every:
                self.flush()
                pending = 0

        if pending:
            self.flush()

    def _produce_one(self, item: dict[str, Any]) -> None:
        key = None
        if self._key_field:
            raw_key = item.get(self._key_field)
            if raw_key is not None:
                key = str(raw_key).encode("utf-8")
        message = self.serialize(key=key, value=item)
        self.produce(key=message.key, value=message.value, timestamp=message.timestamp)

    def stop(self) -> None:
        super().stop()
        # Unblock `run()` if it is parked on an empty queue.
        try:
            self._queue.put_nowait(_SHUTDOWN)
        except Exception:  # queue full or already closed
            pass

    def default_topic(self) -> Topic:
        return Topic(
            name=self.name,
            key_serializer="bytes",
            key_deserializer="bytes",
            value_serializer="json",
            value_deserializer="json",
        )
