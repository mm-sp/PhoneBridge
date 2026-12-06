#!/usr/bin/env python3
"""Strict request/reply correlation on the phone (Correlation.kt on a JVM); the PC's twin is test_correlation.py. Run directly."""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import sys
import tempfile
from pathlib import Path

import _kotlin as K

HERE = Path(__file__).resolve().parent
tc = K.find()
with tempfile.TemporaryDirectory() as tmp:
    built = K.compile_pure(tc, ["Correlation.kt"], Path(tmp) / "out", harness=[HERE / "correlation/Harness.kt"])
    result = K.run(tc, Path(tmp) / "out", "HarnessKt", []) if built.ok else None
lines = result.stdout.splitlines() if result else []
print("\n".join(lines) if lines else (result or built).stderr[-2000:])
passed = sum(line.startswith("  ok") for line in lines)
failed = sum(line.startswith("  FAIL") for line in lines) + (not lines)
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
