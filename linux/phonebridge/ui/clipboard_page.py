from __future__ import annotations

import base64
import json
import os
import sys
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

HISTORY_PATH = Path(GLib.get_user_data_dir()) / "phonebridge" / "clipboard_history.json"
MAX_HISTORY = 300


class ClipboardBridge:
    """Watches and sets the desktop clipboard even while PhoneBridge isn't focused, via
    the XWayland helper in clipboard_watcher.py. Falls back to GTK's own clipboard
    (which only reports changes while focused on Wayland) if the helper can't start."""

    _on_replaced = None

    def __init__(self, widget: Gtk.Widget, on_changed, on_image_changed=None, on_replaced=None) -> None:
        """`on_replaced()`: what was last reported as the clipboard's text is not there any more."""
        self._on_changed = on_changed
        self._on_image_changed = on_image_changed
        self._on_replaced = on_replaced
        self._widget = widget
        self._proc: Gio.Subprocess | None = None
        self._stdin: Gio.OutputStream | None = None
        self._fallback_last: str | None = None
        self._current: str | None = None   # the text we believe is on the clipboard (to clear only our own synced text)
        if not self._start_helper():
            widget.get_clipboard().connect("changed", self._on_gtk_changed)

    def _start_helper(self) -> bool:
        if not os.environ.get("DISPLAY"):
            return False
        launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE)
        launcher.setenv("GDK_BACKEND", "x11", True)
        pkg_parent = str(Path(__file__).resolve().parents[2])
        launcher.setenv("PYTHONPATH", pkg_parent + os.pathsep + os.environ.get("PYTHONPATH", ""), True)
        try:
            self._proc = launcher.spawnv([sys.executable, "-m", "phonebridge.clipboard_watcher"])
        except GLib.Error:
            return False
        self._stdin = self._proc.get_stdin_pipe()
        stdout = Gio.DataInputStream.new(self._proc.get_stdout_pipe())
        self._read(stdout)
        return True

    def _read(self, stream: Gio.DataInputStream) -> None:
        stream.read_line_async(GLib.PRIORITY_DEFAULT, None, self._on_line)

    def _on_line(self, stream: Gio.DataInputStream, result) -> None:
        try:
            line, _ = stream.read_line_finish_utf8(result)
        except GLib.Error:
            line = None
        if line is None:  # helper died: fall back to the in-process clipboard
            self._proc = None
            self._widget.get_clipboard().connect("changed", self._on_gtk_changed)
            return
        try:
            msg = json.loads(line)
        except ValueError:
            msg = {}
        self._handle_message(msg)
        self._read(stream)

    def _handle_message(self, msg: dict) -> None:
        text = msg.get("changed")
        if text:
            self._current = text
            self._on_changed(text)
        elif msg.get("replaced"):
            self._replaced()
        elif msg.get("changed_image"):
            self._current = None
            if self._on_image_changed:
                self._on_image_changed(msg["changed_image"])

    def _replaced(self) -> None:
        self._current = None   # no longer our synced text: expiry must leave it alone
        self._fallback_last = None
        if self._on_replaced:
            self._on_replaced()

    def _on_gtk_changed(self, clipboard) -> None:
        from .. import privacy

        formats = clipboard.get_formats()
        if any(formats.contain_mime_type(m) for m in privacy.SENSITIVE_CLIPBOARD_MIMES):
            self._replaced()
            return   # a password manager's copy: not forwarded, not stored
        clipboard.read_text_async(None, self._on_gtk_read)

    def _on_gtk_read(self, clipboard, result) -> None:
        try:
            text = clipboard.read_text_finish(result)
        except GLib.Error:
            if not clipboard.is_local():
                self._replaced()   # another program copied something that isn't text
            return
        if text and text != self._fallback_last:
            self._current = text
            self._fallback_last = text
            self._on_changed(text)

    def set_text(self, text: str, expire: bool = False) -> None:
        """Puts text on the clipboard. With expire=True (text that came from the phone) it is removed again after the
        configured time, unless something else was copied in the meantime."""
        self._current = text
        if expire and text:
            from .. import privacy

            seconds = privacy.get("clipboard_expiry_s")
            if seconds > 0:
                GLib.timeout_add_seconds(seconds, self._expire, text)
        self._set_text_now(text)

    def _expire(self, text: str) -> bool:
        if self._current == text:   # still our synced text: nobody copied anything else
            self._replaced()
            self._current = ""
            self._set_text_now("")
        return False

    def _set_text_now(self, text: str) -> None:
        if self._proc is not None and self._stdin is not None:
            data = (json.dumps({"set": text}) + "\n").encode()
            self._stdin.write_bytes(GLib.Bytes.new(data), None)
            self._stdin.flush(None)
        else:
            self._fallback_last = text
            self._widget.get_clipboard().set(text)

    def set_image(self, b64: str) -> bool:
        """Puts an image (base64 PNG/JPEG) on the PC clipboard. False if it isn't a picture that can be shown."""
        try:
            texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(base64.b64decode(b64)))
        except (GLib.Error, ValueError, TypeError):
            return False
        self._current = None   # the image replaces any synced text: its expiry must not wipe the image
        if self._proc is not None and self._stdin is not None:
            data = (json.dumps({"set_image": b64}) + "\n").encode()
            self._stdin.write_bytes(GLib.Bytes.new(data), None)
            self._stdin.flush(None)
        else:
            self._fallback_last = None
            self._widget.get_clipboard().set(texture)
        return True

    def stop(self) -> None:
        if self._proc is not None:
            self._proc.force_exit()


class ClipboardPage(Gtk.Box):
    """Everything copied on either device, newest first. Sync is automatic when switched on; each entry
    can be copied again on the PC or re-sent to the phone."""

    def __init__(self, on_send_to_phone) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._on_send_to_phone = on_send_to_phone
        from .. import privacy

        # Off until the user chooses. While off, a history file from an earlier version is never rewritten.
        self.keeping = bool(privacy.get("clipboard_history_enabled"))
        self._history: list[dict] = self._load() if self.keeping else []
        self._purge_old()
        GLib.timeout_add_seconds(300, lambda: (self._purge_old(), True)[1])   # keep forgetting old entries while the app runs

        header = Gtk.Box(spacing=8, margin_top=12, margin_start=16, margin_end=16)
        header.append(Gtk.Label(label="Clipboard history", xalign=0, hexpand=True, css_classes=["title-3"]))
        header.append(Gtk.Label(label="Sync automatically"))
        self.sync_switch = Gtk.Switch(active=bool(privacy.get("clipboard_sync")), valign=Gtk.Align.CENTER)
        self.sync_switch.connect("notify::active", lambda s, _p: privacy.set_value("clipboard_sync", int(s.get_active())))
        header.append(self.sync_switch)
        clear = Gtk.Button(label="Clear history")
        clear.connect("clicked", self._on_clear)
        header.append(clear)
        header.append(Gtk.Label(label="Keep history"))
        self.keep_switch = Gtk.Switch(active=self.keeping, valign=Gtk.Align.CENTER)
        self.keep_switch.connect("notify::active", lambda s, _p: self.set_keeping(s.get_active()))
        header.append(self.keep_switch)
        self.append(header)

        self.notice = Gtk.Box(spacing=8, margin_start=16, margin_end=16)
        self._notice_label = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        self.notice.append(self._notice_label)
        self.notice_buttons = {}
        for label, action in (("Keep and enable", lambda: self.keep_switch.set_active(True)),
                              ("Export…", self._on_export), ("Delete now", self._confirm_delete)):
            button = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
            button.connect("clicked", lambda _b, a=action: a())
            self.notice.append(button)
            self.notice_buttons[label] = button
        self.append(self.notice)
        self._update_notice()

        hint = Gtk.Label(
            label="With “Sync automatically” on, text you copy on the PC is sent to the phone. Android only lets apps read the "
                  "clipboard while they're on screen, so on the phone, copy then tap \"Send clipboard to PC\" "
                  "in the PhoneBridge notification (or just open the app).",
            wrap=True, xalign=0, css_classes=["dim-label", "caption"], margin_start=16, margin_end=16,
        )
        self.append(hint)

        compose = Gtk.Box(spacing=6, margin_start=16, margin_end=16)
        self._entry = Gtk.Entry(placeholder_text="Type text to put on the phone's clipboard…", hexpand=True)
        self._entry.connect("activate", self._on_compose)
        send = Gtk.Button(label="Send to phone", css_classes=["suggested-action"])
        send.connect("clicked", self._on_compose)
        compose.append(self._entry)
        compose.append(send)
        self.append(compose)

        self._list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        self._list.set_placeholder(Gtk.Label(label="Nothing to show. Turn on “Keep history” to list what you copy.", margin_top=24, margin_bottom=24,
                                             css_classes=["dim-label"]))
        clamp = Adw.Clamp(maximum_size=900, margin_start=16, margin_end=16, margin_bottom=16)
        clamp.set_child(self._list)
        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_child(clamp)
        self.append(scroll)
        for item in self._history:
            self._list.append(self._row(item))

    # --- history choice ---

    def set_keeping(self, on: bool) -> None:
        """Turning it off stops recording; what was saved stays on disk until the user deletes it."""
        from .. import privacy

        privacy.set_value("clipboard_history_enabled", int(on))
        self.keeping = on
        self._history = self._load() if on else []
        self._purge_old()
        self._rebuild()
        self._update_notice()

    def _update_notice(self) -> None:
        saved = 0 if self.keeping else len(self._load())
        self.notice.set_visible(bool(saved))
        self._notice_label.set_label(f"Clipboard history is off. {saved} saved "
                                     f"{'entry is' if saved == 1 else 'entries are'} still on this computer.")

    def export(self, path: Path) -> None:
        """A copy of the saved history, readable by this user only."""
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as out:
            os.fchmod(out.fileno(), 0o600)
            out.write(HISTORY_PATH.read_text())

    def _on_export(self) -> None:
        def chosen(dialog, result) -> None:
            try:
                self.export(Path(dialog.save_finish(result).get_path()))
            except (GLib.Error, OSError) as exc:
                self._notice_label.set_label(f"Not exported: {exc}")

        Gtk.FileDialog(initial_name="clipboard-history.json").save(self.get_root(), None, chosen)

    def _confirm_delete(self) -> None:
        dialog = Adw.MessageDialog(transient_for=self.get_root(), heading="Delete the saved clipboard history?",
                                   body="This cannot be undone.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", lambda _d, answer: answer == "delete" and self.delete_saved())
        dialog.present()

    def delete_saved(self) -> None:
        HISTORY_PATH.unlink(missing_ok=True)
        self._history = []
        self._rebuild()
        self._update_notice()

    # --- public ---

    def _purge_old(self) -> None:
        """Forgets history entries older than the configured retention (privacy setting, default 24 h)."""
        from .. import privacy

        hours = privacy.get("clipboard_history_hours")
        if hours <= 0 or not self.keeping:
            return
        cutoff = time.time() - hours * 3600
        # Only entries recorded since the user chose: older saved ones never expire by themselves.
        kept = [h for h in self._history if not h.get("expires") or h.get("ts", 0) >= cutoff]
        if len(kept) != len(self._history):
            self._history = kept
            if hasattr(self, "_list"):
                self._rebuild()
            self._save()

    def add(self, text: str, source: str) -> None:
        """source: "phone" or "pc"."""
        if not self.keeping or self._history and self._history[0]["text"] == text:
            return
        self._history = [h for h in self._history if h["text"] != text]
        item = {"text": text, "source": source, "ts": time.time(), "expires": True}
        self._history.insert(0, item)
        del self._history[MAX_HISTORY:]
        self._rebuild()
        self._save()

    def set_remote_text(self, text: str) -> None:
        self.add(text, "phone")

    # --- UI ---

    def _rebuild(self) -> None:
        # Rows only: get_first_child() also returns the placeholder, and removing that leaves an empty list blank.
        while (row := self._list.get_row_at_index(0)) is not None:
            self._list.remove(row)
        for item in self._history:
            self._list.append(self._row(item))

    def _row(self, item: dict) -> Gtk.Widget:
        text = item["text"]
        preview = " ".join(text.split())
        preview = preview if len(preview) <= 160 else preview[:157] + "…"
        ts = item.get("ts")
        when = time.strftime("%d %b %H:%M", time.localtime(ts)) if isinstance(ts, (int, float)) else "age unknown"
        src = "From phone" if item.get("source") == "phone" else "From PC"
        row = Adw.ActionRow(title=GLib.markup_escape_text(preview), subtitle=f"{src} · {when} · {len(text)} chars")
        row.set_title_lines(3)
        row.add_prefix(Gtk.Image.new_from_icon_name("phone-symbolic" if item.get("source") == "phone" else "computer-symbolic"))
        copy = Gtk.Button(icon_name="edit-copy-symbolic", tooltip_text="Copy on PC", valign=Gtk.Align.CENTER,
                          css_classes=["flat"])
        copy.connect("clicked", lambda _b: self.get_root().copy_to_pc(text))
        send = Gtk.Button(icon_name="send-to-symbolic", tooltip_text="Send to phone", valign=Gtk.Align.CENTER,
                          css_classes=["flat"])
        send.connect("clicked", lambda _b: self._on_send_to_phone(text))
        delete = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove", valign=Gtk.Align.CENTER,
                            css_classes=["flat"])
        delete.connect("clicked", lambda _b: self._remove(item))
        for b in (copy, send, delete):
            row.add_suffix(b)
        return row

    def _remove(self, item: dict) -> None:
        self._history = [h for h in self._history if h is not item]
        self._rebuild()
        self._save()

    def _on_clear(self, _b) -> None:
        if not self.keeping:
            return   # saved entries are deleted only through "Delete now", which asks first
        self._history = []
        self._rebuild()
        self._save()

    def _on_compose(self, _w) -> None:
        text = self._entry.get_text()
        if text:
            self._on_send_to_phone(text)
            self.add(text, "pc")
            self._entry.set_text("")

    # --- persistence ---

    @staticmethod
    def _load() -> list[dict]:
        try:
            data = json.loads(HISTORY_PATH.read_text())
            return [d for d in data if isinstance(d, dict) and d.get("text")][:MAX_HISTORY]
        except (OSError, ValueError):
            return []

    def _save(self) -> None:
        try:
            HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            HISTORY_PATH.write_text(json.dumps(self._history))
            HISTORY_PATH.chmod(0o600)
        except OSError:
            pass
