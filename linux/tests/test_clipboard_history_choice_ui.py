#!/usr/bin/env python3
"""COMMIT-E5: clipboard history is off until chosen, and an earlier history file is left exactly as it was.
Run directly: `xvfb-run -a python3 tests/test_clipboard_history_choice_ui.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw  # noqa: E402

from phonebridge import privacy  # noqa: E402
from phonebridge.ui import clipboard_page as cp  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


Adw.init()
tmp = Path(tempfile.mkdtemp())
cp.HISTORY_PATH = tmp / "history.json"
LEGACY = json.dumps([{"text": "no age", "source": "phone"}, {"text": "very old", "source": "pc", "ts": 1}])
cp.HISTORY_PATH.write_text(LEGACY)
page = cp.ClipboardPage(on_send_to_phone=lambda _t: None)

print("test_clipboard_history_off_by_default")
check("history is off", privacy.get("clipboard_history_enabled") == 0 and not page.keeping and not page.keep_switch.get_active())
page.add("copied now", "pc")
check("nothing copied is recorded", page._history == [])

print("test_clipboard_legacy_file_untouched")
page._purge_old()
page._on_clear(None)
check("start, copy, purge and Clear leave the old file byte for byte", cp.HISTORY_PATH.read_text() == LEGACY)

print("test_clipboard_choices_offered")
check("the notice offers keep, export and delete", page.notice.get_visible()
      and set(page.notice_buttons) == {"Keep and enable", "Export…", "Delete now"})
check("…and counts the saved entries", "2 saved entries" in page._notice_label.get_label())
page.export(tmp / "out.json")
check("export writes a private copy", (tmp / "out.json").read_text() == LEGACY
      and stat.S_IMODE(os.stat(tmp / "out.json").st_mode) == 0o600)
page.notice_buttons["Keep and enable"].emit("clicked")
check("Keep and enable shows both old entries, whatever their age",
      page.keeping and [h["text"] for h in page._history] == ["no age", "very old"] and not page.notice.get_visible())
check("…without inventing a time or rewriting the file", "ts" not in page._history[0] and cp.HISTORY_PATH.read_text() == LEGACY)
page.add("new one", "pc")
page._history[0]["ts"] = 1
page._purge_old()
check("only entries recorded after the choice expire", [h["text"] for h in page._history] == ["no age", "very old"])
page.keep_switch.set_active(False)
check("turning it off keeps the file for later", cp.HISTORY_PATH.exists() and page.notice.get_visible())
page.delete_saved()
check("a confirmed delete removes it", not cp.HISTORY_PATH.exists() and not page.notice.get_visible())
print("test_clipboard_empty_text_survives_rebuild")


def shows_empty_text():
    child = page._list.get_first_child()
    while child is not None:
        if isinstance(child, cp.Gtk.Label) and child.get_label().startswith("Nothing to show"):
            return True
        child = child.get_next_sibling()
    return False


page.keep_switch.set_active(True)
page.add("short lived", "pc")
page._on_clear(None)
check("after Clear history the empty list still says why it is empty",
      page._list.get_row_at_index(0) is None and shows_empty_text())
page.keep_switch.set_active(False)
print("test_clipboard_sync_off_by_default")
check("automatic sync is off until chosen", privacy.get("clipboard_sync") == 0 and not page.sync_switch.get_active())
page.sync_switch.set_active(True)
check("turning it on is remembered", privacy.get("clipboard_sync") == 1
      and cp.ClipboardPage(on_send_to_phone=lambda _t: None).sync_switch.get_active())
page.sync_switch.set_active(False)
check("…and so is turning it off", privacy.get("clipboard_sync") == 0
      and not cp.ClipboardPage(on_send_to_phone=lambda _t: None).sync_switch.get_active())
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
