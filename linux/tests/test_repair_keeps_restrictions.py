#!/usr/bin/env python3
"""Pairing a phone again must not turn a Deny or Ask back into the default Allow.
Run: python3 tests/test_repair_keeps_restrictions.py"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import os
import sys

sys.path.insert(0, _p.dirname(_p.dirname(_p.abspath(__file__))))
from phonebridge import pairing  # noqa: E402
from phonebridge.security import permissions as P  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def device(fp, name):
    d = pairing.PairedDevice(fingerprint=fp, name=name, session_key=os.urandom(32))
    d.save()
    return d


old = device("a" * 16, "My Phone")
old = pairing.PairedDevice.update("a" * 16, identity_pub="phone-key")
twin = device("d" * 16, "My Phone")   # a second phone of the same model
P.set_mode(old, "clipboard", P.DENY)
P.set_mode(old, "files", P.ASK)
P.set_mode(old, "clipboard_out", P.ALLOW)
P.set_mode(old, "sms", P.ALLOW)
P.set_mode(old, "pc.files", P.ALLOW, 900)
other = device("b" * 16, "Another Phone")
P.set_mode(other, "calls", P.DENY)

new = pairing.PairedDevice(fingerprint="c" * 16, name="My Phone", session_key=os.urandom(32))
pairing.keep_restrictions(new)
new.save()
loaded = pairing.PairedDevice.load("c" * 16)
check("a Deny carries over to the new pairing", P.mode_of(loaded, "clipboard") == P.DENY)
check("the other clipboard direction stays as it was set", P.mode_of(loaded, "clipboard_out") == P.ALLOW)
check("an Ask carries over", P.mode_of(loaded, "files") == P.ASK)
check("an Allow is not copied (it is the default anyway)", "sms" not in loaded.permissions)
check("no PC permission is carried", P.mode_of(loaded, "pc.files") == P.DENY and not loaded.pc_grants)
check("another phone's choices don't leak in", P.mode_of(loaded, "calls") == P.ALLOW)
loaded.identity_pub = "phone-key"
pairing.remove_stale_pairings(loaded)
check("…and it still holds after the old record is removed",
      pairing.PairedDevice.load("a" * 16) is None and P.mode_of(pairing.PairedDevice.load("c" * 16), "clipboard") == P.DENY)
check("a same-named phone with another identity keeps its pairing", pairing.PairedDevice.load("d" * 16) is not None)
src = open(pairing.__file__, encoding="utf-8").read()
check("pairing completion applies it before saving", "keep_restrictions(device)\n        device.save()" in src)

print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
