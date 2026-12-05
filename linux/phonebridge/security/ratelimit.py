"""Per-device message rate limits (the numbers of the security plan, section 7.7). Mirrors android/.../RateLimits.kt.

A bucket belongs to the device, not the connection: reconnecting never refills it. Buckets live as long as the process.
Over a limit a message is dropped; drops in three windows in a row end the session and keep the device out for a minute.
"""
from __future__ import annotations

import time
from typing import Any, Callable, NamedTuple


class Limit(NamedTuple):
    sustained: int
    window: float
    burst: int


# name -> limit. Names are message types, except where one limit covers several (see `bucket_for`).
RATE_LIMITS: dict[str, Limit] = {
    "ping": Limit(4, 60, 4),
    "pong": Limit(4, 60, 4),
    "session.end": Limit(3, 60, 3),
    "rekey": Limit(1, 30, 1),                  # rekey, rekey.ack, rekey.done: each its own bucket, over it ends the session
    "identity.rotate": Limit(3, 86400, 3),
    "identity.rotated": Limit(3, 86400, 3),
    "device.unpair": Limit(1, 600, 1),
    "link.disconnect": Limit(6, 600, 6),
    "relay.config": Limit(6, 600, 3),
    "error": Limit(10, 60, 5),
    "load.progress": Limit(10, 1, 20),         # per "what"
    "device.info": Limit(1, 10, 3),
    "screen.state": Limit(2, 1, 4),
    "volume.state": Limit(2, 1, 4),
    "hotspot.request": Limit(6, 600, 3),
    "hotspot.state": Limit(1, 1, 3),
    "stream.status": Limit(10, 10, 20),        # mirror.status, video.started, video.stopped, webcam.status
    "stream.start": Limit(6, 60, 3),           # mirror.start, webcam.start, webcam.switch
    "sync.command": Limit(10, 60, 5),
    "CONNECTION_STATUS": Limit(1, 2, 3),
    "MIRROR_READY": Limit(1, 5, 2),
    "sync.ack": Limit(40, 60, 20),
    "notification": Limit(50, 10, 100),        # notification.posted, notification.removed
    "sms.new": Limit(20, 60, 40),
    "call": Limit(10, 10, 20),                 # call.ringing, call.state
    "clipboard.update": Limit(10, 10, 20),
    "file.offer": Limit(20, 60, 5),
    "file.cancel": Limit(20, 60, 10),
    "sessions": Limit(30, 600, 30),
    "bad_message": Limit(20, 60, 20),          # unsolicited, stale or malformed
}

_GROUPS = {"mirror.status": "stream.status", "video.started": "stream.status", "video.stopped": "stream.status",
           "webcam.status": "stream.status", "mirror.start": "stream.start", "webcam.start": "stream.start",
           "webcam.switch": "stream.start", "notification.posted": "notification", "notification.removed": "notification",
           "call.ringing": "call", "call.state": "call"}
CLOSE_AT_ONCE = ("rekey", "bad_message")
QUARANTINE_SECONDS = 60
SESSION_REFUSAL_SECONDS = 300
AUDIT_EVERY = 60

OK, DROP, CLOSE = "ok", "drop", "close"


def bucket_for(type_: str, payload: dict[str, Any] | None) -> tuple[str, str] | None:
    """(limit name, sub-key) for a received message, or None if the table has no limit for it."""
    payload = payload if isinstance(payload, dict) else {}
    if type_ == "sync.command":
        cmd = payload.get("cmd")
        return (cmd, "") if cmd in ("CONNECTION_STATUS", "MIRROR_READY") else (type_, "")
    if type_ in ("rekey", "rekey.ack", "rekey.done"):
        return "rekey", type_
    if type_ in _GROUPS:
        return _GROUPS[type_], ""
    if type_ == "load.progress":
        return type_, str(payload.get("what"))[:32]
    if type_ in ("screen.state", "volume.state"):
        return type_, ""
    return (type_, "") if type_ in RATE_LIMITS and type_ not in ("sessions", "bad_message") else None


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic, limits: dict[str, Limit] = RATE_LIMITS) -> None:
        self._clock, self._limits = clock, limits
        self._buckets: dict[tuple[str, str, str], list[float]] = {}   # -> [tokens, last refill]
        self._drop_windows: dict[tuple[str, str], list[int]] = {}
        self._audited: dict[tuple[str, str], float] = {}
        self._blocked_until: dict[str, float] = {}

    def _take(self, device: str, name: str, sub: str) -> bool:
        limit, now = self._limits[name], self._clock()
        if len(self._buckets) > 4096:   # sub-keys come from the peer: don't let them grow without end
            for key in [k for k, (_, at) in self._buckets.items() if now - at > 900]:
                del self._buckets[key]
        bucket = self._buckets.setdefault((device, name, sub), [float(limit.burst), now])
        bucket[0] = min(float(limit.burst), bucket[0] + (now - bucket[1]) * limit.sustained / limit.window)
        bucket[1] = now
        if bucket[0] < 1.0:
            return False
        bucket[0] -= 1.0
        return True

    def delay(self, device: str, name: str) -> float:
        """For a sender keeping within the other side's limit: 0 (and one is counted) when it may send now, else how
        long to wait before asking again."""
        if self._take(device, name, ""):
            return 0.0
        limit = self._limits[name]
        return (1.0 - self._buckets[(device, name, "")][0]) * limit.window / limit.sustained + 0.01

    def check(self, device: str, name: str, sub: str = "") -> str:
        """OK, DROP (leave this message out) or CLOSE (end the session; the device is kept out for a while)."""
        if self._take(device, name, sub):
            return OK
        window = int(self._clock() // self._limits[name].window)
        seen = self._drop_windows.setdefault((device, name), [])
        if not seen or seen[-1] != window:
            seen.append(window)
            del seen[:-3]
        if name in CLOSE_AT_ONCE or seen == [window - 2, window - 1, window]:
            seen.clear()
            self._blocked_until[device] = max(self._blocked_until.get(device, 0.0), self._clock() + QUARANTINE_SECONDS)
            return CLOSE
        return DROP

    def audit_due(self, device: str, name: str) -> bool:
        """True at most once a minute per device and limit."""
        now = self._clock()
        if now - self._audited.get((device, name), float("-inf")) < AUDIT_EVERY:
            return False
        self._audited[(device, name)] = now
        return True

    def session_allowed(self, device: str) -> bool:
        """Counts one more authenticated session for this device. Too many keep it out for five minutes."""
        now = self._clock()
        if now < self._blocked_until.get(device, 0.0):
            return False
        if not self._take(device, "sessions", ""):
            self._blocked_until[device] = now + SESSION_REFUSAL_SECONDS
            return False
        return True


# Files the owner sends without being asked count against the receiver's "file.offer" limit, so the sender paces itself a
# little inside it: many files then take longer instead of being refused.
SEND_PACE = {"file.offer": Limit(18, 60, 4)}
