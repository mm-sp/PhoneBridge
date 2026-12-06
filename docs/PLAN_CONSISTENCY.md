# Plan-consistency check (release gate 21)

The security remediation plan is private and is not in this repository. `linux/tests/test_plan_consistency.py` compares
the code with it without copying it:

    PHONEBRIDGE_PRIVATE_PLAN=/path/to/the/plan.md python3 linux/tests/test_plan_consistency.py

* It reads from the plan only the gate numbers and the test names written in backticks in the gate table.
* `linux/tests/plan_gates.json` (this repository's own words) says which test files carry each gate. Every gate must
  have evidence mapped, or be marked external (needs a person or a device), and every mapped file must exist.
* Every test name the plan requires must exist in `linux/tests`. A name that does not is listed (gate number and
  identifier only) and the run exits 1.
* Without the plan the comparison is **not run** and the exit status is 3, never 0. `--schema-only` checks just the
  mapping and exits 0 when it is consistent.

Exit 0 therefore means: the plan was supplied, every gate is mapped, and every test it names exists.
