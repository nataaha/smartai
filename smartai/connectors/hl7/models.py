"""What an HL7 v2 connection is.

HL7 v2 is pushed, not pulled: a sending system (a lab, an ADT feed) opens a TCP
connection to the MLLP listener (`smartai.connectors.hl7.listener`) and sends
messages; each is acknowledged once it is safely on Kafka. A connection is the
sender as the listener recognises it — its sending application and/or facility
(MSH-3 / MSH-4), optionally the addresses it may connect from — and which message
types it may send. It has no schedule and no secret.

Pydantic and stdlib only.
"""

from __future__ import annotations

import ipaddress
import re
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

#: `ADT`, `ADT^A01` or `ORU^R01`.
MESSAGE_TYPE = re.compile(r"^[A-Z0-9]{3}(\^[A-Z0-9]{3})?$")


class SpecModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Hl7ConnectionSpec(SpecModel):
    """A sender of HL7 v2 messages."""

    #: MSH-3 (first component) the sender's messages carry; empty: any.
    sending_application: Optional[str] = None
    #: MSH-4 (first component); empty: any. Both empty: any sender (a catch-all).
    sending_facility: Optional[str] = None
    #: Addresses or networks (`10.1.2.3`, `10.1.0.0/16`) it may connect from; empty: any.
    allowed_peers: list[str] = Field(default_factory=list)
    #: Accepted message types (`ADT`, `ADT^A01`, `ORU^R01`); empty: every type.
    message_types: list[str] = Field(default_factory=list)
    #: Keep the message as received (`payload.raw`) besides its parsed segments.
    store_raw: bool = True

    @field_validator("sending_application", "sending_facility")
    @classmethod
    def _blank_is_any(cls, value: Optional[str]) -> Optional[str]:
        value = (value or "").strip()
        return value or None

    @field_validator("allowed_peers")
    @classmethod
    def _networks(cls, value: list[str]) -> list[str]:
        networks = []
        for item in (v.strip() for v in value):
            if not item:
                continue
            try:
                networks.append(str(ipaddress.ip_network(item, strict=False)))
            except ValueError as exc:
                raise ValueError(f"{item!r} is not an address or network") from exc
        return networks

    @field_validator("message_types")
    @classmethod
    def _types(cls, value: list[str]) -> list[str]:
        types = [item.strip().upper() for item in value if item and item.strip()]
        for item in types:
            if not MESSAGE_TYPE.match(item):
                raise ValueError(f"{item!r} is not a message type (ADT or ADT^A01)")
        return types

    # ── matching ─────────────────────────────────────────────────────────────

    def matches(self, application: str, facility: str) -> bool:
        """Whether a message's MSH-3 / MSH-4 are this sender's."""
        same = lambda mine, theirs: mine is None or mine.lower() == (theirs or "").strip().lower()  # noqa: E731
        return same(self.sending_application, application) and same(self.sending_facility, facility)

    def specificity(self) -> tuple[int, int]:
        """Connections naming both application and facility win over those naming one,
        which win over a catch-all; at the same level, one restricted to addresses wins."""
        return int(bool(self.sending_application)) + int(bool(self.sending_facility)), int(bool(self.allowed_peers))

    def identity(self) -> tuple[str, str, tuple[str, ...]]:
        """What tells two connections apart for the listener (MSH-3, MSH-4, addresses)."""
        return (
            (self.sending_application or "").lower(),
            (self.sending_facility or "").lower(),
            tuple(sorted(self.allowed_peers)),
        )

    def allows_peer(self, address: Optional[str]) -> bool:
        if not self.allowed_peers:
            return True
        try:
            ip = ipaddress.ip_address((address or "").split("%")[0])
        except ValueError:
            return False
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return any(ip in ipaddress.ip_network(network) for network in self.allowed_peers)

    def allows_type(self, message_type: str) -> bool:
        if not self.message_types:
            return True
        code = message_type.split("^", 1)[0]
        return message_type.upper() in self.message_types or code.upper() in self.message_types

    def source(self) -> str:
        """How the sender is described in the registry (`hl7v2://LAB@HOSPITAL`)."""
        return f"hl7v2://{self.sending_application or '*'}@{self.sending_facility or '*'}"


class Sender(BaseModel):
    """An HL7 v2 connection as the listener needs it."""

    id: str
    organization: Optional[str] = None
    spec: Hl7ConnectionSpec
    active: bool = True
    search_index: bool = False


class Activity(BaseModel):
    """What a sender did since the listener last wrote it back."""

    last_at: Optional[datetime] = None
    accepted: int = 0
    rejected: int = 0
    last_error: Optional[str] = None
