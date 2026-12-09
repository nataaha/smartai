"""HL7 v2 connections: the parser and ACKs, MLLP framing, sender matching, the rows of
the shared tables, and the MLLP listener over a real local TCP socket — no Kafka,
ClickHouse or Postgres server."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from smartai.connection.postgres_manager import PostgreSQLManager
from smartai.connectors.hl7.listener import Hl7Listener, SenderRegistry, merge_activity
from smartai.connectors.hl7.models import Activity, Hl7ConnectionSpec, Sender
from smartai.connectors.hl7.parser import END_BLOCK, START_BLOCK, Hl7Error, ack, frame, hl7_timestamp, iter_frames, parse
from smartai.connectors.hl7.schema import envelope, is_metadata, normalise, view_statements
from smartai.core.security.secrets import SecretBox
from smartai.core.settings import Hl7Settings
from smartai.orchestration.schedules import ScheduledConnection, connection_schedules
from smartai.server.connections.models import TYPE_HL7, DataConnection
from smartai.server.connections.store import ConnectionStore

ORU = "\r".join(
    [
        "MSH|^~\\&|LABSYS|GULU-RRH|SMARTAI|MOH|20261008103000+0300||ORU^R01^ORU_R01|MSG0001|P|2.5.1",
        "PID|1||P123^^^GULU-RRH^MR||Okello^Ada||19900501|F|||Plot 4^^Gulu||0772000000",
        "PV1|1|O|OPD^^^GULU-RRH",
        "OBR|1|ORD1|FIL1|57021-8^CBC panel^LN|||20261008090000+0300",
        "OBX|1|NM|718-7^Hemoglobin^LN||13.2|g/dL|12-16|N|||F|||20261008095000+0300",
        "OBX|2|CWE|882-1^ABO+Rh group^LN||A+^A positive^LN||||||F",
        "OBX|3|ST|8251-1^Comment^LN||Sample slightly \\T\\ haemolysed||||||F",
    ]
)
ADT = "\r".join(
    [
        "MSH|^~\\&|ADTSYS|LIRA-HC|SMARTAI|MOH|20261008080000||ADT^A01|A0001|P|2.3",
        "EVN|A01|20261008075500",
        "PID|1||P9^^^LIRA-HC||Akello^Grace||20010101|F",
    ]
)


def run(coro):
    return asyncio.run(coro)


# ── parser ────────────────────────────────────────────────────────────────────


def test_parse_reads_fields_in_the_standards_numbering():
    message = parse(ORU)
    assert (message.message_type, message.control_id, message.version) == ("ORU^R01", "MSG0001", "2.5.1")
    assert (message.sending_application, message.sending_facility) == ("LABSYS", "GULU-RRH")
    assert message.get("MSH", 1) == "|" and message.get("MSH", 2) == "^~\\&"
    assert message.get("PID", 3) == "P123" and message.get("PID", 3, 4) == "GULU-RRH"
    assert message.get("PID", 5, 2) == "Ada"
    assert len(message.all("OBX")) == 3
    assert message.value(message.all("OBX")[2], 5) == "Sample slightly & haemolysed"  # \T\ unescaped
    assert message.to_json()["PID"][0]["8"] == "F"
    assert parse(ORU.replace("\r", "\n")).control_id == "MSG0001"
    for bad in ("PID|1", "MSH|^~", "MSH|^~\\&|A|B|C|D|2026||ADT^A01||P|2.5"):
        with pytest.raises(Hl7Error):
            parse(bad)


def test_timestamps():
    assert hl7_timestamp("20261008103000+0300") == datetime(2026, 10, 8, 7, 30, tzinfo=timezone.utc)
    assert hl7_timestamp("20261008") == datetime(2026, 10, 8, tzinfo=timezone.utc)
    assert hl7_timestamp("202610081030.25") == datetime(2026, 10, 8, 10, 30, 0, 250000, tzinfo=timezone.utc)
    assert hl7_timestamp("nope") is None and hl7_timestamp("") is None


def test_acks_swap_sender_and_receiver():
    now = datetime(2026, 10, 8, 10, 0, tzinfo=timezone.utc)
    accepted = ack(parse(ORU), "AA", now=now).split("\r")
    assert accepted[0].startswith("MSH|^~\\&|SMARTAI|MOH|LABSYS|GULU-RRH|20261008100000||ACK^R01^ACK|")
    assert accepted[0].endswith("|P|2.5.1")
    assert accepted[1] == "MSA|AA|MSG0001|"
    rejected = ack(parse(ADT), "AR", "unknown sender", now=now).split("\r")
    assert rejected[1] == "MSA|AR|A0001|unknown sender" and rejected[2].startswith("ERR|")
    assert ack(None, "AR", "garbage").split("\r")[1] == "MSA|AR||garbage"


def test_mllp_frames():
    buffer = bytearray(b"noise" + frame("MSH|a") + frame("MSH|b")[:-1])
    assert list(iter_frames(buffer)) == [b"MSH|a"]
    buffer.extend(END_BLOCK[-1:] + START_BLOCK + b"MSH|c")
    assert list(iter_frames(buffer)) == [b"MSH|b"]
    assert bytes(buffer) == START_BLOCK + b"MSH|c"


# ── the connection spec ───────────────────────────────────────────────────────


def test_spec_matching():
    spec = Hl7ConnectionSpec(sending_application="labsys", sending_facility="GULU-RRH", allowed_peers=["10.1.0.0/16"],
                             message_types=["oru^r01", "ADT"])
    assert spec.matches("LABSYS", "gulu-rrh") and not spec.matches("LABSYS", "LIRA")
    assert spec.allows_peer("10.1.2.3") and spec.allows_peer("::ffff:10.1.2.3") and not spec.allows_peer("192.168.1.1")
    assert spec.allows_type("ORU^R01") and spec.allows_type("ADT^A08") and not spec.allows_type("ORM^O01")
    assert spec.source() == "hl7v2://labsys@GULU-RRH"
    assert Hl7ConnectionSpec(sending_facility="X").matches("anything", "x")
    catch_all = Hl7ConnectionSpec(sending_application=" ", sending_facility="")
    assert catch_all.matches("ANY", "") and catch_all.matches("", "") and catch_all.source() == "hl7v2://*@*"
    with pytest.raises(ValidationError):
        Hl7ConnectionSpec(sending_facility="X", allowed_peers=["not-an-ip"])
    with pytest.raises(ValidationError):
        Hl7ConnectionSpec(sending_facility="X", message_types=["ORU-R01"])


def test_hl7_connections_have_no_schedule():
    assert connection_schedules("q", ScheduledConnection(id="h1", type="hl7v2", interval_minutes=60, active=True)) == {}


# ── rows of the shared tables ─────────────────────────────────────────────────


def message_envelope(text: str, **overrides: Any) -> dict[str, Any]:
    message = parse(text)
    return envelope(connection_id="h1", organization="moh", message=text, received_at="2026-10-08T07:31:00+00:00",
                    peer="10.1.2.3", message_type=message.message_type, control_id=message.control_id,
                    index=True, **overrides)


def test_an_oru_becomes_a_message_its_results_and_the_patient():
    rows = normalise(message_envelope(ORU))
    message, *observations, patient = rows
    assert (message["data_type"], message["record_key"], message["item_id"], message["value"]) == (
        "message", "MSG0001", "ORU^R01", "P123")
    assert message["location_id"] == "OPD" and message["last_updated"] == "2026-10-08T07:30:00.000"
    assert message["payload"]["segments"]["OBX"][0]["5"] == "13.2" and "raw" in message["payload"]

    assert [(o["record_key"], o["item_id"], o["value"]) for o in observations] == [
        ("MSG0001:1:1", "718-7", "13.2"),
        ("MSG0001:1:2", "882-1", "A+"),
        ("MSG0001:1:3", "8251-1", "Sample slightly & haemolysed"),
    ]
    first = observations[0]
    assert first["occurred_at"] == "2026-10-08T06:50:00.000"  # OBX-14, in UTC
    assert observations[1]["occurred_at"] == "2026-10-08T06:00:00.000"  # OBR-7
    assert {k: first["payload"][k] for k in ("unit", "reference_range", "abnormal_flags", "order_id", "status")} == {
        "unit": "g/dL", "reference_range": "12-16", "abnormal_flags": "N", "order_id": "FIL1", "status": "F"}

    assert is_metadata(patient) and not any(is_metadata(r) for r in rows[:-1])
    assert (patient["resource"], patient["id"], patient["name"], patient["type"], patient["code"]) == (
        "Patient", "P123", "Ada Okello", "F", "GULU-RRH")
    assert patient["index"] is True


def test_an_adt_uses_the_event_time_and_raw_can_be_left_out():
    message, patient = normalise(message_envelope(ADT, store_raw=False))
    assert message["occurred_at"] == "2026-10-08T07:55:00.000" and message["location_id"] == "LIRA-HC"
    assert "raw" not in message["payload"] and patient["name"] == "Grace Akello"
    assert normalise({"connection_id": "h1", "message": "garbage"})[0]["reject_reason"]
    assert normalise("x")[0]["reject_reason"] == "not an HL7 envelope"


def test_views():
    text = "\n".join(view_statements("lake", "connection_data", "connection_metadata"))
    for name in ("hl7_messages", "hl7_observations", "hl7_patients"):
        assert f"CREATE OR REPLACE VIEW `lake`.`{name}`" in text
    assert "connection_type = 'hl7v2' AND data_type = 'observation'" in text


# ── the listener ──────────────────────────────────────────────────────────────


class FakePublisher:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def publish(self, key: str, value: dict[str, Any]) -> None:
        if self.fail:
            raise RuntimeError("kafka down")
        self.sent.append((key, value))


LAB = Sender(id="h1", organization="moh", spec=Hl7ConnectionSpec(sending_application="LABSYS", sending_facility="GULU-RRH"))
ANY_GULU = Sender(id="h2", spec=Hl7ConnectionSpec(sending_facility="GULU-RRH", allowed_peers=["10.0.0.0/8"]))


def listener(*senders: Sender, fail: bool = False) -> tuple[Hl7Listener, FakePublisher]:
    publisher = FakePublisher(fail)
    return Hl7Listener(Hl7Settings(), SenderRegistry(list(senders)), publisher), publisher


def msa(reply: str) -> list[str]:
    return reply.split("\r")[1].split("|")


def test_accepted_messages_are_on_kafka_before_the_ack():
    hl7, publisher = listener(ANY_GULU, LAB)
    reply = run(hl7.process(ORU.encode(), "192.168.1.5"))
    assert msa(reply)[:3] == ["MSA", "AA", "MSG0001"]
    ((key, value),) = publisher.sent
    assert key == "h1:MSG0001" and value["connection_id"] == "h1"  # the most specific sender
    assert value["message"] == ORU and value["peer"] == "192.168.1.5"
    assert hl7.activity["h1"].accepted == 1


def test_rejections_and_errors():
    hl7, publisher = listener(LAB.model_copy(update={"spec": LAB.spec.model_copy(update={"message_types": ["ADT"]})}))
    assert msa(run(hl7.process(ORU.encode(), "1.2.3.4")))[1:4] == ["AR", "MSG0001", "message type ORU^R01 not accepted"]
    assert "unknown sender ADTSYS@LIRA-HC" in run(hl7.process(ADT.encode(), "1.2.3.4"))
    assert msa(run(hl7.process(b"garbage", "1.2.3.4")))[1] == "AR"

    stopped, _ = listener(LAB.model_copy(update={"active": False}))
    assert "this connection is stopped" in run(stopped.process(ORU.encode(), None))
    restricted, _ = listener(ANY_GULU)
    assert "192.168.1.5 may not send" in run(restricted.process(ORU.encode(), "192.168.1.5"))

    down, _ = listener(LAB, fail=True)
    assert msa(run(down.process(ORU.encode(), None)))[1] == "AE"  # the sender sends it again
    assert down.activity["h1"].rejected == 1 and "kafka down" in down.activity["h1"].last_error
    assert publisher.sent == []


def test_the_listener_speaks_mllp_over_tcp():
    hl7, publisher = listener(LAB)

    async def exchange() -> list[bytes]:
        server = await asyncio.start_server(hl7.handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            two = frame(ORU) + frame(ORU.replace("MSG0001", "MSG0002"))
            writer.write(two[:50])  # split across reads
            await writer.drain()
            writer.write(two[50:])
            await writer.drain()
            replies = [await reader.readuntil(END_BLOCK) for _ in range(2)]
            writer.close()
            await writer.wait_closed()
            return replies

    replies = run(exchange())
    assert [msa(r.decode().strip("\x0b\x1c\r"))[2] for r in replies] == ["MSG0001", "MSG0002"]
    assert [key for key, _ in publisher.sent] == ["h1:MSG0001", "h1:MSG0002"]


def test_unwritten_activity_is_kept():
    current = {"h1": Activity(accepted=1)}
    merge_activity(current, {"h1": Activity(accepted=2, rejected=1, last_error="x"), "h2": Activity(accepted=5)})
    assert (current["h1"].accepted, current["h1"].rejected, current["h1"].last_error) == (3, 1, "x")
    assert current["h2"].accepted == 5


# ── the store ─────────────────────────────────────────────────────────────────


def test_the_store_lists_senders_and_records_their_activity(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'c.db'}", poolclass=NullPool)
    pg = PostgreSQLManager(engine=engine)
    store = ConnectionStore(pg, SecretBox("pZ0n1pXc8f6Jt0Hn4mI4w2Zz7Z3m2y9u8yq6yQyq2bU="))

    async def go():
        await pg.init_db()
        async with pg.session() as session:
            row = DataConnection(name="Lab", type=TYPE_HL7, organization="moh",
                                 spec={"sending_application": "LABSYS", "sending_facility": "GULU-RRH"})
            session.add(row)
            session.add(DataConnection(name="Other", spec={"request": {"url": "https://x.test"}}))
            await session.commit()
            key = str(row.id)
        senders = await store.hl7_senders()
        at = datetime(2026, 10, 8, 7, 30, tzinfo=timezone.utc)
        await store.record_hl7_activity({key: Activity(last_at=at, accepted=4, rejected=1, last_error="bad type")})
        async with pg.session() as session:
            saved = await session.get(DataConnection, row.id)
        await pg.close()
        return key, senders, saved

    key, senders, saved = run(go())
    assert [(s.id, s.organization, s.spec.sending_facility) for s in senders] == [(key, "moh", "GULU-RRH")]
    assert (saved.last_status, saved.last_records, saved.last_error) == ("received", 4, "bad type")


# ── what senders are told ─────────────────────────────────────────────────────


def test_endpoint_details():
    from smartai.server.connections.hl7_endpoint import hl7_endpoint

    plain = run(hl7_endpoint(Hl7Settings(port=2600)))
    assert (plain.domain, plain.ip_addresses, plain.port, plain.tls) == (None, [], 2600, False)
    ip = run(hl7_endpoint(Hl7Settings(public_address="mllps://10.2.3.4:6661")))
    assert (ip.domain, ip.ip_addresses, ip.port, ip.tls) == (None, ["10.2.3.4"], 6661, True)
    named = run(hl7_endpoint(Hl7Settings(public_address="localhost:2575", tls_cert="/x.crt")))
    assert named.domain == "localhost" and named.port == 2575 and named.tls


def test_catch_all_loses_to_named_senders():
    anyone = Sender(id="h9", spec=Hl7ConnectionSpec())
    registry = SenderRegistry([anyone, LAB, ANY_GULU])
    assert registry.match("LABSYS", "GULU-RRH", "192.168.1.5")[0] is LAB
    assert registry.match("OTHER", "GULU-RRH", "10.1.1.1")[0] is ANY_GULU
    assert registry.match("DEVICE", "", "192.168.1.5")[0] is anyone
