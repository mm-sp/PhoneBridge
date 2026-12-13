#!/usr/bin/env python3
"""The phone app's "control this PC" requests, answered by the real PcControl over the
real TLS control channel: PC info, ports/network, apps, shared-folder listing and a file
download. (Mouse/keyboard/screen need the desktop's RemoteDesktop portal and a human
clicking "Allow", so they're not covered here.)
Run directly: `python3 tests/test_pc_control.py`
"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import os
import ssl
import time
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _grants import put

from phonebridge import crypto, pairing, pc_info, shared_layout, tls_identity, transport  # noqa: E402
from phonebridge.pc_control import PcControl  # noqa: E402
from phonebridge.security.capabilities import PC_CAPS  # noqa: E402
from phonebridge.protocol import Envelope  # noqa: E402

PASS = 0
FAIL = 0
PORT = 28195


def check(label: str, cond: bool) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {label}")
    else:
        FAIL += 1
        print(f" FAIL {label}")


async def main_async() -> int:
    tmp = Path(tempfile.mkdtemp())
    pairing.DEVICES_DIR = tmp / "devices"
    tls_identity.CONFIG_DIR, tls_identity.CERT_PATH, tls_identity.KEY_PATH = tmp, tmp / "c.pem", tmp / "k.pem"
    transport.DISCOVERY_PORT = 28196
    home = tmp / "home"
    (home / "Documents").mkdir(parents=True)
    (home / "Documents" / "notes.txt").write_text("hello from the PC")
    pc_info.HOME = home
    os.environ["HOME"] = str(home)   # the shared folder is found under it: never the real one
    shared = shared_layout.ensure_layout().outgoing
    (shared / "Documents").mkdir()
    (shared / "Documents" / "notes.txt").write_text("hello from the PC")
    (home / "private.txt").write_text("not shared")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _phone import new_identity, phone_connect
    ident = new_identity()
    phone = pairing.PairedDevice("cafe", "Test Phone", os.urandom(32), pc_grants=dict.fromkeys(PC_CAPS, time.time() + 3600), identity_pub=ident.public_b64)
    phone.save()

    server = transport.ControlChannelServer(port=PORT)
    await server.start()
    # Run the expiry sweeps explicitly below without scheduling background sweeps.
    pc_loop = Mock(wraps=asyncio.get_running_loop())
    pc_loop.call_later.return_value = None
    pc = PcControl(server, pc_loop, clipboard_text=lambda: "")
    serve = asyncio.ensure_future(server.serve_forever())

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    reader, writer = await asyncio.open_connection("127.0.0.1", PORT, ssl=ctx)
    session = await phone_connect(reader, writer, "cafe", phone.session_key, ident, server.cert_fingerprint)
    cipher = session.cipher
    seq = [0]

    async def ask(type_: str, payload: dict | None = None) -> Envelope:
        seq[0] += 1
        writer.write(crypto.pack_frame(cipher.encrypt(Envelope("control", type_, seq[0], payload or {}).to_json())))
        await writer.drain()
        return await recv()

    async def recv_raw() -> bytes:
        n = crypto.unpack_frame_len(await reader.readexactly(4))
        return cipher.decrypt(await reader.readexactly(n))

    async def recv() -> Envelope:
        while True:
            env = Envelope.from_json(await asyncio.wait_for(recv_raw(), 20))
            if env.type not in ("pc.permissions", "file.cancel"):   # revocation notices: test_pc_capabilities, test_revoke_transfers
                return env

    print("0. PC control is refused while it is switched off for the phone")
    def grant_all(until):
        phone.pc_grants = {} if until is None else dict.fromkeys(PC_CAPS, until)
        put(phone)

    grant_all(None)
    denied = await ask("pc.info_request")
    check("denied with a pc.status message when nothing is granted",
          denied.type == "pc.status" and denied.payload.get("denied") is True)
    record = pairing.DEVICES_DIR / "cafe.json"
    old = record.read_text()
    record.write_text(old.replace('"allow_pc_control": false', '"allow_pc_control": true')
                      .replace('"pc_control_until": null', '"pc_control_until": 4000000000.0'))
    denied = await ask("pc.info_request")
    check("the single switch of older versions grants nothing", denied.payload.get("denied") is True)
    grant_all(time.time() - 1)
    denied = await ask("pc.info_request")
    check("an expired grant is refused on the very next message",
          denied.type == "pc.status" and denied.payload.get("denied") is True)
    check("pc_control_active() is False after the deadline", not phone.pc_control_active())

    # A change that leaves the file's size and modification time as they were (two writes within one timestamp tick)
    grant_all(4000000000.0)
    before = record.stat()
    allowed_before = pc._allowed("cafe", "pc.files")
    record.write_bytes(record.read_bytes().replace(b"4000000000.0", b"1000000000.0"))
    os.utime(record, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = record.stat()
    check("a change is seen even when the file's size and time are unchanged",
          allowed_before and (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)
          and not pc._allowed("cafe", "pc.files"))
    grant_all(time.time() + 3600)

    print("1. device info")
    info = await ask("pc.info_request")
    check("pc.info has hostname, OS, RAM, disk", info.type == "pc.info" and
          all(info.payload.get(k) for k in ("hostname", "os", "ram_total", "disk_total")))

    print("2. ports + network")
    ports = await ask("pc.ports_request")
    check("pc.ports lists ports and interfaces", ports.type == "pc.ports" and "ports" in ports.payload
          and isinstance(ports.payload.get("interfaces"), list))
    check("PhoneBridge's own port 28195 is listed", any(p["port"] == PORT for p in ports.payload["ports"]))

    print("2b. basic and detailed are separate")
    from phonebridge import pc_info as info_module

    def only(*caps):
        phone.pc_grants = dict.fromkeys(caps, time.time() + 600)
        put(phone)

    only("pc.info.basic")
    basic = await ask("pc.info_request")
    check("pc.info.basic sends only the basic keys", set(basic.payload) == set(info_module.BASIC_INFO_KEYS))
    check("…and no ports or addresses", (await ask("pc.ports_request")).type == "pc.status")
    only("pc.docker")
    split = (await ask("pc.servers_request")).payload
    check("test_servers_split_by_capability: containers only with pc.docker",
          split["services"] == [] and split["programs"] == [] and split["docker"].get("error") != "Containers are not allowed for this phone")
    real_servers = info_module.servers
    info_module.servers = lambda: {"docker": {"available": True, "containers": [{"id": "x"}]},
                                   "services": [{"name": "s"}], "programs": [{"process": "p"}]}
    only("pc.info.detailed")
    split = (await ask("pc.servers_request")).payload
    check("test_servers_split_by_capability: services and programs only with pc.info.detailed",
          split["docker"]["containers"] == [] and split["services"] and split["programs"])
    info_module.servers = real_servers
    grant_all(time.time() + 3600)

    print("2c. bounded typing, nothing held after a disconnect")
    from phonebridge import pc_control as control_module

    typed: list = []
    fake = type("R", (), {"ready": True, "type_text": lambda self, t: typed.append(len(t)),
                          "button": lambda self, code, down: typed.append((code, down)),
                          "tap_key": lambda self, sym, mods: typed.append(("mods", len(mods)))})()
    control_module.PcControl._apply_input(fake, "text", {"text": "x" * 100000})
    control_module.PcControl._apply_input(fake, "key", {"key": "a", "mods": ["ctrl"] * 100000})
    control_module.PcControl._apply_input(fake, "key", {"key": "a", "mods": 7})
    check("one message types a bounded amount", typed[0] == control_module.MAX_TYPED_CHARS and typed[1][1] <= 8)
    released: list = []
    real_idle = control_module.GLib.idle_add
    control_module.GLib.idle_add = lambda fn, *a: released.append(fn.__name__)
    try:
        pc._on_connection_change(type("C", (), {"fingerprint": "cafe"})(), False)
    finally:
        control_module.GLib.idle_add = real_idle
    check("a connection ending releases held mouse buttons", "_release_buttons" in released)

    print("2d. bounded sends")
    pc._sending["cafe"] = control_module.MAX_SENDS_PER_PHONE
    busy = await ask("pcfiles.get", {"path": "x"})
    check("a phone can't hold more than a few files open", busy.type == "pc.status" and "Too many" in busy.payload["message"])
    pc._sending.clear()

    print("3. apps")
    apps = await ask("pc.apps_request")
    check("pc.apps returns a list", apps.type == "pc.apps" and isinstance(apps.payload.get("apps"), list))

    print("3b. launching an app that can't be launched is answered")
    from phonebridge import pc_control as launcher

    app_dir = tmp / "applications"
    app_dir.mkdir()
    (app_dir / "gone.desktop").write_text("[Desktop Entry]\nType=Application\nName=Gone\nExec=/nonexistent/gone\n"
                                          "TryExec=/nonexistent/gone\n")
    real_dirs, real_idle_add = pc_info._APP_DIRS, launcher.GLib.idle_add

    def now(fn, *args):
        try:
            fn(*args)
        except Exception as exc:  # noqa: BLE001 - what GLib would only print
            print(f"     the launch raised {exc!r}")

    pc_info._APP_DIRS, launcher.GLib.idle_add = [app_dir], now
    try:
        for app_id in ("gone.desktop", "never-installed.desktop", ""):
            try:
                answer = await ask("pc.app_launch", {"id": app_id})
            except asyncio.TimeoutError:
                answer = None
            check(f"launching {app_id!r} says it couldn't", answer is not None and answer.type == "pc.status"
                  and answer.payload.get("message", "").startswith("Couldn't open"))
    finally:
        pc_info._APP_DIRS, launcher.GLib.idle_add = real_dirs, real_idle_add

    print("4. shared-folder files")
    root = await ask("pcfiles.list", {"path": "/"})
    check("root lists Documents", [e["name"] for e in root.payload["entries"]] == ["Documents"])
    docs = await ask("pcfiles.list", {"path": "/Documents"})
    check("Documents lists notes.txt", docs.payload["entries"][0]["name"] == "notes.txt")
    outside = await ask("pcfiles.list", {"path": "/../../etc"})
    check("paths outside the shared folder are refused", bool(outside.payload.get("error")))

    print("5. download a file to the phone")
    offer = await ask("pcfiles.get", {"path": "/Documents/notes.txt"})
    check("file.offer for notes.txt", offer.type == "file.offer" and offer.payload["filename"] == "notes.txt")
    check("offer announces a separate data connection with a resume key",
          offer.payload.get("data_conn") is True and bool(offer.payload.get("resume_key")))

    print("7. the expiry sweep clears an expired grant, records it and ends a live screen view")
    import types
    from phonebridge import pc_control as pcmod

    events = []
    stops = []
    real_audit, real_idle = server.audit, pcmod.GLib.idle_add
    server.audit = lambda event, device=None, **meta: events.append((event, device, meta))
    pcmod.GLib.idle_add = lambda fn, *a: stops.append(fn)
    other = pairing.PairedDevice("beef", "Other Phone", os.urandom(32),
                                 pc_grants={"pc.screen": time.time() + 3600}, identity_pub=ident.public_b64)
    put(other)
    phone.pc_grants = {"pc.screen": time.time() - 1}
    put(phone)
    told: list = []

    def viewer(fp: str):
        async def send(_channel, type_, payload):
            told.append((fp, type_, payload))

        return types.SimpleNamespace(fingerprint=fp, send=send)

    pc._stream_conn = viewer("beef")      # a view of the phone whose grant is still valid
    pc._sweep_expired()
    other_untouched = not stops
    pc._stream_conn = viewer("cafe")      # a view of the phone whose grant just expired
    pc._sweep_expired()
    await asyncio.sleep(0.1)
    check("…and tells that phone why its view ended (and no other phone anything)",
          told == [("cafe", "pc.status", {"denied": True, "message": PcControl.CONTROL_ENDED})])
    stored = pairing.PairedDevice.load("cafe")
    expired_events = [e for e in events if e[0] == "permission.changed" and e[2].get("action") == "pc_control.expired"]
    parts = {"grant cleared": stored.pc_grants == {},
             "one expired record": len(expired_events) == 1 and expired_events[0][1] == "cafe",
             "gate cache no longer allows the phone": not pc._allowed("cafe", "pc.screen"),
             "screen view of the expired phone stopped once": stops == [pc._stop_screen],
             "running that stop clears the view": [fn() for fn in stops] == [False] and pc._stream_conn is None,
             "other phone's view not stopped": other_untouched}
    check("sweep clears the expired grant, records pc_control.expired once and stops only that phone's screen view", all(parts.values()))
    for k, v in parts.items():
        if not v:
            print("       failed part:", k)
    pc._stream_conn = None
    server.audit, pcmod.GLib.idle_add = real_audit, real_idle
    (pairing.DEVICES_DIR / "beef.json").unlink()

    print("8. a phone cannot enable PC control by itself: only the answer on the PC does")
    from phonebridge.security import permissions as P

    async def next_status(timeout=10):
        while True:
            env = await asyncio.wait_for(recv(), timeout)
            if env.type == "pc.status":
                return env

    async def drain():
        try:
            while True:
                await asyncio.wait_for(recv(), 0.5)
        except asyncio.TimeoutError:
            pass

    await drain()
    phone.pc_grants = {}
    put(phone)
    pc._gate_cache.clear()
    pc._approval_cooldown.clear()
    check("no approval callback: request stays refused, nothing is enabled",
          (await ask("pc.info_request")).payload.get("denied") is True and not pairing.PairedDevice.load("cafe").pc_control_active())

    prompts = []

    async def grant(minutes):
        async def cb(device, cap):
            prompts.append(device.name)
            return minutes
        return cb

    pc.approval_callback = await grant(15)
    first = await ask("pc.info_request")
    check("while a prompt is open the phone is told to wait", first.payload.get("denied") is True and "approval" in first.payload["message"].lower())
    done = await next_status()
    check("approval on the PC enables control", done.payload.get("ok") is True and prompts == ["Test Phone"])
    check("…and the phone is told it is an approval, so it can load what it was refused",
          done.payload.get("approved") is True and "denied" not in done.payload)
    left = pairing.PairedDevice.load("cafe").pc_grants["pc.info.basic"] - time.time()
    check("granted for the chosen 15 minutes", 14 * 60 < left <= 15 * 60 + 5)
    check("requests now work", (await ask("pc.info_request")).type == "pc.info")

    P.set_mode(pairing.PairedDevice.load("cafe"), "remote_control", P.DENY)
    check("revoking is immediate (very next message refused)", (await ask("pc.info_request")).payload.get("denied") is True)
    await drain()
    check("a revoked phone cannot raise a new prompt straight away", prompts == ["Test Phone"] and not pairing.PairedDevice.load("cafe").pc_control_active())

    pc._approval_cooldown.clear()
    pc.approval_callback = await grant(9999)
    await ask("pc.info_request")
    await next_status()
    left = pairing.PairedDevice.load("cafe").pc_grants["pc.info.basic"] - time.time()
    check("an absurd request is clamped to that capability's longest grant (60 minutes)",
          59 * 60 < left <= 60 * 60 + 5)
    P.set_mode(pairing.PairedDevice.load("cafe"), "remote_control", P.DENY)
    await drain()
    pc._approval_cooldown.clear()
    pc.approval_callback = await grant(10 ** 9)
    await ask("pc.info_request")
    await next_status()
    left = pairing.PairedDevice.load("cafe").pc_grants["pc.info.basic"] - time.time()
    check("…and a huge number never turns into forever", left <= 60 * 60 + 5)
    P.set_mode(pairing.PairedDevice.load("cafe"), "remote_control", P.DENY)
    await drain()

    pc._approval_cooldown.clear()
    pc.approval_callback = await grant(pairing.PC_CONTROL_FOREVER)
    await ask("pc.info_request")
    approved = await next_status()
    stored = pairing.PairedDevice.load("cafe")
    check("\"forever\" is never granted for system details, whatever the dialog answers",
          approved.payload.get("denied") is True and not pairing.PairedDevice.load("cafe").pc_control_active())
    await drain()

    prompts.clear()
    pc._approval_cooldown.clear()
    pc.approval_callback = await grant(0)
    await ask("pc.info_request")
    refused = await next_status()
    check("refusal is reported and nothing is enabled", refused.payload.get("denied") is True and not pairing.PairedDevice.load("cafe").pc_control_active())
    await ask("pc.info_request")
    await drain()
    check("after a refusal the phone cannot spam prompts (cooldown)", prompts == ["Test Phone"])

    print("9. revoking records the event, starts the cooldown and ends a live screen view")
    # The periodic expiry sweep also stops views and caches what it reads: landing in the waits below it would add a
    # second stop. Hold it back (section 7 tests it): the calls already scheduled run out and reschedule this stand-in.
    pc._sweep_expired = lambda: None
    await asyncio.sleep(5.2)
    pc._approval_cooldown.clear()
    P.set_mode(pairing.PairedDevice.load("cafe"), "remote_control", P.ALLOW)
    pc._gate_cache.clear()
    await drain()
    events, stops = [], []
    server.audit = lambda event, device=None, **meta: events.append((event, device, meta))
    pcmod.GLib.idle_add = lambda fn, *a: stops.append(fn)
    told.clear()
    pc._stream_conn = viewer("beef")      # another phone's view must survive this revoke
    P.set_mode(pairing.PairedDevice.load("cafe"), "remote_control", P.ALLOW)
    P.set_mode(pairing.PairedDevice.load("cafe"), "remote_control", P.DENY)
    await asyncio.sleep(0.3)
    other_untouched = not stops and not told
    P.set_mode(pairing.PairedDevice.load("cafe"), "remote_control", P.ALLOW)
    pc._stream_conn = server.get_connection("cafe")   # the real phone, viewing
    check("a gate answer is cached before the revoke, so there is something to drop",
          pc._allowed("cafe", "pc.info.basic") and "cafe" in pc._gate_cache)
    events.clear()
    pc._approval_cooldown.clear()
    P.set_mode(pairing.PairedDevice.load("cafe"), "remote_control", P.DENY)
    ended = await next_status()
    check("revoking tells the viewing phone, which would otherwise keep showing the last picture",
          ended.payload == {"denied": True, "message": PcControl.CONTROL_ENDED})
    await asyncio.sleep(0.3)
    revoked = [e for e in events if e[0] == "permission.changed" and e[2].get("action") == "pc_control.revoked"]
    parts = {"one revoked record": len(revoked) == 1 and revoked[0][1] == "cafe",
             "cooldown set": pc._approval_cooldown.get(("cafe", "pc.screen"), 0) > time.monotonic() + 100,
             "no cached grant left": pc._gate_cache.get("cafe", (b"", {}))[1] == {},
             "screen view stopped once": stops == [pc._stop_screen],
             "running that stop clears the view": [fn() for fn in stops] == [False] and pc._stream_conn is None,
             "other phone's view not stopped": other_untouched}
    check("revoke records pc_control.revoked once, starts the cooldown and stops only that phone's screen view", all(parts.values()))
    for k, v in parts.items():
        if not v:
            print("       failed part:", k)
    pc._stream_conn = None
    server.audit, pcmod.GLib.idle_add = real_audit, real_idle

    print("10. a phone may always stop its screen view; that asks for nothing")
    await drain()
    prompts.clear()
    pc._approval_cooldown.clear()             # as after a grant that ran out: nothing holds a new prompt back
    pc.approval_callback = await grant(0)
    real_cancel = pc._cancel_screen
    cancelled: list = []
    pc._cancel_screen = lambda: cancelled.append(True) and False
    pcmod.GLib.idle_add = lambda fn, *a: fn(*a)   # no GTK main loop here: run what it would run
    seq[0] += 1
    writer.write(crypto.pack_frame(cipher.encrypt(Envelope("control", "pc.screen_stop", seq[0], {}).to_json())))
    await writer.drain()
    answers = []
    try:
        while True:
            answers.append(await asyncio.wait_for(recv(), 0.7))
    except asyncio.TimeoutError:
        pass
    check("\"Stop\" without PC control stops the view and raises no prompt on the PC",
          cancelled == [True] and prompts == [] and not [a for a in answers if a.type == "pc.status"])
    pc._cancel_screen = real_cancel

    print("11. a request that finds the grant gone is answered once")
    pc.approval_callback = None
    pcmod.GLib.idle_add = lambda fn, *a: None
    pc._stream_conn = server.get_connection("cafe")
    first = await ask("pc.screen_start")
    try:
        second = await asyncio.wait_for(recv(), 0.7)
    except asyncio.TimeoutError:
        second = None
    check("only the refusal reaches the phone", first.type == "pc.status" and first.payload.get("denied") is True
          and first.payload["message"] != PcControl.CONTROL_ENDED and second is None)
    pc._stream_conn = None
    pcmod.GLib.idle_add = real_idle

    writer.close()
    serve.cancel()
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main_async()))
