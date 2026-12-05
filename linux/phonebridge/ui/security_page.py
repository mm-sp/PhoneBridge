"""Security dashboard: status, devices + permissions, emergency disconnect, recent security events."""
from __future__ import annotations

import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from .. import pairing, privacy, secure_session
from ..security import keystore, ledger as L, permissions as P
from ..security.capabilities import PC_CAPS
from . import pc_control_dialog

_EVENT_LABELS = {
    L.PAIRED: "Device paired", L.REVOKED: "Device revoked", L.AUTH_OK: "Authenticated", L.AUTH_FAIL: "Authentication FAILED",
    L.AUTH_THROTTLED: "Address locked out", L.SESSION_START: "Session started", L.SESSION_END: "Session ended",
    L.DISCONNECT_ALL: "All devices disconnected", L.PERMISSION: "Permission changed", L.FILE_TRANSFER: "File transfer",
    L.SECURITY_ERROR: "Security error", L.DENIED: "Access denied", L.CLIPBOARD_READ: "Phone asked for the clipboard",
}
_MODE_LABELS = ["Allow", "Ask", "Deny"]
_MODES = [P.ALLOW, P.ASK, P.DENY]


def _pretty_fp(fp: str) -> str:
    return " ".join(fp[i:i + 4] for i in range(0, len(fp), 4))


class SecurityPage(Gtk.ScrolledWindow):
    works_offline = True   # paired devices, permissions and the event log are this PC's own

    def __init__(self, server, net_thread, on_toast=None, on_revoked=None) -> None:
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self._server, self._net, self._toast, self._on_revoked = server, net_thread, on_toast or (lambda _m: None), on_revoked
        self._box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=18, margin_bottom=18,
                            margin_start=18, margin_end=18)
        self.set_child(Adw.Clamp(maximum_size=760, child=self._box))
        self._building = False
        self.refresh()

    def on_shown(self) -> None:
        self.refresh()

    # ------------------------------------------------------------------ building

    def _clear(self) -> None:
        child = self._box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._box.remove(child)
            child = nxt

    def refresh(self) -> None:
        self._building = True
        self._clear()
        self._box.append(self._status_group())
        self._box.append(self._emergency_group())
        self._box.append(self._privacy_group())
        self._box.append(self._devices_group())
        self._box.append(self._events_group())
        self._building = False

    def _row(self, title: str, subtitle: str = "", icon: str | None = None) -> Adw.ActionRow:
        row = Adw.ActionRow(title=GLib.markup_escape_text(title), subtitle=GLib.markup_escape_text(subtitle))
        if icon:
            row.add_prefix(Gtk.Image.new_from_icon_name(icon))
        return row

    def _status_group(self) -> Adw.PreferencesGroup:
        g = Adw.PreferencesGroup(title="Security status")
        ks = keystore.for_config_dir(pairing.DEVICES_DIR.parent)
        if ks.protected:
            g.add(self._row("Secret storage", f"Keys are held by the {ks.backend.replace('-', ' ')}", "security-high-symbolic"))
        else:
            g.add(self._row("Secret storage: NOT PROTECTED",
                            "No desktop keyring found — keys are in a private file only. Start GNOME Keyring/KDE Wallet "
                            "or set PHONEBRIDGE_PASSPHRASE.", "dialog-warning-symbolic"))
        ident = pairing.pc_identity()
        idrow = self._row("This PC's identity key (Ed25519)", _pretty_fp(secure_session.fingerprint_of(ident.public_b64)),
                          "dialog-password-symbolic")
        rot = Gtk.Button(label="Rotate", valign=Gtk.Align.CENTER,
                         tooltip_text="Create a new identity key; paired phones are told automatically")
        rot.connect("clicked", self._on_rotate_identity)
        idrow.add_suffix(rot)
        g.add(idrow)
        usb = getattr(self._server, "usb_serials", [])
        from .. import usb_link
        if usb:
            g.add(self._row("USB link active", f"{len(usb)} phone(s) can connect through the cable (adb reverse; nothing exposed on a network)",
                            "drive-removable-media-usb-symbolic"))
        else:
            g.add(self._row("USB link", "Optional: connect the phone with a USB cable and enable USB debugging"
                            if usb_link.adb_path() else "Optional: install adb and enable USB debugging on the phone to link over a cable",
                            "drive-removable-media-usb-symbolic"))
        g.add(self._row("Encryption", "TLS 1.3 (pinned certificate) + AES-256-GCM per frame, direction-bound, replay-checked",
                        "channel-secure-symbolic"))
        led = self._server.ledger
        if led is None:
            g.add(self._row("Audit ledger", "Not running", "dialog-warning-symbolic"))
        else:
            from ..security import anchor

            anchored = isinstance(led, anchor.PrivateBlockchain)
            g.add(self._ledger_row(led, anchored))
            if anchored:
                note = ("Anchored on your private chain" + (f" — {led.pending} anchor(s) waiting (service unreachable)" if led.pending else ""))
                g.add(self._row("Private blockchain anchoring", note + ". Only hashes are stored there.", "network-transmit-receive-symbolic"))
            else:
                g.add(self._row("Private blockchain anchoring", "Off (optional): configure anchor.json to anchor the log on a machine you run",
                                "network-offline-symbolic"))
        return g

    def _ledger_row(self, led, anchored: bool) -> Adw.ActionRow:
        """What verifying the audit ledger found. Asking the anchors can take seconds (a service that doesn't answer), so
        an anchored ledger first shows what its own records prove and adds the anchors' answer when it is there."""
        row = Adw.ActionRow()
        icon = Gtk.Image()
        row.add_prefix(icon)
        self._ledger_shown = row
        if not anchored:
            self._show_verdict(row, icon, led.verify())
            return row
        local = led.local.verify()
        self._show_verdict(row, icon, local, "checking the anchors…")
        if local.ok:   # the anchors can only add to a log that holds up by itself
            threading.Thread(target=self._check_anchors, args=(led, row, icon, local), daemon=True).start()
        return row

    def _check_anchors(self, led, row, icon, local) -> None:
        """Runs on its own thread."""
        try:
            found = led.verify()
        except Exception as exc:  # noqa: BLE001 - the row must not claim for ever that it is still checking
            found = L.VerifyResult(True, local.records, f"the anchors could not be checked ({str(exc)[:60]}); "
                                                         "local ledger verified only")
        # Not at idle priority: redraws outrank that, so on a busy PC the verdict (a failed one too) could stay unshown.
        GLib.idle_add(self._anchors_checked, row, icon, found, priority=GLib.PRIORITY_DEFAULT)

    def _anchors_checked(self, row, icon, found) -> bool:
        if row is self._ledger_shown:   # a rebuilt page has a newer check of its own
            self._show_verdict(row, icon, found)
        return False

    @staticmethod
    def _show_verdict(row: Adw.ActionRow, icon: Gtk.Image, res, pending: str = "") -> None:
        if res.ok:
            title, name = "Audit ledger verified", "emblem-ok-symbolic"
            detail = f"{res.records} signed, hash-chained records, no tampering found"
            note = pending or res.error   # a check that could not be made (e.g. the anchor service is unreachable) is said
            if note:
                detail += f" · {note}"
        else:
            title, name = "AUDIT LEDGER FAILED VERIFICATION", "dialog-error-symbolic"
            detail = f"{res.error} (record {res.bad_index}). The log may have been tampered with."
        row.set_title(GLib.markup_escape_text(title))
        row.set_subtitle(GLib.markup_escape_text(detail))
        icon.set_from_icon_name(name)

    def _emergency_group(self) -> Adw.PreferencesGroup:
        g = Adw.PreferencesGroup(title="Emergency")
        active = len(self._server.connected_fingerprints())
        if self._server.locked_down:
            row = self._row("Connections are blocked", "No phone can connect until you resume.", "dialog-warning-symbolic")
            btn = Gtk.Button(label="Resume connections", valign=Gtk.Align.CENTER)
            btn.connect("clicked", self._on_resume)
        else:
            row = self._row("DISCONNECT ALL DEVICES",
                            f"{active} active session(s). Ends every session now and blocks new ones until you resume. "
                            "Pairings are kept — use Revoke to remove a phone.", "process-stop-symbolic")
            btn = Gtk.Button(label="Disconnect all", css_classes=["destructive-action"], valign=Gtk.Align.CENTER)
            btn.connect("clicked", self._on_disconnect_all)
        row.add_suffix(btn)
        g.add(row)
        return g

    _CLIP_EXPIRY = [("Never", 0), ("30 seconds", 30), ("2 minutes", 120), ("10 minutes", 600)]
    _HISTORY = [("Keep forever", 0), ("1 hour", 1), ("24 hours", 24), ("7 days", 168)]

    def _privacy_group(self) -> Adw.PreferencesGroup:
        g = Adw.PreferencesGroup(title="Privacy",
                                 description="Clipboard text from a password manager is never forwarded or stored. "
                                             "Messages are not saved on this PC's disk.")
        for title, subtitle, options, key in (
            ("Clear text received from the phone", "Removes synced text from the clipboard after this long", self._CLIP_EXPIRY, "clipboard_expiry_s"),
            ("Forget clipboard history after", "Older history entries are deleted", self._HISTORY, "clipboard_history_hours"),
        ):
            combo = Adw.ComboRow(title=title, subtitle=subtitle, model=Gtk.StringList.new([o[0] for o in options]))
            current = privacy.get(key)
            combo.set_selected(next((i for i, o in enumerate(options) if o[1] == current), 0))
            combo.connect("notify::selected", self._on_privacy_changed, key, options)
            g.add(combo)
        return g

    def _on_privacy_changed(self, combo: Adw.ComboRow, _p, key: str, options) -> None:
        if self._building:
            return
        privacy.set_value(key, options[combo.get_selected()][1])
        if self._server.ledger is not None:
            self._server.audit("privacy.changed", None, setting=key, value=options[combo.get_selected()][1])

    def _devices_group(self) -> Adw.PreferencesGroup:
        g = Adw.PreferencesGroup(title="Trusted devices and permissions",
                                 description="Pairing a phone does not grant it access. Each feature is set per phone: "
                                             "Allow, Ask (confirm once per connection) or Deny.")
        devices = pairing.PairedDevice.list_all()
        if not devices:
            g.add(self._row("No paired devices"))
        connected = set(self._server.connected_fingerprints())
        for dev in devices:
            exp = Adw.ExpanderRow(title=GLib.markup_escape_text(dev.name),
                                  subtitle=("Connected — " if dev.fingerprint in connected else "Offline — ")
                                  + _pretty_fp(dev.fingerprint))
            exp.add_prefix(Gtk.Image.new_from_icon_name("phone-symbolic"))
            conn = self._server.get_connection(dev.fingerprint)
            if dev.identity_pub:
                exp.add_row(self._row("Device ID (identity-key fingerprint)", _pretty_fp(secure_session.fingerprint_of(dev.identity_pub)),
                                      "dialog-password-symbolic"))
            if conn is not None:
                exp.add_row(self._row("Active session", f"{conn.session_id[:12]}…  ·  encrypted", "network-transmit-receive-symbolic"))
            for feature, label in P.FEATURES.items():
                combo = Adw.ComboRow(title=label, model=Gtk.StringList.new(
                    ["Allow", "Deny"] if feature in PC_CAPS or feature in P.NO_ASK else _MODE_LABELS))
                mode = P.mode_of(dev, feature)
                if feature in PC_CAPS or feature in P.NO_ASK:
                    if feature in PC_CAPS:
                        combo.set_tooltip_text(PC_CAPS[feature][1])
                    combo.set_selected(0 if mode == P.ALLOW else 1)
                else:
                    combo.set_selected(_MODES.index(mode))
                combo.connect("notify::selected", self._on_mode_changed, dev.fingerprint, feature)
                exp.add_row(combo)
            revoke = Gtk.Button(label="Revoke this device", css_classes=["destructive-action"], valign=Gtk.Align.CENTER)
            revoke.connect("clicked", self._on_revoke, dev)
            rrow = self._row("Revoke", "Deletes its pairing and key. It must be paired again to reconnect.", "user-trash-symbolic")
            rrow.add_suffix(revoke)
            exp.add_row(rrow)
            g.add(exp)
        return g

    def _events_group(self) -> Adw.PreferencesGroup:
        g = Adw.PreferencesGroup(title="Recent security events")
        led = self._server.ledger
        # A tampered file may hold lines that parse but aren't records (the status row above reports it).
        records = [r for r in (led.records() if led else []) if isinstance(r, dict)
                   and isinstance(r.get("type"), str) and isinstance(r.get("ts"), (int, float))]
        hour_ago = time.time() - 3600
        failed = sum(1 for r in records if r["type"] == L.AUTH_FAIL and r["ts"] > hour_ago)
        g.add(self._row("Failed authentication attempts (last hour)", str(failed),
                        "dialog-warning-symbolic" if failed else "emblem-ok-symbolic"))
        for r in reversed(records[-15:]):
            when = time.strftime("%H:%M:%S", time.localtime(r["ts"]))
            who = r.get("device") or "—"
            meta = r.get("meta")
            detail = ", ".join(f"{k}={v}" for k, v in (meta if isinstance(meta, dict) else {}).items())
            g.add(self._row(_EVENT_LABELS.get(r["type"], r["type"]), f"{when}  ·  {who}  ·  {detail}".strip(" ·")))
        return g

    # ------------------------------------------------------------------ actions

    def _run(self, coro):
        return self._net.run_coro(coro)

    def _on_rotate_identity(self, _b) -> None:
        try:
            n = self._run(self._server.rotate_pc_identity()).result(timeout=10)
        except pairing.RotationPending as exc:
            self._toast(f"Not yet: {exc} has not received the last new key. Connect it first, or revoke it.")
            return
        self._toast(f"New identity key created; {n} connected phone(s) updated, the rest on their next connection")
        self.refresh()

    def _on_disconnect_all(self, _b) -> None:
        n = self._run(self._server.disconnect_all(True)).result(timeout=10)
        self._toast(f"Disconnected {n} device(s); connections are blocked until you resume")
        self.refresh()

    def _on_resume(self, _b) -> None:
        self._net.loop.call_soon_threadsafe(self._server.lift_lockdown)
        self._toast("Connections allowed again")
        GLib.timeout_add(300, lambda: (self.refresh(), False)[1])

    def _on_mode_changed(self, combo: Adw.ComboRow, _p, fingerprint: str, feature: str) -> None:
        if self._building:
            return
        dev = pairing.PairedDevice.load(fingerprint)
        if dev is None:
            return
        idx = combo.get_selected()
        two = feature in PC_CAPS or feature in P.NO_ASK
        mode = (P.ALLOW if idx == 0 else P.DENY) if two else _MODES[idx]
        if feature in PC_CAPS and mode == P.ALLOW:   # nothing is switched on until a time has been chosen
            self._chooser = pc_control_dialog.ask_how_long(
                self.get_root(), dev, feature, lambda minutes: self._grant_pc_control(fingerprint, feature, minutes),
                self.refresh)
            return
        P.set_mode(dev, feature, mode)

    def _grant_pc_control(self, fingerprint: str, cap: str, minutes: int) -> None:
        dev = pairing.PairedDevice.load(fingerprint)
        if dev is None:   # revoked while the dialog was open
            return
        forever = minutes == pairing.PC_CONTROL_FOREVER
        P.set_mode(dev, cap, P.ALLOW,
                   duration=pairing.PC_CONTROL_FOREVER if forever else minutes * 60)

    def _on_revoke(self, _b, dev) -> None:
        dialog = Adw.MessageDialog(transient_for=self.get_root(), heading=f"Revoke {dev.name}?",
                                   body="Its pairing and key are deleted and it is disconnected now. "
                                        "To use it again you must pair it from scratch.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("revoke", "Revoke")
        dialog.set_response_appearance("revoke", Adw.ResponseAppearance.DESTRUCTIVE)

        def done(_d, response: str) -> None:
            if response != "revoke":
                return
            self._run(self._server.revoke(dev.fingerprint, "user")).result(timeout=10)
            if self._on_revoked:
                self._on_revoked(dev.fingerprint)
            self._toast(f"{dev.name} was revoked")
            self.refresh()

        dialog.connect("response", done)
        dialog.present()
