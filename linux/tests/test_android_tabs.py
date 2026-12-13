"""The phone has no terminal: no tab, no screen, no path for its output (PanelCatalog.kt and its use).
Run directly: `python3 tests/test_android_tabs.py`"""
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
    built = K.compile_pure(tc, ["PanelCatalog.kt"], Path(tmp) / "out", harness=[HERE / "tabs/TabsHarness.kt"])
    result = K.run(tc, Path(tmp) / "out", "TabsHarnessKt", []) if built.ok else None
    lines = [x for x in (result.stdout.splitlines() if result else []) if x.startswith("  ")]
    check("PanelCatalog.kt compiles and its harness runs", bool(result and result.ok and lines))
    for line in lines:
        check(line[6:].strip(), line.startswith("  ok"))

code = {n: re.sub(r"/\*.*?\*/", "", re.sub(r"//[^\n]*", "", f.read_text()), flags=re.S) for n, f in
        ((f.name, f) for f in K.ANDROID_SRC.glob("*.kt"))}
check("test_android_no_terminal_ui_reachable: no terminal screen exists and nothing sends a terminal request",
      not any("TerminalPanel" in s or "TerminalBuffer" in s or '"pc.term_' in s for s in code.values()))
check("test_android_term_output_not_forwarded: replies reach the tabs only through the catalog's list",
      "in PanelCatalog.TAB_REPLIES ->" in code["BridgeService.kt"])
check("the main screen builds its tabs from the catalog", "PanelCatalog.TITLES.map" in code["MainActivity.kt"])

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
