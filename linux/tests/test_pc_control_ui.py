#!/usr/bin/env python3
"""PC-side indicator for phone remote control: the Device card shows the minutes left and unticks itself on expiry,
and the main window's banner appears while a phone has control and goes away on revoke.
Needs a display or xvfb-run: `xvfb-run -a python3 tests/test_pc_control_ui.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_TMP = Path(tempfile.mkdtemp())
os.environ["HOME"] = str(_TMP)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw  # noqa: E402

from phonebridge import pairing  # noqa: E402
from phonebridge.security import permissions as P  # noqa: E402
from phonebridge.security.capabilities import PC_CAPS  # noqa: E402
from phonebridge.ui.device_page import DevicePage, _DeviceCard  # noqa: E402
from phonebridge.ui.main_window import MainWindow  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


pairing.DEVICES_DIR = _TMP / "devices"   # never the real ~/.config/phonebridge
Adw.init()
dev = pairing.PairedDevice(name="Test phone", fingerprint="beef", session_key=os.urandom(32))
dev.save()
banner = Adw.Banner(title="", revealed=False)
fake_window = SimpleNamespace(_control_banner=banner)
refresh = lambda: MainWindow._refresh_control_banner(fake_window)  # noqa: E731

refresh()
check("default: nothing can control the PC, banner hidden", not banner.get_revealed() and not dev.pc_control_active())

def stored():
    return pairing.PairedDevice.load(dev.fingerprint)


def tick(card, *caps):
    card._pc_control.emit("clicked")
    for cap, box in card._chooser.checks.items():
        box.set_active(cap in caps)
    return card._chooser


card = _DeviceCard(dev, lambda d: None, lambda *a: None, lambda fp: None)
check("the card shows nothing granted", card._pc_control.get_label() == "PC permissions (none)")
card._pc_control.emit("clicked")
check("the window lists every capability, all unticked, and changes nothing by opening",
      list(card._chooser.checks) == list(PC_CAPS) and not any(b.get_active() for b in card._chooser.checks.values())
      and stored().pc_grants == {})
card._chooser.response("cancel")
tick(card, "pc.screen").response("cancel")
check("cancel: still off", card._chooser is None and stored().pc_grants == {})
tick(card, "pc.screen").response("apply")
check("ticked but no time chosen: nothing is granted", stored().pc_grants == {})
tick(card, "pc.screen").response("custom")   # the pre-filled custom time is one hour
fresh = stored()
check("only the ticked capability is granted, for one hour",
      list(fresh.pc_grants) == ["pc.screen"] and 3500 < fresh.pc_grants["pc.screen"] - time.time() <= 3600 + 2)
check("the card counts it and says the time left",
      card._pc_control.get_label() == "PC permissions (1 on)" and "min left" in card._pc_control.get_tooltip_text())
refresh()
check("banner appears and names the phone", banner.get_revealed() and "Test phone" in banner.get_title()
      and "1 PC permission on" in banner.get_title() and "switches off" in banner.get_title())

deadline = stored().pc_grants["pc.screen"]
chooser = tick(card, "pc.screen", "pc.mouse")
check("the several-at-once window never offers \"forever\"", not chooser.has_response("forever"))
chooser.response("custom")
check("adding one leaves the other's deadline alone; the mouse is cut to 15 minutes",
      stored().pc_grants["pc.screen"] == deadline and 800 < stored().pc_grants["pc.mouse"] - time.time() <= 902)
check("only shared files are written to disk",
      "pc.mouse" not in pairing.DEVICES_DIR.joinpath(f"{dev.fingerprint}.json").read_text())
tick(card, "pc.mouse").response("apply")
check("unticking revokes just that one", list(stored().pc_grants) == ["pc.mouse"])
P.set_mode(stored(), "pc.files", P.ALLOW, duration=pairing.PC_CONTROL_FOREVER)
P.set_mode(stored(), "pc.mouse", P.DENY)
refresh()
check("forever (shared files only): the banner says until revoked", "until you revoke it" in banner.get_title())

revoke_self = SimpleNamespace(_control_banner=banner, toast=lambda m: None, _refresh_control_banner=refresh)
MainWindow._revoke_pc_control(revoke_self)
check("Revoke now: everything off and the banner hidden", stored().pc_grants == {} and not banner.get_revealed())

P.set_mode(stored(), "pc.files", P.ALLOW, duration=600)
pairing.PairedDevice.update(dev.fingerprint, pc_grants={"pc.files": time.time() - 1})
card.sync_pc_control(stored())
refresh()
check("expired: shown as none, banner hidden",
      card._pc_control.get_label() == "PC permissions (none)" and not banner.get_revealed())

page = DevicePage(on_pair=lambda: None, on_forget=lambda d: None, on_control=lambda fp: None, on_disconnect=lambda fp: None)
card = page._cards[dev.fingerprint]
window = SimpleNamespace(_control_banner=banner, _device_page=page)
changes: list = []
P.on_change.append(lambda _d, f, mode: changes.append((f, mode)))
P.set_mode(stored(), "pc.docker", P.ALLOW)
MainWindow._refresh_control_banner(window)
MainWindow._refresh_control_banner(window)
check("approved elsewhere: the card follows, and showing it records nothing",
      card._pc_control.get_label() == "PC permissions (1 on)" and changes == [("pc.docker", P.ALLOW)])

chooser = tick(card, "pc.docker", "pc.apps")
amount, unit = chooser.custom_amount, chooser.custom_unit
limits = []
for chosen in (1, 0):   # hours, minutes
    unit.set_selected(chosen)
    limits.append(amount.get_adjustment().get_upper())
check("the custom time can't be typed past 60 minutes in either unit", limits == [1, 60])
amount.set_value(1)
unit.set_selected(1)
chooser.response("custom")
check("an hour asked for apps is cut to its 15 minutes",
      800 < stored().pc_grants["pc.apps"] - time.time() <= 902)

chooser = tick(card, "pc.keyboard")
pairing.DEVICES_DIR.joinpath(f"{dev.fingerprint}.json").unlink()   # forgotten while the window is open
chooser.response("15")
check("a phone forgotten while the window was open stays forgotten", stored() is None)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
