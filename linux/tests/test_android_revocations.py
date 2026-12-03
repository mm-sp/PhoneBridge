#!/usr/bin/env python3
"""Withdrawing a permission on the phone ends the work resting on it: Revocations.kt on the JVM, and that the transfer
code, the permission switch and "Disconnect now" use it. Run directly: `python3 tests/test_android_revocations.py`"""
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
    built = K.compile_pure(tc, ["Revocations.kt"], Path(tmp) / "out", harness=[HERE / "files/RevocationsHarness.kt"])
    check("Revocations.kt compiles on the JVM", built.ok)
    result = K.run(tc, Path(tmp) / "out", "RevocationsHarnessKt", []) if built.ok else None
    lines = result.stdout.splitlines() if result else []
    print("\n".join(lines))
    if not (result and result.ok):
        print((result or built).stderr[-800:])
    check("every revocation case holds", len(lines) == 6 and all(line.startswith("  ok") for line in lines))

src = {name: (K.ANDROID_SRC / f"{name}.kt").read_text() for name in ("Media", "PcAccess", "BridgeService")}
check("transfers in both directions take a ticket", src["Media"].count("revocations.open(") == 2
      and "if (!ticket.alive)" in src["Media"])
check("switching a permission to Deny reaches the running work",
      "if (mode == Mode.DENY) BridgeService.instance?.onWithdrawn(feature)" in src["PcAccess"])
check("…including screen capture", 'if (feature == "screen") main.post { video.stopAll() }' in src["BridgeService"])
check("\"Disconnect now\" and unpairing end every transfer", src["BridgeService"].count("revocations.withdraw()") == 2)
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
