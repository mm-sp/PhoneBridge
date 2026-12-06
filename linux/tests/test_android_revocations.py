#!/usr/bin/env python3
"""Withdrawing a permission on the phone ends the work resting on it. The lifecycle itself is tested in
test_android_leases.py (JVM); this checks that the transfer code, capture, camera, the permission switch, "Disconnect
now", unpairing, key changes and the end of a session all go through the one registry. Run directly."""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import re
import sys

import _kotlin as K

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def code(name):
    return re.sub(r"/\*.*?\*/|//[^\n]*", "", (K.ANDROID_SRC / f"{name}.kt").read_text(), flags=re.S)


src = {name: code(name) for name in ("Media", "PcAccess", "BridgeService", "Video")}
everything = "".join(code(p.stem) for p in K.ANDROID_SRC.glob("*.kt"))
check("the old ticket class is gone", "Revocations" not in everything and not (K.ANDROID_SRC / "Revocations.kt").exists())
check("transfers in both directions take a lease", src["Media"].count("leases.register(") == 2 and "LeaseKind.FILE_OUT" in src["Media"]
      and "LeaseKind.FILE_IN" in src["Media"] and src["Media"].count("leases.finish(ticket)") == 2)
check("a refused lease means the transfer does not start", src["Media"].count("catch (e: LeaseRejected)") == 2)
check("a transfer checks its lease while it runs", "if (!ticket.alive)" in src["Media"])
check("capture and the camera take a lease and give it back", "LeaseKind.SCREEN_CAPTURE" in src["Video"] and "LeaseKind.WEBCAM" in src["Video"]
      and src["Video"].count("leases.finish(") == 2)
check("switching a permission to Deny reaches the running work",
      "if (mode == Mode.DENY) BridgeService.instance?.onWithdrawn(feature)" in src["PcAccess"]
      and 'leases.revoke(feature, "permission_changed")' in src["BridgeService"])
check("...including screen capture and the camera, each by its own permission",
      'if (feature == "screen") main.post { video.stopMirror() }' in src["BridgeService"]
      and 'if (feature == "webcam") main.post { video.endWebcam(' in src["BridgeService"])
service = src["BridgeService"]
for label, needle in (("\"Disconnect now\"", 'leases.revokeAll("lockdown")'), ("unpairing", 'leases.revokeAll("unpaired")'),
                      ("stopping the service", 'leases.revokeAll("service_stopped")'),
                      ("the end of a session", 'leases.revokeSession(it, "disconnected")'),
                      ("a session replaced by another", 'leases.revokeSession(it, "session_replaced")')):
    check(f"{label} ends the leases", needle in service)
check("either side's new identity key ends the PC's leases", service.count('leases.revokeDevice(connectedTo, "identity_rotated")') == 2)
check("the old session's leases end before the new session is current",
      service.index('"session_replaced"') < service.index("conn = c"))
check("a lease is registered only for the session that asked", all("session?.sessionId" in src[n] for n in ("Media", "Video")))
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
