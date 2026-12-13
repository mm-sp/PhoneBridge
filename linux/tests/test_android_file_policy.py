#!/usr/bin/env python3
"""COMMIT-E1: what the PC may reach in the phone's storage (FilePolicy.kt on the JVM) and that Media.kt uses it.
Run directly: `python3 tests/test_android_file_policy.py`"""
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
    built = K.compile_pure(tc, ["FilePolicy.kt"], Path(tmp) / "out", harness=[HERE / "files/Harness.kt"])
    check("FilePolicy.kt compiles on the JVM", built.ok)
    result = K.run(tc, Path(tmp) / "out", "HarnessKt", [tmp]) if built.ok else None
    lines = result.stdout.splitlines() if result else []
    print("\n".join(lines))
    if not (result and result.ok):
        print((result or built).stderr[-800:])
    for group, name in (("hidden", "test_android_hidden_files_unreachable"),
                        ("upload", "test_android_upload_destination_confined")):
        mine = [line for line in lines if f" {group}: " in line]
        check(name, bool(mine) and all(line.startswith("  ok") for line in mine) and bool(result and result.ok))

media = (K.ANDROID_SRC / "Media.kt").read_text()
files = media[media.index("object Files {"):]
check("every PC-supplied path goes through the policy",
      "FilePolicy.requestAllowed(rel)" in files and "FilePolicy.within(" in files)
check("the destination of a file from the PC goes through the policy", "FilePolicy.uploadDir(inbox" in files)
mine = [line for line in lines if " name: " in line]
check("names from the PC are made safe", len(mine) == 6 and all(line.startswith("  ok") for line in mine))
check("a received file is saved under the safe name", 'val name = FilePolicy.safeName(offer.optString("filename", "file"))' in media)
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
