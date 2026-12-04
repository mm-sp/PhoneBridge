#!/usr/bin/env python3
"""The phone's open Allow/Deny questions (PendingPrompts.kt), run on a JVM, and where the app shows them."""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401
import tempfile
from pathlib import Path

import _kotlin as K

HERE = Path(__file__).resolve().parent
APP = HERE.parents[1] / "android/app/src/main/java/dev/phonebridge"
PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = PASS + bool(cond), FAIL + (not cond)
    print(("  ok  " if cond else " FAIL ") + label)


def main():
    try:
        tc = K.find()
    except K.ToolchainError as exc:
        print(f"SKIP: {exc}")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        built = K.compile_pure(tc, ["PendingPrompts.kt"], out, harness=[HERE / "files/PendingPromptsHarness.kt"])
        check("PendingPrompts.kt compiles on the JVM", built.ok)
        run = K.run(tc, out, "PendingPromptsHarnessKt", []) if built.ok else None
        got = dict(line.split(" ", 1) for line in (run.stdout if run else "").splitlines() if " " in line)
    for name, value, label in (("SAME", "true 100", "asking again neither doubles the question nor extends it"),
                               ("LIVE", "files_upload,hotspot#1", "open questions are listed, oldest first"),
                               ("ANSWER", "true true", "an answer in time is taken"),
                               ("TWICE", "false", "only once"),
                               ("UNKNOWN", "false", "an unknown question allows nothing"),
                               ("LATE", "false 0", "a tap at or after the deadline allows nothing"),
                               ("CANCEL", "true false false", "a changed permission ends its own questions only"),
                               ("ALL", "true 0", "a lost link ends every question"),
                               ("QUIET_AFTER_NO", "true", "after a Deny it isn't asked again at once"),
                               ("QUIET_ENDS", "true", "…and can be asked again later"),
                               ("QUIET_AFTER_SILENCE", "true", "no answer also quietens it"),
                               ("CHANGE_ASKS_AGAIN", "true", "changing the setting asks afresh"),
                               ("NO_QUIET_AFTER_YES", "true", "a yes does not quieten"),
                               ("NO_QUIET_AFTER_LOST_LINK", "true", "nor does a lost link"),
                               ("CAP", "5", "only five questions can be open at once")):
        check(label, got.get(name) == value)
    app = (APP / "MainActivity.kt").read_text()
    service = (APP / "BridgeService.kt").read_text()
    check("the app shows the waiting question with the PC, the request, how long Allow lasts and how to undo it",
          all(s in app for s in ("PC: $pc", "Wants: ", "Allow lasts: ", "To take it back", "Expires in")))
    check("a launch is forwarded to the PC only after an unobscured touch, whatever the intent says",
          "forwardOnTouch = origin == Origin.USER" in app and "FLAG_WINDOW_IS_OBSCURED" in app
          and "sync.onUserOpenedApp(origin)\n        else" not in app)
    info = (APP / "DeviceInfo.kt").read_text()
    basic = info[:info.index("if (!detailed) {")]
    check("without the Device details permission no network name, carrier, custom name or storage is collected",
          all(k not in basic for k in ('"wifi_ssid"', '"carrier"', '"storage_total"', '"ram_total"', '"sim_state"'))
          and 'if (detailed) runCatching {\n            Settings.Global' in basic)
    check("a lost link cancels what is waiting", "PcAccess.prompts.cancel()" in service)
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


raise SystemExit(main())
