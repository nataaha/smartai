"""The MLLP listener HL7 v2 connections send to: `uv run python -m smartai.connectors.hl7.listener`.

One asyncio TCP server (`hl7.host`:`hl7.port`, TLS when `hl7.tls_cert` is set)
for every sender. Each framed message is

1. parsed — an unparsable one is rejected (`AR`);
2. matched to an HL7 v2 connection by MSH-3 / MSH-4 (the most specific match
   wins) and the peer address — unknown senders, addresses not allowed, stopped
   connections and message types not accepted are rejected (`AR`);
3. put on Kafka (`hl7.topic_raw`) as received — and only once Kafka has it,
   acknowledged (`AA`). If Kafka does not take it the sender gets `AE` and sends
   it again.

The connections are re-read from Postgres every `hl7.refresh_seconds`, so new,
edited and stopped senders apply without a restart; each sender's last message
(and last rejection) is written back onto its connection row then.
"""

from __future__ import annotations

import asyncio
import logging
import ssl
import threading
from datetime import datetime, timezone
from typing import Any, Optional, Protocol

from smartai.connectors.hl7.models import Activity, Sender
from smartai.connectors.hl7.parser import Hl7Error, ack, decode, frame, iter_frames, parse
from smartai.connectors.hl7.schema import envelope, message_key
from smartai.core.settings import Hl7Settings, Settings, get_base_settings

logger = logging.getLogger(__name__)

FLUSH_TIMEOUT_SECONDS = 10.0


class SenderRegistry:
    def __init__(self, senders: Optional[list[Sender]] = None) -> None:
        self.senders: list[Sender] = list(senders or [])

    def replace(self, senders: list[Sender]) -> None:
        self.senders = list(senders)

    def match(self, application: str, facility: str, peer: Optional[str]) -> tuple[Optional[Sender], Optional[str]]:
        """The sender a message is from, or why there is none."""
        candidates = sorted(
            (s for s in self.senders if s.spec.matches(application, facility)),
            key=lambda s: s.spec.specificity(),
            reverse=True,
        )
        if not candidates:
            return None, f"unknown sender {application or '-'}@{facility or '-'}"
        for sender in candidates:
            if sender.spec.allows_peer(peer):
                return sender, None
        return None, f"{peer} may not send for {application or '-'}@{facility or '-'}"


class Publisher(Protocol):
    async def publish(self, key: str, value: dict[str, Any]) -> None: ...


class KafkaPublisher:
    """QuixStreams producer for `hl7.topic_raw`; each message is flushed before it is acknowledged."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._topic = None
        self._producer = None
        self._lock = threading.Lock()

    def _send(self, key: str, value: dict[str, Any]) -> None:
        with self._lock:
            if self._producer is None:
                from quixstreams import Application

                app = Application(broker_address=self._settings.broker.servers)
                self._topic = app.topic(self._settings.hl7.topic_raw, key_serializer="str", value_serializer="json")
                self._producer = app.get_producer()
            try:
                serialized = self._topic.serialize(key=key, value=value)
                self._producer.produce(topic=self._topic.name, key=serialized.key, value=serialized.value)
                pending = self._producer.flush(timeout=FLUSH_TIMEOUT_SECONDS)
            except Exception:
                self._producer = None
                raise
            if pending:
                self._producer = None
                raise RuntimeError("Kafka did not acknowledge the message")

    async def publish(self, key: str, value: dict[str, Any]) -> None:
        await asyncio.to_thread(self._send, key, value)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Hl7Listener:
    def __init__(self, settings: Hl7Settings, registry: SenderRegistry, publisher: Publisher) -> None:
        self.settings = settings
        self.registry = registry
        self.publisher = publisher
        self.activity: dict[str, Activity] = {}

    def _record(self, sender: Sender, error: Optional[str] = None) -> None:
        activity = self.activity.setdefault(sender.id, Activity())
        activity.last_at = _now()
        if error:
            activity.rejected += 1
            activity.last_error = error
        else:
            activity.accepted += 1

    def take_activity(self) -> dict[str, Activity]:
        taken, self.activity = self.activity, {}
        return taken

    async def process(self, payload: bytes, peer: Optional[str]) -> str:
        """One framed message in, its ACK out."""
        text = decode(payload, self.settings.charset)
        try:
            message = parse(text)
        except Hl7Error as exc:
            logger.warning("unparsable message from %s: %s", peer, exc)
            return ack(None, "AR", f"not a valid HL7 v2 message: {exc}")
        sender, reason = self.registry.match(message.sending_application, message.sending_facility, peer)
        if sender is None:
            logger.warning("message %s rejected: %s", message.control_id, reason)
            return ack(message, "AR", reason or "rejected")
        if not sender.active:
            self._record(sender, "connection stopped")
            return ack(message, "AR", "this connection is stopped")
        if not sender.spec.allows_type(message.message_type):
            reason = f"message type {message.message_type} not accepted"
            self._record(sender, reason)
            return ack(message, "AR", reason)
        value = envelope(
            connection_id=sender.id,
            organization=sender.organization,
            message=text,
            received_at=_now().isoformat(timespec="milliseconds"),
            peer=peer,
            message_type=message.message_type,
            control_id=message.control_id,
            store_raw=sender.spec.store_raw,
            index=sender.search_index,
        )
        try:
            await self.publisher.publish(message_key(value), value)
        except Exception as exc:
            logger.error("message %s not stored: %s", message.control_id, exc)
            self._record(sender, f"could not store a message: {exc}")
            return ack(message, "AE", "could not store the message; send it again")
        self._record(sender)
        return ack(message, "AA")

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """One TCP connection: read frames, answer each with its ACK, in order."""
        peername = writer.get_extra_info("peername")
        peer = peername[0] if isinstance(peername, tuple) else None
        buffer = bytearray()
        try:
            while True:
                try:
                    chunk = await asyncio.wait_for(reader.read(65536), timeout=self.settings.idle_timeout_seconds)
                except asyncio.TimeoutError:
                    break
                if not chunk:
                    break
                buffer.extend(chunk)
                if len(buffer) > self.settings.max_message_bytes:
                    logger.warning("message from %s larger than %s bytes; closing", peer, self.settings.max_message_bytes)
                    writer.write(frame(ack(None, "AR", "message too large")))
                    await writer.drain()
                    break
                for payload in iter_frames(buffer):
                    writer.write(frame(await self.process(payload, peer)))
                    await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError) as exc:
            logger.info("connection from %s ended: %s", peer, exc)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


def tls_context(settings: Hl7Settings) -> Optional[ssl.SSLContext]:
    if not settings.tls_cert:
        return None
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(settings.tls_cert, settings.tls_key)
    return context


def merge_activity(into: dict[str, Activity], earlier: dict[str, Activity]) -> None:
    """Put back activity that could not be written (newer values win)."""
    for key, old in earlier.items():
        new = into.get(key)
        if new is None:
            into[key] = old
            continue
        new.accepted += old.accepted
        new.rejected += old.rejected
        new.last_error = new.last_error or old.last_error
        new.last_at = new.last_at or old.last_at


async def keep_in_step(listener: Hl7Listener, store: Any, interval: float) -> None:
    """Re-read the senders and write their activity back, every `interval` seconds."""
    while True:
        taken = listener.take_activity()
        try:
            await store.record_hl7_activity(taken)
        except Exception as exc:
            merge_activity(listener.activity, taken)
            logger.warning("could not record HL7 activity: %s", exc)
        try:
            listener.registry.replace(await store.hl7_senders())
        except Exception as exc:
            logger.warning("could not refresh the HL7 senders: %s", exc)
        await asyncio.sleep(interval)


async def run_listener(settings: Optional[Settings] = None) -> None:
    from smartai.connection.postgres_manager import PostgreSQLManager
    from smartai.core.security.secrets import get_secret_box
    from smartai.server.connections.store import ConnectionStore

    s = settings or get_base_settings()
    store = ConnectionStore(PostgreSQLManager(s.postgres), get_secret_box())
    registry = SenderRegistry()
    try:
        registry.replace(await store.hl7_senders())
    except Exception as exc:
        logger.warning("HL7 senders not loaded yet (retried every %ss): %s", s.hl7.refresh_seconds, exc)
    listener = Hl7Listener(s.hl7, registry, KafkaPublisher(s))
    server = await asyncio.start_server(listener.handle, s.hl7.host, s.hl7.port, ssl=tls_context(s.hl7))
    logger.info(
        "HL7 v2 MLLP listener on %s:%s%s with %s sender(s)",
        s.hl7.host,
        s.hl7.port,
        " (TLS)" if s.hl7.tls_cert else "",
        len(registry.senders),
    )
    refresher = asyncio.create_task(keep_in_step(listener, store, s.hl7.refresh_seconds))
    try:
        async with server:
            await server.serve_forever()
    finally:
        refresher.cancel()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run_listener())


if __name__ == "__main__":
    main()
