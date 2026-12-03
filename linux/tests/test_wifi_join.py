#!/usr/bin/env python3
"""Joining the phone's hotspot must never put the Wi-Fi password on a command line (visible in `ps` to every local user).
Logic with fakes, plus a real NetworkManager round trip with a throwaway profile (skipped without NetworkManager/nmcli).
Run: python3 tests/test_wifi_join.py"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phonebridge import wifi_join as W  # noqa: E402

PASS = FAIL = 0
SECRET = "pb-Secret-Pa55 word!"


def check(label, cond, extra=""):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label} {extra}")


print("A. logic")
s = W.connection_settings("Hotspot-1", SECRET)
check("WPA-PSK profile with the ssid as bytes", s["802-11-wireless-security"]["key-mgmt"] == "wpa-psk"
      and s["802-11-wireless"]["ssid"] == b"Hotspot-1" and s["802-11-wireless-security"]["psk"] == SECRET)
check("does not auto-connect later on its own", s["connection"]["autoconnect"] is False)

STATE = Path.home() / "hotspot-test" / "hotspot_profile.json"
argvs = []
def run_ok(args, timeout):
    argvs.append(list(args))
    return 0, ""
added = []
ok, msg = W.join("Hotspot-1", SECRET, STATE, run=run_ok, add=lambda st: added.append(st) or "/p/1")
check("join succeeds when the profile is created and activated", ok and "Hotspot-1" in msg, f"({msg})")
check("the password is NOT in any command-line argument", not any(SECRET in " ".join(av) for av in argvs))
check("the password reached NetworkManager through the D-Bus call instead", added and added[0]["802-11-wireless-security"]["psk"] == SECRET)
ident = added[0]["connection"]["uuid"]
check("the profile gets its own UUID, recorded for cleanup", W.recorded(STATE) == ident)
check("…and the record holds no secret and no network name", SECRET not in STATE.read_text() and "Hotspot-1" not in STATE.read_text())
check("nothing is deleted by name", not any(av[:4] == ["nmcli", "connection", "delete", "id"] for av in argvs))
check("activation is by that UUID", argvs[-1] == ["nmcli", "connection", "up", "uuid", ident])
check("the profile is added unsaved, so the password isn't written to disk",
      '"AddConnectionUnsaved"' in Path(W.__file__).read_text())

argvs.clear()
check("cleanup removes exactly that profile", W.cleanup(STATE, run=run_ok)
      and argvs == [["nmcli", "connection", "delete", "uuid", ident]] and not STATE.exists())
argvs.clear()
check("with nothing recorded, cleanup runs no command", W.cleanup(STATE, run=run_ok) and not argvs)

W.join("Hotspot-1", SECRET, STATE, run=run_ok, add=lambda st: "/p/1")
first = W.recorded(STATE)
argvs.clear()
W.join("Hotspot-2", SECRET, STATE, run=run_ok, add=lambda st: "/p/2")
check("a new join removes the previous temporary profile first",
      argvs[0] == ["nmcli", "connection", "delete", "uuid", first] and W.recorded(STATE) != first)

active = lambda uuids, rc=0: (lambda args, t: (rc, "\n".join(uuids)) if "--active" in args else run_ok(args, t))
current = W.recorded(STATE)
check("a profile in use is kept", not W.cleanup_if_inactive(STATE, run=active([current])) and STATE.exists())
check("…and when NetworkManager can't be asked", not W.cleanup_if_inactive(STATE, run=active([], 8)) and STATE.exists())
argvs.clear()
check("once the PC has left the network it is removed", W.cleanup_if_inactive(STATE, run=active(["other-uuid"]))
      and argvs == [["nmcli", "connection", "delete", "uuid", current]] and not STATE.exists())

W.join("Hotspot-1", SECRET, STATE, run=run_ok, add=lambda st: "/p/1")
check("a failed delete keeps the record, to retry", not W.cleanup(STATE, run=lambda a, t: (1, "denied")) and STATE.exists())
check("a profile already gone counts as removed", W.cleanup(STATE, run=lambda a, t: (10, "unknown")) and not STATE.exists())
STATE.write_text('{"uuid": "Home Wi-Fi"}')
argvs.clear()
check("a damaged record never names a connection", W.cleanup(STATE, run=run_ok) and not argvs)

def add_fails(st): raise RuntimeError(f"org.freedesktop.NetworkManager is not running {SECRET}")
ok, msg = W.join("Hotspot-1", SECRET, STATE, run=run_ok, add=add_fails)
check("D-Bus failure is reported, not raised, and does not leak the secret", not ok and SECRET not in msg, f"({msg})")
check("…and leaves nothing behind", not STATE.exists())

def run_up_fails(args, timeout):
    argvs.append(list(args))
    return (4, "Error: Connection activation failed: No network with SSID 'Hotspot-1' found.") if "up" in args else (0, "")
argvs.clear()
ok, msg = W.join("Hotspot-1", SECRET, STATE, run=run_up_fails, add=lambda st: "/p/1")
check("activation failure gives a readable reason", not ok and "No network" in msg, f"({msg})")
check("…and removes the profile it made", argvs[-1][:4] == ["nmcli", "connection", "delete", "uuid"] and not STATE.exists())
check("empty ssid is refused", W.join("", SECRET, STATE, run=run_ok, add=lambda st: "/p")[0] is False)

print("B. real NetworkManager (throwaway profile)")
NAME = "pbtest-delete-me"
if os.environ.get("PHONEBRIDGE_TEST_REAL_NM") != "1":
    # It adds (and deletes) a connection profile in this computer's NetworkManager, so only when asked for.
    print("  SKIP: set PHONEBRIDGE_TEST_REAL_NM=1 to test against the real NetworkManager (6 checks not run)")
elif not shutil.which("nmcli") or subprocess.run(["nmcli", "-t", "general", "status"], capture_output=True).returncode != 0:
    print("  SKIP: no NetworkManager here")
else:
    subprocess.run(["nmcli", "connection", "delete", "id", NAME], capture_output=True)
    try:
        path = W.add_profile(W.connection_settings("pbtest-nonexistent-ssid", SECRET, NAME))
        check("profile created over D-Bus", path.startswith("/org/freedesktop/NetworkManager/Settings/"), f"({path})")
        psk = subprocess.run(["nmcli", "-s", "-g", "802-11-wireless-security.psk", "connection", "show", "id", NAME],
                             capture_output=True, text=True).stdout.strip()
        check("the stored password is exactly what was sent", psk == SECRET)
        ssid = subprocess.run(["nmcli", "-g", "802-11-wireless.ssid", "connection", "show", "id", NAME], capture_output=True, text=True).stdout.strip()
        check("the stored network name is right", ssid == "pbtest-nonexistent-ssid", f"({ssid})")
    except Exception as exc:  # noqa: BLE001
        check("profile created over D-Bus", False, f"({exc})")
    finally:
        subprocess.run(["nmcli", "connection", "delete", "id", NAME], capture_output=True)
    gone = subprocess.run(["nmcli", "-g", "NAME", "connection", "show"], capture_output=True, text=True).stdout
    check("the throwaway profile was cleaned up", NAME not in gone.splitlines())

    seen = []
    def spy_run(args, timeout):
        seen.append(list(args))
        return W._run(args, timeout)
    ok, msg = W.join("pbtest-nonexistent-ssid", SECRET, STATE, run=spy_run, name=NAME)
    subprocess.run(["nmcli", "connection", "delete", "id", NAME], capture_output=True)
    check("a real join to a network that does not exist fails cleanly", ok is False and bool(msg), f"({msg})")
    check("and the password never appeared in any nmcli argument", not any(SECRET in a for av in seen for a in av))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
