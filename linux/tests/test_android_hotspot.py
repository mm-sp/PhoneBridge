#!/usr/bin/env python3
"""Hotspot requests from the PC: HotspotPolicy.kt on the JVM, and that Hotspot.kt shares the password only through it.
Run directly: `python3 tests/test_android_hotspot.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import sys
import tempfile
from pathlib import Path

import _kotlin as K

HERE = Path(__file__).resolve().parent
PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


tc = K.find()
with tempfile.TemporaryDirectory() as tmp:
    built = K.compile_pure(tc, ["HotspotPolicy.kt"], Path(tmp) / "out", harness=[HERE / "files/HotspotHarness.kt"])
    check("HotspotPolicy.kt compiles on the JVM", built.ok)
    result = K.run(tc, Path(tmp) / "out", "HotspotHarnessKt", []) if built.ok else None
    lines = result.stdout.splitlines() if result else []
    print("\n".join(lines))
    check("every hotspot rule holds", len(lines) == 12 and all(line.startswith("  ok") for line in lines))

hotspot = (K.ANDROID_SRC / "Hotspot.kt").read_text()
service = (K.ANDROID_SRC / "BridgeService.kt").read_text()
access = (K.ANDROID_SRC / "PcAccess.kt").read_text()
check("the password is written into a message in one place only, behind the policy",
      hotspot.count('put("password"') <= 2 and hotspot.count("credentials(r, ") == 1
      and "HotspotPolicy.mayShare(" in hotspot)
check("an unknown action sends no state", "else -> svc.send(\"hotspot.state\", state(svc))" not in hotspot
      and '"unsupported_action"' in hotspot)
check("starting asks every time", '"hotspot" -> ' not in access and '"sms_send", "call_dial", "hotspot"' in (K.ANDROID_SRC / "PermissionRegistry.kt").read_text())
check("Deny, \"Disconnect now\" and unpairing stop the hotspot", service.count("Hotspot.stopLocal()") >= 3)
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
