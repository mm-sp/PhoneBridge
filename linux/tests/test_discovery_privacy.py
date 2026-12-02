#!/usr/bin/env python3
"""COMMIT-E4: nothing the PC announces on the network carries its host name. Run directly: `python3 tests/test_discovery_privacy.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import json
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gi.repository import Gio  # noqa: E402

from phonebridge import mdns, transport, wifi_pairing  # noqa: E402

PASS = FAIL = 0
ANDROID = Path(__file__).resolve().parents[2] / "android/app/src/main/java/dev/phonebridge"


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def test_discovery_no_hostname_in_advertisement():
    sent: list = []

    class Bus:
        def call_sync(self, _name, _path, _iface, method, params, *_a):
            if method == "AddService":
                sent.append(params.unpack())
            return type("Reply", (), {"unpack": lambda self: ("/group",)})()

    real = Gio.bus_get_sync
    Gio.bus_get_sync = lambda *_a: Bus()
    try:
        check("the service is advertised", mdns.advertise(1234, "ab" * 32))
    finally:
        Gio.bus_get_sync = real
        mdns._keepalive.clear()
    everything = repr(sent) + "".join(bytes(t).decode() for s in sent for t in s[-1])
    check("its name is just PhoneBridge", sent and sent[0][3] == "PhoneBridge")
    check("the host name is nowhere in it", socket.gethostname() not in everything)


def pairing_reply() -> dict:
    out: list = []
    responder = transport._DiscoveryResponder(1234)
    responder.connection_made(type("T", (), {"sendto": lambda self, data, addr: out.append(data)})())
    wifi_pairing.active_pairing = {"port": 28102, "name": "my-laptop"}   # even if a caller still passes one
    try:
        responder.datagram_received(json.dumps({"phonebridge": "pair_discover"}).encode(), ("192.168.1.20", 5000))
    finally:
        wifi_pairing.active_pairing = None
    return json.loads(out[0]) if out else {}


def test_pairing_here_has_no_name():
    check("the pairing reply is only the kind and the port", pairing_reply() == {"phonebridge": "pairing_here", "port": 28102})


def test_legacy_client_still_resolves_and_pairs():
    source = (ANDROID / "Pairing.kt").read_text()
    block = source[source.index('"pairing_here"'):][:300]
    check("shipped phones read the port from the reply, and no name", '"port"' in block and '"name"' not in block)
    check("the phone never reads the mDNS service name", "serviceName" not in (ANDROID / "Mdns.kt").read_text())


def test_cert_prefix_filter_only_not_trust():
    source = (ANDROID / "Mdns.kt").read_text()
    check("cert= only filters which address to try", "(cert == null || cert == wanted)" in source
          and "result.compareAndSet(null, host to info.port)" in source)


def test_missing_cert_never_bypasses_pinning():
    mdns_source, connection = (ANDROID / "Mdns.kt").read_text(), (ANDROID / "Connection.kt").read_text()
    check("discovery opens no connection and touches no trust setting",
          "Socket" not in mdns_source and "TrustManager" not in mdns_source)
    check("every connection checks the pinned certificate", "certFingerprint" in connection)


for name, test in list(globals().items()):
    if name.startswith("test_"):
        print(name)
        test()
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
