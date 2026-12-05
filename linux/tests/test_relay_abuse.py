#!/usr/bin/env python3
"""Outsiders cannot use up a relay that serves an allow list. Run: `python3 tests/test_relay_abuse.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import contextlib
import io
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phonebridge import crypto, pairing, relay_server  # noqa: E402

PASS = FAIL = 0
HELD: list = []   # a writer that is garbage-collected closes its connection


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


async def sign_in(port, key, role="pc", source="127.0.0.1"):
    """-> (reader, writer) of an accepted registration, or None if the relay hung up."""
    try:
        r, w = await asyncio.open_connection("127.0.0.1", port, local_addr=(source, 0))
        room = crypto.relay_room(key)
        w.write(f"PBRELAY2 {role} {room}\n".encode())
        challenge = (await asyncio.wait_for(r.readline(), 5)).split()
        if not challenge:
            return None
        w.write(crypto.relay_auth_line(key, role, room, challenge[1].decode()))
        if role == "phone":
            return r, w
        try:
            return None if await asyncio.wait_for(r.read(1), 0.2) == b"" else (r, w)
        except asyncio.TimeoutError:
            return r, w
    except ConnectionError:
        return None


async def joined(port, key):
    """The owner's PC and phone get through to each other."""
    pc = await sign_in(port, key)
    if pc is None:
        return False
    phone = await sign_in(port, key, "phone")
    try:
        if phone is None or await asyncio.wait_for(pc[0].readline(), 5) != b"GO\n":
            return False
        HELD.extend((pc[1], phone[1]))
        pc[1].write(b"READY\n")
        if await asyncio.wait_for(phone[0].readline(), 5) != b"OK\n":
            return False
        phone[1].write(b"hello")
        return await asyncio.wait_for(pc[0].readexactly(5), 5) == b"hello"
    except (ConnectionError, asyncio.TimeoutError, asyncio.IncompleteReadError):
        return False


async def main() -> None:
    tmp = Path(tempfile.mkdtemp())
    mine, other = os.urandom(32), os.urandom(32)
    allow = tmp / "rooms.txt"
    allow.write_text(f"# mine\n{crypto.relay_room(mine)}  # Pixel\nnot a room\n")
    small = relay_server.Limits(max_connections=24, max_per_address=8, max_unproven=6)

    relay = relay_server.RelayServer(small, relay_server.AllowFile(allow))
    port = await relay.start("127.0.0.1", 0)
    outsiders = [await sign_in(port, os.urandom(32), source=f"127.0.0.{2 + i % 20}") for i in range(60)]
    check("60 outsiders with their own keys, from 20 addresses, get no place", not any(outsiders))
    check("outsiders leave nothing behind", relay._open == 0 and not relay._rooms)
    check("the owner still gets through", await joined(port, mine))
    check("a listed room name does not admit a phone with another key",
          (await (await sign_in(port, other, "phone"))[0].read()) == b"")

    silent = [await asyncio.open_connection("127.0.0.1", port, local_addr=(f"127.0.0.{2 + i % 20}", 0))
              for i in range(40)]
    await asyncio.sleep(0.2)
    check("40 silent connections are held to the unsigned-in limit", len(relay._unproven) <= small.max_unproven)
    check("the owner gets through while they are held", await joined(port, mine))
    for _r, w in silent:
        w.close()

    allow.write_text(f"{crypto.relay_room(other)}\n")
    check("editing the file takes effect without a restart",
          await sign_in(port, other) is not None and await sign_in(port, mine) is None)
    allow.unlink()
    check("a missing file serves nobody", await sign_in(port, other) is None)
    relay.server.close()

    pairs = relay_server.RelayServer(relay_server.Limits(max_pairs_per_room=2), {crypto.relay_room(mine)})
    port = await pairs.start("127.0.0.1", 0)
    got = [await joined(port, mine) for _ in range(3)]
    check("one room holds a bounded number of joined connections", got == [True, True, False])
    pairs.server.close()

    check("an IPv6 host counts as its /64",
          relay_server.source_of("2001:db8:1:2::1") == relay_server.source_of("2001:db8:1:2:ffff::9")
          != relay_server.source_of("2001:db8:1:3::1"))
    check("IPv4 addresses are counted one by one",
          relay_server.source_of("::ffff:192.0.2.1") != relay_server.source_of("::ffff:192.0.2.2"))

    pairing.DEVICES_DIR = tmp / "devices"
    pairing.PairedDevice("beef", "My\nPhone", mine).save()
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        relay_server.main(["--list-rooms"])
    listed = tmp / "listed.txt"
    listed.write_text(out.getvalue())
    check("--list-rooms writes a file the relay accepts, with no key in it",
          relay_server.read_rooms(listed) == {crypto.relay_room(mine)} and mine.hex() not in out.getvalue())
    for argv in ([], ["--allow-file", str(tmp / "absent")]):
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                relay_server.main(argv)
            refused = False
        except SystemExit as e:
            refused = e.code == 2
        check(f"the relay will not start with {argv[:1] or 'no choice of who it serves'}", refused)


asyncio.run(main())
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
