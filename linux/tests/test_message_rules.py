#!/usr/bin/env python3
"""Every message either side sends or handles has a rule, and one without a rule is refused.
Run: `python3 tests/test_message_rules.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "linux"))

from phonebridge import app, pairing, transport  # noqa: E402
from phonebridge.security import permissions  # noqa: E402
from phonebridge.security import capabilities  # noqa: E402

PASS = FAIL = 0
KT = ROOT / "android/app/src/main/java/dev/phonebridge"
TYPE = r"[a-z_]+\.[a-z_]+|ping|pong|error|wake|unlock|lock|copy"


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def block(source: str, start: str, end: str) -> str:
    i = source.index(start)
    return source[i:source.index(end, i + len(start))]


def quoted(text: str) -> set:
    return set(re.findall(rf'"({TYPE})"', text))


# the phone
generator = ROOT / "tools/gen_permissions.py"
check("both generated tables match protocol/permissions.json",
      subprocess.run([sys.executable, str(generator), "--check"]).returncode == 0)
registry = json.loads((ROOT / "protocol/permissions.json").read_text())


def phone_rule(type_: str) -> bool:
    return type_ in registry["phone"]["messages"] or type_ in registry["phone"]["exempt"]


spec = importlib.util.spec_from_file_location("gen_permissions", generator)
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)
bad = Path(tempfile.mkdtemp()) / "permissions.json"
twice = (ROOT / "protocol/permissions.json").read_text().replace('"files.get": "files_download",', '"files.get": "files_download", "files.get": "apps",')
bad.write_text(twice)
gen.SOURCE = bad
try:
    gen.load()
    check("a type listed twice is refused", False)
except ValueError:
    check("a type listed twice is refused", True)
check("a message mapped to a name nobody declared would be caught",
      set(registry["phone"]["messages"].values()) <= {p[0] for p in registry["phone"]["permissions"]})


dispatch = block((KT / "BridgeService.kt").read_text(), "private fun dispatchAllowed(", "else -> Log.i(TAG, \"unhandled")
handled = set()
for line in dispatch.splitlines():
    if re.match(r'            "[^>]*->', line):
        handled |= quoted(line.split("->")[0])
check("the phone's dispatcher was read", len(handled) > 30)
check(f"every type the phone handles has a rule {sorted(t for t in handled if not phone_rule(t))}",
      all(map(phone_rule, handled)))
check("a made-up type has none on the phone", not phone_rule("system.run") and not phone_rule("file.chunk"))
check("the phone refuses before it dispatches",
      "if (!PcAccess.hasRule(type))" in block((KT / "BridgeService.kt").read_text(), "private fun dispatch(c",
                                             "PcAccess.featureFor(type)"))

# the PC
sources = "".join(p.read_text() for p in (ROOT / "linux/phonebridge").rglob("*.py"))
pc_handles = set(app.PHONE_MESSAGE_TYPES) | quoted(block((ROOT / "linux/phonebridge/pc_control.py").read_text(),
                                                        "for type_, handler, cap in", "server.on_connection_change("))
pc_handles -= set(capabilities.PC_CAPS)   # the same table names the capability each needs; those are not messages
pc_handles |= set(re.findall(rf'server\.on\("({TYPE})"', sources)) | {"sync.command", "sync.ack"}
check(f"every type the PC handles has a rule {sorted(t for t in pc_handles if not permissions.has_rule(t))}",
      len(pc_handles) > 40 and all(map(permissions.has_rule, pc_handles)))
phone_sends = set()
for path in KT.glob("*.kt"):
    phone_sends |= set(re.findall(rf'\bsend\w*\(\s*"({TYPE})"', path.read_text()))
check(f"every type the phone sends has a rule on the PC {sorted(t for t in phone_sends if not permissions.has_rule(t))}",
      len(phone_sends) > 30 and all(map(permissions.has_rule, phone_sends)))

audits: list = []
server = SimpleNamespace(audit=lambda *a, **k: audits.append(k))
conn = SimpleNamespace(fingerprint="beef")


def authorize(type_: str) -> bool:
    envelope = SimpleNamespace(type=type_, payload={}, re=None, req=None)
    return asyncio.run(transport.ControlChannelServer._authorize(server, conn, envelope))


pairing.PairedDevice("beef", "Pixel", b"k" * 32).save()
check("the PC refuses and records a type with no rule",
      authorize("system.run") is False and audits[-1]["reason"] == "unmapped")
check("housekeeping still passes", authorize("identity.rotated") and authorize("session.end"))

print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
