#!/usr/bin/env python3
"""The app writes its audit ledger and key under $HOME, never into the account's real config when HOME points elsewhere.
(It once did: an isolated run appended a record to the real ledger.) Run under a display:
`xvfb-run -a python3 tests/test_isolated_home_ledger_ui.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, _p.dirname(_p.dirname(_p.abspath(__file__))))
from phonebridge import app as appmod, pairing  # noqa: E402
from phonebridge.security import keystore, permissions  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


account = Path(tempfile.mkdtemp()) / "account-config"   # stands in for the real ~/.config/phonebridge
account.mkdir()
(account / "audit.jsonl").write_text("untouched\n")
keystore.DEFAULT_CONFIG_DIR = account
appmod.GLib.timeout_add_seconds = lambda *_a: 0
server = SimpleNamespace(audit=lambda *a, **k: None, ledger=None, rotation_listeners=[])
engine = SimpleNamespace(server=server, _maybe_anchor=lambda local, cfg: local, _verify_ledger=lambda _l: None,
                         _ask_permission=None, _prepare_shared_folder=lambda: False, _usb_tick=lambda: False)
import json
pairing.PairedDevice("cafe", "Old Phone", b"k" * 32).save()
saved = pairing.DEVICES_DIR / "cafe.json"
record = json.loads(saved.read_text())
record["pc_grants"] = {"pc.mouse": 4000000000.0}   # as an older version stored it
saved.write_text(json.dumps(record))
audited: list = []
server.audit = lambda *a, **k: audited.append((a, k))
appmod.PhoneBridgeApp._start_security_engine(engine)
check("starting with a grant saved by an older version works, drops it and records that",
      [k.get("action") for _a, k in audited] == ["permission.migrated"]
      and "pc.mouse" not in json.loads(saved.read_text())["pc_grants"])
here = pairing.DEVICES_DIR.parent
sent: list = []
shown = SimpleNamespace(send_notification=lambda ident, note: sent.append(ident))
pairing.PairedDevice("beef", "Test Phone", b"k" * 32).save()
for fingerprint, who in (("beef", "phone"), (None, "pc")):
    appmod.PhoneBridgeApp._notify_rotation(shown, fingerprint, who)
check("a key change by either side raises a desktop notification", sent == ["rotation-phone", "rotation-pc"])
check("HOME is isolated for this test", Path.home() in here.parents)
check("a ledger was started under HOME", server.ledger is not None and server.ledger._path == here / "audit.jsonl")  # noqa: SLF001
server.ledger.append("security.error", None, error="probe")
check("the record went there", (here / "audit.jsonl").read_text().count("probe") == 1)
check("nothing in the account's directory changed", sorted(p.name for p in account.iterdir()) == ["audit.jsonl"]
      and (account / "audit.jsonl").read_text() == "untouched\n")
permissions.on_change.clear()
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
