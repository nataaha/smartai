"""Form events: PostgreSQL `form_events` -> Kafka.

The service writes an event row in the same transaction as the change it
describes, so an event exists exactly when the change does. `FormEventRelay`
ships unpublished rows to Kafka in order and stamps them; with Kafka down the
rows simply wait, and no request is slowed or failed by it. Delivery is
at-least-once — the ClickHouse table collapses repeats by event id.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional, Protocol

from sqlmodel import select

from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.core.settings import Settings
from smartai.server.forms.models import FormEvent, utcnow
from smartai.server.forms.schemas import FormEventMessage

logger = logging.getLogger(__name__)

FLUSH_TIMEOUT_SECONDS = 10


def event_message(event: FormEvent) -> FormEventMessage:
    return FormEventMessage(
        event_id=event.id,
        event_type=event.event_type,
        form_key=event.form_key,
        form_version=event.form_version,
        instance_id=event.instance_id,
        parent_id=(event.payload or {}).get("parentId"),
        action=event.action,
        from_state=event.from_state,
        to_state=event.to_state,
        actor=event.actor,
        comment=event.comment,
        data=(event.payload or {}).get("data") or {},
        occurred_at=event.occurred_at,
    )


class EventPublisher(Protocol):
    def publish(self, messages: list[FormEventMessage]) -> None: ...


class FormEventPublisher:
    """QuixStreams producer for the `forms.events` topic (blocking; run in a thread)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._topic = None
        self._producer = None

    def _connect(self) -> None:
        from quixstreams import Application

        app = Application(broker_address=self._settings.kafka_broker)
        self._topic = app.topic(
            name=self._settings.forms.events_topic, key_serializer="str", value_serializer="json"
        )
        self._producer = app.get_producer()

    def publish(self, messages: list[FormEventMessage]) -> None:
        """Send `messages`, keyed by instance so one instance's events stay ordered.
        Raises if Kafka did not take them all."""
        if self._producer is None:
            self._connect()
        try:
            for message in messages:
                serialized = self._topic.serialize(
                    key=str(message.instance_id), value=message.model_dump(mode="json")
                )
                self._producer.produce(topic=self._topic.name, key=serialized.key, value=serialized.value)
            pending = self._producer.flush(timeout=FLUSH_TIMEOUT_SECONDS)
        except Exception:
            self._producer = None
            raise
        if pending:
            self._producer = None
            raise RuntimeError(f"Kafka did not acknowledge {pending} form event(s)")

    def close(self) -> None:
        if self._producer is not None:
            try:
                self._producer.flush(timeout=FLUSH_TIMEOUT_SECONDS)
            finally:
                self._producer = None


class FormEventRelay:
    def __init__(
        self,
        pg: PostgreSQLManager,
        publisher: EventPublisher,
        *,
        interval: float = 30.0,
        batch_size: int = 200,
    ) -> None:
        self._pg = pg
        self._publisher = publisher
        self._interval = interval
        self._batch_size = batch_size
        self._wake: Optional[asyncio.Event] = None

    def notify(self) -> None:
        """Called after a commit: there is something new to publish."""
        if self._wake is not None:
            self._wake.set()

    async def flush_once(self) -> int:
        """Publish the oldest unpublished events; returns how many were sent."""
        async with self._pg.session() as session:
            statement = (
                select(FormEvent)
                .where(FormEvent.published_at.is_(None))
                .order_by(FormEvent.occurred_at)
                .limit(self._batch_size)
                # Two app workers must not pick up the same rows.
                .with_for_update(skip_locked=True)
            )
            events = (await session.exec(statement)).all()
            if not events:
                return 0
            await asyncio.to_thread(self._publisher.publish, [event_message(event) for event in events])
            now = utcnow()
            for event in events:
                event.published_at = now
                session.add(event)
            await session.commit()
            return len(events)

    async def run(self) -> None:
        """Publish on every `notify()`, and every `interval` seconds regardless."""
        self._wake = asyncio.Event()
        while True:
            self._wake.clear()
            try:
                while await self.flush_once() >= self._batch_size:
                    pass
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("form events not published (will retry): %s", exc)
                await asyncio.sleep(self._interval)
                continue
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self._interval)
            except asyncio.TimeoutError:
                pass
