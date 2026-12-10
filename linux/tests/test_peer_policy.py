#!/usr/bin/env python3
"""The PC's ports only answer LAN/USB sources, not the internet. Run: `python3 tests/test_peer_policy.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import os
import shutil
import ssl
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent)); sys.path.insert(0, str(HERE))
import ipaddress  # noqa: E402

from _isolate import isolate_tls  # noqa: E402
from phonebridge import pairing, peer_policy as pp, transport  # noqa: E402
from phonebridge.security import keystore, ledger as L  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


async def live(tmp):
    pairing.DEVICES_DIR = tmp / "cfg" / "devices"
    isolate_tls(tmp / "cfg")
    transport.DISCOVERY_PORT = 28186
    server = transport.ControlChannelServer(port=0)
    server.ledger = L.LocalLedger(tmp / "a.jsonl", keystore.for_config_dir(tmp / "cfg"))
    await server.start()
    asyncio.ensure_future(server.serve_forever())
    port = server._server.sockets[0].getsockname()[1]  # noqa: SLF001
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT); ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE

    async def closed_quickly():
        r, w = await asyncio.open_connection("127.0.0.1", port, ssl=ctx)
        w.write(b"somefp\n"); await w.drain()
        try:
            await asyncio.wait_for(r.read(100), 2)
            return True
        except asyncio.TimeoutError:
            return False
        finally:
            w.close()
    real = pp.is_allowed
    pp.is_allowed = lambda ip, networks=None: False       # pretend the peer is on the internet
    check("a connection from a non-LAN address is dropped before any protocol runs", await closed_quickly())
    await closed_quickly(); await closed_quickly()
    off = [r for r in server.ledger.records() if r["meta"].get("reason") == "off_network"]
    check("it is recorded once (a scanner can't fill the ledger)", len(off) == 1)
    pp.is_allowed = real
    check("loopback (the USB tunnel) is accepted", pp.is_allowed("127.0.0.1"))


def main():
    nets = [ipaddress.ip_network("192.168.7.0/24"), ipaddress.ip_network("2401:4900:4e12:d332::/64")]
    allowed = lambda ip: pp.is_allowed(ip, nets)
    for ip in ("127.0.0.1", "::1", "10.1.2.3", "172.16.0.9", "192.168.1.50", "169.254.3.4", "fe80::1%wlan0", "fd00::5", "::ffff:192.168.1.5"):
        check(f"{ip} is allowed (loopback / private / link-local)", allowed(ip))
    check("a phone's global IPv6 on the PC's own Wi-Fi prefix is allowed", allowed("2401:4900:4e12:d332:258e:ca8e:ab2c:ce0f"))
    for ip in ("8.8.8.8", "1.1.1.1", "203.0.113.9" if False else "93.184.216.34", "2606:4700:4700::1111", "2401:4900:4e12:ffff::1", "100.64.0.1", "garbage", ""):
        check(f"{ip or '(empty)'} is refused (internet / off-link / invalid)", not allowed(ip))
    os.environ["PHONEBRIDGE_ALLOW_PUBLIC"] = "1"
    check("PHONEBRIDGE_ALLOW_PUBLIC=1 switches the check off on purpose", pp.is_allowed("8.8.8.8", nets))
    del os.environ["PHONEBRIDGE_ALLOW_PUBLIC"]
    real = pp._egress_dev  # noqa: SLF001
    pp._egress_dev = lambda ip: "tailscale0"  # noqa: SLF001
    check("tailnet peer (100.x routed via tailscale0) is allowed", pp.is_allowed("100.101.1.1", nets))
    check("100.x outside CGNAT range is still refused", not pp.is_allowed("101.101.1.1", nets))
    pp._egress_dev = lambda ip: "wlp4s0"  # noqa: SLF001
    check("100.x routed via a normal interface (carrier CGNAT) is refused", not pp.is_allowed("100.101.1.1", nets))
    pp._egress_dev = lambda ip: ""  # noqa: SLF001
    check("100.x with unknown route is refused", not pp.is_allowed("100.101.1.1", nets))
    pp._egress_dev = real  # noqa: SLF001
    check("is_remote: loopback/USB is local", not pp.is_remote("127.0.0.1", nets))
    check("is_remote: home LAN is local", not pp.is_remote("10.106.48.230", nets))
    check("is_remote: Tailscale 100.x is remote", pp.is_remote("100.64.204.71", nets))
    check("is_remote: public address is remote", pp.is_remote("8.8.8.8", nets))
    check("is_remote: garbage counts as local", not pp.is_remote("not-an-ip", nets))
    check("this machine's own networks are discovered", len(pp.local_networks()) > 0)
    tmp = Path(tempfile.mkdtemp())
    try:
        asyncio.run(live(tmp))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
