from __future__ import annotations

import logging
import os
import sys
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import ble_wake, file_transfer, pairing, shared_files, shared_layout, tls_identity
from .net_thread import NetThread
from .pc_control import PcControl
from .transport import ControlChannelServer, DeviceConnection
from .protocol import Envelope
from .ui import pc_control_dialog
from .ui.main_window import MainWindow
from .ui.files_page import DOWNLOADS_DIR
from .ui.photos_page import PHOTOS_DIR

APP_ID = "dev.phonebridge.Linux"

file_transfer.PARTIAL_DIRS.append(PHOTOS_DIR)   # requested photos: their partials are swept and revoked too

class PhoneBridgeApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.net_thread = NetThread()
        self.server = ControlChannelServer()
        self._startup_problem = None
        self.connect("activate", self._on_activate)

    def _on_activate(self, app: Adw.Application) -> None:
        if self._startup_problem is not None:
            self._startup_problem.present()
            return
        # Launching again while already running re-activates this instance: just raise the
        # existing window instead of re-starting the net thread / re-binding the port.
        if self.get_active_window() is not None:
            self.get_active_window().present()
            self.get_active_window()._sync.user_opened_viewer()   # noqa: SLF001 - launcher clicked again: still one session
            return
        self._load_css()
        self._register_icons()
        # Before anything creates a key: with the keyring unreachable, the audit ledger and the server would each make a
        # new one in its place.
        problem = tls_identity.unreachable_identity()
        if problem:
            self._show_startup_problem(problem)
            return
        self._start_security_engine()
        self.net_thread.start()

        win = MainWindow(app, self.server, self.net_thread)
        self._wire_server_events(win)
        # The phone app's "control this PC" tabs (mouse, keyboard, screen, files, ports…).
        self.pc_control = PcControl(self.server, self.net_thread.loop, clipboard_text=win.current_clipboard_text)
        self.pc_control.approval_callback = self._ask_pc_control

        # Listen only now that everything is wired: a phone that got in earlier would be missed by the window (shown as
        # not connected, its messages dropped).
        try:
            self.net_thread.run_coro(self.server.start()).result(timeout=10)
        except Exception:
            win.destroy()   # no half-started app left running without a window
            raise
        self.net_thread.run_coro(self.server.serve_forever())

        show_page = Gio.SimpleAction.new("show-page", GLib.VariantType.new("s"))
        show_page.connect("activate", lambda _a, key: win.show_page_from_notification(key.get_string()))
        self.add_action(show_page)
        win.present()
        # Opening PhoneBridge on this PC is an explicit user launch (unless started by autostart: PHONEBRIDGE_ORIGIN=auto):
        # bring the phone side up and start mirroring. Re-activation by the launcher counts too (a no-op if already active).
        from .screensync.commands import Origin
        self._user_launch_origin = Origin.AUTO if os.environ.get("PHONEBRIDGE_ORIGIN") == "auto" else Origin.USER
        GLib.idle_add(lambda: (win._sync.user_opened_viewer(self._user_launch_origin), False)[1])  # noqa: SLF001
        ble_wake.start()  # BLE beacon: lets a scanning phone reconnect the moment this PC is up
        self.connect("shutdown", lambda *_: ble_wake.stop())
        self.connect("shutdown", lambda *_: self._drop_hotspot_connection())

    def _show_startup_problem(self, message: str) -> None:
        """The app cannot run: say why in a window of its own (closing it ends the app)."""
        logging.getLogger("phonebridge").error("%s", message)
        dialog = Adw.MessageDialog(heading="PhoneBridge cannot start", body=message)
        dialog.add_response("close", "Close")
        dialog.set_close_response("close")
        self.add_window(dialog)
        self._startup_problem = dialog
        dialog.present()

    @staticmethod
    def _drop_hotspot_connection() -> None:
        """Quitting removes the temporary connection to a phone hotspot (a start after a crash does too)."""
        from . import pairing, wifi_join

        wifi_join.cleanup(pairing.DEVICES_DIR.parent / "hotspot_profile.json", timeout=5, wait=5)

    def _start_security_engine(self) -> None:
        """Signed audit ledger + permission-change auditing. A ledger failure never stops the app."""
        from .security import keystore, ledger, permissions

        try:
            # The same directory as the pairings: it follows $HOME, so a run pointed elsewhere never writes into the
            # account's real audit log (the desktop keyring is still used only for the real one).
            cfg = pairing.DEVICES_DIR.parent
            local = ledger.LocalLedger(cfg / "audit.jsonl", keystore.for_config_dir(cfg))
            self.server.ledger = self._maybe_anchor(local, cfg)
            # On a thread of its own: an anchor service that doesn't answer must not hold up the window.
            threading.Thread(target=self._verify_ledger, args=(self.server.ledger,), daemon=True).start()
        except Exception:  # noqa: BLE001
            logging.getLogger("phonebridge.security").exception("audit ledger unavailable; continuing without it")
        for fingerprint, dropped in pairing.migrate_stored_grants():   # saved by an older version: ask again
            self.server.audit(ledger.PERMISSION, fingerprint, action="permission.migrated",
                              features=",".join(dropped))
        permissions.on_change.append(lambda dev, feat, mode: self.server.audit(
            ledger.PERMISSION, dev.fingerprint, feature=feat, mode=mode))
        self.server.ask_callback = self._ask_permission
        self.server.rotation_listeners.append(
            lambda fp, who: GLib.idle_add(self._notify_rotation, fp, who))
        self._prepare_shared_folder()
        GLib.timeout_add_seconds(3600, self._prepare_shared_folder)
        GLib.timeout_add_seconds(15, self._usb_tick)

    def _notify_rotation(self, fingerprint, who: str) -> bool:
        device = pairing.PairedDevice.load(fingerprint) if fingerprint else None
        note = Gio.Notification.new("Security key changed")
        note.set_body("This PC has a new identity key. Paired phones are told over their encrypted connection."
                      if who == "pc" else f"{device.name if device else 'A paired phone'} changed its identity key.")
        self.send_notification(f"rotation-{who}", note)
        return False

    def _prepare_shared_folder(self) -> bool:
        """At start and hourly: the shared folder exists and abandoned partial uploads are gone."""
        try:
            shared_layout.ensure_layout()
            file_transfer.purge_all_stale_partials()
        except (OSError, shared_files.PathRejected) as exc:
            logging.getLogger("phonebridge").warning("the shared folder can't be used: %s", exc)
        return True

    def _verify_ledger(self, led) -> None:
        """The start-up check of the audit ledger: a failed one is logged and recorded in the ledger itself."""
        from .security import ledger

        log = logging.getLogger("phonebridge.security")
        try:
            verdict = led.verify()
        except Exception:  # noqa: BLE001
            log.exception("audit ledger could not be verified")
            return
        if not verdict.ok:
            log.error("audit ledger FAILED verification: %s (record %s)", verdict.error, verdict.bad_index)
            self.server.audit(ledger.SECURITY_ERROR, None, error="ledger_verification_failed", at=verdict.bad_index)

    @staticmethod
    def _maybe_anchor(local, cfg):
        """Optional: anchor the ledger on a private chain you host. Configure with ~/.config/phonebridge/anchor.json, e.g.
        {"url": "http://nas.local:8480", "service_pub": "<key printed by the anchor service>"} or {"file": "/mnt/usb/anchors.jsonl"}.
        Absent, unreadable or unusable config means the plain local ledger; an unreachable service never affects the app."""
        import json

        path = cfg / "anchor.json"
        try:
            conf = json.loads(path.read_text())
        except FileNotFoundError:
            return local
        except (OSError, ValueError):
            conf = None
        from .security import anchor

        if isinstance(conf, dict):
            url, file, pub = conf.get("url"), conf.get("file"), conf.get("service_pub")
            if isinstance(url, str) and url and (pub is None or isinstance(pub, str)):
                return anchor.PrivateBlockchain(local, anchor.HttpAnchor(url, pub))
            if not url and isinstance(file, str) and file:
                return anchor.PrivateBlockchain(local, anchor.FileAnchor(file))
        logging.getLogger("phonebridge.security").warning(
            "anchor.json is unusable (it needs a \"url\" or a \"file\"); the ledger is not anchored")
        return local

    def _usb_tick(self) -> bool:
        """Every 15 s: if adb sees an authorised phone, (re)create the USB tunnel to the control port."""
        from . import usb_link

        def work() -> None:
            self.server.usb_serials = usb_link.ensure_reverse(self.server.port) if usb_link.adb_path() else []
        threading.Thread(target=work, daemon=True).start()
        return True

    async def _ask_permission(self, device, feature: str) -> bool:
        """'Ask' permissions: show a dialog on the GTK thread and wait for the answer (net loop side)."""
        import asyncio

        from .security.permissions import FEATURES
        from .transport import ASK_DETAIL

        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        dialogs = self._close_when_abandoned(fut)
        detail = ASK_DETAIL.get()
        lasts = "Your answer is for this file only." if feature == "files" else "Your answer lasts until it disconnects."
        if detail:
            lasts = f"File: {detail}\n{lasts}"

        def show() -> bool:
            if fut.done():   # already given up on before the GTK thread got here
                return False
            win = self.get_active_window()
            dialog = Adw.MessageDialog(transient_for=win, heading=f"Allow {FEATURES[feature]}?",
                                       body=f"{device.name} wants to use “{FEATURES[feature]}” on this PC. "
                                            + lasts)
            dialog.add_response("deny", "Deny")
            dialog.add_response("allow", "Allow")
            dialog.set_response_appearance("allow", Adw.ResponseAppearance.SUGGESTED)
            dialog.connect("response", lambda _d, r: loop.call_soon_threadsafe(
                lambda: fut.done() or fut.set_result(r == "allow")))
            dialogs.append(dialog)
            dialog.present()
            return False

        GLib.idle_add(show)
        return await fut

    @staticmethod
    def _close_when_abandoned(fut) -> list:
        """The caller stops waiting for a prompt after a minute. Returns a list for the prompt's dialog: it is closed
        then, so nobody clicks "Allow" on a question whose answer no longer counts."""
        dialogs: list = []

        def close() -> bool:
            for dialog in dialogs:
                dialog.close()
            return False

        fut.add_done_callback(lambda f: f.cancelled() and GLib.idle_add(close))
        return dialogs

    async def _ask_pc_control(self, device, cap: str) -> int:
        """A phone asked for a capability it isn't granted: ask the person at the PC about that one. Returns minutes granted (0 = refused,
        pairing.PC_CONTROL_FOREVER = until revoked). The dialog defaults to Deny."""
        import asyncio

        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        dialogs = self._close_when_abandoned(fut)

        def show() -> bool:
            if fut.done():
                return False
            heading, body = pc_control_dialog.request_text(device, cap)
            dialog = Adw.MessageDialog(transient_for=self.get_active_window(), heading=heading, body=body)
            minutes_for = pc_control_dialog.add_choices(dialog, "deny", "Deny", cap)

            def answered(_d, response: str) -> None:
                minutes = minutes_for(response)   # read the widgets here, on the GTK thread
                loop.call_soon_threadsafe(lambda: fut.done() or fut.set_result(minutes))

            dialog.connect("response", answered)
            dialogs.append(dialog)
            dialog.present()
            return False

        GLib.idle_add(show)
        return await fut

    def _load_css(self) -> None:
        # Dark like the phone app; style.css retunes Adwaita's dark palette to match it.
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.PREFER_DARK)
        css_path = Path(__file__).parent / "ui" / "style.css"
        provider = Gtk.CssProvider()
        provider.load_from_path(str(css_path))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def _register_icons(self) -> None:
        """Some sidebar icon names (notification/chat-bubble) aren't in every system icon
        theme — bundle our own so they always render instead of showing nothing."""
        icons_dir = Path(__file__).parent / "ui" / "icons"
        Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(str(icons_dir))

    def _wire_server_events(self, win: MainWindow) -> None:
        def on_connection(conn: DeviceConnection, connected: bool) -> None:
            peer = conn._writer.get_extra_info("peername")
            GLib.idle_add(win.on_connection_changed, conn.fingerprint, connected, peer[0] if peer else "", getattr(conn, "link", "lan"))

        self.server.on_connection_change(on_connection)

        def forward(type_: str):
            async def handler(conn: DeviceConnection, envelope: Envelope) -> None:
                GLib.idle_add(win.on_phone_message, conn.fingerprint, type_, envelope.payload)
            return handler

        for type_ in PHONE_MESSAGE_TYPES:
            self.server.on(type_, forward(type_))

        def dest_dir_for(payload: dict) -> Path:
            return PHOTOS_DIR if payload.get("photo_id") else DOWNLOADS_DIR

        def progress_for(payload: dict):
            last_pct = -1

            def on_progress(received: int, total: int) -> None:
                nonlocal last_pct
                pct = int(received * 100 / total) if total else 100
                if pct != last_pct:  # don't flood the GTK thread with one update per chunk
                    last_pct = pct
                    GLib.idle_add(win.on_receive_progress, payload, received, total)

            return on_progress

        def on_done(dest_path: Path, _size: int, payload: dict) -> None:
            GLib.idle_add(win.on_file_received, payload, dest_path)

        def on_failed(payload: dict, reason: str) -> None:
            GLib.idle_add(win.on_file_failed, payload, reason)

        file_transfer.register(self.server, dest_dir_for, progress_for, on_done, on_failed)


# Phone -> PC message types routed to MainWindow.on_phone_message (see PROTOCOL.md section 4).
PHONE_MESSAGE_TYPES = (
    "device.info",
    "notifications.all", "notifications.unavailable", "notification.posted", "notification.removed",
    "clipboard.update",
    "sms.thread_list", "sms.thread_messages", "sms.new", "sms.sent", "sms.mms_status",
    "calls.history", "contacts.list", "call.ringing", "call.state",
    "photos.list_result", "files.list_result", "file.saved",
    "apps.list",
    "hotspot.state",
    "video.started", "video.stopped", "mirror.status", "webcam.status",
    "screen.state", "volume.state",
    "load.progress", "device.unpair",
    "error", "permission.denied",
)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    return PhoneBridgeApp().run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
