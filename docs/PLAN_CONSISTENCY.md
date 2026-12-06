# Plan-consistency check (release gate 21)

The security remediation plan is private and is not in this repository. `linux/tests/test_plan_consistency.py` compares
the code with it without copying it:

    PHONEBRIDGE_PRIVATE_PLAN=/path/to/the/plan.md python3 linux/tests/test_plan_consistency.py

* It reads from the plan only the gate numbers and the test names written in backticks in the gate table.
* `linux/tests/plan_gates.json` (this repository's own words) says which test files carry each gate. Every gate must
  have evidence mapped, or be marked external (needs a person or a device), and every mapped file must exist.
* Every test name the plan requires must exist in `linux/tests`. A name that does not is listed (gate number and
  identifier only) and the run exits 1.
* Without the plan the comparison is **not run**; the script says so and checks only the mapping (exit 0 if consistent,
  so the strict suite can include it; with `--require-plan` it exits 3 instead). That is not a pass of gate 21.

Gate 21 passes only when the run **with the plan** exits 0: every gate mapped and every test name it requires present.
