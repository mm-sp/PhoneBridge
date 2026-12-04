#!/usr/bin/env python3
"""A new or never-configured pairing: writing to this PC asks first, PC control is off, and "Get PC clipboard" answers
only with the permission. Real ControlChannelServer._authorize and PcControl handlers.
Run directly: `python3 tests/test_safe_defaults.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import os
import sys
import threading
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phonebridge import pairing, pc_control as pcmod, transport  # noqa: E402
from phonebridge.protocol import Envelope  # noqa: E402
from phonebridge import correlation  # noqa: E402
from phonebridge.security import permissions as P  # noqa: E402
from phonebridge.security.capabilities import PC_CAPS  # noqa: E402

PASS = FAIL = 0
FP = "cafecafecafecafe"


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


class Conn(transport.DeviceConnection):
    def __init__(self, device):   # no socket: only the state _authorize and the handlers read
        self.fingerprint, self.granted, self.ask_not_before = device.fingerprint, set(), {}
        self.correlator, self.asked = correlation.Correlator(), {}
        self.sent = []

    async def send(self, ch, type_, payload):
        self.asked[type_] = self.correlator.outgoing(type_)
        self.sent.append((type_, payload))


def env(type_, **payload):
    return Envelope("control", type_, 1, payload)


async def main_async():
    device = pairing.PairedDevice(FP, "Phone", os.urandom(32))
    device.save()
    check("uploads ask by default", P.mode_of(device, "files") == P.ASK)
    check("setting the PC clipboard asks by default", P.mode_of(device, "clipboard") == P.ASK)
    check("every PC-control permission is off", all(P.mode_of(device, c) == P.DENY for c in PC_CAPS))

    server = transport.ControlChannelServer(port=28297)
    conn = Conn(device)
    offer = env("file.offer", transfer_id="t1", filename="a")
    check("with nobody to ask, an upload is refused", not await server._authorize(conn, offer))
    check("…and a clipboard write", not await server._authorize(conn, env("clipboard.update", text="x")))
    conn.ask_not_before.clear()
    await conn.send("control", "files.get", {"path": "/DCIM/a.jpg"})
    await conn.send("control", "files.list", {"path": "/DCIM"})
    async def take(message, request=None):   # the receive loop's order: correlation first, then the permission
        message.re = conn.asked.get(request)
        if conn.correlator.incoming(message.type, message.payload, message.req, message.re):
            return False
        return await server._authorize(conn, message)

    answer = env("file.offer", transfer_id="t2", source_path="/DCIM/a.jpg")
    check("a file the PC asked for is taken without a prompt", await take(answer, "files.get"))
    check("…once: the same answer again is not", not await take(answer, "files.get"))
    conn.ask_not_before.clear()
    check("a file it did not ask for is not",
          not await take(env("file.offer", transfer_id="t3", source_path="/DCIM/b.jpg")))
    conn.ask_not_before.clear()
    check("the listing it asked for arrives", await take(env("files.list_result", path="/DCIM"), "files.list"))
    check("…but no second one", not await take(env("files.list_result", path="/DCIM"), "files.list"))
    P.set_mode(pairing.PairedDevice.load(FP), "files", P.DENY)
    await conn.send("control", "files.get", {"path": "/c"})
    check("Deny still refuses even what the PC asked for",
          not await take(env("file.offer", transfer_id="t4", source_path="/c"), "files.get"))

    asked = []

    async def yes(_device, feature):
        asked.append(feature)
        return True

    server.ask_callback = yes
    P.set_mode(pairing.PairedDevice.load(FP), "files", P.ASK)
    conn = Conn(device)
    check("approved at the prompt, the upload goes through", await server._authorize(conn, offer))
    await server._authorize(conn, offer)
    check("…for that file only: the next one is asked about again", asked == ["files", "files"])

    async def no(_device, feature):
        asked.append(feature)
        return False

    names = []

    async def look(_device, _feature):
        names.append(transport.ASK_DETAIL.get())
        return True

    server.ask_callback = look
    await server._authorize(Conn(device), env("file.offer", transfer_id="t9", filename="a\nAllow\u202eb.txt"))
    check("the prompt gets the file's name without line breaks or direction marks", names == ["aAllowb.txt"])

    asked.clear()
    server.ask_callback = no
    await server._authorize(Conn(device), offer)
    await server._authorize(Conn(device), offer)
    check("after a No, reconnecting does not raise the prompt again", asked == ["files"])
    server.forget_answers(FP, "files")
    server.ask_callback = yes

    print("answers don't outlive what they were given for")
    asked.clear()
    conn = Conn(device)
    server._connections[FP] = conn  # noqa: SLF001
    await server._authorize(conn, offer)
    server.forget_answers(FP, "files")   # what a change of the setting does (pc_control)
    await server._authorize(conn, offer)
    check("changing the setting ends the quiet time too", asked == ["files", "files"])
    server._connections.clear()  # noqa: SLF001

    conn = Conn(device)

    async def yes_but_gone(_device, _feature):
        conn.closed = True   # replaced or lost while the question was open
        return True

    server.ask_callback = yes_but_gone
    check("a yes for a connection that has ended runs nothing", not await server._authorize(conn, offer))

    print("Get PC clipboard")
    loop = asyncio.get_running_loop()
    clip = {"value": "secret words"}
    fake = Mock()
    fake.get_connection.side_effect = lambda fp: conn
    pc = pcmod.PcControl(fake, loop, clipboard_text=lambda: clip["value"])
    pc._gate_cache = {}
    pcmod.GLib = Mock()
    pcmod.GLib.idle_add.side_effect = lambda fn, *a: fn(*a)
    pc.CLIPBOARD_MIN_GAP = 0.0
    handler = pc._gated(pc._on_clipboard_get, "pc.clipboard.read")
    rid = "a" * 32

    async def get(ident=rid):
        conn.sent.clear()
        await handler(conn, env("pc.clipboard_get", id=ident))
        await asyncio.sleep(0.05)
        return [p for t, p in conn.sent if t == "pc.clipboard"]

    got = await get()
    check("without the permission: refused, nothing sent", got == [{"id": rid, "state": "denied"}])
    pc.approval_callback = lambda d, c: asyncio.sleep(30, result=0)
    pc._approval_cooldown.clear()
    check("while the PC's owner is being asked: pending, nothing sent", await get() == [{"id": rid, "state": "pending"}])
    pc.approval_callback = None
    pc._approval_pending.clear()
    P.set_mode(pairing.PairedDevice.load(FP), "pc.clipboard.read", P.ALLOW, 600)
    check("with it: the text, for this request", await get() == [{"id": rid, "state": "ok", "text": "secret words"}])
    check("the audit record has the outcome and no contents",
          "secret" not in repr(fake.audit.call_args_list) and "result='ok'" in repr(fake.audit.call_args_list))
    for value, state in (("", "empty"), (None, "unsupported"), ("é" * 200_000, "too_large"), ("x" * 262_145, "too_large")):
        clip["value"] = value
        check(f"{state} ({len(value or '')} chars) carries no text", await get() == [{"id": rid, "state": state}])
    clip["value"] = "x" * 262_144
    check("256 KiB exactly is sent", (await get())[0]["state"] == "ok")
    for bad in (None, 7, "short", "a" * 65, "é" * 20):
        check(f"a bad request id ({bad!r:.12}) gets nothing", await get(bad) == [])
    pc.CLIPBOARD_MIN_GAP = 60.0
    clip["value"] = "t"
    await get()
    check("asked again at once: busy", await get() == [{"id": rid, "state": "busy"}])
    pc.CLIPBOARD_MIN_GAP, pc._clipboard_next = 0.0, {}

    def revoke_while_reading():
        P.set_mode(pairing.PairedDevice.load(FP), "pc.clipboard.read", P.DENY)
        pc._gate_cache.clear()

    def reading():
        threading.Event().wait(0)
        return "late secret"

    pc._clipboard_text = reading
    pcmod.GLib.idle_add.side_effect = lambda fn, *a: (fn(*a), revoke_while_reading())
    check("revoked after the text was read: not sent", await get() == [{"id": rid, "state": "denied"}])
    pcmod.GLib.idle_add.side_effect = lambda fn, *a: fn(*a)
    P.set_mode(pairing.PairedDevice.load(FP), "pc.clipboard.read", P.ALLOW, 600)
    pc._gate_cache.clear()
    pc._clipboard_text = lambda: "gone"
    fake.get_connection.side_effect = lambda fp: None
    check("the phone disconnected meanwhile: no text", all("text" not in p for p in await get()))
    for task in asyncio.all_tasks() - {asyncio.current_task()}:
        task.cancel()


asyncio.run(main_async())
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
