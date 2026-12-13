#!/usr/bin/env python3
"""COMMIT-RY1: which relay the phone connects to (RelayAddressPolicy.kt on the JVM) and that Connection.kt uses it.
Run directly: `python3 tests/test_android_relay_policy.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import sys
import tempfile
from pathlib import Path

import _kotlin as K

HERE = Path(__file__).resolve().parent
PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


tc = K.find()
with tempfile.TemporaryDirectory() as tmp:
    built = K.compile_pure(tc, ["RelayAddressPolicy.kt"], Path(tmp) / "out", harness=[HERE / "relaypolicy/Harness.kt"])
    check("RelayAddressPolicy.kt compiles on the JVM", built.ok)
    result = K.run(tc, Path(tmp) / "out", "HarnessKt", []) if built.ok else None
    lines = result.stdout.splitlines() if result else []
    if not (result and result.ok):
        print((result or built).stderr[-1500:])
    print("\n".join(line for line in lines if "FAIL" in line))
    for group, name in (("grammar", "test_relay_hostname_grammar_table"), ("numeric", "test_relay_numeric_forms_rejected"),
                        ("classes", "test_relay_address_class_table"), ("mixed", "test_relay_mixed_answers_refused"),
                        ("pinned", "test_relay_connect_pinned_no_second_resolution"),
                        ("revalidate", "test_relay_revalidated_every_connection"),
                        ("deadline", "test_relay_overall_deadline"), ("reply", "test_relay_reply_over_cap_closed"),
                        ("noline", "test_relay_no_newline_stream_bounded"), ("ports", "test_relay_port_policy"),
                        ("register", "test_relay_challenge_required")):
        mine = [line for line in lines if f" {group}: " in line]
        check(f"{name} ({len(mine)} cases)",
              bool(mine) and all(line.startswith("  ok") for line in mine) and bool(result and result.ok))

sys.path.insert(0, str(HERE.parent))
from phonebridge import crypto  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    built = K.compile_pure(tc, ["RelayAuth.kt"], Path(tmp) / "out", harness=[HERE / "relayauth/AuthHarness.kt"], bc=True)
    result = K.run(tc, Path(tmp) / "out", "AuthHarnessKt", [], bc=True) if built.ok else None
    got = result.stdout.splitlines() if result and result.ok else []
    if not got:
        print((result or built).stderr[-1500:])
    key = bytes(range(32))
    want = crypto.relay_auth_line(key, "phone", crypto.relay_room(key), "00112233445566778899aabbccddeeff")
    check("phone and PC derive the same room and sign the challenge identically",
          got == [crypto.relay_room(key), want.decode().strip()])

link = (K.ANDROID_SRC / "Connection.kt").read_text()
check("the relayed connection is dialled by the policy, with one deadline",
      "RelayDialer.open(relayHost, Relay.port" in link and "InetSocketAddress(relayHost" not in link
      and "deadline.guard(raw)" in link and "relayGuard?.close()" in link)
check("private addresses are not allowed: nothing has asked the phone's owner yet",
      "allowPrivate = true" not in link)
frames = link[link.index("private fun readFramePlain"):link.index("fun recvRaw")]
check("test_relay_handshake_frame_cap", "length > maxFrame" in frames
      and "maxFrame = RelayDialer.MAX_HANDSHAKE_FRAME" in link and "maxFrame = Int.MAX_VALUE" in link)
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
