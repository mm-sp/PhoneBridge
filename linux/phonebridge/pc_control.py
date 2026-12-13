"""Answers the phone app's "control this PC" tabs (protocol/PROTOCOL.md section 4c):
PC info, open ports/network, apps, shared-folder files, clipboard, and remote mouse /
keyboard / screen view through the RemoteDesktop portal (pc_remote.py).
"""
from __future__ import annotations

import asyncio
import logging
import shutil
import time
from pathlib import Path

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

from .netutil import spawn
from . import file_transfer, pc_info, shared_files, shared_layout
from .pc_remote import BTN_LEFT, BTN_MIDDLE, BTN_RIGHT, KEYSYMS, RemoteDesktop, ScreenStreamer
from . import pairing, peer_policy
from .security.capabilities import PC_CAPS, PERSISTABLE
from .security import ledger as sec_ledger, permissions
from .pairing import PairedDevice
from .transport import ControlChannelServer, DeviceConnection

log = logging.getLogger("phonebridge.pc_control")

_BUTTONS = {"left": BTN_LEFT, "right": BTN_RIGHT, "middle": BTN_MIDDLE}


_MOUSE_INPUT = ("move", "click", "button", "scroll", "tap_abs", "abs")


def _input_cap(payload: dict) -> str | None:
    """The capability one pc.input needs; None (never granted) for a kind this PC doesn't know."""
    kind = payload.get("kind")
    if kind in ("text", "key"):
        return "pc.keyboard"
    return "pc.mouse" if kind in _MOUSE_INPUT else None


def _re(env) -> dict:
    """How a reply names the request it answers; nothing for a message that carried no id."""
    return {"re": env.req} if getattr(env, "req", None) else {}


MAX_TYPED_CHARS = 1000   # per pc.input message
MAX_SENDS_PER_PHONE = 4

class PcControl:
    _control_ended: dict = {}   # (fingerprint, capability) -> times it was ended; replaced, never changed in place
    _held: frozenset = frozenset()   # pointer buttons a phone is holding down; replaced, never changed in place

    def __init__(self, server: ControlChannelServer, loop: asyncio.AbstractEventLoop, clipboard_text) -> None:
        """`clipboard_text()` returns the PC's current clipboard text (GTK thread)."""
        self._server = server
        self._loop = loop
        self._clipboard_text = clipboard_text
        self._remote: RemoteDesktop | None = None
        self._streamer: ScreenStreamer | None = None
        self._stream_conn: DeviceConnection | None = None
        self._frame_in_flight = False
        self._needs_reask = False
        self._screen_request = 0  # only the newest screen request may start a stream; "stop" cancels a pending one
        self._portal_refused_at = float("-inf")
        self._gate_cache: dict[str, tuple[bytes, dict]] = {}
        self._sending: dict[str, int] = {}   # fingerprint -> files being sent to it now
        # PC-side approval: an async callable (device, capability) -> minutes granted (0 = refused,
        # pairing.PC_CONTROL_FOREVER = until revoked). The GUI shows the prompt.
        # Without one (tests, headless) a phone's request simply stays refused.
        self.approval_callback = None
        self._approval_pending: dict[str, str] = {}   # fingerprint -> the capability its open prompt is about
        # (fingerprint, capability) -> time before which no new prompt is raised
        self._approval_cooldown: dict[tuple[str, str], float] = {}
        permissions.on_change.append(self._on_permission_change)

        for type_, handler, cap in (
            ("pc.info_request", self._on_info, "pc.info.basic"),
            ("pc.ports_request", self._on_ports, "pc.info.detailed"),
            # either one lets it through; each part of the answer needs its own (the last is the one asked for)
            ("pc.servers_request", self._on_servers, ("pc.docker", "pc.info.detailed")),
            ("pc.server_action", self._on_server_action, "pc.docker"),
            ("pc.apps_request", self._on_apps, "pc.apps"),
            ("pc.app_launch", self._on_app_launch, "pc.apps"),
            ("pcfiles.list", self._on_files_list, "pc.files"),
            ("pcfiles.get", self._on_files_get, "pc.files"),
            ("pc.clipboard_get", self._on_clipboard_get, "pc.clipboard.read"),
            ("pc.input", self._on_input, _input_cap),
            ("pc.screen_start", self._on_screen_start, "pc.screen"),
        ):
            server.on(type_, self._gated(handler, cap))
        # Giving access up, like stopping, needs none.
        server.on("pc.permissions_drop", self._on_permissions_drop)
        # Stopping only takes access away, so it needs none. Gated, a "Stop" sent after control had ended raised a
        # prompt on the PC asking to allow control.
        server.on("pc.screen_stop", self._on_screen_stop)
        # The terminal is unavailable. These types are deliberately NOT wrapped by `_gated`: `_gated` would raise a PC
        # approval prompt for a phone without PC control before any refusal could happen.
        for type_ in ("pc.term_open", "pc.term_input", "pc.term_resize", "pc.term_close"):
            server.on(type_, self._refuse_terminal)
        server.on_connection_change(self._on_connection_change)
        loop.call_soon_threadsafe(loop.call_later, 5.0, self._sweep_expired)

    # ------------------------------------------------------------- helpers

    def _grants(self, fingerprint: str) -> dict:
        """The phone's grants, parsed again only when the device file's contents changed (one small read per message
        instead of a read + JSON parse + key unwrap), so revoking takes effect on the very next message.
        The contents are compared, not the file's time and size: two writes within one filesystem timestamp tick can
        leave both identical."""
        try:
            stamp = (pairing.DEVICES_DIR / f"{fingerprint}.json").read_bytes()
        except OSError:
            self._gate_cache.pop(fingerprint, None)
            return {}
        stamp += repr(sorted(pairing.session_grants(fingerprint).items())).encode()   # not in the file
        hit = self._gate_cache.get(fingerprint)
        if hit and hit[0] == stamp:
            return hit[1]
        device = PairedDevice.load(fingerprint)
        grants = dict(device.pc_grants) if device else {}
        self._gate_cache[fingerprint] = (stamp, grants)
        return grants

    def _allowed(self, fingerprint: str, cap: str | None) -> bool:
        until = self._grants(fingerprint).get(cap)
        return until is not None and time.time() < until

    # ------------------------------------------------------------- approval on the PC

    APPROVAL_TIMEOUT = 60       # an unanswered prompt counts as "refused"
    APPROVAL_COOLDOWN = 120     # after a refusal/timeout the same phone cannot raise another prompt for this long

    def _maybe_request_approval(self, conn: DeviceConnection, cap: str) -> bool:
        """A phone asked for something it isn't granted: raise ONE prompt on the PC for that one capability (if a GUI is
        attached). True while the prompt for it is open. Only the answer given on the PC ever grants anything."""
        fp = conn.fingerprint
        if fp in self._approval_pending:
            return self._approval_pending[fp] == cap
        if self.approval_callback is None or time.monotonic() < self._approval_cooldown.get((fp, cap), 0.0):
            return False
        self._approval_pending[fp] = cap
        self._server.audit(sec_ledger.PERMISSION, fp, feature=cap, action="pc_control.requested")
        spawn(self._run_approval(conn, cap))
        return True

    async def _run_approval(self, conn: DeviceConnection, cap: str) -> None:
        fp = conn.fingerprint
        minutes = 0
        try:
            device = PairedDevice.load(fp)
            if device is not None:
                minutes = int(await asyncio.wait_for(self.approval_callback(device, cap), self.APPROVAL_TIMEOUT) or 0)
        except Exception:  # noqa: BLE001 - timeout, dialog failure, bad answer: all mean "refused"
            minutes = 0
        finally:
            self._approval_pending.pop(fp, None)
        forever = minutes == pairing.PC_CONTROL_FOREVER
        if forever and cap not in PERSISTABLE:
            forever, minutes = False, 0   # not on offer for this one, so not an approval
        elif not forever:
            minutes = max(0, min(minutes, pairing.PC_CONTROL_MAX_SECONDS // 60))
        device = PairedDevice.load(fp)
        name = PC_CAPS[cap][0]
        if minutes and device is not None:
            permissions.set_mode(device, cap, permissions.ALLOW,
                                 duration=pairing.PC_CONTROL_FOREVER if forever else minutes * 60)
            self._gate_cache.pop(fp, None)
            self._server.audit(sec_ledger.PERMISSION, fp, feature=cap, action="pc_control.approved",
                               minutes="forever" if forever else minutes)
            length = "until revoked" if forever else f"for {minutes} min"
            message = {"message": f"“{name}” approved on the PC {length}", "ok": True, "approved": True}
        else:
            self._approval_cooldown[(fp, cap)] = time.monotonic() + self.APPROVAL_COOLDOWN
            self._server.audit(sec_ledger.PERMISSION, fp, feature=cap, action="pc_control.refused")
            message = {"message": f"“{name}” was not approved on the PC"}
            if cap not in ("pc.mouse", "pc.keyboard"):   # "denied" would also end a screen view that is allowed
                message["denied"] = True
        try:
            await conn.send("control", "pc.status", message)
        except Exception:  # noqa: BLE001 - the phone may have gone away
            pass

    # ------------------------------------------------------------- what the phone is told it holds

    def _permissions_payload(self, fingerprint: str) -> dict:
        grants = self._grants(fingerprint)
        return {"permissions": [
            {"id": cap, "name": name, "description": text, "granted": self._allowed(fingerprint, cap),
             "until": 0 if grants.get(cap, 0) >= pairing.PC_CONTROL_NO_DEADLINE else int(grants.get(cap, 0))}
            for cap, (name, text) in PC_CAPS.items()]}

    def _send_permissions(self, fingerprint: str) -> None:
        conn = self._server.get_connection(fingerprint)
        if conn is None:
            return

        async def send() -> None:
            try:
                await conn.send("control", "pc.permissions", self._permissions_payload(fingerprint))
            except Exception:  # noqa: BLE001 - the phone may have gone away
                pass

        spawn(send())

    async def _on_permissions_drop(self, conn: DeviceConnection, env) -> None:
        """The phone gives up capabilities it holds. It can only ever take away."""
        asked = env.payload.get("ids")
        device = PairedDevice.load(conn.fingerprint)
        if device is None or not isinstance(asked, list):
            return
        for cap in [c for c in PC_CAPS if c in asked and c in device.pc_grants]:
            permissions.set_mode(device, cap, permissions.DENY)

    def _on_permission_change(self, device, feature: str, mode: str) -> None:
        """Revoking a capability (Device page, Security page, the banner's "Revoke", the phone giving it up) ends what
        it was being used for at once; so does denying "files" or "photos" for what the phone is sending."""
        fp = device.fingerprint
        if feature in ("files", "photos") and mode == permissions.DENY:
            self._loop.call_soon_threadsafe(self._cancel_transfers, fp, feature)
        if feature not in PC_CAPS and feature != permissions.ALL_PC:
            self._loop.call_soon_threadsafe(self._server.forget_answers, fp, feature)
            if mode == permissions.DENY:
                self._loop.call_soon_threadsafe(lambda: spawn(self._server.withdraw(fp, feature)))
        caps = tuple(PC_CAPS) if feature == permissions.ALL_PC else (feature,) if feature in PC_CAPS else ()
        if not caps:
            return
        self._gate_cache.pop(fp, None)
        if mode == permissions.DENY:
            for cap in caps:
                # The owner just switched it off: the phone may not immediately raise a new prompt.
                self._approval_cooldown[(fp, cap)] = time.monotonic() + self.APPROVAL_COOLDOWN
            self._server.audit(sec_ledger.PERMISSION, fp, feature=feature, action="pc_control.revoked")
            self._loop.call_soon_threadsafe(self._revoke_live_sessions, fp, True, caps)
        self._loop.call_soon_threadsafe(self._send_permissions, fp)

    CONTROL_ENDED = "PC control was switched off or timed out on the PC, so its screen is no longer shown"

    def _cancel_transfers(self, fingerprint: str, kind: str) -> None:
        stopped = file_transfer.revoke_transfers(fingerprint, kind)
        conn = self._server.get_connection(fingerprint) if stopped else None
        if conn is not None:
            for tid in stopped:
                spawn(conn.send("control", "file.cancel", {"transfer_id": tid}))

    def _revoke_live_sessions(self, fingerprint: str, tell_phone: bool = True, caps: tuple = tuple(PC_CAPS)) -> None:
        """These capabilities were revoked or ran out: end what is running under them now. A screen view says so (the
        phone would otherwise stay on a frozen picture of the PC); files it is fetching from this PC stop."""
        self._control_ended = {**self._control_ended,
                               **{(fingerprint, c): self._control_ended.get((fingerprint, c), 0) + 1 for c in caps}}
        if "pc.mouse" in caps and self._held:
            GLib.idle_add(self._release_buttons)
        if "pc.files" in caps:
            self._cancel_transfers(fingerprint, "pc_control")
        conn = self._stream_conn
        if "pc.screen" in caps and conn is not None and conn.fingerprint == fingerprint:
            if tell_phone:
                self._send_control_ended(conn)
            GLib.idle_add(self._stop_screen)

    def _send_control_ended(self, conn: DeviceConnection) -> None:
        # `pc.status` with `denied`: the phone then ends its view without sending anything back.
        self._send_from_gtk(conn, "pc.status", {"denied": True, "message": self.CONTROL_ENDED})

    def _sweep_expired(self) -> None:
        """Every few seconds: (1) every grant whose time ran out is removed, with an `expired` audit record,
        (2) screen views of phones that are no longer allowed are closed, even if the phone is silent."""
        try:
            for d in PairedDevice.list_all():
                over = tuple(c for c in d.pc_grants if not d.pc_active(c))
                if not over:
                    continue
                pairing.set_session_grants(d.fingerprint, list(over), None)
                PairedDevice.mutate(d.fingerprint, lambda x: setattr(
                    x, "pc_grants", {c: t for c, t in x.pc_grants.items() if x.pc_active(c)}))
                self._gate_cache.pop(d.fingerprint, None)
                for cap in over:
                    self._server.audit(sec_ledger.PERMISSION, d.fingerprint, feature=cap, action="pc_control.expired")
                self._revoke_live_sessions(d.fingerprint, True, over)
                self._send_permissions(d.fingerprint)
        except Exception:  # noqa: BLE001 - housekeeping must never stop the sweep
            log.exception("expiry sweep failed")
        live = [self._stream_conn.fingerprint] if self._stream_conn else []
        for fp in live:
            if not self._allowed(fp, "pc.screen"):
                self._revoke_live_sessions(fp, True, ("pc.screen",))
        self._loop.call_later(5.0, self._sweep_expired)

    INPUT_REFUSAL_EVERY = 5.0   # a drag sends many messages: answer the refusal once in this time
    _refusal_said: dict = {}    # replaced, never mutated

    def _gated(self, handler, cap):
        """Nothing of this PC is reachable without the capability for it. `cap` is its name, or a function of the
        payload for messages that need different ones."""

        async def wrapper(conn: DeviceConnection, env) -> None:
            needed = cap(env.payload) if callable(cap) else cap
            if needed is None:
                self._server.audit(sec_ledger.DENIED, conn.fingerprint, feature="pc.unknown", message=env.type, mode="deny")
                return
            if isinstance(needed, tuple):   # any of them lets it through
                needed = next((c for c in needed if self._allowed(conn.fingerprint, c)), needed[-1])
            if self._allowed(conn.fingerprint, needed):
                await handler(conn, env)
                return
            self._revoke_live_sessions(conn.fingerprint, False, (needed,))   # the refusal below tells it
            asking = self._maybe_request_approval(conn, needed)
            name = PC_CAPS[needed][0]
            message = (f"“{name}” needs approval. Waiting for the PC's owner to approve on the PC…" if asking else
                       f"“{name}” is turned off for this phone. It can only be switched on at the PC "
                       "(Device page → PC permissions, or approve the prompt a request raises).")
            if env.type == "pc.clipboard_get":   # answered to the request, so the phone can end it
                self._server.audit(sec_ledger.DENIED, conn.fingerprint, feature=needed, message=env.type, mode="deny")
                await conn.send("control", "pc.clipboard", {"id": self._clipboard_request_id(env.payload) or "",
                                                            "state": "pending" if asking else "denied"}, **_re(env))
                return
            if needed in ("pc.mouse", "pc.keyboard"):
                # Not "denied": the phone would also end a screen view that is allowed.
                key, now = (conn.fingerprint, needed), time.monotonic()
                if now >= self._refusal_said.get(key, 0.0):
                    self._refusal_said = {**self._refusal_said, key: now + self.INPUT_REFUSAL_EVERY}
                    await conn.send("control", "pc.remote_status", {"state": "no_input", "message": message})
                return
            await conn.send("control", "pc.status", {"denied": True, "message": message}, **_re(env))

        return wrapper

    async def _off_thread(self, fn, *args):
        return await self._loop.run_in_executor(None, fn, *args)

    def _send_from_gtk(self, conn: DeviceConnection, type_: str, payload: dict) -> None:
        asyncio.run_coroutine_threadsafe(conn.send("control", type_, payload), self._loop)

    def _on_connection_change(self, conn: DeviceConnection, connected: bool) -> None:
        if connected:
            self._loop.call_soon_threadsafe(self._send_permissions, conn.fingerprint)
        # A phone that reconnects before the PC noticed the old link was dead is only announced as "connected": the
        # screen capture feeding the old link must end then too.
        if not connected or (self._stream_conn is not None and self._stream_conn is not conn):
            GLib.idle_add(self._stop_screen)
        # Dropped, revoked, "disconnect all" or replaced by a new connection: nothing of the old one stays pressed.
        GLib.idle_add(self._release_buttons)

    # ------------------------------------------------------------- terminal (unavailable)

    async def _refuse_terminal(self, conn: DeviceConnection, env) -> None:
        """Every terminal request is refused, in every grant state, before any approval workflow. Reads only `env.type`
        (never the payload), writes one `access.denied` record and sends one `pc.status`."""
        self._server.audit(sec_ledger.DENIED, conn.fingerprint, feature="terminal", message=env.type, mode="unavailable")
        try:
            await conn.send("control", "pc.status", {"denied": True, "message": "The terminal is not available"})
        except Exception:  # noqa: BLE001 - the phone may have gone away
            pass

    # ------------------------------------------------------------- info / ports / apps / files

    async def _on_info(self, conn: DeviceConnection, env) -> None:
        detailed = self._allowed(conn.fingerprint, "pc.info.detailed")
        info = await self._off_thread(pc_info.pc_info if detailed else pc_info.basic_info)
        if not self._allowed(conn.fingerprint, "pc.info.detailed"):   # ended while it was put together
            info = {k: v for k, v in info.items() if k in pc_info.BASIC_INFO_KEYS}
        await self._reply(conn, env, "pc.info.basic", "pc.info", info)

    async def _on_ports(self, conn: DeviceConnection, env) -> None:
        ports, ifaces = await asyncio.gather(self._off_thread(pc_info.listening_ports),
                                             self._off_thread(pc_info.interfaces))
        await self._reply(conn, env, "pc.info.detailed", "pc.ports", {"ports": ports, "interfaces": ifaces})

    async def _on_servers(self, conn: DeviceConnection, env) -> None:
        everything = await self._off_thread(pc_info.servers)
        docker = self._allowed(conn.fingerprint, "pc.docker")
        detailed = self._allowed(conn.fingerprint, "pc.info.detailed")
        if not (docker or detailed):
            return
        answer = {"docker": everything["docker"] if docker else
                  {"available": False, "error": "Containers are not allowed for this phone", "containers": []},
                  "services": everything["services"] if detailed else [],
                  "programs": everything["programs"] if detailed else []}
        await conn.send("control", "pc.servers", answer, **_re(env))

    async def _reply(self, conn: DeviceConnection, env, cap: str, type_: str, payload: dict) -> None:
        """For answers that took a while to put together: nothing goes out if the capability ended meanwhile."""
        if self._allowed(conn.fingerprint, cap):
            await conn.send("control", type_, payload, **_re(env))

    async def _on_server_action(self, conn: DeviceConnection, env) -> None:
        p = env.payload
        if p.get("kind") != "docker":
            await conn.send("control", "pc.status", {"message": "Only Docker containers can be started/stopped from here"})
            return
        ok, message = await self._off_thread(pc_info.docker_action, str(p.get("id", "")), str(p.get("action", "")))
        await conn.send("control", "pc.status", {"message": message, "ok": ok})
        await self._on_servers(conn, env)

    async def _on_apps(self, conn: DeviceConnection, env) -> None:
        apps = await self._off_thread(pc_info.list_apps)
        await self._reply(conn, env, "pc.apps", "pc.apps", {"apps": apps})

    async def _on_app_launch(self, conn: DeviceConnection, env) -> None:
        path = pc_info.desktop_file_path(str(env.payload.get("id", "")))

        def launch() -> bool:
            if not self._allowed(conn.fingerprint, "pc.apps"):
                return False
            info = None
            try:
                # TypeError: an entry GLib won't load (its program is gone, it isn't a valid application entry)
                info = Gio.DesktopAppInfo.new_from_filename(str(path)) if path else None
                ok = bool(info and info.launch([], None))
            except (GLib.Error, TypeError) as exc:
                log.warning("launch failed: %s", exc)
                ok = False
            name = info.get_display_name() if info else env.payload.get("id")
            self._send_from_gtk(conn, "pc.status", {"message": f"Opened {name} on the PC" if ok
                                                    else f"Couldn't open {name}"})
            return False

        GLib.idle_add(launch)

    # Only ~/PhoneBridge-Shared/Outgoing is readable by a phone; shared_files resolves every path inside it.

    @staticmethod
    def _shared_root() -> shared_files.SafeRoot:
        return shared_files.SafeRoot(str(shared_layout.ensure_layout().outgoing))

    def _files_unavailable(self, conn: DeviceConnection, exc: Exception) -> str:
        if isinstance(exc, shared_files.ResolverUnavailable):
            self._server.audit(sec_ledger.DENIED, conn.fingerprint, feature="files", message="pcfiles",
                               mode="files.resolver_unavailable")
            return "File sharing is off: this PC can't open shared files safely"
        if isinstance(exc, shared_files.PathRejected):
            # The rule that refused it, never the path: file names stay out of the log.
            self._server.audit(sec_ledger.DENIED, conn.fingerprint, feature="files", message="pcfiles",
                               mode=f"files.refused.{exc.reason}")
            return str(exc)
        return (isinstance(exc, OSError) and exc.strerror) or "The folder can't be read"

    def _list_shared(self, rel: str) -> dict:
        with self._shared_root() as root:
            found, truncated = root.list_dir(rel)
        usage = shutil.disk_usage(shared_layout.layout().outgoing)
        entries = [{"name": e["name"], "is_dir": e["kind"] == "dir", "size": e.get("size", 0),
                    "mtime": e["mtime"] * 1000} for e in found]
        entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
        return {"path": "/" + rel if rel else "/", "entries": entries, "truncated": truncated,
                "free": usage.free, "total": usage.total}

    async def _on_files_list(self, conn: DeviceConnection, env) -> None:
        rel = str(env.payload.get("path", "/")).strip("/")
        try:
            listing = await self._off_thread(self._list_shared, rel)
        except (OSError, ValueError) as exc:
            listing = {"path": "/", "entries": [], "error": self._files_unavailable(conn, exc)}
        await self._reply(conn, env, "pc.files", "pc.files", listing)

    def _open_shared(self, rel: str) -> shared_files.OpenedFile:
        with self._shared_root() as root:
            return root.open_file(rel)

    async def _on_files_get(self, conn: DeviceConnection, env) -> None:
        if self._sending.get(conn.fingerprint, 0) >= MAX_SENDS_PER_PHONE:   # each holds a file open until it is taken
            await conn.send("control", "pc.status", {"message": "Too many files are already being sent"}, **_re(env))
            return
        self._sending[conn.fingerprint] = self._sending.get(conn.fingerprint, 0) + 1
        rel = str(env.payload.get("path", "")).lstrip("/")
        ended_key = (conn.fingerprint, "pc.files")
        ended_before = self._control_ended.get(ended_key, 0)
        try:
            opened = await self._off_thread(self._open_shared, rel)
        except BaseException as exc:
            self._sending[conn.fingerprint] -= 1
            if not isinstance(exc, (OSError, ValueError)):
                raise
            self._files_unavailable(conn, exc)
            await conn.send("control", "pc.status", {"message": "That file can't be sent"}, **_re(env))
            return
        path = Path(rel)   # supplies the name only; the content comes from the open descriptor
        # Lands in the phone's Download/PhoneBridge (Files.receive on the phone).
        # In the background: handlers run inline on the connection's read loop, which must
        # stay free to read the phone's file.accept / file.reject.
        async def go() -> None:
            try:
                # Control may have ended while the file was being opened. Nothing awaits between this and the transfer
                # being registered, after which ending control stops it.
                if self._control_ended.get(ended_key, 0) != ended_before:
                    raise file_transfer.TransferError(file_transfer.REVOKED_REASON)
                await file_transfer.send_file(conn, path, extra_offer_fields={"from_pc": True}, opened=opened,
                                              grant="pc_control", **_re(env))
            except Exception as exc:  # noqa: BLE001
                await conn.send("control", "pc.status", {"message": f"Couldn't send {path.name}: {exc}"})
            finally:
                opened.close()
                self._sending[conn.fingerprint] -= 1

        spawn(go())

    CLIPBOARD_MAX_BYTES = 256 * 1024   # a phone's clipboard doesn't take much more; nothing is cut off silently
    CLIPBOARD_MIN_GAP = 2.0
    _clipboard_next: dict = {}   # fingerprint -> earliest next fetch; replaced, never mutated

    @staticmethod
    def _clipboard_request_id(payload: dict) -> str | None:
        rid = payload.get("id")
        return rid if isinstance(rid, str) and 16 <= len(rid) <= 64 and rid.isascii() and rid.isalnum() else None

    async def _on_clipboard_get(self, conn: DeviceConnection, env) -> None:
        """One fetch of the clipboard's text, answered only to this request (`id`). Contents are never logged."""
        rid = self._clipboard_request_id(env.payload)
        fp = conn.fingerprint
        if rid is None:
            self._server.audit(sec_ledger.DENIED, fp, feature="pc.clipboard.read", message=env.type, mode="deny")
            return
        now = time.monotonic()
        if now < self._clipboard_next.get(fp, 0.0):
            await conn.send("control", "pc.clipboard", {"id": rid, "state": "busy"}, **_re(env))
            return
        self._clipboard_next = {**self._clipboard_next, fp: now + self.CLIPBOARD_MIN_GAP}

        async def answer(text: str | None) -> None:
            # Checked here, right before sending: the owner may have revoked it since the request arrived.
            if not self._still_wanted(conn, "pc.clipboard.read"):
                reply = {"state": "denied"}
            elif text is None:
                reply = {"state": "unsupported"}
            elif not text:
                reply = {"state": "empty"}
            elif len(text) > self.CLIPBOARD_MAX_BYTES or len(text.encode("utf-8", "replace")) > self.CLIPBOARD_MAX_BYTES:
                reply = {"state": "too_large"}
            else:
                reply = {"state": "ok", "text": text}
            self._server.audit(sec_ledger.CLIPBOARD_READ, fp, result=reply["state"])
            await conn.send("control", "pc.clipboard", {"id": rid, **reply}, **_re(env))

        def read() -> bool:
            text = self._clipboard_text() if self._allowed(fp, "pc.clipboard.read") else None
            asyncio.run_coroutine_threadsafe(answer(text), self._loop)
            return False

        GLib.idle_add(read)

    # ------------------------------------------------------------- remote input / screen

    INPUT_MAX_AGE = 5.0         # input that waited longer than this for the PC's dialog is dropped, never replayed
    INPUT_REASK_COOLDOWN = 30   # after the dialog is refused, touch/typing alone cannot raise it again this soon

    def _still_wanted(self, conn: DeviceConnection, cap: str) -> bool:
        """The PC's dialog can stay open for minutes: by the time it is answered the phone may have disconnected, or
        PC control may have been revoked or have expired."""
        return self._server.get_connection(conn.fingerprint) is conn and self._allowed(conn.fingerprint, cap)

    def _with_remote(self, conn: DeviceConnection, then, cap: str, from_input: bool = False) -> None:
        """Runs then(remote) on the GTK thread once the portal session is ready, if the phone is still allowed then."""
        def go() -> bool:
            if self._remote is None:
                self._remote = RemoteDesktop()
                self._remote.on_closed = self._on_remote_closed
            remote = self._remote
            quiet = from_input and remote.starting  # a stream of touch events must not repeat every status message
            if not remote.ready and not quiet:
                self._send_from_gtk(conn, "pc.remote_status", {
                    "state": "waiting", "message": "On the laptop: turn ON \"Allow remote interaction\", then click "
                               "\"Share\" (first time only)"})

            def ready(error: str | None) -> None:
                if error:
                    self._portal_refused_at = time.monotonic()
                    if not quiet:
                        self._send_from_gtk(conn, "pc.remote_status", {"state": "denied", "message": error})
                    return
                if not self._still_wanted(conn, cap):
                    if cap == "pc.screen" and self._server.get_connection(conn.fingerprint) is conn:
                        self._send_control_ended(conn)   # or the phone waits for ever for the dialog it was told about
                    return
                if quiet:
                    then(remote)
                    return
                if remote.can_control:
                    self._send_from_gtk(conn, "pc.remote_status", {"state": "ready", "message": "Controlling the PC"})
                else:
                    # Viewing works, but touch/typing was not granted: forget this choice so
                    # the next Start shows the dialog again.
                    self._send_from_gtk(conn, "pc.remote_status", {
                        "state": "no_input",
                        "message": "Touch and typing are off: tap Stop, then Start, and in the laptop's dialog turn ON "
                                   "\"Allow remote interaction\" before clicking Share."})
                    self._needs_reask = True
                then(remote)

            remote.ensure(ready)
            return False

        GLib.idle_add(go)

    async def _on_input(self, conn: DeviceConnection, env) -> None:
        p = env.payload
        kind = p.get("kind")
        cap = _input_cap(p)
        if self._remote is not None and self._remote.ready:
            GLib.idle_add(self._apply_allowed_input, conn.fingerprint, self._remote, kind, p)
            return
        asked = time.monotonic()
        if asked - self._portal_refused_at < self.INPUT_REASK_COOLDOWN:
            return

        def apply_if_fresh(remote) -> None:
            if time.monotonic() - asked <= self.INPUT_MAX_AGE:
                self._apply_allowed_input(conn.fingerprint, remote, kind, p)

        self._with_remote(conn, apply_if_fresh, cap, from_input=True)

    def _apply_allowed_input(self, fingerprint: str, remote: RemoteDesktop, kind: str, p: dict) -> bool:
        """GTK thread: checked here too, so input already queued is dropped once its capability is revoked."""
        if not self._allowed(fingerprint, _input_cap(p)):
            return False
        self._apply_input(remote, kind, p)
        if kind in ("button", "abs") and "down" in p:
            code = _BUTTONS.get(p.get("button", "left"), BTN_LEFT) if kind == "button" else BTN_LEFT
            self._held = self._held | {code} if p.get("down") else self._held - {code}
        return False

    def _release_buttons(self) -> bool:
        """A button held by a phone that lost the mouse would otherwise stay down on this PC."""
        held, self._held = self._held, frozenset()
        if self._remote is not None and self._remote.ready:
            for code in held:
                self._remote.button(code, False)
        return False

    @staticmethod
    def _apply_input(remote: RemoteDesktop, kind: str, p: dict) -> bool:
        if not remote.ready:   # the session ended while this was on its way to the GTK thread
            return False
        if kind == "move":
            remote.move(float(p.get("dx", 0)), float(p.get("dy", 0)))
        elif kind == "click":
            remote.click(_BUTTONS.get(p.get("button", "left"), BTN_LEFT))
        elif kind == "button":
            remote.button(_BUTTONS.get(p.get("button", "left"), BTN_LEFT), bool(p.get("down")))
        elif kind == "scroll":
            remote.scroll(int(p.get("dy", 0)), int(p.get("dx", 0)))
        elif kind == "tap_abs":
            remote.move_abs(float(p.get("x", 0)), float(p.get("y", 0)))
            remote.click(_BUTTONS.get(p.get("button", "left"), BTN_LEFT))
        elif kind == "abs":
            # Absolute pointer on the viewed window; optional press/release for drags.
            remote.move_abs(float(p.get("x", 0)), float(p.get("y", 0)))
            if "down" in p:
                remote.button(_BUTTONS.get(p.get("button", "left"), BTN_LEFT), bool(p["down"]))
        elif kind == "text":
            remote.type_text(str(p.get("text", ""))[:MAX_TYPED_CHARS])   # typed on the GTK thread: bounded
        elif kind == "key":
            sym = KEYSYMS.get(str(p.get("key")))
            if sym is None and len(str(p.get("key", ""))) == 1:
                from gi.repository import Gdk
                sym = Gdk.unicode_to_keyval(ord(str(p["key"]).lower()))
            mods = p.get("mods")
            mods = [KEYSYMS[m] for m in (mods[:8] if isinstance(mods, list) else []) if isinstance(m, str) and m in KEYSYMS]
            if sym:
                remote.tap_key(sym, mods)
        return False

    async def _on_screen_start(self, conn: DeviceConnection, _env) -> None:
        def go() -> bool:
            if self._needs_reask and self._remote is not None:
                self._needs_reask = False
                self._stop_screen()
                self._remote.forget_choice()  # ask again (with remote interaction this time)
            self._screen_request += 1
            request = self._screen_request

            def show(remote) -> None:
                if request == self._screen_request:
                    self._show_stream(conn, remote, 0)

            self._with_remote(conn, show, "pc.screen")
            return False

        GLib.idle_add(go)

    def _show_stream(self, conn: DeviceConnection, remote: RemoteDesktop, index: int) -> None:
        self._stop_screen()
        if not remote.streams:
            self._send_from_gtk(conn, "pc.remote_status", {"state": "denied", "message": "No window or screen was shared"})
            return
        remote.current = max(0, min(index, len(remote.streams) - 1))
        try:
            self._stream_conn = conn
            # Mobile data, a VPN or a relay queue instead of dropping: smaller, slower frames keep the picture current.
            if peer_policy.is_remote(getattr(conn, "peer_ip", "")):
                profile = {"max_width": 960, "fps": 5, "quality": 40}
            else:
                profile = {}
            log.info("screen view to %s: %s", getattr(conn, "peer_ip", "") or "?", f"remote profile {profile}" if profile else "local profile")
            if profile and hasattr(conn, "limit_unsent"):
                conn.limit_unsent(16 * 1024)   # no seconds-old frames queued in the kernel
            streamer = self._streamer = ScreenStreamer(remote, self._on_frame, **profile)
            streamer.on_error = lambda message: self._on_stream_failed(streamer, message)
        except Exception as exc:  # noqa: BLE001
            self._stream_conn = None
            log.warning("screen stream failed: %s", exc)
            self._send_from_gtk(conn, "pc.remote_status", {"state": "denied", "message": f"Screen capture failed: {exc}"})
            return
        stream = remote.stream
        self._send_from_gtk(conn, "pc.screen_started", {
            "index": remote.current, "count": len(remote.streams), "kind": stream["kind"],
            "width": self._streamer.size[0], "height": self._streamer.size[1]})

    async def _on_screen_stop(self, _conn: DeviceConnection, _env) -> None:
        GLib.idle_add(self._cancel_screen)

    def _cancel_screen(self) -> bool:
        """The phone asked to stop: end the stream, and don't start one that is still waiting for the PC's dialog."""
        self._screen_request += 1
        return self._stop_screen()

    def _end_view(self, message: str) -> None:
        """The screen view stopped on the PC's side: say so, instead of leaving the phone on a frozen picture."""
        conn = self._stream_conn
        self._stop_screen()
        if conn is not None:
            self._send_from_gtk(conn, "pc.remote_status", {"state": "denied", "message": message})

    def _on_remote_closed(self) -> None:
        """The owner ended the share from the desktop. Like a refusal, touch and typing alone can't reopen it at once."""
        self._portal_refused_at = time.monotonic()
        self._end_view("Screen sharing was stopped on the PC")

    def _on_stream_failed(self, streamer: ScreenStreamer, message: str) -> None:
        if streamer is self._streamer:
            self._end_view(f"Screen capture stopped: {message}")

    def _stop_screen(self) -> bool:
        if self._streamer is not None:
            self._streamer.stop()
            self._streamer = None
        if self._stream_conn is not None and hasattr(self._stream_conn, "limit_unsent"):
            self._stream_conn.limit_unsent(0)
        self._stream_conn = None
        return False

    def _on_frame(self, jpeg: bytes) -> None:
        """GStreamer thread. Drops frames while the previous one is still being sent so a
        slow phone/Wi-Fi never builds up a backlog (it just gets a lower frame rate)."""
        conn = self._stream_conn
        if conn is None or self._frame_in_flight:
            return
        self._frame_in_flight = True
        streamer = self._streamer

        async def send() -> None:
            started = time.monotonic()
            try:
                if not self._allowed(conn.fingerprint, "pc.screen"):
                    return   # revoked since this frame was captured: it is not sent
                async with conn.write_lock:
                    await conn.send_unlocked("control", "pc.screen_frame", {"size": len(jpeg)})
                    await conn.send_raw(jpeg)
                if streamer is not None:
                    streamer.adapt(time.monotonic() - started)
            except Exception:  # noqa: BLE001 - connection gone; the disconnect stops the stream
                pass
            finally:
                self._frame_in_flight = False

        asyncio.run_coroutine_threadsafe(send(), self._loop)
