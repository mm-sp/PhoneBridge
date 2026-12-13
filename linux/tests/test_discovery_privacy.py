#!/usr/bin/env python3
"""COMMIT-E4: nothing the PC announces on the network carries its host name. Run directly: `python3 tests/test_discovery_privacy.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import json
import re
import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gi.repository import Gio  # noqa: E402

from phonebridge import display_name, mdns, pc_info, transport, wifi_pairing  # noqa: E402

PASS = FAIL = 0
PC = Path(__file__).resolve().parents[1] / "phonebridge"
ANDROID = Path(__file__).resolve().parents[2] / "android/app/src/main/java/dev/phonebridge"


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def test_discovery_no_hostname_in_advertisement():
    sent: list = []
    records: list = []
    real_addresses = mdns.interface_addresses
    mdns.interface_addresses = lambda: [(2, "192.168.1.5"), (3, "10.0.0.7")]

    class Bus:
        def call_sync(self, _name, _path, _iface, method, params, *_a):
            if method == "AddService":
                sent.append(params.unpack())
            if method == "AddAddress":
                records.append(params.unpack())
            return type("Reply", (), {"unpack": lambda self: ("/group",)})()

    real = Gio.bus_get_sync
    Gio.bus_get_sync = lambda *_a: Bus()
    try:
        check("the service is advertised", mdns.advertise(1234, "ab" * 32))
    finally:
        Gio.bus_get_sync = real
        mdns.interface_addresses = real_addresses
        mdns._keepalive.clear()
    everything = repr(sent) + "".join(bytes(t).decode() for s in sent for t in s[-1])
    check("its name is generic", sent and re.fullmatch(r"PhoneBridge-[0-9a-f]{4}", sent[0][3]))
    check("the host name is nowhere in it", socket.gethostname() not in everything + repr(records))
    hosts = {s[6] for s in sent}
    check("the target is a random name, not left to Avahi to fill with the host name",
          len(sent) == 2 and len(hosts) == 1 and re.fullmatch(r"pb-[0-9a-f]{12}\.local", hosts.pop()))
    check("…and each interface's address is published under it, without a reverse record",
          [(r[0], r[4]) for r in records] == [(2, "192.168.1.5"), (3, "10.0.0.7")]
          and all(r[2] == mdns._NO_REVERSE and r[3] == sent[0][6] for r in records))


def test_advertisement_recovers():
    state = {"state": 2, "alive": "/group1", "groups": 0, "refuse": None}
    calls: list = []
    addresses = [(2, "192.168.1.5"), (3, "10.0.0.7")]
    real = mdns.interface_addresses
    mdns.interface_addresses = lambda: list(addresses)

    class Bus:
        def call_sync(self, _name, path, _iface, method, params, *_a):
            value = None
            if method == "EntryGroupNew":
                state["groups"] += 1
                state["alive"] = value = f"/group{state['groups']}"
            elif path != state["alive"]:
                raise OSError("no such object")
            elif method == "GetState":
                value = state["state"]
            elif method == "AddAddress" and params.unpack()[0] == state["refuse"]:
                raise OSError("interface refused")
            calls.append((method, params.unpack() if params is not None else None))
            return type("Reply", (), {"unpack": lambda self: (value,)})()

    def done(method):
        return [c[1] for c in calls if c[0] == method]

    try:
        publisher = mdns.Publisher(Bus(), 1234, "ab" * 32)
        publisher.refresh()
        calls.clear()
        publisher.refresh()
        check("nothing is republished while nothing changed", not done("Commit"))
        addresses[:] = [(2, "192.168.9.9")]
        publisher.refresh()
        check("a network change republishes the new address only",
              [r[4] for r in done("AddAddress")] == ["192.168.9.9"] and len(done("Commit")) == 1)
        calls.clear()
        name, state["state"] = publisher.host, 3
        publisher.refresh()
        state["state"] = 2
        check("a name collision is answered with another random name",
              publisher.host != name and done("AddService")[0][6] == publisher.host and len(done("Commit")) == 1)
        calls.clear()
        state["alive"] = None   # avahi-daemon restarted: the old group is gone
        publisher.refresh()
        check("a restarted daemon gets a new group and the advertisement again",
              state["groups"] == 2 and len(done("Commit")) == 1)
        calls.clear()
        addresses[:] = [(2, "192.168.1.5"), (3, "10.0.0.7")]
        state["refuse"] = 3
        publisher.refresh()
        check("one refused interface does not hide the others",
              [s[0] for s in done("AddService")] == [2] and len(done("Commit")) == 1)
        calls.clear()
        addresses[:] = []
        publisher.refresh()
        check("with no network the old records are withdrawn", done("Reset") != [] and not done("Commit"))
    finally:
        mdns.interface_addresses = real


def test_pc_names_sent_to_phones():
    name = display_name.display_name("abcd1234")
    check("the default name is generic", name == "Linux PC abcd" and socket.gethostname() not in name)
    chosen = Path.home() / ".config" / "phonebridge" / "display_name"
    chosen.parent.mkdir(parents=True, exist_ok=True)
    chosen.write_text("Study\x07 desk" + "x" * 80 + "\nsecond line\n")
    check("the owner's own name is used, cleaned and bounded",
          display_name.display_name("ab") == ("Study desk" + "x" * 80)[:40])
    chosen.unlink()
    check("the pairing offer carries that name",
          "pc_name=display_name(" in (PC / "ui/pairing_window.py").read_text())
    info = json.dumps(pc_info.pc_info())
    check("the system panel sends no host name", f'"hostname": "{socket.gethostname()}"' not in info)
    source = "".join(p.read_text() for p in PC.rglob("*.py"))
    check("no PC code asks for the host name", "gethostname" not in source and "get_host_name" not in source
          and "getfqdn" not in source and "platform.node" not in source)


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
