#!/usr/bin/env python3
"""PC permissions other than shared files live in memory and end with the connection; grants older versions stored are
never honoured. Real ControlChannelServer, real TLS and handshake. Run: `python3 tests/test_session_grants.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import hashlib
import json
import os
import ssl
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phonebridge import pairing, transport  # noqa: E402
from phonebridge.security import permissions as P  # noqa: E402
from phonebridge.security.capabilities import MAX_SESSION_SECONDS, PC_CAPS, PERSISTABLE  # noqa: E402

PASS = FAIL = 0
FP = "cafecafecafecafe"


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def stored():
    return pairing.PairedDevice.load(FP)


def on_disk() -> dict:
    return json.loads((pairing.DEVICES_DIR / f"{FP}.json").read_text())


async def until(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while not cond() and time.monotonic() < end:
        await asyncio.sleep(0.02)
    return cond()


async def main_async():
    from _isolate import isolate_tls; isolate_tls()
    from _phone import new_identity, phone_connect

    identity, key = new_identity(), os.urandom(32)
    pairing.PairedDevice(FP, "Phone", key, identity_pub=identity.public_b64).save()

    print("what can be granted")
    for cap in PC_CAPS:
        if cap in PERSISTABLE:
            continue
        try:
            P.set_mode(stored(), cap, P.ALLOW, duration=pairing.PC_CONTROL_FOREVER)
            refused = False
        except ValueError:
            refused = True
        P.set_mode(stored(), cap, P.ALLOW, duration=30 * 24 * 3600)
        left = stored().pc_grants[cap] - time.time()
        check(f"{cap}: never forever, at most {MAX_SESSION_SECONDS[cap] // 60} min, not written to disk",
              refused and left <= MAX_SESSION_SECONDS[cap] + 1 and cap not in on_disk()["pc_grants"])
    check("every capability is either storable or has a limit",
          set(PERSISTABLE) | set(MAX_SESSION_SECONDS) == set(PC_CAPS) and PERSISTABLE == ("pc.files",))

    print("restart")
    P.set_mode(stored(), "pc.files", P.ALLOW, duration=pairing.PC_CONTROL_FOREVER)
    pairing._session_grants.clear()   # what a restart or crash does
    check("only shared files survives", stored().pc_active_caps() == ["pc.files"])

    print("grants stored by an older version")
    record = on_disk()
    record["pc_grants"] = {c: pairing.PC_CONTROL_NO_DEADLINE for c in PC_CAPS}
    (pairing.DEVICES_DIR / f"{FP}.json").write_text(json.dumps(record))
    check("a stored 'forever' is not honoured even before migration", stored().pc_active_caps() == ["pc.files"])
    migrated = pairing.migrate_stored_grants()
    check("migration removes them and reports which",
          migrated == [(FP, sorted(MAX_SESSION_SECONDS))] and list(on_disk()["pc_grants"]) == ["pc.files"])
    check("…once", pairing.migrate_stored_grants() == [])

    print("the connection")
    server = transport.ControlChannelServer(port=0)
    await server.start()
    port = server._server.sockets[0].getsockname()[1]
    serve = asyncio.ensure_future(server.serve_forever())
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE

    async def connect():
        reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=ctx)
        cert = hashlib.sha256(writer.get_extra_info("ssl_object").getpeercert(binary_form=True)).hexdigest()
        await phone_connect(reader, writer, FP, key, identity, cert)
        assert await until(lambda: FP in server._connections)
        return writer

    def grant():
        P.set_mode(stored(), "pc.mouse", P.ALLOW)

    writer = await connect()
    grant()
    writer.close()
    check("gone when the phone disconnects",
          await until(lambda: FP not in server._connections) and not stored().pc_active("pc.mouse"))
    check("…while the stored shared-files grant stays", stored().pc_active("pc.files"))

    writer = await connect()
    check("reconnecting brings nothing back", not stored().pc_active("pc.mouse"))
    grant()
    old = server._connections[FP]
    second = await connect()
    await until(lambda: server._connections.get(FP) is not old)
    check("gone when a new connection replaces the old one", not stored().pc_active("pc.mouse"))
    grant()
    await asyncio.sleep(0.3)   # the replaced connection's clean-up runs late
    check("…and that old connection's end takes nothing from the new one", stored().pc_active("pc.mouse"))

    await server.disconnect_all(lockdown=False)
    check("gone on Disconnect all", not stored().pc_active("pc.mouse"))
    second.close()
    writer.close()

    writer = await connect()
    grant()
    await server.revoke(FP)
    check("gone when the pairing is removed", pairing.session_grants(FP) == {})
    writer.close()
    serve.cancel()


asyncio.run(asyncio.wait_for(main_async(), 60))
print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
