#!/usr/bin/env python3
"""A failing message handler costs that message, not the phone's session; repeated failures end it. Real TLS server."""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401
import asyncio
import io
import logging
import os
import ssl
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _isolate import isolate_tls  # noqa: E402
from _phone import new_identity, phone_connect  # noqa: E402
from phonebridge import crypto, mdns, pairing, transport  # noqa: E402
from phonebridge.protocol import Envelope  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = PASS + bool(cond), FAIL + (not cond)
    print(("  ok  " if cond else " FAIL ") + label)


async def main():
    tmp = Path(tempfile.mkdtemp())
    pairing.DEVICES_DIR = tmp / "devices"
    isolate_tls()
    mdns.advertise = lambda *a, **k: False
    transport.DISCOVERY_PORT = 28196
    key, ident = os.urandom(32), new_identity()
    pairing.PairedDevice("beef", "Pixel", key, identity_pub=ident.public_b64).save()
    server = transport.ControlChannelServer(port=0)

    async def broken(conn, env):
        raise KeyError(env.payload["secret"])

    server.on("load.progress", broken)
    await server.start()
    serving = asyncio.ensure_future(server.serve_forever())
    port = server._server.sockets[0].getsockname()[1]  # noqa: SLF001
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    r, w = await asyncio.open_connection("127.0.0.1", port, ssl=ctx)
    session = await phone_connect(r, w, "beef", key, ident, server.cert_fingerprint)
    seq = 0

    async def send(type_, payload):
        nonlocal seq
        seq += 1
        w.write(crypto.pack_frame(session.cipher.encrypt(Envelope("control", type_, seq, payload).to_json())))
        await w.drain()

    async def recv():
        n = crypto.unpack_frame_len(await asyncio.wait_for(r.readexactly(4), 3))
        return Envelope.from_json(session.cipher.decrypt(await r.readexactly(n)))

    logged = io.StringIO()
    handler = logging.StreamHandler(logged)
    logging.getLogger("phonebridge").addHandler(handler)
    for _ in range(transport.MAX_HANDLER_ERRORS - 1):
        await send("load.progress", {"secret": "do-not-log-this"})
    await send("ping", {})
    check("the session survives a failing handler", (await recv()).type == "pong")
    check("the log names the message and error, not its contents",
          "load.progress failed: KeyError" in logged.getvalue() and "do-not-log-this" not in logged.getvalue())
    await send("load.progress", {"secret": "x"})
    try:
        await asyncio.wait_for(r.read(), 3)
        ended = True
    except asyncio.TimeoutError:
        ended = False
    check("repeated failures end the session", ended and not server.is_connected("beef"))
    w.close()
    serving.cancel()
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


raise SystemExit(asyncio.run(main()))
