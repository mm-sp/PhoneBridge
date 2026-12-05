"""The PC's "Disconnect" holds the phone off for ten minutes and never stores a pause (StepAside.kt and its use). The
device procedure of gate 31 is separate. Run directly: `python3 tests/test_android_link_disconnect.py`"""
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
    built = K.compile_pure(tc, ["StepAside.kt"], Path(tmp) / "out", harness=[HERE / "stepaside/AsideHarness.kt"])
    result = K.run(tc, Path(tmp) / "out", "AsideHarnessKt", []) if built.ok else None
    lines = [x for x in (result.stdout.splitlines() if result else []) if x.startswith("  ")]
    check("StepAside.kt compiles and its harness runs", bool(result and result.ok and lines))
    for line in lines:
        check(line[6:].strip(), line.startswith("  ok"))

service = re.sub(r"//[^\n]*", "", (K.ANDROID_SRC / "BridgeService.kt").read_text())
branch = service[service.index('"link.disconnect" -> {'):]
branch = branch[:branch.index("\n            }\n")]
check("test_link_disconnect_does_not_persist_pause: the message never stores a pause",
      "setPaused" not in branch and "stepAside.requested()" in branch and "c.close()" in branch)
pauses = re.findall(r"setPaused\(this, true\)", service)
emergency = service[service.index("fun emergencyDisconnect()"):]
check("the only persistent pause left is the owner's emergency disconnect",
      len(pauses) == 1 and "setPaused(this, true)" in emergency[:emergency.index("\n    }\n")])
loop = service[service.index("private fun connectionLoop()"):service.index("tryOpen(pc)")]
check("test_backoff_blocks_every_reconnect_path: every connection attempt passes the hold, which waking doesn't end",
      "stepAside.remainingMs()" in loop and "continue" in loop[loop.index("stepAside.remainingMs()"):]
      and service.count("stepAside.clear()") == 1 and "ACTION_CONNECT -> { Store.setPaused(this, false); stepAside.clear()" in service)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
