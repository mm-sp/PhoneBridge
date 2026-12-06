#!/usr/bin/env python3
"""Phone permission choices and the one-time migration, on the JVM. Run directly."""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import re
import sys
import tempfile
from pathlib import Path

import _kotlin as K

HERE = Path(__file__).resolve().parent
access = (K.ANDROID_SRC / "PcAccess.kt").read_text()
features = re.findall(r'"([a-z_]+)" to "', access.split("val FEATURES = linkedMapOf(")[1].split("\n    )")[0])
tc = K.find()
with tempfile.TemporaryDirectory() as tmp:
    built = K.compile_pure(tc, ["PermissionSetup.kt"], Path(tmp) / "out", harness=[HERE / "permsetup/Harness.kt"])
    result = K.run(tc, Path(tmp) / "out", "HarnessKt", [",".join(features)]) if built.ok else None
lines = result.stdout.splitlines() if result else []
print("\n".join(lines) if lines else (result or built).stderr[-1500:])
defaults = access.split("private val DEFAULTS = mapOf(")[1].split(")\n")[0]
privacy = (K.ANDROID_SRC / "Privacy.kt").read_text()
extra = {
    "every permission has a default and none is Always": all(f'"{f}" to Mode.' in defaults for f in features)
    and "Mode.ALLOW" not in defaults and "?: Mode.DENY" in access,
    "sharing switches are off until chosen": '"notif_enabled", false' in privacy and '"clip_enabled", false' in privacy,
    "migration runs before the service or the screen reads settings":
        all("PcAccess.migrate(this)" in (K.ANDROID_SRC / n).read_text() for n in ("BridgeService.kt", "MainActivity.kt")),
}
for label, ok in extra.items():
    print(("  ok " if ok else "  FAIL ") + label)
passed = sum(line.startswith("  ok") for line in lines) + sum(extra.values())
failed = sum(line.startswith("  FAIL") for line in lines) + len(extra) - sum(extra.values()) + (not lines)
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
