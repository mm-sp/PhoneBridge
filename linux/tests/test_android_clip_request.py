#!/usr/bin/env python3
""""Get PC clipboard" on the phone: ClipRequest.kt on the JVM, and how BridgeService uses it.
Run directly: `python3 tests/test_android_clip_request.py`"""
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
    built = K.compile_pure(tc, ["ClipRequest.kt"], Path(tmp) / "out", harness=[HERE / "cliprequest/ClipHarness.kt"])
    check("ClipRequest.kt compiles on the JVM", built.ok)
    result = K.run(tc, Path(tmp) / "out", "ClipHarnessKt", []) if built.ok else None
    lines = result.stdout.splitlines() if result and result.ok else []
    if not lines:
        print((result or built).stderr[-1500:])
    for line in lines:
        check(line[7:], line.startswith("  ok"))
    check("all 9 cases ran", len(lines) == 9)

service = (K.ANDROID_SRC / "BridgeService.kt").read_text()
got = service[service.index("private fun onPcClipboard"):service.index("private fun setClipboardFromPc")]
check("the reply is matched before anything else happens", got.index("clipRequest.take(") < got.index("p.optString(\"state\")"))
check("the text is never logged or recorded", "Log." not in got and '"result" to state' in got and "to text" not in got)
check("the only caller of the request is the button",
      sum(f.read_text().count("requestPcClipboard()") for f in K.ANDROID_SRC.glob("*.kt")) == 2
      and "requestPcClipboard()" in (K.ANDROID_SRC / "MainActivity.kt").read_text())
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
