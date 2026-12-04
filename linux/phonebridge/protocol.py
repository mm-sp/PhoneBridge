"""Control-channel envelope (de)serialization — matches protocol/schema.json."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from . import correlation

VALID_CH = {"control", "file", "video"}


@dataclass
class Envelope:
    ch: str
    type: str
    seq: int
    payload: dict[str, Any] = field(default_factory=dict)
    req: str | None = None   # set on a request; its reply carries the same value in `re` (correlation.py)
    re: str | None = None

    def to_json(self) -> bytes:
        if self.ch not in VALID_CH:
            raise ValueError(f"invalid channel {self.ch!r}")
        obj = {"ch": self.ch, "type": self.type, "seq": self.seq, "payload": self.payload}
        obj |= {k: v for k, v in (("req", self.req), ("re", self.re)) if v is not None}
        return json.dumps(obj, separators=(",", ":")).encode("utf-8")

    @staticmethod
    def from_json(blob: bytes) -> "Envelope":
        obj = json.loads(blob.decode("utf-8"))
        if not isinstance(obj, dict):
            raise ValueError("not a message")
        envelope = Envelope(ch=obj.get("ch"), type=obj.get("type"), seq=obj.get("seq"), payload=obj.get("payload", {}),
                            req=obj.get("req"), re=obj.get("re"))
        if envelope.ch not in VALID_CH or not isinstance(envelope.type, str) or type(envelope.seq) is not int \
                or any(v is not None and not correlation.valid_id(v) for v in (envelope.req, envelope.re)):
            raise ValueError("malformed message")
        if not isinstance(envelope.payload, dict):
            envelope.payload = {}   # junk in place of the fields: handlers see none of them, and the link stays up
        return envelope


class SeqCounter:
    """Monotonic per-connection sequence numbers, one counter per direction."""

    def __init__(self) -> None:
        self._n = 0

    def next(self) -> int:
        self._n += 1
        return self._n
