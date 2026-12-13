#!/usr/bin/env python3
"""Text typed on the phone for the PC is cut into messages without breaking a character. Run directly."""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import sys
import tempfile
from pathlib import Path

import _kotlin as K

HERE = Path(__file__).resolve().parent
tc = K.find()
with tempfile.TemporaryDirectory() as tmp:
    built = K.compile_pure(tc, ["FrameLimit.kt"], Path(tmp) / "out", harness=[HERE / "typed/Harness.kt"])
    result = K.run(tc, Path(tmp) / "out", "HarnessKt", []) if built.ok else None
lines = result.stdout.splitlines() if result else []
print("\n".join(lines) if lines else (result or built).stderr[-800:])
passed = sum(line.startswith("  ok") for line in lines)
used = "typedPieces(part)" in (K.ANDROID_SRC / "PcPanels.kt").read_text()
print(("  ok " if used else "  FAIL ") + " the keyboard tab sends text through it")
passed, total = passed + used, len(lines) + 1
ok = passed == total and total == 6
print(f"{passed} passed, {max(total, 6) - passed} failed")
sys.exit(0 if ok else 1)
