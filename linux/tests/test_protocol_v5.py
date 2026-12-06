#!/usr/bin/env python3
"""Protocol v5: request ids, refusal of other versions, malformed messages. Python on a real TLS server, the phone's
Correlation.kt on a JVM. Run: `python3 tests/test_protocol_v5.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import hashlib
import json
import os
import ssl
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
HERE = Path(__file__).resolve().parent

from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: E402

import _kotlin as K  # noqa: E402
from phonebridge import correlation, crypto, pairing, secure_session as ss, transport  # noqa: E402
from phonebridge.protocol import Envelope  # noqa: E402
from phonebridge.security import ledger as L  # noqa: E402

PASS = FAIL = 0
FP = "cafecafecafecafe"


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def old_hello(psk: bytes) -> bytes:
    nonce = os.urandom(12)
    key = ss._hkdf(psk, None, b"phonebridge-v4|handshake")
    return nonce + AESGCM(key).encrypt(nonce, json.dumps({"v": 4}).encode(), b"phonebridge-v4|hs|phone>pc")


def refused(fn) -> Exception | None:
    try:
        fn()
    except Exception as exc:  # noqa: BLE001
        return exc
    return None


def unit():
    print("the version")
    check("both sides speak 5", ss.VERSION == 5 and pairing.PROTOCOL_VERSION == 5
          and "const val VERSION = 5" in (K.ANDROID_SRC / "SecureSession.kt").read_text()
          and "PROTOCOL_VERSION = 5" in (K.ANDROID_SRC / "Pairing.kt").read_text())
    check("no version 4 label is left for deriving keys on the phone",
          "phonebridge-v4" not in (K.ANDROID_SRC / "SecureSession.kt").read_text())
    psk, ident = os.urandom(32), ss.Identity.generate()
    serve = lambda frame, key=psk: ss.server_hello(key, FP, "aa", ident.public_b64, ident, frame)  # noqa: E731
    exc = refused(lambda: serve(old_hello(psk)))
    check("a version 4 hello is refused and named", isinstance(exc, ss.VersionMismatch) and exc.received == 4)
    exc = refused(lambda: serve(old_hello(os.urandom(32))))
    check("…only if it knew the pairing key", isinstance(exc, ss.HandshakeError) and not isinstance(exc, ss.VersionMismatch))
    for v in (4, 6, "5", None):
        body = {"v": v, "eph": "x", "n": "x", "sig": "x"}
        exc = refused(lambda: serve(ss._seal_hs(psk, "client", body)))
        check(f"a current hello claiming version {v!r} is refused", isinstance(exc, ss.VersionMismatch))

    print("messages")
    good = Envelope("control", "files.list", 1, {"path": ""}, req=correlation.new_id()).to_json()
    check("req survives the round trip", Envelope.from_json(good).req)
    base = {"ch": "control", "type": "x", "seq": 1, "payload": {}}
    for bad in ([1], {**base, "ch": "root"}, {**base, "type": 7}, {**base, "seq": "1"}, {**base, "seq": True},
                {**base, "req": "short"}, {**base, "re": 5}, {**base, "re": "a" * 33},
                {**base, "req": "../" * 8}, {k: v for k, v in base.items() if k != "type"}):
        check(f"malformed is refused: {json.dumps(bad)[:60]}",
              isinstance(refused(lambda: Envelope.from_json(json.dumps(bad).encode())), ValueError))

    check("a payload that is not an object arrives as no fields at all",
          Envelope.from_json(json.dumps({**base, "payload": [1]}).encode()).payload == {})
    print("correlation on the PC")
    now = [0.0]
    c = correlation.Correlator(clock=lambda: now[0])
    check("a message that expects nothing gets no id", c.outgoing("ping") is None)
    rid = c.outgoing("files.list")
    check("an unasked-for listing is not taken", c.incoming("files.list_result", {}, None, None) == "unsolicited")
    check("nor one answering an id nobody sent", c.incoming("files.list_result", {}, None, "A" * 22) == "unsolicited")
    check("nor the wrong type for that id", c.incoming("apps.list", {}, None, rid) == "mismatch")
    check("the answer is taken", c.incoming("files.list_result", {}, None, rid) is None)
    check("once: the second copy is a duplicate", c.incoming("files.list_result", {}, None, rid) == "duplicate")
    rid = c.outgoing("files.get")
    check("a file claiming to be asked for needs the id", c.incoming("file.offer", {"source_path": "a"}, None, None) == "unsolicited")
    check("a file the phone's owner sends needs none", c.incoming("file.offer", {"filename": "a"}, None, None) is None)
    now[0] += correlation.TTL + 1
    check("a late answer is refused", c.incoming("file.offer", {"source_path": "a"}, None, rid) == "expired")
    check("hotspot credentials need an id",
          c.incoming("hotspot.state", {"password": "p"}, None, None) == "unsolicited"
          and c.incoming("hotspot.state", {"on": False}, None, None) is None)
    rid = c.outgoing("sms.get_thread")
    check("a refusal answers the request", c.incoming("permission.denied", {}, None, rid) is None)
    peer = correlation.new_id()
    check("a request id used twice is refused",
          c.incoming("pc.info_request", {}, peer, None) is None
          and c.incoming("pc.info_request", {}, peer, None) == "duplicate")
    check("a new connection knows none of it",
          correlation.Correlator().incoming("files.list_result", {}, None, c.outgoing("files.list")) == "unsolicited")
    for _ in range(correlation.MAX_OUTSTANDING + 20):
        c.outgoing("files.list")
    check("outstanding requests are capped", len(c._out) <= correlation.MAX_OUTSTANDING)


async def live():
    print("a real server")
    from _isolate import isolate_tls; isolate_tls()
    from _phone import new_identity, phone_connect

    identity, key = new_identity(), os.urandom(32)
    pairing.PairedDevice(FP, "Phone", key, identity_pub=identity.public_b64).save()
    server = transport.ControlChannelServer(port=0)
    audit = []
    server.audit = lambda event, device=None, **meta: audit.append((event, meta))
    seen = []

    async def listing(_conn, envelope):
        seen.append(envelope)

    server.on("files.list_result", listing)
    await server.start()
    port = server._server.sockets[0].getsockname()[1]
    serve = asyncio.ensure_future(server.serve_forever())
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE

    for _ in range(8):   # more tries than the failed-login limit allows
        reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=ctx)
        writer.write(f"{FP}\n".encode() + crypto.pack_frame(old_hello(key)))
        answer = await asyncio.wait_for(reader.read(64), 5)
        writer.close()
    check("a version 4 phone is told both versions", answer == b"PBVERSION 5 4\n")
    check("…recorded as a version mismatch, not a failed login",
          any(m.get("reason") == "version_mismatch" for _e, m in audit) and not any(e == L.AUTH_FAIL for e, _m in audit))
    check("…and no session exists", FP not in server._connections)

    reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=ctx)
    cert = hashlib.sha256(writer.get_extra_info("ssl_object").getpeercert(binary_form=True)).hexdigest()
    session = await phone_connect(reader, writer, FP, key, identity, cert)
    check("a version 5 phone then connects", session is not None)
    for _ in range(100):
        if FP in server._connections:
            break
        await asyncio.sleep(0.02)
    conn = server._connections[FP]
    conn.ask_not_before.clear()

    async def phone_send(seq, type_, payload, **ids):
        writer.write(crypto.pack_frame(session.cipher.encrypt(Envelope("control", type_, seq, payload, **ids).to_json())))
        await writer.drain()

    async def pc_asks():
        await conn.send("control", "files.list", {"path": ""})
        while True:
            n = crypto.unpack_frame_len(await reader.readexactly(4))
            env = Envelope.from_json(session.cipher.decrypt(await reader.readexactly(n)))
            if env.type == "files.list":
                return env.req

    rid = await asyncio.wait_for(pc_asks(), 5)
    check("the PC's request carries an id", correlation.valid_id(rid))
    await phone_send(1, "files.list_result", {"path": "", "entries": []})
    await phone_send(2, "files.list_result", {"path": "", "entries": []}, re="Z" * 22)
    await phone_send(3, "files.list_result", {"path": "", "entries": []}, re=rid)
    await phone_send(4, "files.list_result", {"path": "", "entries": []}, re=rid)
    await asyncio.sleep(0.4)
    check("only the real answer reaches the app, once", [e.re for e in seen] == [rid])
    check("…and the others are recorded (two unsolicited, one duplicate)",
          sorted(m.get("reason") for _e, m in audit if m.get("feature") == "protocol" and m.get("reason") in ("unsolicited", "duplicate"))
          == ["duplicate", "unsolicited", "unsolicited"])
    await phone_send(4, "files.list_result", {})
    check("a replayed sequence number ends the session",
          await asyncio.wait_for(reader.read(), 5) is not None and FP not in server._connections)
    serve.cancel()


def kotlin():
    print("correlation on the phone (JVM)")
    tc = K.find()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out"
        built = K.compile_pure(tc, ["Correlation.kt"], out, harness=[HERE / "files/CorrelationHarness.kt"])
        check("Correlation.kt compiles on the JVM", built.ok)
        run = K.run(tc, out, "CorrelationHarnessKt", []) if built.ok else None
        got = dict(line.split(" ", 1) for line in (run.stdout if run else "").splitlines() if " " in line)
    expect = {"NOT_A_REQUEST": "null", "ID_SHAPE": "true", "UNSOLICITED": "unsolicited", "UNKNOWN_RE": "unsolicited",
              "MISMATCH": "mismatch", "ACCEPTED": "null", "REPEATED": "duplicate", "EXPIRED": "expired",
              "ANSWERS": "true false false", "PUSH": "null", "REQ_TWICE": "null duplicate", "REQ_BAD": "invalid",
              "OTHER_CONNECTION": "unsolicited"}
    for name, value in expect.items():
        check(f"phone: {name} -> {value}", got.get(name) == value)
    tables = (K.ANDROID_SRC / "Correlation.kt").read_text()
    check("the phone knows every PC request it can answer with data",
          all(f'"{t}"' in tables for t in ("pc.info_request", "pcfiles.get", "pc.clipboard_get")))


unit()
asyncio.run(asyncio.wait_for(live(), 90))
kotlin()
print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
