#!/usr/bin/env python3
"""Remote paths (mobile data, VPN, relay) get a lower video bitrate cap (VideoPolicy.kt on the JVM) and Video.kt uses it.
Run directly: `python3 tests/test_android_video_policy.py`"""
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
    built = K.compile_pure(tc, ["VideoPolicy.kt"], Path(tmp) / "out", harness=[HERE / "videopolicy/Harness.kt"])
    check("VideoPolicy.kt compiles on the JVM", built.ok)
    result = K.run(tc, Path(tmp) / "out", "HarnessKt", []) if built.ok else None
    lines = [x for x in (result.stdout.splitlines() if result else []) if "policy:" in x]
    if not (result and result.ok):
        print((result or built).stderr[-1500:])
    for line in lines:
        check(line.split("policy:", 1)[1].strip(), line.startswith("  ok"))
    check("the harness ran its cases", len(lines) >= 14)

video = (K.ANDROID_SRC / "Video.kt").read_text()
check("the encoder takes its limit from VideoPolicy and the control peer",
      "VideoPolicy.maxBitrate(requestedBitrate, remote)" in video and "controlPeer()" in video)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
