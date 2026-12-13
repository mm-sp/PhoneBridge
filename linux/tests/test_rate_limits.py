"""Per-device message rate limits on both sides. Run directly: `python3 tests/test_rate_limits.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import _kotlin as K  # noqa: E402
from phonebridge.security import ratelimit as R  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


# The rows of the plan's table that are message or session limits: sustained, window in seconds, burst.
PLAN = {"ping": (4, 60, 4), "pong": (4, 60, 4), "session.end": (3, 60, 3), "rekey": (1, 30, 1), "identity.rotate": (3, 86400, 3),
        "identity.rotated": (3, 86400, 3), "device.unpair": (1, 600, 1), "link.disconnect": (6, 600, 6),
        "relay.config": (6, 600, 3), "error": (10, 60, 5), "load.progress": (10, 1, 20), "device.info": (1, 10, 3),
        "screen.state": (2, 1, 4), "volume.state": (2, 1, 4), "hotspot.request": (6, 600, 3), "hotspot.state": (1, 1, 3),
        "stream.status": (10, 10, 20), "stream.start": (6, 60, 3), "sync.command": (10, 60, 5), "CONNECTION_STATUS": (1, 2, 3),
        "MIRROR_READY": (1, 5, 2), "sync.ack": (40, 60, 20), "notification": (50, 10, 100), "sms.new": (20, 60, 40),
        "call": (10, 10, 20), "clipboard.update": (10, 10, 20), "file.offer": (20, 60, 5), "file.cancel": (20, 60, 10),
        "sessions": (30, 600, 30), "bad_message": (20, 60, 20)}

print("the table")
check("the PC's values are the plan's", {k: tuple(v) for k, v in R.RATE_LIMITS.items()} == PLAN)

print("PC engine")
now = [5000.0]
r = R.RateLimiter(clock=lambda: now[0])
check("the burst passes, the next is dropped",
      [r.check("a", "relay.config") for _ in range(4)] == [R.OK, R.OK, R.OK, R.DROP])
check("each phone has its own bucket", r.check("b", "relay.config") == R.OK)
check("a drop is audited once a minute", r.audit_due("a", "relay.config") and not r.audit_due("a", "relay.config"))
now[0] += 100
check("it refills with time", r.check("a", "relay.config") == R.OK)
check("a second rekey.ack at once ends the session", r.check("a", "rekey", "rekey.ack") == R.OK
      and r.check("a", "rekey", "rekey.ack") == R.CLOSE and not r.session_allowed("a"))
now[0] += R.QUARANTINE_SECONDS + 1
check("…and the phone may return after the quarantine", r.session_allowed("a"))
r = R.RateLimiter(clock=lambda: now[0])
allowed = [r.session_allowed("c") for _ in range(31)]
check("30 sessions in ten minutes, not one more", allowed == [True] * 30 + [False])
now[0] += 299
check("refused for five minutes", not r.session_allowed("c"))
now[0] += 2
check("then allowed again: no lasting lockout", r.session_allowed("c"))
for i in range(6000):
    r.check("d", "load.progress", str(i))
    now[0] += 1
check("sub-keys chosen by the peer don't pile up", len(r._buckets) < 4200)  # noqa: SLF001
check("limits by message name", R.bucket_for("video.started", {}) == ("stream.status", "")
      and R.bucket_for("sync.command", {"cmd": "CONNECTION_STATUS"}) == ("CONNECTION_STATUS", "")
      and R.bucket_for("sync.command", None) == ("sync.command", "") and R.bucket_for("sessions", {}) is None
      and R.bucket_for("sms.thread_list", {}) is None)

print("PC transport: a flood is dropped, then ends the session, and reconnecting doesn't reset it")
from phonebridge import transport  # noqa: E402
from phonebridge.protocol import Envelope  # noqa: E402


class Conn:
    fingerprint = "beef"

    def __init__(self):
        self.sent = []

    async def send(self, ch, type_, payload):
        self.sent.append((type_, payload))


async def flood():
    server = transport.ControlChannelServer(port=0)
    audits = []
    server.audit = lambda event, device=None, **meta: audits.append((event, meta))
    t = [100.0]
    server.rates = R.RateLimiter(clock=lambda: t[0])
    conn = Conn()
    offer = Envelope("control", "file.offer", 1, {"transfer_id": "x"})
    got = [await server._within_limits(conn, offer) for _ in range(7)]  # noqa: SLF001
    check("unasked file offers: five pass, the rest are rejected to the phone",
          got == [R.OK] * 5 + [R.DROP] * 2 and [s[0] for s in conn.sent] == ["file.reject"] * 2
          and conn.sent[0][1]["reason"] == "rate_limited")
    check("one audit record, without content", len(audits) == 1 and audits[0][1] ==
          {"feature": "protocol", "message": "file.offer", "reason": "rate_limited"})
    asked = Envelope("control", "file.offer", 2, {"transfer_id": "y"}, re="A" * 22)
    check("a file the PC asked for is not counted", await server._within_limits(conn, asked) == R.OK)  # noqa: SLF001
    verdicts = []
    for _ in range(3):
        verdicts += [await server._within_limits(conn, Envelope("control", "error", 3, {})) for _ in range(20)]  # noqa: SLF001
        t[0] += 60
    check("flooding in three windows in a row ends the session", transport.CLOSE in verdicts)


asyncio.run(flood())

print("senders keep inside the receiver's limit")
from phonebridge import file_transfer  # noqa: E402

pace = R.RateLimiter(clock=lambda: now[0], limits=R.SEND_PACE)
receiver = R.RateLimiter(clock=lambda: now[0])
outcomes, waited = [], 0.0
for _ in range(40):
    while (wait := pace.delay("p", "file.offer")) > 0:
        now[0] += wait
        waited += wait
    outcomes.append(receiver.check("p", "file.offer"))
check("40 files in a row all pass the receiver's limit, only later", outcomes == [R.OK] * 40 and waited > 60)
check("the PC's sends are paced", file_transfer._pace._limits is R.SEND_PACE)  # noqa: SLF001
check("so are the phone's", "pace.delayMs(pc.fingerprint, \"file.offer\")" in (K.ANDROID_SRC / "Media.kt").read_text())

print("phone engine (RateLimits.kt)")
tc = K.find()
with tempfile.TemporaryDirectory() as tmp:
    built = K.compile_pure(tc, ["RateLimits.kt"], Path(tmp) / "out", harness=[HERE / "ratelimit/RateHarness.kt"])
    result = K.run(tc, Path(tmp) / "out", "RateHarnessKt", []) if built.ok else None
    out = result.stdout.splitlines() if result else []
    rows = {w[1]: (int(w[2]), int(w[3]) / 1000, int(w[4])) for w in (x.split() for x in out) if w[:1] == ["ROW"]}
    check("RateLimits.kt compiles and its harness runs", bool(result and result.ok and rows))
    check("the phone's values are the plan's", rows == PLAN)
    for line in out:
        if line.startswith("  "):
            check(line[6:].strip(), line.startswith("  ok"))

service = (K.ANDROID_SRC / "BridgeService.kt").read_text()
dispatch = service[service.index("    private fun dispatch("):]
check("the phone counts before it acts", dispatch.index("withinLimits(c, type, p, env)") < dispatch.index("PcAccess.featureFor(type)"))
check("the phone's limiter outlives connections and is consulted before reconnecting",
      "private val rates = RateLimiter(" in service[service.index("companion object {"):]
      and "rates.blockedFor(pc.fingerprint)" in service)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
