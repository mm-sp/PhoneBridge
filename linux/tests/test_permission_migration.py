#!/usr/bin/env python3
"""Saved permission records of every shape load without becoming more generous. Run directly."""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phonebridge import pairing  # noqa: E402
from phonebridge.security import permissions as perms  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


pairing.DEVICES_DIR = Path(tempfile.mkdtemp()) / "devices"
pairing.PairedDevice("beef", "Pixel", b"k" * 32).save()
path = pairing.DEVICES_DIR / "beef.json"
base = json.loads(path.read_text())
base.pop("permissions", None)
PLAIN = [f for f in perms.FEATURES if f not in pairing.PC_CAPS]


def load(**changes):
    path.write_text(json.dumps(base | changes))
    return pairing.PairedDevice.load("beef")


def modes(device):
    return {f: perms.mode_of(device, f) for f in PLAIN}


check("a record from before permissions has exactly the defaults",
      modes(load()) == {f: perms.DEFAULTS[f] for f in PLAIN})
for value in ("maybe", "", None, 5, "ALLOW", [], {}):
    check(f"an unreadable value {value!r} refuses that feature", perms.mode_of(load(permissions={"sms": value}), "sms") == "deny")
for whole in (["allow"], "allow", 7, None):
    check(f"permissions saved as {whole!r} refuse everything", set(modes(load(permissions=whole)).values()) == {"deny"})
for mode in perms.MODES:
    check(f"an explicit {mode} is kept", perms.mode_of(load(permissions={"photos": mode}), "photos") == mode)
check("an unknown name grants nothing", modes(load(permissions={"pc.bogus": "allow"})) == modes(load()))
check("a saved capability name cannot switch a capability on",
      not load(permissions={"pc.mouse": "allow"}).pc_active("pc.mouse"))
old = load(permissions={"clipboard": "deny"})
check("the old clipboard refusal still covers both directions", perms.mode_of(old, "clipboard_out") == "deny")
once = load(permissions={"sms": "maybe", "photos": "ask"})
once.save()
twice = pairing.PairedDevice.load("beef")
twice.save()
check("saving and loading again changes nothing",
      twice.permissions == once.permissions == pairing.PairedDevice.load("beef").permissions
      and twice.permissions["sms"] == "deny")
path.write_text("{ not json")
check("a corrupt record is no device and is left alone",
      pairing.PairedDevice.load("beef") is None and path.read_text() == "{ not json")
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
