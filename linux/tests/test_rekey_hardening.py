#!/usr/bin/env python3
"""Rekey rules on both sides (EXM-3, GATE-29): pending state, generation, frequency, stray `rekey.done`, ack timeout.
The phone's rules run as the real Kotlin on the JVM. Run directly: `python3 tests/test_rekey_hardening.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import _kotlin as K  # noqa: E402
from phonebridge import transport  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def phone_results() -> list[tuple[str, str, bool]]:
    tc = K.find(need_bc=True)
    sources = [K.ANDROID_SRC / n for n in ("RateLimits.kt", "SecureSession.kt", "Crypto.kt", "RelayAuth.kt")]
    sources += [HERE / "v4/android/util/Base64.kt", HERE / "rekey/Harness.kt"]
    with tempfile.TemporaryDirectory() as out:
        built = K.compile(tc, sources, out, bc=True)
        ran = K.run(tc, out, "HarnessKt", bc=True) if built.returncode == 0 else built
    if ran.returncode:
        print(ran.stdout, ran.stderr)
    results = []
    for line in ran.stdout.splitlines():
        state, _, rest = line.partition(" ")
        group, _, label = rest.strip().partition("|")
        results.append((group, label, state == "ok"))
    return results


PHONE = phone_results()


def phone(group: str, expected: int) -> None:
    mine = [(label, ok) for g, label, ok in PHONE if g == group]
    check(f"the phone ran its {expected} checks", len(mine) == expected)
    for label, ok in mine:
        check(f"phone: {label}", ok)


class Session:
    generation = 0

    def __init__(self):
        self.finished = 0

    def needs_rekey(self):
        return True

    def start_rekey(self):
        return "eph"

    def finish_rekey(self, _eph):
        self.finished += 1

    def commit_send(self):
        self.generation += 1


def connection():
    """The real rekey methods of DeviceConnection on a recording stand-in for the socket."""
    conn = object.__new__(transport.DeviceConnection)
    conn.session, conn.write_lock, conn.server = Session(), asyncio.Lock(), None
    conn.sent, conn.closed = [], 0

    async def send_unlocked(_channel, type_, payload):
        conn.sent.append((type_, payload))

    conn.send_unlocked = send_unlocked
    conn.close = lambda: setattr(conn, "closed", conn.closed + 1)
    return conn


async def refused(conn, payload) -> bool:
    try:
        await conn.on_rekey_ack(payload)
    except ValueError:
        return True
    return False


def test_rekey_requires_pending_and_generation():
    async def run():
        conn = connection()
        check("PC: an acknowledgement with nothing pending is refused", await refused(conn, {"eph": "e", "gen": 1}))
        await conn.maybe_rekey()
        check("PC: the offer names the next generation", conn.sent == [("rekey", {"eph": "eph", "gen": 1})])
        for bad in ({"eph": "e"}, {"eph": "e", "gen": 2}, {"eph": "e", "gen": "1"}, {"eph": "e", "gen": True}):
            check(f"PC: acknowledgement {bad} is refused", await refused(conn, bad) and conn.session.finished == 0)
        await conn.on_rekey_ack({"eph": "e", "gen": 1})
        check("PC: the right one finishes the rekey", conn.session.finished == 1 and conn.sent[-1][0] == "rekey.done")
        check("PC: and a repeat is refused", await refused(conn, {"eph": "e", "gen": 1}))

    asyncio.run(run())
    phone("requires_pending_and_generation", 3)
    source = (K.ANDROID_SRC / "Connection.kt").read_text()
    check("phone: the connection applies the rule and echoes the generation",
          "RateLimiter.rekeyRefusal(" in source and 'put("gen", s.generation + 1)' in source)


def test_rekey_frequency_limited():
    async def run():
        conn = connection()
        await conn.maybe_rekey()
        await conn.on_rekey_ack({"eph": "e", "gen": 1})
        await conn.maybe_rekey()
        check("PC: no second rekey straight after the first", [t for t, _ in conn.sent].count("rekey") == 1)
        check("PC: its spacing is longer than the phone's 30 s", conn.REKEY_SPACING > 30)

    asyncio.run(run())
    phone("frequency_limited", 2)


def test_stray_rekey_done_rejected():
    phone("stray_done", 2)
    source = (K.ANDROID_SRC / "Connection.kt").read_text()
    check("phone: the failure leaves recv(), ending the session", '"rekey.done" -> if (s != null) { s.commitRecv()' in source)


def test_rekey_ack_timeout_closes():
    check("the limit is 5 s", transport.DeviceConnection.REKEY_ACK_S == 5.0)

    async def run():
        silent = connection()
        silent.REKEY_ACK_S = 0.05
        await silent.maybe_rekey()
        await asyncio.sleep(0.2)
        check("an unanswered rekey closes the session", silent.closed == 1)
        prompt = connection()
        prompt.REKEY_ACK_S = 0.05
        await prompt.maybe_rekey()
        await prompt.on_rekey_ack({"eph": "e", "gen": 1})
        await asyncio.sleep(0.2)
        check("an answered one does not", prompt.closed == 0)

    asyncio.run(run())


for name, test in list(globals().items()):
    if name.startswith("test_"):
        print(name)
        test()
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL or not PASS else 0)
