#!/usr/bin/env python3
"""Optional relay (protocol/PROTOCOL.md section 1g): a fake phone reaches the PC only through a real relay
server — relay handshake, TLS upgrade, pairing-key auth, per-connection slot replenishment, and refusal of
junk. Run: `python3 tests/test_relay.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import os
import shutil
import socket
import ssl
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phonebridge import crypto, pairing, relay_client, relay_server, transport  # noqa: E402
from phonebridge.protocol import Envelope  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


KEYS: dict = {}   # room -> pairing key, for registering


def room_of(key: bytes) -> str:
    KEYS[crypto.relay_room(key)] = key
    return crypto.relay_room(key)


async def register(reader, write, role, room, key=None):
    """PBRELAY2 line, then the signed answer to the relay's challenge."""
    write(f"PBRELAY2 {role} {room}\n".encode())
    challenge = (await asyncio.wait_for(reader.readline(), 10)).split()
    write(crypto.relay_auth_line(key or KEYS[room], role, room, challenge[1].decode()))


async def phone_via_relay(port, room, tls=True):
    """-> (reader, writer, first_line) after the relay handshake and TLS upgrade."""
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    transport_, protocol = await loop.create_connection(lambda: asyncio.StreamReaderProtocol(reader), "127.0.0.1", port)
    # Write on the raw transport: a throwaway StreamWriter would close the connection when garbage-collected.
    await register(reader, transport_.write, "phone", room)
    line = (await asyncio.wait_for(reader.readline(), 10)).strip()
    if line != b"OK" or not tls:
        return reader, asyncio.StreamWriter(transport_, protocol, reader, loop), line
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    tls_transport = await loop.start_tls(transport_, protocol, ctx, server_hostname="pc")
    return reader, asyncio.StreamWriter(tls_transport, protocol, reader, loop), line


async def read_envelope(reader, cipher):
    n = crypto.unpack_frame_len(await reader.readexactly(4))
    return Envelope.from_json(cipher.decrypt(await reader.readexactly(n)))


async def main_async() -> int:
    tmp = Path(tempfile.mkdtemp())
    pairing.DEVICES_DIR = tmp / "devices"
    sys.path.insert(0, str(Path(__file__).resolve().parent)); from _isolate import isolate_tls; isolate_tls()
    key = os.urandom(32)
    fp = "0123456789abcdef"
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _phone import new_identity, phone_connect
    ident = new_identity()
    pairing.PairedDevice(fingerprint=fp, name="Pixel", session_key=key, identity_pub=ident.public_b64).save()
    room = room_of(key)

    relay = relay_server.RelayServer()
    relay_port = await relay.start("127.0.0.1", 0)
    os.environ["PHONEBRIDGE_RELAY"] = f"127.0.0.1:{relay_port}"
    server = transport.ControlChannelServer(port=0)
    await server.start()
    asyncio.ensure_future(server.serve_forever())
    seen = []

    async def on_info(conn, env):
        seen.append(env.payload)

    server.on("device.info", on_info)
    await asyncio.sleep(0.6)                                    # slots park at the relay
    print("1. room name")
    check("room is 32 hex chars and differs per key", len(room) == 32 and room != crypto.relay_room(os.urandom(32)))

    print("2. a phone with no PC waiting")
    _r, w, line = await phone_via_relay(relay_port, room_of(os.urandom(32)))
    check("unknown room gets NOPC", line == b"NOPC")
    w.close()
    r2 = asyncio.StreamReader()
    t, p = await asyncio.get_running_loop().create_connection(lambda: asyncio.StreamReaderProtocol(r2), "127.0.0.1", relay_port)
    t.write(b"GET / HTTP/1.1\r\n\r\n")
    check("junk first line is dropped", await asyncio.wait_for(r2.read(10), 5) == b"")

    print("3. control connection through the relay")
    reader, writer, line = await phone_via_relay(relay_port, room)
    check("relay answers OK once the PC is ready", line == b"OK")
    session = await phone_connect(reader, writer, fp, key, ident, server.cert_fingerprint)
    cipher = session.cipher
    writer.write(crypto.pack_frame(cipher.encrypt(Envelope("control", "device.info", 1, {"battery_pct": 77}).to_json())))
    await writer.drain()
    await asyncio.sleep(0.4)
    check("PC authenticates the phone over the relayed TLS connection", server.is_connected(fp))
    check("a message sent through the relay is dispatched", seen == [{"battery_pct": 77}])
    check("the relay's address is not remembered as the phone's LAN address",
          pairing.PairedDevice.load(fp).last_lan_ip is None)
    env = await asyncio.wait_for(read_envelope(reader, cipher), 5)
    check("PC tells the phone which relay to use", env.type == "relay.config" and env.payload["port"] == relay_port)

    print("4. more connections while the first is open (file transfer / video do this)")
    frames = []
    server.set_video_sink(fp, frames.append)
    vreader, vwriter, line2 = await phone_via_relay(relay_port, room)
    check("a second relay connection is served (replacement slot was parked)", line2 == b"OK")
    vwriter.write((fp + ":video\n").encode())
    vwriter.write(crypto.pack_frame(session.data_cipher("video").encrypt(b"frame-through-relay")))
    await vwriter.drain()
    await asyncio.sleep(0.4)
    check("video frames arrive over a relayed connection", frames == [b"frame-through-relay"])
    check("control connection is still up", server.is_connected(fp))

    print("4b. a phone's remote access can be switched off on its own")
    from phonebridge.security import permissions as P
    records = []
    real_audit = server.audit
    server.audit = lambda event, device=None, **meta: records.append((event, meta))
    server.relay.refresh()
    P.set_mode(pairing.PairedDevice.load(fp), "remote", P.DENY)
    await server.withdraw(fp, "remote")
    await asyncio.sleep(0.6)
    check("the live relayed session is ended", not server.is_connected(fp))
    _rx, wx, linex = await phone_via_relay(relay_port, room, tls=False)
    check("nothing stays parked for that phone: the relay answers NOPC", linex == b"NOPC")
    wx.close()
    check("remote access gave no PC permission at any point", pairing.PairedDevice.load(fp).pc_grants == {})
    P.set_mode(pairing.PairedDevice.load(fp), "remote", P.ALLOW)
    await server.withdraw(fp, "files")
    server.relay.refresh()
    await asyncio.sleep(0.6)
    writer.close()
    vwriter.close()
    reader, writer, line = await phone_via_relay(relay_port, room)
    session = await phone_connect(reader, writer, fp, key, ident, server.cert_fingerprint)
    cipher = session.cipher
    await asyncio.sleep(0.3)
    check("allowed again, the phone can come back through the relay", line == b"OK" and server.is_connected(fp))
    writer.write(crypto.pack_frame(cipher.encrypt(
        Envelope("control", "relay.status", 2, {"status": "approved"}).to_json())))
    await writer.drain()
    await asyncio.sleep(0.3)
    check("the phone's answer to the proposal is recorded",
          any(m.get("action") == "relay.approved" for _e, m in records))
    server.audit = real_audit
    vreader, vwriter, line2 = await phone_via_relay(relay_port, room)

    print("5. closing")
    writer.close()
    vwriter.close()
    await asyncio.sleep(0.4)
    check("PC notices the phone leaving", not server.is_connected(fp))
    _r3, w3, line3 = await phone_via_relay(relay_port, room, tls=False)
    check("PC re-parks slots, so the phone can come back", line3 == b"OK")
    w3.close()

    print("6. turning the relay off while running")
    await server.configure_relay(None, 0)
    await asyncio.sleep(0.5)
    _r4, w4, line4 = await phone_via_relay(relay_port, room, tls=False)
    check("parked slots are withdrawn, the relay answers NOPC", line4 == b"NOPC")
    w4.close()
    check("server has no relay client any more", server.relay is None)

    print("6b. a phone that was away when the relay was switched off is told when it is next on this network")
    saved_env = os.environ.pop("PHONEBRIDGE_RELAY")
    relay_client.CONFIG_PATH = tmp / "switch" / "relay.json"

    async def first_answer_on_lan() -> Envelope:
        """Connects directly, as a phone on this network does, pings, and returns the first message the PC sends."""
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        r, w = await asyncio.open_connection("127.0.0.1", server._server.sockets[0].getsockname()[1], ssl=ctx)  # noqa: SLF001
        lan = await phone_connect(r, w, fp, key, ident, server.cert_fingerprint)
        w.write(crypto.pack_frame(lan.cipher.encrypt(Envelope("control", "ping", 1, {}).to_json())))
        await w.drain()
        answer = await asyncio.wait_for(read_envelope(r, lan.cipher), 5)
        w.close()
        await asyncio.sleep(0.3)
        return answer

    check("a relay that was never set up is not mentioned", (await first_answer_on_lan()).type == "pong")
    relay_client.save_config("relay.example.com", 4000)
    relay_client.save_config(None)                      # what the Device page does when the address is cleared
    check("a relay that was switched off is off", relay_client.load_config() is None)
    answer = await first_answer_on_lan()
    check("…and the connecting phone is told to forget it", answer.type == "relay.config" and answer.payload["host"] == "")
    os.environ["PHONEBRIDGE_RELAY"] = saved_env
    check("a relay set in the environment is not reported as switched off", not relay_client.switched_off())
    del os.environ["PHONEBRIDGE_RELAY"]
    relay_client.save_config("relay.example.com", 4000)
    check("a relay switched on again is not reported as switched off", not relay_client.switched_off())
    os.environ["PHONEBRIDGE_RELAY"] = saved_env

    print("7. a connection that fails after a phone took the slot is not parked twice")
    open_now: set = set()
    accepted = 0

    async def broken_relay(r, w):
        nonlocal accepted
        accepted += 1
        first = accepted <= 4          # the first few "phones" send junk instead of a TLS hello
        open_now.add(w)
        try:
            await r.readline()                           # PBRELAY2 pc <room>
            w.write(b"CHALLENGE " + b"0" * 32 + b"\n")
            await r.readline()                           # AUTH
            if first:
                w.write(b"GO\n")
                await r.readline()     # READY
                w.write(b"this is not TLS\r\n" * 4)
                await w.drain()
                w.close()
            await r.read()
        except ConnectionError:
            pass
        finally:
            open_now.discard(w)
            w.close()

    fake = await asyncio.start_server(broken_relay, "127.0.0.1", 0)
    relay_client.RETRY_SECONDS = 0.05
    client = relay_client.RelayClient(server, "127.0.0.1", fake.sockets[0].getsockname()[1])
    client.start()
    await asyncio.sleep(2.0)
    check("the failures happened", accepted >= 5)
    check("exactly the configured number of connections stays parked",
          len(open_now) == relay_client.SLOTS_PER_DEVICE and client._idle[room] == relay_client.SLOTS_PER_DEVICE)  # noqa: SLF001
    client.stop()
    await asyncio.sleep(0.3)
    fake.close()

    print("8. the relay forgets a parked connection the PC closed")
    relay_server.REAP_SECONDS = 0.1
    other = relay_server.RelayServer()
    other_port = await other.start("127.0.0.1", 0)
    gone_room, kept_room = room_of(os.urandom(32)), room_of(os.urandom(32))
    parked = []
    for name in (gone_room, kept_room):
        r, w = await asyncio.open_connection("127.0.0.1", other_port)
        await register(r, w.write, "pc", name)
        await w.drain()
        parked.append((r, w))
    await asyncio.sleep(0.4)
    check("both rooms are parked", set(other._rooms) == {gone_room, kept_room})  # noqa: SLF001
    parked[0][1].close()
    await asyncio.sleep(0.6)
    check("the closed one is removed without any phone asking", set(other._rooms) == {kept_room})  # noqa: SLF001
    _r5, w5, line5 = await phone_via_relay(other_port, gone_room, tls=False)
    check("…and a phone asking for it is told there is no PC", line5 == b"NOPC")
    w5.close()
    phone5 = asyncio.ensure_future(phone_via_relay(other_port, kept_room, tls=False))
    go = await asyncio.wait_for(parked[1][0].readline(), 5)
    parked[1][1].write(b"READY\n")
    _r6, w6, line6 = await phone5
    await asyncio.sleep(0.4)                       # several reap periods while the connection is in use
    w6.write(b"still-here")
    check("a connection in use is left alone", go == b"GO\n" and line6 == b"OK"
          and await asyncio.wait_for(parked[1][0].readexactly(10), 5) == b"still-here")
    w6.close()
    parked[1][1].close()
    other.server.close()

    print("8b. a phone that vanishes while the PC is answering doesn't leave the PC's connection behind")
    gone_early = relay_server.RelayServer()
    early_port = await gone_early.start("127.0.0.1", 0)
    for label, answer in (("answers", b"READY\n"), ("sends junk without end", b"x" * 200_000)):
        pc_r, pc_w = await asyncio.open_connection("127.0.0.1", early_port)
        dee = room_of(b"d" * 32)
        await register(pc_r, pc_w.write, "pc", dee)
        await pc_w.drain()
        await asyncio.sleep(0.2)
        _pr, p_w = await asyncio.open_connection("127.0.0.1", early_port)
        await register(_pr, p_w.write, "phone", dee)
        await asyncio.wait_for(pc_r.readline(), 5)          # GO
        if answer == b"READY\n":                            # the phone's connection is reset before the PC is ready
            p_w.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            p_w.transport.abort()
            await asyncio.sleep(0.2)
        pc_w.write(answer)
        try:
            closed = await asyncio.wait_for(pc_r.read(), 3) == b""
        except asyncio.TimeoutError:
            closed = False
        except ConnectionError:
            closed = True
        check(f"the PC {label}: its connection is closed", closed)
        pc_w.close()
        p_w.close()
    await asyncio.sleep(0.5)
    parked_tasks = [t for t in asyncio.all_tasks() if "RelayServer._handle" in repr(t.get_coro())
                    and not t.done()]
    check("…and no relay task is left waiting for either", not parked_tasks)
    gone_early.server.close()

    print("9. relay addresses that are not usable")

    def parsed(text):
        try:
            return relay_client.parse_address(text)
        except ValueError:
            return None

    check("host and host:port are understood", parsed(" relay.example.com ") == ("relay.example.com", 28200)
          and parsed("relay.example.com:4000") == ("relay.example.com", 4000) and parsed("10.0.0.2:") == ("10.0.0.2", 28200))
    bad = (":28200", "host:0", "host:65536", "host:99999999", "host:-1", "host:abc", "host:²", "https://relay.example.com",
           "two words", "")
    check("anything else is refused", [t for t in bad if parsed(t) is not None] == [])
    for text in ("host:abc", "host:70000", ":1"):
        os.environ["PHONEBRIDGE_RELAY"] = text
        check(f"PHONEBRIDGE_RELAY={text!r} leaves the relay off instead of failing", relay_client.load_config() is None)
    del os.environ["PHONEBRIDGE_RELAY"]
    relay_client.CONFIG_PATH = tmp / "relay.json"
    for stored in ('[1]', '"x"', '{"host": "h", "port": "abc"}', '{"host": "h", "port": 70000}', "{nonsense"):
        relay_client.CONFIG_PATH.write_text(stored)
        check(f"stored setting {stored} leaves the relay off", relay_client.load_config() is None)
    relay_client.save_config("relay.example.com", 4000)
    check("a saved setting is read back", relay_client.load_config() == ("relay.example.com", 4000))

    print("10. a relay that doesn't answer in time is tried again")
    attempts = []

    class SeparateTimeout(Exception):
        """asyncio.TimeoutError as Python 3.10 has it: not an OSError (from 3.11 it is the built-in TimeoutError)."""

    async def times_out(room_, state):
        attempts.append(room_)
        if len(attempts) < 3:
            raise asyncio.TimeoutError()   # what a connect that exceeds its limit raises
        await asyncio.Event().wait()       # the third attempt stays parked

    relay_client.RETRY_SECONDS = 0.05
    real_timeout, asyncio.TimeoutError = asyncio.TimeoutError, SeparateTimeout
    try:
        slow = relay_client.RelayClient(server, "127.0.0.1", 1, slots=1)
        slow._park_and_serve = times_out  # noqa: SLF001
        slow._topup("c" * 32)  # noqa: SLF001
        await asyncio.sleep(0.6)
        check("the same slot keeps retrying", len(attempts) == 3)
        slow.stop()
        await asyncio.sleep(0.05)
    finally:
        asyncio.TimeoutError = real_timeout

    print("11. only the pairing that owns a room can register in it")
    guard = relay_server.RelayServer()
    gport = await guard.start("127.0.0.1", 0)
    mine, theirs = os.urandom(32), os.urandom(32)
    target = room_of(mine)

    async def attempt(first: bytes, answer=None) -> bytes:
        """Sends `first`, answers any challenge with `answer(nonce)`, returns what comes back after that."""
        r, w = await asyncio.open_connection("127.0.0.1", gport)
        w.write(first)
        try:
            challenge = (await asyncio.wait_for(r.readline(), 3)).split()
            if not challenge:
                return b""
            if answer is not None:
                w.write(answer(challenge[1].decode()))
            return await asyncio.wait_for(r.read(64), 3)
        except ConnectionError:
            return b""
        finally:
            w.close()

    pc_r, pc_w = await asyncio.open_connection("127.0.0.1", gport)
    await register(pc_r, pc_w.write, "pc", target)
    await asyncio.sleep(0.2)
    hello = f"PBRELAY2 phone {target}\n".encode()
    for label, first, answer in (
            ("the old protocol", f"PBRELAY phone {target}\n".encode(), None),
            ("another pairing's key", hello, lambda n: crypto.relay_auth_line(theirs, "phone", target, n)),
            ("a signature for the other role", hello, lambda n: crypto.relay_auth_line(mine, "pc", target, n)),
            ("a replayed answer", hello, lambda n: crypto.relay_auth_line(mine, "phone", target, "0" * 32)),
            ("no signature", hello, lambda n: b"AUTH nonsense nonsense\n"),
            ("an endless answer", hello, lambda n: b"A" * 100_000),
            ("a PC registration with another key", f"PBRELAY2 pc {target}\n".encode(),
             lambda n: crypto.relay_auth_line(theirs, "pc", target, n))):
        check(f"{label}: refused", await attempt(first, answer) == b"")
    check("none of them disturbed the PC's parked connection", len(guard._rooms[target]) == 1)  # noqa: SLF001
    pc_w.close()
    guard.server.close()

    print("12. relay limits")
    small = relay_server.RelayServer(relay_server.Limits(max_per_address=3, new_per_minute=6, idle_seconds=0.5,
                                                         max_bytes=1000))
    sport = await small.start("127.0.0.1", 0)

    async def joined():
        key_ = os.urandom(32)
        name = room_of(key_)
        a_r, a_w = await asyncio.open_connection("127.0.0.1", sport)
        await register(a_r, a_w.write, "pc", name)
        await asyncio.sleep(0.1)
        b_r, b_w = await asyncio.open_connection("127.0.0.1", sport)
        await register(b_r, b_w.write, "phone", name)
        await a_r.readline()
        a_w.write(b"READY\n")
        await b_r.readline()
        return a_r, a_w, b_r, b_w

    a_r, a_w, b_r, b_w = await joined()
    b_w.write(b"x" * 600)
    await a_r.readexactly(600)
    b_w.write(b"x" * 600)
    check("a joined pair is closed at the byte limit", await asyncio.wait_for(a_r.read(), 3) == b"")
    a_w.close()
    b_w.close()
    await asyncio.sleep(0.2)
    a_r, a_w, b_r, b_w = await joined()
    started = asyncio.get_running_loop().time()
    quiet = await asyncio.wait_for(a_r.read(), 3)
    check("a silent pair is closed after the idle limit", quiet == b""
          and 0.4 <= asyncio.get_running_loop().time() - started < 2)
    a_w.close()
    b_w.close()
    await asyncio.sleep(0.2)
    held = [await asyncio.open_connection("127.0.0.1", sport) for _ in range(2)]   # 5th and 6th this minute
    r7, w7 = await asyncio.open_connection("127.0.0.1", sport)
    check("more new connections a minute than allowed are dropped", await asyncio.wait_for(r7.read(), 3) == b"")
    for _r, w in held:
        w.close()
    w7.close()
    await asyncio.sleep(0.2)
    small._recent.clear()  # noqa: SLF001
    held = [await asyncio.open_connection("127.0.0.1", sport) for _ in range(3)]
    await asyncio.sleep(0.1)
    r4, w4_ = await asyncio.open_connection("127.0.0.1", sport)
    check("more open connections from one address than allowed are dropped", await asyncio.wait_for(r4.read(), 3) == b"")
    for _r, w in held:
        w.close()
    w4_.close()
    await asyncio.sleep(0.3)
    check("closed connections are no longer counted", small._open == 0 and small._per_address == {})  # noqa: SLF001
    small.server.close()

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main_async()))
