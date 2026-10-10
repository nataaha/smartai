"""HL7 v2 messages: parsing, field access, ACKs and MLLP framing. Stdlib only.

A message is segments separated by carriage returns; a segment is fields
separated by the field separator (MSH-1, normally `|`); fields hold repetitions
(`~`), components (`^`) and subcomponents (`&`), with `\\` escapes — the encoding
characters are MSH-2. Fields are numbered as the standard numbers them: in MSH,
MSH-1 is the field separator itself and MSH-2 the encoding characters, so
`message.get("MSH", 9)` is the message type in every segment's numbering.

MLLP frames a message as `<VT> message <FS><CR>` (0x0B ... 0x1C 0x0D).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterator, Optional

from pydantic import BaseModel, Field

START_BLOCK = b"\x0b"
END_BLOCK = b"\x1c\x0d"


class Hl7Error(ValueError):
    """Not a parsable HL7 v2 message."""


class Encoding(BaseModel):
    field: str = "|"
    component: str = "^"
    repetition: str = "~"
    escape: str = "\\"
    subcomponent: str = "&"


class Segment(BaseModel):
    name: str
    #: Field values as sent (still encoded), `fields[0]` being the segment name —
    #: so `fields[n]` is field n (in MSH too: see `Hl7Message.segment_fields`).
    fields: list[str] = Field(default_factory=list)


class Hl7Message(BaseModel):
    encoding: Encoding
    segments: list[Segment]

    # ── access ───────────────────────────────────────────────────────────────

    def all(self, name: str) -> list[Segment]:
        return [segment for segment in self.segments if segment.name == name]

    def first(self, name: str) -> Optional[Segment]:
        return next((segment for segment in self.segments if segment.name == name), None)

    def raw(self, segment: Optional[Segment], number: int) -> str:
        """Field `number` of a segment, still encoded ('' when absent)."""
        if segment is None or number < 1:
            return ""
        return segment.fields[number] if number < len(segment.fields) else ""

    def value(
        self,
        segment: Optional[Segment],
        number: int,
        component: int = 1,
        subcomponent: int = 1,
        repetition: int = 1,
    ) -> str:
        """One decoded value: field `number`, its `repetition`, `component`, `subcomponent` (1-based)."""
        enc = self.encoding
        field = self.raw(segment, number)
        if segment is not None and segment.name == "MSH" and number in (1, 2):
            return field  # the separators themselves
        parts = field.split(enc.repetition)
        field = parts[repetition - 1] if repetition <= len(parts) else ""
        parts = field.split(enc.component)
        field = parts[component - 1] if component <= len(parts) else ""
        parts = field.split(enc.subcomponent)
        field = parts[subcomponent - 1] if subcomponent <= len(parts) else ""
        return self.unescape(field)

    def get(self, name: str, number: int, component: int = 1, subcomponent: int = 1) -> str:
        """`get("PID", 3)` — the first `name` segment's value."""
        return self.value(self.first(name), number, component, subcomponent)

    def unescape(self, text: str) -> str:
        enc = self.encoding
        if enc.escape not in text:
            return text
        replacements = {
            "F": enc.field,
            "S": enc.component,
            "T": enc.subcomponent,
            "R": enc.repetition,
            "E": enc.escape,
            ".br": "\n",
        }
        out: list[str] = []
        parts = text.split(enc.escape)
        out.append(parts[0])
        index = 1
        while index < len(parts):
            code = parts[index]
            if index + 1 < len(parts) and code in replacements:
                out.append(replacements[code])
                out.append(parts[index + 1])
                index += 2
            elif index + 1 < len(parts) and code.startswith("X"):
                try:
                    out.append(bytes.fromhex(code[1:]).decode("latin-1"))
                except ValueError:
                    pass
                out.append(parts[index + 1])
                index += 2
            else:
                out.append(enc.escape + code)
                index += 1
        return "".join(out)

    # ── header ───────────────────────────────────────────────────────────────

    @property
    def message_type(self) -> str:
        """`ADT^A01` (MSH-9 code and trigger event)."""
        code, event = self.get("MSH", 9, 1), self.get("MSH", 9, 2)
        return f"{code}^{event}" if event else code

    @property
    def control_id(self) -> str:
        return self.get("MSH", 10)

    @property
    def sending_application(self) -> str:
        return self.get("MSH", 3)

    @property
    def sending_facility(self) -> str:
        return self.get("MSH", 4)

    @property
    def version(self) -> str:
        return self.get("MSH", 12)

    # ── as JSON ──────────────────────────────────────────────────────────────

    def segment_fields(self, segment: Segment) -> dict[str, str]:
        """Field number -> value (components joined by `^`, unescaped), empty fields left out."""
        found: dict[str, str] = {}
        for number in range(1, len(segment.fields)):
            if segment.name == "MSH" and number in (1, 2):
                continue
            raw = segment.fields[number]
            if raw:
                found[str(number)] = self.unescape(raw)
        return found

    def to_json(self) -> dict[str, list[dict[str, str]]]:
        """Segment name -> its occurrences, each field number -> value."""
        out: dict[str, list[dict[str, str]]] = {}
        for segment in self.segments:
            out.setdefault(segment.name, []).append(self.segment_fields(segment))
        return out


def parse(text: str) -> Hl7Message:
    """Parse a message (segments separated by CR, LF or CRLF)."""
    text = text.strip("\x0b\x1c\r\n \t")
    if not text.startswith("MSH") or len(text) < 8:
        raise Hl7Error("the message does not start with an MSH segment")
    separator = text[3]
    end = text.find(separator, 4)
    characters = text[4:end] if end > 0 else ""
    if len(characters) < 4:
        raise Hl7Error("MSH-2 (the encoding characters) is incomplete")
    encoding = Encoding(
        field=separator,
        component=characters[0],
        repetition=characters[1],
        escape=characters[2],
        subcomponent=characters[3],
    )
    segments: list[Segment] = []
    for line in text.replace("\r\n", "\r").replace("\n", "\r").split("\r"):
        line = line.strip()
        if not line:
            continue
        parts = line.split(separator)
        name = parts[0]
        if len(name) != 3 or not name.isalnum():
            raise Hl7Error(f"bad segment name {name!r}")
        if name == "MSH":
            # MSH-1 is the separator itself: shift so fields[n] is MSH-n.
            parts = ["MSH", separator, *parts[1:]]
        segments.append(Segment(name=name, fields=parts))
    message = Hl7Message(encoding=encoding, segments=segments)
    if not message.control_id:
        raise Hl7Error("MSH-10 (the message control id) is empty")
    if not message.get("MSH", 9):
        raise Hl7Error("MSH-9 (the message type) is empty")
    return message


def hl7_timestamp(value: str) -> Optional[datetime]:
    """An HL7 TS/DTM (`YYYY[MM[DD[HH[MM[SS[.S]]]]]][+/-ZZZZ]`) as an aware UTC datetime.

    Without an offset the time is taken as UTC.
    """
    value = (value or "").strip()
    if not value:
        return None
    offset = timedelta(0)
    for sign in ("+", "-"):
        index = value.find(sign, 4)
        if index > 0:
            zone = value[index + 1 :]
            value = value[:index]
            if len(zone) == 4 and zone.isdigit():
                minutes = int(zone[:2]) * 60 + int(zone[2:])
                offset = timedelta(minutes=minutes if sign == "+" else -minutes)
            break
    seconds, _, fraction = value.partition(".")
    if not seconds.isdigit() or len(seconds) < 4 or len(seconds) % 2:
        return None
    padded = seconds + "0101000000"[len(seconds) - 4 :] if len(seconds) < 14 else seconds[:14]
    try:
        parsed = datetime.strptime(padded, "%Y%m%d%H%M%S")
    except ValueError:
        return None
    if fraction.isdigit():
        parsed = parsed.replace(microsecond=int(fraction[:6].ljust(6, "0")))
    return (parsed - offset).replace(tzinfo=timezone.utc)


def ack(message: Optional[Hl7Message], code: str, text: str = "", *, now: Optional[datetime] = None) -> str:
    """An original-mode ACK: `AA` accepted, `AE` error (send again), `AR` rejected.

    Sender and receiver are swapped; MSA-2 echoes the message's control id. With
    no parsable message, a generic ACK is built.
    """
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%d%H%M%S")
    enc = message.encoding if message else Encoding()
    sep = enc.field
    characters = f"{enc.component}{enc.repetition}{enc.escape}{enc.subcomponent}"

    def raw(number: int) -> str:
        return message.raw(message.first("MSH"), number) if message else ""

    control = message.control_id if message else ""
    event = message.get("MSH", 9, 2) if message else ""
    version = raw(12) or "2.5.1"
    msh = [
        "MSH", characters, raw(5), raw(6), raw(3), raw(4), stamp, "",
        f"ACK{enc.component}{event}{enc.component}ACK" if event else "ACK",
        f"ACK{stamp}{control}"[:199], raw(11) or "P", version,
    ]
    clean = text.replace("\r", " ").replace("\n", " ").replace(sep, " ")[:80]
    msa = ["MSA", code, control, clean]
    segments = [sep.join(msh), sep.join(msa)]
    if code != "AA" and clean:
        segments.append(sep.join(["ERR", "", "", "", "E", "", "", "", clean]))
    return "\r".join(segments) + "\r"


def frame(text: str) -> bytes:
    """A message (or ACK) framed for MLLP."""
    return START_BLOCK + text.encode("utf-8") + END_BLOCK


def iter_frames(buffer: bytearray) -> Iterator[bytes]:
    """Take every complete MLLP frame out of `buffer` (it keeps the incomplete rest).

    Bytes before a start block are dropped.
    """
    while True:
        start = buffer.find(START_BLOCK)
        if start < 0:
            buffer.clear()
            return
        end = buffer.find(END_BLOCK, start + 1)
        if end < 0:
            if start:
                del buffer[:start]
            return
        payload = bytes(buffer[start + 1 : end])
        del buffer[: end + len(END_BLOCK)]
        yield payload


def decode(payload: bytes, charset: str = "utf-8") -> str:
    """Message bytes as text; undecodable bytes fall back to Latin-1 (HL7's 8859/1)."""
    try:
        return payload.decode(charset)
    except (UnicodeDecodeError, LookupError):
        return payload.decode("latin-1")


def message_summary(message: Hl7Message) -> dict[str, Any]:
    return {
        "type": message.message_type,
        "control_id": message.control_id,
        "version": message.version,
        "sending_application": message.sending_application,
        "sending_facility": message.sending_facility,
    }
