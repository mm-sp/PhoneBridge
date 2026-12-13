#!/usr/bin/env python3
"""Names that come from the phone or its surroundings (carrier, Wi-Fi network, device and file names) are shown as
written. libadwaita reads row subtitles as Pango markup, where a bare "&" or "<" leaves the line blank (the banner takes
plain text, so nothing must be escaped there).
Needs a display or xvfb-run: `xvfb-run -a python3 tests/test_markup_text_ui.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
tmp = Path(tempfile.mkdtemp())
os.environ["HOME"] = str(tmp)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from _grants import put  # noqa: E402
from phonebridge import pairing  # noqa: E402
from phonebridge.ui.device_page import DevicePage, _DeviceCard  # noqa: E402
from phonebridge.ui.files_page import FilesPage  # noqa: E402
from phonebridge.ui.main_window import MainWindow  # noqa: E402
from phonebridge.ui.sync_page import SyncPage  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def shown(widget, out=None):
    """The text of every label inside the widget, as it appears on screen (markup already read)."""
    out = [] if out is None else out
    if isinstance(widget, Gtk.Label):
        out.append(widget.get_text())
    child = widget.get_first_child()
    while child is not None:
        shown(child, out)
        child = child.get_next_sibling()
    return out


def says(widget, start):
    return any(text.startswith(start) for text in shown(widget))


Adw.init()
pairing.DEVICES_DIR = tmp / "devices"
NAME = "Tom & Jerry's <phone>"
dev = pairing.PairedDevice(fingerprint="a" * 16, name=NAME, session_key=b"k" * 32)

print("1. Device card")
card = _DeviceCard(dev, lambda d: None, lambda *a: None, lambda fp: None)
card.set_connected(True, "192.168.1.20", "lan")
card.update({"carrier": "AT&T", "wifi_ssid": "Bed & <Breakfast>", "on_wifi": True, "signal_level": 3,
             "model": "A&B", "os": "Android <15>", "battery_pct": 50, "battery_health": "Too <hot>"})
check("the carrier is shown", says(card._rows["signal"], "AT&T · 3/4 bars"))
check("the Wi-Fi network name is shown", says(card._rows["wifi"], "Bed & <Breakfast>"))
check("model and system are shown", says(card._rows["system"], "A&B · Android <15> · updated "))
check("the battery's state is shown", says(card._rows["battery"], "50% · Too <hot>"))
page_stub = type("P", (), {"_cards": {dev.fingerprint: card}})()
DevicePage.set_hotspot_text(page_stub, dev.fingerprint, "On — Tom & Jerry  /  p<ss&word")
check("hotspot name and password are shown", says(card._hotspot_row, "On — Tom & Jerry  /  p<ss&word"))
card.set_connected(False)
check("the offline line still reads normally", says(card._rows["link"], "Not connected (last address "))

print("2. Files tab transfers")
files = FilesPage(lambda _p: None, lambda _p: None, None, None)
files._transfer_row("in:1", "R&D <1>.txt", "Failed: can't open R&D <1>.txt", incoming=True)
row = files._transfer_rows["in:1"][0]
check("a new row shows the file name", says(row, "R&D <1>.txt"))
check("…and the reason", says(row, "Failed: can't open R&D <1>.txt"))
files._update_transfer("in:1", "Saved to /tmp/Q&A.txt", 1.0)
check("an updated row shows the new text", says(row, "Saved to /tmp/Q&A.txt"))
files._transfer_row("in:1", "R&D <1>.txt", "Receiving <again> & again", incoming=True)
check("a reused row too", says(row, "Receiving <again> & again"))

print("3. Screen mirroring tab")


class Controller:
    def snapshot(self):
        return {"device": NAME, "link_up": True, "session": "", "state": "DISCONNECTED", "display": "on", "fps": 0.0,
                "mirroring": False, "resolution": "", "latency_ms": None}


sync_stub = type("S", (), {})()
sync_stub._ctl, sync_stub._can_off = Controller(), True
sync_stub._rows = {k: Adw.ActionRow(title=k) for k in ("device", "conn", "mirror", "display", "fps", "res", "lat")}
sync_stub._method_row = Adw.ActionRow(title="method")
sync_stub._start_btn, sync_stub._display_btn, sync_stub._note = Gtk.Button(), Gtk.Button(), Gtk.Label()
try:
    SyncPage.refresh(sync_stub)
except AttributeError:
    pass   # only the status rows matter here
check("the connected device's name is shown", says(sync_stub._rows["device"], NAME))
sync_stub.refresh = lambda: None
SyncPage._method_found(sync_stub, "ADB <real screen off> & dim", True)
check("the screen-off method is shown", says(sync_stub._method_row, "ADB <real screen off> & dim"))

print("4. PC control banner")
dev.pc_grants = {"pc.screen": time.time() + 600}
put(dev)
window_stub = type("W", (), {})()
window_stub._control_banner = Adw.Banner(title="")
MainWindow._refresh_control_banner(window_stub)
check("the banner names the phone that can control this PC",
      says(window_stub._control_banner, f"“{NAME}”: 1 PC permission on"))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
