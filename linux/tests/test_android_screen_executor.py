#!/usr/bin/env python3
"""What a PC's screen-sync commands may do on the phone, run on the JVM. Run directly."""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import sys
import tempfile
from pathlib import Path

import _kotlin as K

HERE = Path(__file__).resolve().parent
tc = K.find()
with tempfile.TemporaryDirectory() as tmp:
    built = K.compile_pure(tc, ["SyncCore.kt", "RemoteScreenExecutor.kt"], Path(tmp) / "out",
                           harness=[HERE / "screenexec/Harness.kt"])
    result = K.run(tc, Path(tmp) / "out", "HarnessKt", []) if built.ok else None
lines = result.stdout.splitlines() if result else []
print("\n".join(lines) if lines else (result or built).stderr[-1500:])
sync = (K.ANDROID_SRC / "ScreenSync.kt").read_text()
only = ("executor.execute(c)" in sync and "PcAccess.mode" not in sync.split("private val ports")[0]
        and '"screen_sync" to PcAccess.Mode.ASK' in (K.ANDROID_SRC / "PermissionRegistry.kt").read_text())
print(("  ok " if only else "  FAIL ") + " the phone runs commands through it, and the permission asks by default")
passed = sum(line.startswith("  ok") for line in lines) + only
failed = sum(line.startswith("  FAIL") for line in lines) + (not only) + (not lines)
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
