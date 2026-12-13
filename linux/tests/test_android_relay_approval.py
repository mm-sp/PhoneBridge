#!/usr/bin/env python3
"""Remote access is the phone owner's choice: RelayApproval.kt on the JVM, and that nothing else decides which relay is
used. Run directly: `python3 tests/test_android_relay_approval.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import re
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
    built = K.compile_pure(tc, ["RelayApproval.kt", "RelayAddressPolicy.kt"], Path(tmp) / "out",
                           harness=[HERE / "relayauth/ApprovalHarness.kt"])
    check("RelayApproval.kt compiles on the JVM", built.ok)
    result = K.run(tc, Path(tmp) / "out", "ApprovalHarnessKt", []) if built.ok else None
    lines = result.stdout.splitlines() if result else []
    print("\n".join(lines))
    if not (result and result.ok):
        print((result or built).stderr[-1500:])
    check("every approval case holds", len(lines) == 27 and all(line.startswith("  ok") for line in lines)
          and bool(result and result.ok))

src = {p.name: p.read_text() for p in K.ANDROID_SRC.glob("*.kt")}
check("the relay used is set only from the approval",
      not any(re.search(r"Relay\.host\s*=(?!=)", s) for s in src.values()) and "private set" in src["Connection.kt"])
load = src["Connection.kt"][src["Connection.kt"].index("fun load(ctx"):]
load = load[:load.index("host = a?.host")]
check("a 1.4.0 relay found at load is cleared and the clearing is audited, once (only when something was stored)",
      "if (old.all.isNotEmpty())" in load and load.index("clear()") < load.index('"relay.cleared_on_migration"')
      and load.count("relay.cleared_on_migration") == 1)
check("only the Security tab can approve, and only through the owner's own press",
      [n for n, s in src.items() if "Relay.approve(" in s and "fun approve(" not in s] == ["SecurityPanel.kt"]
      and [n for n, s in src.items() if "approval(ctx).approve(" in s] == ["Connection.kt"]
      and "by: LocalIntent" in src["Connection.kt"].split("fun approve(")[1].split(")")[0])
check("what the PC sends goes in as a proposal", "p.opt(\"host\"), p.opt(\"port\"))" in src["BridgeService.kt"])
check("the dialer allows private addresses only as approved", "allowPrivate = Relay.allowPrivate" in src["Connection.kt"])
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
