#!/usr/bin/env python3
"""The PC takes a hotspot password only as the answer to a start it asked that phone for, and keeps it out of the page.
Run under a display: `xvfb-run -a python3 tests/test_hotspot_pc_ui.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import sys
from types import SimpleNamespace

sys.path.insert(0, _p.dirname(_p.dirname(_p.abspath(__file__))))
from phonebridge.ui import main_window as mw  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


shown, audited = [], []
win = SimpleNamespace(HOTSPOT_ANSWER_SECONDS=180, _hotspot_asked=None, _fingerprint=lambda: "aa", _send=lambda *a: True,
                      _server=SimpleNamespace(audit=lambda *a, **k: audited.append(k)),
                      _device_page=SimpleNamespace(set_hotspot_text=lambda fp, text: shown.append(text)),
                      toast=lambda *a: None)
take = lambda fp="aa", **p: mw.MainWindow._hotspot_credentials(win, fp, {"ssid": "net", "password": "pass1234", **p})
ask = lambda action="start_local": mw.MainWindow._request_hotspot(win, action)
dropped = []
win._drop_hotspot_profile = lambda: dropped.append(1)

check("a password nobody asked for is ignored", take() is None)
ask("open_settings")
check("opening settings asks for no password", take() is None)
ask()
check("another phone can't answer it", take("bb") is None)
for label, bad in (("a number", {"password": 12345678}), ("a short password", {"password": "short"}),
                   ("an endless name", {"ssid": "n" * 33}), ("no name", {"ssid": ""})):
    check(f"{label} is refused", take(**bad) is None)
check("the answer is taken", take() == ("net", "pass1234"))
check("…once", take() is None)
ask()
dropped.clear()
ask("stop_local")
check("stopping cancels the question", take() is None)
check("…and removes the temporary connection", dropped == [1])
ask()
win._hotspot_asked = ("aa", win._hotspot_asked[1] - 181)
check("a late answer is ignored", take() is None)
win._hotspot_credentials = lambda fp, p: None
mw.MainWindow._msg_hotspot_state(win, {"on": True, "ssid": "net", "password": "pass1234"})
check("the device page says only that it is on", shown == ["On"])
win._hotspot_joined_fp = "aa"
dropped.clear()
mw.MainWindow._msg_hotspot_state(win, {"on": False, "kind": "local_only"})
check("the phone's hotspot going off removes the connection", dropped == [1])
win._fingerprint = lambda: "bb"
mw.MainWindow._msg_hotspot_state(win, {"on": False, "kind": "local_only"})
check("another phone's status doesn't", dropped == [1])
win._fingerprint = lambda: "aa"
mw.MainWindow._msg_hotspot_state(win, {"on": False, "kind": "tether"})
check("nor does the notification for the phone's own tethering", dropped == [1])
win._connected = {"aa": "x"}
mw.MainWindow._hotspot_phone_gone(win, "aa")
check("a phone that came back keeps it", dropped == [1])
win._connected = {}
mw.MainWindow._hotspot_phone_gone(win, "aa")
check("a phone that stays gone loses it", dropped == [1, 1])

# The dialog: the network's name, never its password.
bodies = []
real = mw.Adw.MessageDialog
class Dialog:
    def __init__(self, **kw): bodies.append(kw.get("heading", "") + kw.get("body", ""))
    def __getattr__(self, _name): return lambda *a: None
mw.Adw.MessageDialog = Dialog
win._hotspot_credentials = lambda fp, p: ("net-name", "pass1234")
mw.MainWindow._msg_hotspot_state(win, {"on": True, "ssid": "net-name", "password": "pass1234"})
mw.Adw.MessageDialog = real
check("the dialog names the network but never shows the password",
      len(bodies) == 1 and "net-name" in bodies[0] and "pass1234" not in bodies[0])
check("requests are recorded without any secret", audited and all("pass1234" not in str(a) for a in audited))
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
