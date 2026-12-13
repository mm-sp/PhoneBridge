#!/usr/bin/env python3
"""Clipboard privacy on the PC: text from the phone is cleared after its expiry (only if still ours), old history entries
are forgotten, and password-manager copies are excluded. Run: `xvfb-run -a python3 tests/test_clipboard_privacy_ui.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import json
import os
import shutil
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
tmp = Path(tempfile.mkdtemp())
os.environ["HOME"] = str(tmp)
os.environ["XDG_DATA_HOME"] = str(tmp / "data")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib  # noqa: E402

from phonebridge import clipboard_watcher as cw, pairing, privacy  # noqa: E402
from phonebridge.ui import clipboard_page as cp  # noqa: E402

PASS = FAIL = 0
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


class FakeClipboard:
    """What the desktop clipboard looks like after someone copied something."""

    def __init__(self, text=None, mimes=(), local=False):
        self.text, self.mimes, self.local = text, mimes, local

    def get_formats(self):
        return types.SimpleNamespace(contain_mime_type=lambda m: m in self.mimes, contain_gtype=lambda _t: False)

    def is_local(self):
        return self.local

    def read_text_async(self, _cancellable, callback):
        callback(self, None)

    def read_text_finish(self, _result):
        if self.text is None:
            raise GLib.Error("not text")
        return self.text


def later_copies() -> None:
    """Whatever the user copies after the phone's text must survive that text's expiry."""
    def bridge():
        b = cp.ClipboardBridge.__new__(cp.ClipboardBridge)
        b._proc = b._stdin = b._current = b._fallback_last = None
        b._widget = types.SimpleNamespace(get_clipboard=lambda: types.SimpleNamespace(set=lambda _v: None))
        written, changed = [], []
        b._set_text_now = written.append
        b._on_changed, b._on_image_changed = changed.append, None
        b.set_text("from-the-phone", expire=True)
        return b, written, changed

    def wiped(b, written):
        b._expire("from-the-phone")
        return "" in written

    b, w, _c = bridge()
    check("with nothing copied since, the phone's text is cleared", wiped(b, w))
    sensitive = privacy.SENSITIVE_CLIPBOARD_MIMES[0]
    for what, action in (
        ("the helper reports a password-manager or file copy", lambda b: b._handle_message({"replaced": True})),
        ("the helper reports an image", lambda b: b._handle_message({"changed_image": "aGk="})),
        ("the phone sends an image", lambda b: b.set_image(PNG)),
        ("(no helper) the user copies other text", lambda b: b._on_gtk_changed(FakeClipboard("mine"))),
        ("(no helper) a password manager copies", lambda b: b._on_gtk_changed(FakeClipboard("pw", mimes=(sensitive,)))),
        ("(no helper) the user copies a picture", lambda b: b._on_gtk_changed(FakeClipboard(None))),
    ):
        b, w, _c = bridge()
        action(b)
        check(f"after {what}, expiry wipes nothing", not wiped(b, w))
    b, w, changed = bridge()
    b._fallback_last = "from-the-phone"      # what _set_text_now records without the helper
    b._on_gtk_changed(FakeClipboard("from-the-phone", local=True))
    check("(no helper) our own write is not a user copy: it still expires", changed == [] and wiped(b, w))

    printed = []
    watcher = cw.Watcher.__new__(cw.Watcher)
    watcher._last = watcher._last_image = None
    cw.print = lambda line, **_kw: printed.append(json.loads(line))
    try:
        watcher._on_changed(FakeClipboard("hunter2", mimes=(sensitive,)))
        check("the helper says a password copy replaced the clipboard, and nothing about its content",
              printed == [{"replaced": True}])
        printed.clear()
        watcher._on_changed(FakeClipboard(None))
        check("the helper reports a non-text copy", printed == [{"replaced": True}])
        printed.clear()
        watcher._on_changed(FakeClipboard(None, local=True))
        check("…but not its own writes", printed == [])
        watcher._on_changed(FakeClipboard("hello"))
        check("text is reported as before", printed == [{"changed": "hello"}])
    finally:
        del cw.print


class PictureClipboard(FakeClipboard):
    """A copied picture (`png`), or other non-text content such as files (png=None)."""

    def __init__(self, png=None, local=False):
        super().__init__(None, mimes=("image/png",) if png else (), local=local)
        self.png = png

    def read_texture_async(self, _cancellable, callback):
        callback(self, None)

    def read_texture_finish(self, _result):
        data = types.SimpleNamespace(get_data=lambda: self.png)
        return types.SimpleNamespace(save_to_png_bytes=lambda: data)


def copied_again() -> None:
    """Copying the same text or picture again, after something else took the clipboard, is a new copy."""
    printed = []
    watcher = cw.Watcher.__new__(cw.Watcher)
    watcher._last = watcher._last_image = None
    own = []
    watcher._clipboard = types.SimpleNamespace(set=own.append)
    cw.print = lambda line, **_kw: printed.append(json.loads(line))

    def seen(*copies):
        printed.clear()
        for copy in copies:
            watcher._on_changed(copy)
        return [next(iter(m.items())) for m in printed if "replaced" not in m]

    def stdin(message):
        line = json.dumps(message)
        stream = types.SimpleNamespace(read_line_finish_utf8=lambda _r: (line, len(line)),
                                       read_line_async=lambda *_a: None)
        watcher._on_line(stream, None)

    sensitive = privacy.SENSITIVE_CLIPBOARD_MIMES[0]
    hello, picture = FakeClipboard("hello"), PictureClipboard(b"picture-1")
    try:
        check("the same text twice in a row is reported once", [k for k, _v in seen(hello, hello)] == ["changed"])
        check("text copied again after a picture is reported again",
              [k for k, _v in seen(picture, hello)] == ["changed_image", "changed"])
        check("…and after files", seen(PictureClipboard(), hello) == [("changed", "hello")])
        check("…and after a password", seen(FakeClipboard("pw", mimes=(sensitive,)), hello) == [("changed", "hello")])
        check("a picture copied again after text is reported again",
              [k for k, _v in seen(picture, hello, picture)] == ["changed_image", "changed", "changed_image"])
        check("…and after files or a password",
              [k for k, _v in seen(PictureClipboard(), picture, FakeClipboard("pw", mimes=(sensitive,)), picture)]
              == ["changed_image", "changed_image"])
        check("the same picture twice in a row is reported once", seen(picture, picture) == [])
        check("a picture the app itself put there is not sent back",
              seen(PictureClipboard(b"re-encoded", local=True)) == [])
        stdin({"set": "from-phone"})
        check("a picture copied again after the phone's text is reported again",
              [k for k, _v in seen(FakeClipboard("from-phone", local=True), picture)] == ["changed_image"])
        seen(hello)
        stdin({"set_image": PNG})
        check("text copied again after the phone's picture is reported again", seen(hello) == [("changed", "hello")])
    finally:
        del cw.print

    replaced, changed = [], []
    clip = []
    b = cp.ClipboardBridge.__new__(cp.ClipboardBridge)
    b._proc = b._stdin = b._current = b._fallback_last = None
    b._widget = types.SimpleNamespace(get_clipboard=lambda: types.SimpleNamespace(set=clip.append))
    b._on_changed, b._on_image_changed = changed.append, None
    b._on_replaced = lambda: replaced.append(1)

    def told(action):
        replaced.clear()
        action()
        return len(replaced)

    mine = FakeClipboard("mine")
    check("the app hears that the helper saw other content", told(lambda: b._handle_message({"replaced": True})) == 1)
    for what, other in (("a password", FakeClipboard("pw", mimes=(sensitive,))), ("a picture", FakeClipboard(None))):
        changed.clear()
        b._fallback_last = None
        b._on_gtk_changed(mine)
        n = told(lambda: b._on_gtk_changed(other))
        b._on_gtk_changed(mine)
        check(f"(no helper) after {what}, the same text is a new copy and the app hears of both",
              n == 1 and changed == ["mine", "mine"])
    check("(no helper) our own non-text write is not a replacement",
          told(lambda: b._on_gtk_changed(FakeClipboard(None, local=True))) == 0)
    b._set_text_now = lambda _t: None
    b.set_text("phone-text")
    check("the app hears when the phone's text expires", told(lambda: b._expire("phone-text")) == 1)
    b._current = "phone-text"
    check("(no helper) a picture from the phone really reaches the clipboard",
          b.set_image(PNG) is True and len(clip) == 1 and isinstance(clip[0], cp.Gdk.Texture) and b._current is None)
    b._current = "phone-text"
    check("something that is not a picture is reported as a failure and changes nothing",
          b.set_image("aGk=") is False and b.set_image("%%%") is False and len(clip) == 1 and b._current == "phone-text")

    from phonebridge.ui import main_window as mw

    sent = []

    class Server:
        def send(self, _fp, _ch, type_, payload):
            sent.append((type_, payload))

    def ignore(*_a):
        pass

    win = types.SimpleNamespace(
        _last_clip_text=None, _last_clip_image=None, _server=Server(), _fingerprint=lambda: "cafe",
        _clipboard_off=lambda _fp: False, _net_thread=types.SimpleNamespace(run_coro=ignore),
        _clipboard_page=types.SimpleNamespace(add=ignore, set_remote_text=ignore,
                                              sync_switch=types.SimpleNamespace(get_active=lambda: True)),
        _mirror_page=types.SimpleNamespace(set_clipboard=ignore))
    text, image = mw.MainWindow._on_local_clipboard_changed, mw.MainWindow._on_local_image_changed
    gone = mw.MainWindow._on_local_clipboard_replaced
    text(win, "a"), gone(win)
    check("the phone is not handed text that is no longer on the clipboard",
          mw.MainWindow.current_clipboard_text(win) is None)
    text(win, "a"), image(win, PNG), text(win, "a"), image(win, PNG), gone(win), image(win, PNG)
    check("every new copy is sent to the phone, also of something copied before",
          [next(iter(p)) for _t, p in sent] == ["text", "text", "image", "text", "image", "image"])
    image(win, PNG)
    check("…while a repeated report of the same content is not", len(sent) == 6)


def main():
    pairing.DEVICES_DIR = tmp / "cfg" / "devices"
    privacy.set_value("clipboard_expiry_s", 1)
    later_copies()
    copied_again()
    privacy.set_value("clipboard_history_hours", 24)
    privacy.set_value("clipboard_history_enabled", 1)
    # history on disk: one entry from 3 days ago, one fresh
    cp.HISTORY_PATH = tmp / "data" / "history.json"
    cp.HISTORY_PATH.parent.mkdir(parents=True)
    now = time.time()
    cp.HISTORY_PATH.write_text(json.dumps([
        {"text": "old secret", "source": "phone", "ts": now - 3 * 86400, "expires": True},
        {"text": "fresh note", "source": "pc", "ts": now - 60, "expires": True}]))
    app = Adw.Application(application_id="dev.phonebridge.cliptest")

    def run(_a):
        win = Adw.ApplicationWindow(application=app); win.present()
        page = cp.ClipboardPage(on_send_to_phone=lambda t: None)
        win.set_content(page)
        check("history older than the retention is forgotten at start", [h["text"] for h in page._history] == ["fresh note"])
        check("…and it is gone from the file too", "old secret" not in cp.HISTORY_PATH.read_text())
        page._history.append({"text": "stale", "source": "pc", "ts": now - 2 * 86400, "expires": True})
        page._purge_old()
        check("the periodic purge drops entries that aged while the app ran", [h["text"] for h in page._history] == ["fresh note"])
        privacy.set_value("clipboard_history_hours", 0)
        page._history.append({"text": "ancient", "source": "pc", "ts": 1, "expires": True})
        page._purge_old()
        check("retention 0 means keep forever", any(h["text"] == "ancient" for h in page._history))

        bridge = cp.ClipboardBridge.__new__(cp.ClipboardBridge)
        bridge._proc = None; bridge._stdin = None; bridge._current = None; bridge._widget = win
        written = []
        bridge._set_text_now = lambda t: written.append(t)
        bridge.set_text("from-phone-token", expire=True)
        bridge.set_text("typed-by-user-here")   # a user copy with no expiry
        bridge.set_text("another-phone-text", expire=True)
        bridge._current = "something the user copied afterwards"

        def after():
            check("text received from the phone is set immediately", written[:3] == ["from-phone-token", "typed-by-user-here", "another-phone-text"])
            check("after the expiry only still-synced text would be cleared — here the user copied something else, so nothing is wiped",
                  "" not in written)
            bridge2 = cp.ClipboardBridge.__new__(cp.ClipboardBridge)
            bridge2._proc = None; bridge2._stdin = None; bridge2._current = None; bridge2._widget = win
            w2 = []
            bridge2._set_text_now = lambda t: w2.append(t)
            bridge2.set_text("expires-soon", expire=True)
            GLib.timeout_add(2600, lambda: (check("synced text that is still on the clipboard IS cleared after the expiry", w2 == ["expires-soon", ""]), finish())[1])
            return False

        def finish():
            privacy.set_value("clipboard_expiry_s", 0)
            b3 = cp.ClipboardBridge.__new__(cp.ClipboardBridge)
            b3._proc = None; b3._stdin = None; b3._current = None; b3._widget = win
            w3 = []
            b3._set_text_now = lambda t: w3.append(t)
            b3.set_text("never-expires", expire=True)
            GLib.timeout_add(1300, lambda: (check("expiry 0 keeps the text", w3 == ["never-expires"]), app.quit())[1])
            return False
        GLib.timeout_add(1500, after)

    app.connect("activate", run)
    app.run([])
    print(f"\n{PASS} passed, {FAIL} failed")
    shutil.rmtree(tmp, ignore_errors=True)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
