#!/usr/bin/env python3
"""Limits on what one address or one phone can open: half-open connections and new sessions. Real TLS server."""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401
import asyncio
import os
import ssl
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _isolate import isolate_tls  # noqa: E402
from _phone import new_identity, phone_connect  # noqa: E402
from phonebridge import mdns, pairing, transport  # noqa: E402
from phonebridge.security import ratelimit  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = PASS + bool(cond), FAIL + (not cond)
    print(("  ok  " if cond else " FAIL ") + label)


async def closed(reader, timeout=1.0):
    try:
        await asyncio.wait_for(reader.read(), timeout)
        return True
    except asyncio.TimeoutError:
        return False
    except (ConnectionError, ssl.SSLError):
        return True


async def main():
    tmp = Path(tempfile.mkdtemp())
    pairing.DEVICES_DIR = tmp / "devices"
    isolate_tls()
    mdns.advertise = lambda *a, **k: False
    transport.DISCOVERY_PORT = 28195
    transport.MAX_PENDING_PER_ADDRESS = 3
    key, ident = os.urandom(32), new_identity()
    pairing.PairedDevice("beef", "Pixel", key, identity_pub=ident.public_b64).save()
    server = transport.ControlChannelServer(port=0)
    now = [1000.0]
    server.rates = ratelimit.RateLimiter(clock=lambda: now[0],
                                         limits={**ratelimit.RATE_LIMITS, "sessions": ratelimit.Limit(3, 600, 3)})
    await server.start()
    serving = asyncio.ensure_future(server.serve_forever())
    port = server._server.sockets[0].getsockname()[1]  # noqa: SLF001
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE

    async def dial():
        return await asyncio.open_connection("127.0.0.1", port, ssl=ctx)

    print("half-open connections")
    stalled = [await dial() for _ in range(3)]
    await asyncio.sleep(0.2)
    r, w = await dial()
    check("one more than the limit from one address is closed at once", await closed(r))
    w.close()
    check("the ones within it stay", not await closed(stalled[0][0], 0.3))
    for _r, writer in stalled:
        writer.close()
    await asyncio.sleep(0.3)
    check("the places are free again afterwards", not server._pending)  # noqa: SLF001

    print("new sessions")

    async def session():
        reader, writer = await dial()
        try:
            await asyncio.wait_for(phone_connect(reader, writer, "beef", key, ident, server.cert_fingerprint), 3)
        except Exception:  # noqa: BLE001 - refused
            return False, writer
        await asyncio.sleep(0.2)
        return not await closed(reader, 0.4), writer

    results = []
    for _ in range(3):
        ok, writer = await session()
        results.append(ok)
        writer.close()
        await asyncio.sleep(0.2)
    check("a phone can reconnect up to the limit", results == [True, True, True])
    ok, writer = await session()
    check("…not beyond it, even with the right keys", not ok and not server.is_connected("beef"))
    writer.close()
    now[0] += 301
    ok, writer = await session()
    check("five minutes later it connects again: no lasting lockout", ok)
    writer.close()
    serving.cancel()
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


raise SystemExit(asyncio.run(main()))
