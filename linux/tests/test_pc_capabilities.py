#!/usr/bin/env python3
"""Each thing a phone may do on this PC is its own grant: every request type needs exactly its capability, revoking one
leaves the others, and queued input, late answers and screen frames stop with it.
Run directly: `python3 tests/test_pc_capabilities.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import json
import os
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _grants import put

from phonebridge import pairing, pc_control as pcmod  # noqa: E402
from phonebridge.protocol import Envelope  # noqa: E402
from phonebridge.security import permissions as P  # noqa: E402
from phonebridge.security.capabilities import PC_CAPS  # noqa: E402

PASS = FAIL = 0
FP = "cafe"


def check(label: str, cond) -> None:
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


NEEDS = [("pc.info_request", {}, "pc.info.basic"), ("pc.ports_request", {}, "pc.info.detailed"),
         ("pc.server_action", {}, "pc.docker"), ("pc.apps_request", {}, "pc.apps"), ("pc.app_launch", {}, "pc.apps"),
         ("pcfiles.list", {}, "pc.files"), ("pcfiles.get", {}, "pc.files"), ("pc.clipboard_get", {}, "pc.clipboard.read"),
         ("pc.screen_start", {}, "pc.screen")]
NEEDS += [("pc.input", {"kind": k}, "pc.mouse") for k in ("move", "click", "button", "scroll", "tap_abs", "abs")]
NEEDS += [("pc.input", {"kind": k}, "pc.keyboard") for k in ("text", "key")]


class Conn:
    fingerprint = FP

    def __init__(self):
        self.sent: list = []
        self.write_lock = asyncio.Lock()

    async def send(self, _channel, type_, payload, re=None):
        self.sent.append((type_, payload))

    async def send_unlocked(self, channel, type_, payload):
        await self.send(channel, type_, payload)

    async def send_raw(self, data):
        self.sent.append(("raw", data))


class Server:
    def __init__(self):
        self.handlers, self.conn, self.audits = {}, None, []

    def on(self, type_, handler):
        self.handlers[type_] = handler

    def on_connection_change(self, _cb):
        pass

    def get_connection(self, _fp):
        return self.conn

    def audit(self, event, device=None, **meta):
        self.audits.append((event, device, meta))


async def main() -> int:
    pairing.DEVICES_DIR = Path(tempfile.mkdtemp()) / "devices"
    reached: list = []
    # Every real handler is replaced before registration: this test is about who gets through to them.
    for name in [n for n in vars(pcmod.PcControl) if n.startswith("_on_") and n not in
                 ("_on_permissions_drop", "_on_permission_change", "_on_connection_change", "_on_frame",
                  "_on_screen_stop", "_on_remote_closed", "_on_stream_failed")]:
        async def handler(self, _conn, env, name=name):
            reached.append(name)
        setattr(pcmod.PcControl, name, handler)
    idle: list = []
    pcmod.GLib.idle_add = lambda fn, *a: idle.append((fn, a))

    def run_idle():
        while idle:
            fn, a = idle.pop(0)
            fn(*a)

    server = Server()
    loop = asyncio.get_running_loop()
    fake_loop = types.SimpleNamespace(call_soon_threadsafe=lambda fn, *a: fn(*a), call_later=lambda *a: None)
    pc = pcmod.PcControl(server, fake_loop, clipboard_text=lambda: "")

    def only(*caps):
        put(pairing.PairedDevice(FP, "Phone", os.urandom(32), pc_grants=dict.fromkeys(caps, time.time() + 600)))

    async def request(type_, payload):
        conn = server.conn = Conn()
        reached.clear()
        pc._refusal_said = {}
        await server.handlers[type_](conn, types.SimpleNamespace(type=type_, payload=payload))
        return conn, bool(reached)

    print("every message needs its own capability and no other")
    only()
    check("a newly paired phone has nothing", pairing.PairedDevice.load(FP).pc_grants == {})
    wrong = []
    for type_, payload, needed in NEEDS:
        only(needed)
        if not (await request(type_, payload))[1]:
            wrong.append((type_, payload, "refused with its capability"))
        only(*(c for c in PC_CAPS if c != needed))
        conn, through = await request(type_, payload)
        answer = {"pc.mouse": "pc.remote_status", "pc.keyboard": "pc.remote_status", "pc.clipboard.read": "pc.clipboard"}
        refused = conn.sent and conn.sent[0][0] == answer.get(needed, "pc.status")
        if through or not refused:
            wrong.append((type_, payload, "not refused with every other capability"))
    check(f"all {len(NEEDS)} requests: allowed by exactly that grant, refused with all the others", not wrong)
    if wrong:
        print("      ", wrong)
    check("every registered pc message is covered here or only gives access up",
          set(server.handlers) - {t for t, _p, _c in NEEDS} - {"pc.servers_request"} ==
          {"pc.screen_stop", "pc.permissions_drop", "pc.term_open", "pc.term_input", "pc.term_resize", "pc.term_close"})
    through = []
    for caps in (("pc.docker",), ("pc.info.detailed",), tuple(c for c in PC_CAPS if c not in ("pc.docker", "pc.info.detailed"))):
        only(*caps)
        through.append(bool((await request("pc.servers_request", {}))[1]))
    check("pc.servers_request needs pc.docker or pc.info.detailed", through == [True, True, False])
    only(*PC_CAPS)
    check("an input kind this PC doesn't know is refused even with everything granted",
          not (await request("pc.input", {"kind": "shell"}))[1] and not (await request("pc.input", {}))[1])
    only("pc.screen")
    conn, _ = await request("pc.input", {"kind": "click"})
    check("a refused click is not reported as 'denied', which would end the allowed screen view",
          conn.sent[0][1].get("state") == "no_input" and "denied" not in conn.sent[0][1])

    print("the prompt grants only what was asked for")
    prompts: list = []

    async def approve(_device, cap):
        prompts.append(cap)
        return 15

    pc.approval_callback = approve
    only()
    await request("pc.screen_start", {})
    await asyncio.sleep(0.05)
    check("approving a screen request grants the screen and nothing else",
          prompts == ["pc.screen"] and list(pairing.PairedDevice.load(FP).pc_grants) == ["pc.screen"])
    pc.approval_callback = None

    print("revoking one leaves the others")
    only("pc.screen", "pc.mouse", "pc.keyboard", "pc.files")
    P.set_mode(pairing.PairedDevice.load(FP), "pc.mouse", P.DENY)
    check("the mouse is off at once", not (await request("pc.input", {"kind": "click"}))[1])
    check("…keyboard, screen and files go on", (await request("pc.input", {"kind": "text"}))[1]
          and (await request("pc.screen_start", {}))[1] and (await request("pcfiles.list", {}))[1])
    check("…and the keyboard grant doesn't cover the mouse", not (await request("pc.input", {"kind": "move"}))[1])

    print("queued work stops with its capability")
    typed: list = []
    remote = types.SimpleNamespace(ready=True, move=lambda *a: typed.append("move"), type_text=typed.append,
                                   button=lambda code, down: typed.append((code, down)))
    only("pc.mouse", "pc.keyboard")
    pc._remote = remote
    pc._apply_allowed_input(FP, remote, "button", {"kind": "button", "down": True})
    typed.clear()
    idle.clear()
    P.set_mode(pairing.PairedDevice.load(FP), "pc.mouse", P.DENY)
    run_idle()
    check("a button the phone was holding is released when the mouse is revoked", typed == [(pcmod.BTN_LEFT, False)])
    typed.clear()
    pc._apply_allowed_input(FP, remote, "move", {"kind": "move"})
    pc._apply_allowed_input(FP, remote, "text", {"kind": "text", "text": "kept"})
    check("input already queued for the GTK thread is dropped for the revoked one only", typed == ["kept"])

    only("pc.screen")
    conn = server.conn = Conn()
    pc._stream_conn, pc._loop, pc._frame_in_flight = conn, loop, False
    pc._on_frame(b"one")
    await asyncio.sleep(0.05)
    check("a frame goes out while viewing is allowed", ("raw", b"one") in conn.sent)
    only("pc.mouse")   # revoked, the stream not yet torn down
    conn.sent.clear()
    pc._on_frame(b"late")
    await asyncio.sleep(0.05)
    check("no frame is sent after the screen grant is gone", conn.sent == [])
    only("pc.files")
    conn.sent.clear()
    asked = Envelope("control", "pc.files_list", 1, {}, req="r" * 22)
    await pc._reply(conn, asked, "pc.files", "pc.files", {})
    only()
    await pc._reply(conn, asked, "pc.files", "pc.files", {})
    check("an answer put together before a revocation is not sent after it", len(conn.sent) == 1)
    pc._loop, pc._stream_conn = fake_loop, None

    print("what the phone is told, and giving up")
    only("pc.files", "pc.docker")
    listed = pc._permissions_payload(FP)["permissions"]
    check("it lists every capability with a description and which are on",
          [p["id"] for p in listed] == list(PC_CAPS) and all(p["description"] for p in listed)
          and {p["id"] for p in listed if p["granted"]} == {"pc.files", "pc.docker"})
    conn = Conn()
    for hostile in ({}, {"ids": "pc.files"}, {"ids": ["nope", 7, None]}):
        await server.handlers["pc.permissions_drop"](conn, types.SimpleNamespace(payload=hostile))
    check("a malformed drop changes nothing", set(pairing.PairedDevice.load(FP).pc_grants) == {"pc.files", "pc.docker"})
    await server.handlers["pc.permissions_drop"](conn, types.SimpleNamespace(payload={"ids": ["pc.docker", "pc.keyboard"]}))
    check("dropping removes what was named and can never add", set(pairing.PairedDevice.load(FP).pc_grants) == {"pc.files"})

    print("the two clipboard directions")
    only()
    device = pairing.PairedDevice.load(FP)
    device.permissions = {"clipboard": "deny"}
    device.save()
    check("\"clipboard\" switched off by an older version keeps both directions off",
          P.mode_of(pairing.PairedDevice.load(FP), "clipboard_out") == P.DENY)
    only()
    P.set_mode(pairing.PairedDevice.load(FP), "clipboard", P.DENY)
    check("switching off what the phone may set leaves the other direction",
          P.mode_of(pairing.PairedDevice.load(FP), "clipboard_out") == P.ALLOW
          and P.mode_of(pairing.PairedDevice.load(FP), "clipboard") == P.DENY)

    print("older records and older versions")
    only("pc.screen")
    record = pairing.DEVICES_DIR / f"{FP}.json"
    stored = json.loads(record.read_text())
    check("the record keeps the old switch off, so a downgrade grants nothing",
          stored["allow_pc_control"] is False and stored["pc_control_until"] is None)
    pairing.end_session_grants(FP)   # as after a restart
    stored.update(allow_pc_control=True, pc_control_until=pairing.PC_CONTROL_NO_DEADLINE,
                  pc_grants={"pc.everything": 9e9, "pc.screen": "9999999999", "pc.mouse": True})
    record.write_text(json.dumps(stored))
    check("an old 'on' switch, unknown names and mistyped deadlines grant nothing",
          pairing.PairedDevice.load(FP).pc_grants == {})
    stored["pc_grants"] = "all"
    record.write_text(json.dumps(stored))
    loaded = pairing.PairedDevice.load(FP)
    check("a grants field of the wrong type doesn't lose the pairing or grant anything",
          loaded is not None and loaded.pc_grants == {})

    for feature in ("clipboard_out", "remote"):   # no prompt exists for these: on or off
        stored = pairing.PairedDevice("ab", "x", b"k" * 32, permissions={feature: "ask"})
        check(f"a stored Ask for {feature} refuses", P.mode_of(stored, feature) == P.DENY)
        try:
            P.set_mode(stored, feature, P.ASK)
            refused = False
        except ValueError:
            refused = True
        check(f"…and Ask can't be set for {feature}", refused)

    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
