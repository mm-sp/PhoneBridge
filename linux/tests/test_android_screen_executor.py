#!/usr/bin/env python3
"""What a PC's screen-sync commands may do on the phone, run on the JVM. Run directly."""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import sys
import tempfile
from pathlib import Path

import _kotlin as K

HERE = Path(__file__).resolve().parent
tc = K.find()
with tempfile.TemporaryDirectory() as tmp:
    built = K.compile_pure(tc, ["SyncCore.kt", "RemoteScreenExecutor.kt"], Path(tmp) / "out",
                           harness=[HERE / "screenexec/Harness.kt"])
    result = K.run(tc, Path(tmp) / "out", "HarnessKt", []) if built.ok else None
lines = result.stdout.splitlines() if result else []
print("\n".join(lines) if lines else (result or built).stderr[-1500:])
sync = (K.ANDROID_SRC / "ScreenSync.kt").read_text()
only = ("executor.execute(c)" in sync and "PcAccess.mode" not in sync.split("private val ports")[0]
        and '"screen_sync" to PcAccess.Mode.ASK' in (K.ANDROID_SRC / "PermissionRegistry.kt").read_text())
print(("  ok " if only else "  FAIL ") + " the phone runs commands through it, and the permission asks by default")
import json
import re
reg = json.loads((K.ANDROID_SRC.parents[6] / "protocol/permissions.json").read_text())["phone"]
video_types = sorted(t for t in set(reg["messages"]) | set(reg["exempt"]) if t.startswith(("mirror.", "webcam.")))
rules = {"mirror.start": "screen", "mirror.input": "remote_control", "webcam.start": "webcam", "webcam.switch": "webcam"}
stops = {"mirror.stop", "webcam.stop"}
paths = (all(reg["messages"].get(t) == f for t, f in rules.items()) and all(t in reg["exempt"] for t in stops)
         and set(video_types) == set(rules) | stops)
print(("  ok " if paths else "  FAIL ") + f" every mirror and webcam message has an explicit rule: {video_types}")
service = re.sub(r"//[^\n]*", "", (K.ANDROID_SRC / "BridgeService.kt").read_text())
callers = {n: len(re.findall(r"video\.(startWebcam|switchWebcam|requestMirror|requestAppStream)\(", re.sub(r"//[^\n]*", "", (K.ANDROID_SRC / n).read_text())))
           for n in [p.name for p in K.ANDROID_SRC.glob("*.kt")]}
callers = {n: c for n, c in callers.items() if c}
gate = service[service.index("private fun dispatch(c: Connection"):service.index("private fun dispatchAllowed(")]
entry = (set(callers) == {"BridgeService.kt", "ScreenSync.kt"} and "PcAccess.featureFor(type)" in gate and "PcAccess.Mode.DENY -> deny(feature, env)" in gate
         and gate.index("PcAccess.hasRule(type)") < gate.index("PcAccess.featureFor(type)") < gate.index("PcAccess.Mode.ALLOW -> dispatchAllowed(c, env)"))
print(("  ok " if entry else "  FAIL ") + " capture and camera start only from the permission-checked dispatcher or the executor's port")
ports = re.sub(r"//[^\n]*", "", (K.ANDROID_SRC / "ScreenSync.kt").read_text())
route = "requestMirror" in ports and "video.requestMirror" in ports and "video.startWebcam" not in ports
print(("  ok " if route else "  FAIL ") + " the executor reaches capture only through requestMirror (the same permission and Android consent), never the camera")
independent = ('"webcam"' in (K.ANDROID_SRC / "Video.kt").read_text() and 'feature == "webcam"' in service and 'feature == "screen"' in service
               and "stopAll" not in service[service.index("fun onWithdrawn("):service.index("fun emergencyDisconnect(")])
print(("  ok " if independent else "  FAIL ") + " screen and camera are withdrawn separately")
passed = sum(line.startswith("  ok") for line in lines) + only + paths + entry + route + independent
failed = sum(line.startswith("  FAIL") for line in lines) + (not only) + (not lines) + (not paths) + (not entry) + (not route) + (not independent)
print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
