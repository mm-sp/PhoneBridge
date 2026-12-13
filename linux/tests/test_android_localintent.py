#!/usr/bin/env python3
"""LocalIntent: what counts as the owner's own press, and what cannot create one. The token rules run on the JVM; the
rest reads the app's sources. Run directly."""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import re
import sys
import tempfile
from pathlib import Path

import _kotlin as K

HERE = Path(__file__).resolve().parent
SRC = K.ANDROID_SRC
PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


tc = K.find()
with tempfile.TemporaryDirectory() as tmp:
    built = K.compile_pure(tc, ["LocalIntent.kt"], Path(tmp) / "out", harness=[HERE / "localintent/Harness.kt"])
    result = K.run(tc, Path(tmp) / "out", "HarnessKt", []) if built.ok else None
lines = result.stdout.splitlines() if result else []
print("\n".join(lines) if lines else (result or built).stderr[-1500:])
PASS += sum(line.startswith("  ok") for line in lines)
FAIL += sum(line.startswith("  FAIL") for line in lines) + (not lines)


def read(name):
    return (SRC / name).read_text()


def body(source, start, end):
    i = source.index(start)
    return source[i:source.index(end, i + len(start))]


core, gate = read("LocalIntent.kt"), read("LocalIntentGate.kt")
code = re.sub(r"/\*.*?\*/|//[^\n]*", "", core, flags=re.S)

# test_local_intent_not_creatable_from_intent
check("a token is not Parcelable, Serializable or an Intent extra", not re.search(r"Parcelable|Serializable|Bundle|(?<![A-Za-z])Intent\b|putExtra", code))
check("its constructor is internal to the app", "class LocalIntent internal constructor(" in core)
mint = [n.name for n in SRC.glob("*.kt") if re.search(r"\bLocalIntent\(", n.read_text()) and n.name != "LocalIntent.kt"]
check(f"nothing else constructs one {mint}", not mint)
check("the only LocalIntents instance is the gate's", [n.name for n in SRC.glob("*.kt") if "LocalIntents(" in re.sub(r"//[^\n]*", "", n.read_text())
                                                     and n.name != "LocalIntent.kt"] == ["LocalIntentGate.kt"])
makers = [n.name for n in SRC.glob("*.kt") if "LocalIntentGate.click(" in n.read_text() or "Ui.localClick(" in n.read_text() or "fun localClick(" in n.read_text()]
check(f"only the app's own screens ask for one {sorted(makers)}",
      set(makers) <= {"MainActivity.kt", "SecurityPanel.kt", "PermissionScreen.kt", "Ui.kt", "LocalIntentGate.kt"})
entry = body(read("MainActivity.kt"), "override fun onCreate(", "override fun onResume(")
check("a launch (onCreate, onNewIntent) never creates one", "localClick" not in entry and "LocalIntentGate.click" not in entry)
check("an external pb_origin is ignored", "EXTRA_ORIGIN" in entry and "Origin.AUTO.wire" in entry)

# test_notification_action_does_not_create_intent
for name in ("PcAccessReceiver.kt", "BootReceiver.kt", "NotificationRelay.kt", "BridgeService.kt", "PendingPrompts.kt"):
    path = SRC / name
    if path.exists():
        text = re.sub(r"//[^\n]*", "", path.read_text())
        mentions = [m for m in re.findall(r"LocalIntent\w*|localClick", text)]
        allowed = {"LocalIntent", "emergencyDisconnect"}
        check(f"{name} cannot create one (it only passes one on where a press made it)", "LocalIntentGate.click" not in text and "localClick" not in text
              and not re.search(r"LocalIntents\(|LocalIntent\(", text))

# the actions that need a press take one: the type makes a call without one a compile error
signatures = {
    "Pairing.kt": "fun setPaused(ctx: Context, paused: Boolean, by: LocalIntent)",
    "BridgeService.kt": "fun emergencyDisconnect(by: LocalIntent)",
    "Connection.kt": "fun approve(ctx: android.content.Context, shown: RelayApproval.Proposal, allowPrivate: Boolean, by: LocalIntent)",
    "PcAccess.kt": "fun setModes(ctx: Context, chosen: Map<String, Mode>, by: LocalIntent)",
}
for name, sig in signatures.items():
    check(f"{sig.split('(')[0].removeprefix('fun ')} requires a LocalIntent", sig in read(name))
check("removing remote access requires one", "fun removeByOwner(ctx: android.content.Context, by: LocalIntent)" in read("Connection.kt"))
check("each of them uses the token up", all(read(n).count("LocalIntentGate.consume(") >= 1 for n in ("Pairing.kt", "Connection.kt", "PcAccess.kt")))
check("the permission write is private: no way around the press", "private fun write(ctx: Context, feature: String, mode: Mode)" in read("PcAccess.kt"))
calls = {}
for path in SRC.glob("*.kt"):
    text = path.read_text()
    for pattern in ("Store.setPaused(", "PcAccess.setMode(", "PcAccess.setModes(", "emergencyDisconnect(", "Relay.approve(", "Relay.removeByOwner("):
        if pattern in text and not re.search(r"fun " + re.escape(pattern[:-1].split(".")[-1]), text.split(pattern)[0][-60:]):
            calls.setdefault(pattern, set()).add(path.name)
check("they are called only from the app's own screens", all(v <= {"MainActivity.kt", "SecurityPanel.kt", "PermissionScreen.kt", "BridgeService.kt", "Connection.kt", "PcAccess.kt"}
                                                              for v in calls.values()))
check("the protocol handlers never call them", not any("BridgeService.kt" in v and k not in ("Store.setPaused(",) for k, v in calls.items() if k != "emergencyDisconnect("))
check("the pause flag is written without a press in one place only (a new pairing)",
      sum(len(re.findall(r'putBoolean\("paused"', read(n))) for n in [p.name for p in SRC.glob("*.kt")]) == 2 and "fun resumeForNewPairing" in read("Pairing.kt"))
check("a remote disconnect or the service's connect action no longer writes the flag",
      "Store.setPaused" not in body(read("BridgeService.kt"), "ACTION_CONNECT ->", "ACTION_UNPAIR"))
check("a refused press is audited with its reason", "local_intent.refused" in gate and "intents.consume(token)" in gate)
check("the activity tells the gate when it comes to the front and leaves", "LocalIntentGate.enter(this)" in read("MainActivity.kt") and "LocalIntentGate.leave(this)" in read("MainActivity.kt"))
check("a dialog's own window focus is the one that counts", "decorView?.hasWindowFocus()" in gate and "Ui.localClick(act, dialog.window)" in read("PermissionScreen.kt"))
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
