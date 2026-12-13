"""An external app opening PhoneBridge sends nothing until the screen is touched (LaunchGate.kt and its use).
Run directly: `python3 tests/test_launch_gate.py`"""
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
    built = K.compile_pure(tc, ["LaunchGate.kt"], Path(tmp) / "out", harness=[HERE / "launchgate/GateHarness.kt"])
    result = K.run(tc, Path(tmp) / "out", "GateHarnessKt", []) if built.ok else None
    lines = [x for x in (result.stdout.splitlines() if result else []) if x.startswith("  ")]
    check("LaunchGate.kt compiles and its harness runs", bool(result and result.ok and lines))
    for line in lines:
        check(line[6:].strip(), line.startswith("  ok"))

app = (K.ANDROID_SRC / "MainActivity.kt").read_text()
code = re.sub(r"//.*", "", app)
sends = [line.strip() for line in code.splitlines() if "Clipboard.sendIfNew" in line]
check("the main screen reads the clipboard on focus only after a touch, on the first touch, and from its button",
      len(sends) == 3 and "if (hasFocus && launchGate.touched) Clipboard.sendIfNew(this)" in sends
      and any("touch.first" in s and "resumed" in s for s in sends)
      and any(s.startswith("val sent =") for s in sends))
check("hiding the screen closes the gate, and obscured touches are marked as such",
      "launchGate.hidden()" in code and "FLAG_WINDOW_IS_OBSCURED != 0" in code)
check("a launch intent is only recorded; the one direct forward is for our own automatic launch",
      "if (origin == Origin.AUTO) BridgeService.instance?.screenSync?.onUserOpenedApp(origin)" in code
      and code.count("onUserOpenedApp(") == 2)
manifest = (HERE.parents[1] / "android/app/src/main/AndroidManifest.xml").read_text()
check("the clipboard-sending activity cannot be started by other apps",
      re.search(r'<activity\s+android:name="\.ClipboardSendActivity"[^>]*android:exported="false"', manifest) is not None)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
