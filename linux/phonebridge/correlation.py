"""Which request a reply answers (protocol v5, protocol/PROTOCOL.md section 1j).

A request carries `req`, a random id; its reply carries `re`. One `Correlator` belongs to one connection, so nothing
outstanding survives a disconnect, a replacement or a restart. Mirrors android/.../Correlation.kt.
"""
from __future__ import annotations

import base64
import os
import re as _re
import time

ID = _re.compile(r"[A-Za-z0-9_-]{16,32}")
TTL = 120.0
MAX_OUTSTANDING = 256
MAX_SEEN = 4096

# What this side (the PC) asks the phone for -> the reply types that may answer it.
REQUESTS: dict[str, tuple[str, ...]] = {
    "files.list": ("files.list_result",),
    "files.get": ("file.offer",),
    "photos.list": ("photos.list_result",),
    "photos.get": ("file.offer",),
    "sms.list_threads": ("sms.thread_list",),
    "sms.get_thread": ("sms.thread_messages",),
    "calls.history_request": ("calls.history",),
    "contacts.list_request": ("contacts.list",),
    "apps.list_request": ("apps.list",),
    "hotspot.request": ("hotspot.state",),
}
SEVERAL_REPLIES = ("hotspot.request",)       # status changes follow the first answer
# Replies any request may get instead of its own.
REFUSALS = ("permission.denied", "error", "file.reject")
# Replies the PC never takes without having asked.
ONLY_REPLIES = ("files.list_result", "photos.list_result", "sms.thread_list", "contacts.list", "apps.list")


def new_id() -> str:
    return base64.urlsafe_b64encode(os.urandom(16)).decode("ascii").rstrip("=")


def valid_id(value: object) -> bool:
    return isinstance(value, str) and ID.fullmatch(value) is not None


def must_be_reply(type_: str, payload: dict) -> bool:
    """True when this message is only ever an answer, so one without `re` is not taken."""
    if type_ in ONLY_REPLIES:
        return True
    if type_ == "file.offer":   # a file naming what was asked for; a file the owner sends on the phone names neither
        return "source_path" in payload or "photo_id" in payload
    return type_ == "hotspot.state" and ("password" in payload or "ssid" in payload)


class Correlator:
    def __init__(self, requests: dict[str, tuple[str, ...]] = REQUESTS, several: tuple[str, ...] = SEVERAL_REPLIES,
                 required=must_be_reply, clock=time.monotonic) -> None:
        self._requests, self._several, self._required, self._clock = requests, several, required, clock
        self._out: dict[str, tuple[str, float]] = {}   # id -> (request type, expiry)
        self._seen: dict[str, None] = {}               # request ids the peer has used on this connection

    def outgoing(self, type_: str) -> str | None:
        """The `req` for a message about to be sent, or None if it expects no reply."""
        if type_ not in self._requests:
            return None
        now = self._clock()
        for key in [k for k, (_, expiry) in self._out.items() if expiry <= now]:
            del self._out[key]
        while len(self._out) >= MAX_OUTSTANDING:
            del self._out[next(iter(self._out))]
        ident = new_id()
        self._out[ident] = (type_, now + TTL)
        return ident

    def incoming(self, type_: str, payload: dict, req: str | None, re: str | None) -> str | None:
        """None if the message may be handled, else why not: "duplicate", "unsolicited", "expired" or "mismatch".
        A message with `re` is only ever a reply; it is never reinterpreted as anything else."""
        if req is not None:
            if req in self._seen:
                return "duplicate"
            if len(self._seen) >= MAX_SEEN:
                del self._seen[next(iter(self._seen))]
            self._seen[req] = None
        if re is None:
            return "unsolicited" if self._required(type_, payload) else None
        entry = self._out.get(re)
        if entry is None:
            return "unsolicited"
        request, expiry = entry
        if expiry <= self._clock():
            del self._out[re]
            return "expired"
        if type_ not in self._requests[request] and type_ not in REFUSALS:
            return "mismatch"
        if request not in self._several:
            del self._out[re]
        return None
