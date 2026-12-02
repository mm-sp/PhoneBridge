#!/usr/bin/env python3
"""Every test file isolates itself from the real home folder before it imports anything of the application.
Run directly: `python3 tests/test_isolation.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import ast
import os
import pwd
import sys
import tempfile
from pathlib import Path

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


real = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
check("HOME is not the account's home", Path.home().resolve() != real)
check("temporary files go into the throw-away folder", tempfile.gettempdir().startswith(os.environ["PHONEBRIDGE_TEST_ROOT"]))
check("the desktop's D-Bus is out of reach", os.environ["DBUS_SESSION_BUS_ADDRESS"].endswith("/no-bus"))


def imports(node):
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    return [node.module or ""] if isinstance(node, ast.ImportFrom) else []


late = []
for path in sorted(Path(__file__).parent.glob("test_*.py")):
    names = [n for node in ast.parse(path.read_text()).body for n in imports(node)]
    order = [i for i, n in enumerate(names) if n.split(".")[0] == "phonebridge"]
    if "_home" not in names or (order and names.index("_home") > order[0]):
        late.append(path.name)
check(f"every test file imports _home first (not: {late})", not late)
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
