#!/usr/bin/env python3
"""Gate 21: does the code carry what the private remediation plan requires? Local only.

The plan is private and is never copied into the repository. Supply it at run time:

    PHONEBRIDGE_PRIVATE_PLAN=/path/to/plan.md python3 tests/test_plan_consistency.py

What is read from it: the identifiers of the gates (GATE-nn) and, per gate, the test names written in `backticks`.
What is checked: every such test name is defined by a test in this repository, and every gate has automated evidence
mapped in tests/plan_gates.json (this repository's own words: gate number, a title, the test files that carry it).
What is printed: gate numbers and test identifiers only, never the plan's sentences. Exit 0 only if nothing is missing.
Without the plan the comparison is NOT RUN and says so: only the repository's own schema is checked (exit 0 if it is
consistent, so the strict suite, which has no plan, can run it; with `--require-plan` the same situation exits 3).
That exit 0 is NOT a pass of gate 21. Exit 1: something required is missing.
"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
schema = json.loads((HERE / "plan_gates.json").read_text(encoding="utf-8"))
corpus = {p.name: p.read_text(encoding="utf-8", errors="replace") for p in list(HERE.rglob("*.py")) + list(HERE.rglob("*.kt"))}
problems: list[str] = []
notes: list[str] = []


def say(label, ok):
    print(f"  {'ok ' if ok else 'FAIL'} {label}")
    if not ok:
        problems.append(label)


print("the schema")
gates = schema["gates"]
say(f"it lists {schema['count']} gates, numbered 1 to {schema['count']}, once each", sorted(int(g) for g in gates) == list(range(1, schema["count"] + 1)))
for number, entry in sorted(gates.items(), key=lambda kv: int(kv[0])):
    files = entry.get("tests", [])
    if entry.get("external"):
        print(f"  --  gate {number}: external ({entry['external']}) - not automatable here")
        continue
    say(f"gate {number}: {len(files)} evidence file(s), all present", bool(files) and all(f in corpus for f in files))

if "--schema-only" in sys.argv:
    print(f"{len(gates)} gates mapped; {len(gates) - len(problems)} passed, {len(problems)} failed")
    sys.exit(1 if problems else 0)

plan_path = os.environ.get("PHONEBRIDGE_PRIVATE_PLAN")
print("the plan")
if not plan_path or not Path(plan_path).is_file():
    print("  NOT RUN  the private plan was not supplied (PHONEBRIDGE_PRIVATE_PLAN): the comparison is not made")
    print(f"{len(gates)} gates mapped; {len(gates) - len(problems)} passed, {len(problems)} failed (the comparison with the plan was NOT RUN)")
    sys.exit(3 if "--require-plan" in sys.argv and not problems else (1 if problems else 0))   # the strict suite runs this without the plan
plan = Path(plan_path).read_text(encoding="utf-8", errors="replace")
rows = {int(m.group(1)): m.group(0) for m in re.finditer(r"^\| GATE-(\d{2}) \|.*$", plan, re.M)}
say(f"the plan has {schema['count']} gates, as the schema does", sorted(rows) == list(range(1, schema["count"] + 1)))
every_test = set()
for text in corpus.values():
    every_test |= set(re.findall(r"\b(test_[a-z0-9_]+)\b", text))
named_total = 0
for number, row in sorted(rows.items()):
    names = sorted(set(re.findall(r"`(test_[a-z0-9_]+)`", row)))
    named_total += len(names)
    gone = [n for n in names if n not in every_test]
    say(f"gate {number}: {len(names) - len(gone)} of {len(names)} named tests exist" + (f"; missing: {', '.join(gone)}" if gone else ""), not gone)
print(f"{named_total} test names read from the plan; {len(problems)} failed")
sys.exit(1 if problems else 0)
