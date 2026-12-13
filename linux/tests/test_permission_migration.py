#!/usr/bin/env python3
"""Saved permission records of every shape load without becoming more generous. Run directly."""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import itertools
import json
import os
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
base.pop("perm_schema", None)
PLAIN = [f for f in perms.FEATURES if f not in pairing.PC_CAPS]


def load(**changes):
    path.write_text(json.dumps(base | changes))
    return pairing.PairedDevice.load("beef")


def modes(device):
    return {f: perms.mode_of(device, f) for f in PLAIN}


def v1_mode(record, feature):
    """What 1.4.0 makes of a saved record: it drops values it cannot read and then allows."""
    value = (record.get("permissions") or {}).get(feature)
    return value if value in ("allow", "deny", "ask") else "allow"


RANK = {"allow": 0, "ask": 1, "deny": 2}
V1 = ("files", "photos", "videos", "notifications", "sms", "calls", "clipboard", "screen", "apps")
worse = [c for c in itertools.product((None, "allow", "deny", "ask"), repeat=len(V1))
         for chosen in [{f: v for f, v in zip(V1, c) if v}]
         for written in [{"permissions": pairing._explicit(chosen)}]
         if any(RANK[v1_mode(written, f)] < RANK[chosen.get(f, perms.DEFAULTS[f])] for f in V1)]
check(f"downgrading is never more generous, over all {4 ** len(V1)} combinations", not worse)

backup = path.with_name("beef.json.v1.bak")
backup.unlink(missing_ok=True)
original = base | {"permissions": {"videos": "deny", "sms": "ask"}, "session_key": "00" * 32}
path.write_text(json.dumps(original))
pairing.migrate_stored_grants()
saved = json.loads(path.read_text())
check("startup rewrites an old record with every feature written out",
      saved["perm_schema"] == 2 and set(saved["permissions"]) == set(PLAIN))
check("an old videos refusal now refuses photos", saved["permissions"]["photos"] == "deny")
real = {k: v for k, v in original.items() if k not in ("pc_grants", "perm_schema")}   # what 1.4.0 itself wrote
real.pop("pc_grants", None)
path.with_name("beef.json.v1.bak").unlink(missing_ok=True)
path.write_text(json.dumps(real))
pairing.migrate_stored_grants()
check("a record exactly as 1.4.0 wrote it (no pc_grants key) is migrated at startup too",
      json.loads(path.read_text()).get("perm_schema") == 2)
path.write_text(json.dumps(original))
backup.unlink(missing_ok=True)
pairing.migrate_stored_grants()
check("the record as it was is kept, readable by its owner only, without any key",
      json.loads(backup.read_text())["permissions"] == original["permissions"]
      and "session_key" not in backup.read_text() and backup.stat().st_mode & 0o777 == 0o600)
kept = backup.read_text()
pairing.PairedDevice.load("beef").save()
pairing.migrate_stored_grants()
check("the first backup is never replaced", backup.read_text() == kept)
check("it is not listed as a device", [d.fingerprint for d in pairing.PairedDevice.list_all()] == ["beef"])
perms.set_mode(pairing.PairedDevice.load("beef"), "photos", "allow")
check("a photos choice made afterwards is not undone by the old videos value",
      perms.mode_of(pairing.PairedDevice.load("beef"), "photos") == "allow")
for broken in ({"perm_schema": 2}, {"perm_schema": 2, "permissions": []}, {"perm_schema": 3, "permissions": {}},
               {"perm_schema": "2", "permissions": {}}):
    check(f"an incomplete or unknown record {broken} refuses everything", set(modes(load(**broken)).values()) == {"deny"})
for stage in ("replace", "fdopen"):
    backup.unlink(missing_ok=True)
    path.write_text(json.dumps(base | {"permissions": {"sms": "deny"}}))
    real = getattr(os, stage)
    setattr(os, stage, lambda *a, **k: (_ for _ in ()).throw(OSError("killed")))
    try:
        pairing.PairedDevice.load("beef").save()
    except OSError:
        pass
    finally:
        setattr(os, stage, real)
    intact = json.loads(path.read_text())["permissions"] == {"sms": "deny"}
    pairing.migrate_stored_grants()
    check(f"interrupted at {stage}: the old record survives and the next run finishes the job",
          intact and json.loads(path.read_text())["perm_schema"] == 2
          and perms.mode_of(pairing.PairedDevice.load("beef"), "sms") == "deny")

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
