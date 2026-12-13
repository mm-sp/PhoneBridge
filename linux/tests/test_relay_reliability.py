#!/usr/bin/env python3
"""The relay server under slow, duplicate, simultaneous and vanishing peers, on loopback (no network path is claimed).
Run: python3 tests/test_relay_reliability.py"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import os
import sys

sys.path.insert(0, _p.dirname(_p.dirname(_p.abspath(__file__))))
from phonebridge import crypto, relay_server  # noqa: E402

PASS = FAIL = 0
KEY = os.urandom(32)
ROOM = crypto.relay_room(KEY)


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


async def line(reader, seconds=3):
    try:
        return await asyncio.wait_for(reader.readline(), seconds)
    except ConnectionError:
        return b""


async def register(port, role):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(f"PBRELAY2 {role} {ROOM}\n".encode())
    nonce = (await line(reader)).split()[1].decode()
    writer.write(crypto.relay_auth_line(KEY, role, ROOM, nonce))
    return reader, writer


async def settle(cond, seconds=3.0):
    for _ in range(int(seconds / 0.02)):
        if cond():
            return True
        await asyncio.sleep(0.02)
    return False


async def run() -> None:
    relay_server.FIRST_LINE_TIMEOUT = 0.5
    relay_server.READY_TIMEOUT = 0.5
    relay = relay_server.RelayServer()
    port = await relay.start("127.0.0.1", 0)
    parked = lambda: len(relay._rooms.get(ROOM, ()))  # noqa: SLF001
    gone = lambda: relay._open == 0 and not relay._per_address and not relay._rooms  # noqa: SLF001
    loop = asyncio.get_running_loop()

    for label, sent in (("nothing at all", b""), ("half a first line", b"PBRELAY2 pc "),
                        ("no answer to the challenge", f"PBRELAY2 pc {ROOM}\n".encode())):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(sent)
        started = loop.time()
        data = await asyncio.wait_for(reader.read(), 3)
        check(f"{label}: dropped at the registration time limit", 0.3 < loop.time() - started < 2 and b"OK" not in data)
        writer.close()
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    writer.write(b"x" * 100_000)
    check("an endless first line is dropped", await line(reader) == b"")
    writer.close()
    check("none of those is still counted or parked", await settle(gone))

    pcs = [await register(port, "pc") for _ in range(relay_server.MAX_SLOTS_PER_ROOM + 3)]
    await asyncio.sleep(0.2)
    check("registering again and again keeps only the allowed slots", parked() == relay_server.MAX_SLOTS_PER_ROOM)
    check("…dropping the oldest", await line(pcs[0][0]) == b"" and await line(pcs[2][0]) == b"")
    for _r, w in pcs:
        w.close()
    relay_server.REAP_SECONDS = 0.1
    ph_r, ph_w = await register(port, "phone")
    check("after the PC has gone the phone is told there is none", await line(ph_r) == b"NOPC\n")
    ph_w.close()
    check("…and nothing is left", await settle(gone))

    silent_r, silent_w = await register(port, "pc")       # parks, then never answers GO
    await settle(lambda: parked() == 1)
    ph_r, ph_w = await register(port, "phone")
    started = loop.time()
    check("a PC that doesn't answer GO is given up after the limit",
          await line(ph_r) == b"NOPC\n" and 0.3 < loop.time() - started < 2)
    check("…and its slot closed", await line(silent_r) == b"GO\n" and await line(silent_r) == b"")
    silent_w.close()
    ph_w.close()

    async def pc_peer(tag: bytes):
        reader, writer = await register(port, "pc")
        if await line(reader, 5) == b"GO\n":
            writer.write(b"READY\n")
            got = await line(reader, 5)
            writer.write(tag + b":" + got)
        return reader, writer

    peers = [asyncio.create_task(pc_peer(b"pc%d" % i)) for i in range(3)]
    await settle(lambda: parked() == 3)

    async def phone(i: int):
        reader, writer = await register(port, "phone")
        first = await line(reader)
        if first != b"OK\n":
            writer.close()
            return first, b""
        writer.write(b"phone%d\n" % i)
        reply = await line(reader)
        writer.close()
        return first, reply

    results = await asyncio.gather(*(phone(i) for i in range(5)))
    paired = [reply for first, reply in results if first == b"OK\n"]
    check("five phones at once with three slots: three paired, two told NOPC",
          len(paired) == 3 and sum(first == b"NOPC\n" for first, _ in results) == 2)
    check("every pair gets only its own bytes",
          sorted(r.split(b":")[1] for r in paired) == sorted(b"phone%d\n" % i for i, (f, _) in enumerate(results) if f == b"OK\n")
          and len({r.split(b":")[0] for r in paired}) == 3)
    ends = await asyncio.gather(*peers)
    check("a phone that leaves ends the PC's side too", all([await line(r) == b"" for r, _w in ends]))
    for _r, w in ends:
        w.close()
    check("no connection, count or room is left over", await settle(gone))
    relay.server.close()


asyncio.run(run())
print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
