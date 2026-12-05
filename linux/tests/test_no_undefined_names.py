#!/usr/bin/env python3
"""No module of the PC app uses a name that nothing defines (a NameError waiting on a rarely taken path).
Run directly: `python3 tests/test_no_undefined_names.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import ast
import builtins
import symtable
import sys
from pathlib import Path

PC = Path(__file__).resolve().parents[1] / "phonebridge"
ALWAYS = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__spec__", "__package__", "__path__"}


def undefined(source: str, name: str) -> list[str]:
    top = symtable.symtable(source, name, "exec")
    defined = ALWAYS | {s.get_name() for s in top.get_symbols() if s.is_assigned() or s.is_imported() or s.is_namespace()}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Global):
            defined |= set(node.names)
    found = []

    def walk(table):
        for s in table.get_symbols():
            if s.is_referenced() and (s.is_global() or table is top) and not s.is_free() and s.get_name() not in defined:
                found.append(f"{name}: {table.get_name()}: {s.get_name()}")
        for child in table.get_children():
            walk(child)

    walk(top)
    return found


control = undefined("def f():\n    return missing.thing\n", "control")
bad = [line for path in sorted(PC.rglob("*.py")) for line in undefined(path.read_text(), str(path.relative_to(PC)))]
for line in bad:
    print("  " + line)
ok = (control == ["control: f: missing"], not bad)
print("  ok " if ok[0] else " FAIL", "the check finds an undefined name")
print("  ok " if ok[1] else " FAIL", "the PC app has none")
print(f"{sum(ok)} passed, {2 - sum(ok)} failed")
sys.exit(0 if all(ok) else 1)
