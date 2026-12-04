"""The phone's certificate pin (PinnedTrust.kt on the JVM) against real TLS servers, and that nothing else decides trust.
Run directly: `python3 tests/test_tls_pinning.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import datetime
import socket
import ssl
import sys
import tempfile
import threading
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

import _kotlin as K

HERE = Path(__file__).resolve().parent
PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def make(name, issuer=None, days=(-1, 30), ca=False):
    """(certificate, key); signed by `issuer` (cert, key) or by itself."""
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject)
            .issuer_name(issuer[0].subject if issuer else subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now + datetime.timedelta(days=days[0])).not_valid_after(now + datetime.timedelta(days=days[1]))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
            .sign(issuer[1] if issuer else key, hashes.SHA256()))
    return cert, key


def pin(pair):
    return pair[0].fingerprint(hashes.SHA256()).hex()


def serve(tmp, chain, version):
    pem = Path(tmp) / f"s{len(list(Path(tmp).iterdir()))}.pem"
    pem.write_bytes(chain[0][1].private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption())
                    + b"".join(c[0].public_bytes(serialization.Encoding.PEM) for c in chain))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ctx.maximum_version = version
    ctx.load_cert_chain(pem)
    listener = socket.create_server(("127.0.0.1", 0))

    def run():
        while True:
            conn, _ = listener.accept()
            try:
                conn.settimeout(10)
                with ctx.wrap_socket(conn, server_side=True) as tls:
                    tls.sendall(b"y")
                    tls.recv(1)
            except OSError:
                pass

    threading.Thread(target=run, daemon=True).start()
    return listener.getsockname()[1]


good, other = make("pc"), make("pc")                 # same name, different key
expired = make("pc", days=(-30, -1))
future = make("pc", days=(5, 30))
wrong_name = make("not-this-host.example")
ca = make("some CA", ca=True)
leaf = make("pc", issuer=ca)
t13, t12 = ssl.TLSVersion.TLSv1_3, ssl.TLSVersion.TLSv1_2
# (label, chain the server presents, pin, expected, version)
CASES = [
    ("the pinned certificate is accepted", [good], pin(good), True, t13),
    ("a pin written in capitals is the same pin", [good], pin(good).upper(), True, t13),
    ("the same check holds on TLS 1.2", [good], pin(good), True, t12),
    ("another certificate with the same name is refused", [other], pin(good), False, t13),
    ("... also on TLS 1.2", [other], pin(good), False, t12),
    ("by design, the pinned certificate is accepted after its expiry date", [expired], pin(expired), True, t13),
    ("by design, ... and before its start date", [future], pin(future), True, t13),
    ("by design, the host name is not checked", [wrong_name], pin(wrong_name), True, t13),
    ("an expired certificate that is not the pinned one is refused", [expired], pin(good), False, t13),
    ("a pinned leaf with its issuer is accepted", [leaf, ca], pin(leaf), True, t13),
    ("pinning an issuer does not admit what it issued", [leaf, ca], pin(ca), False, t13),
    ("the pinned certificate sent as an extra chain entry doesn't help", [other, good], pin(good), False, t13),
    ("an empty pin accepts nothing", [good], "", False, t13),
    ("a shortened pin accepts nothing", [good], pin(good)[:32], False, t13),
    ("a pin that is not hex accepts nothing", [good], "not a fingerprint", False, t13),
]

tc = K.find()
with tempfile.TemporaryDirectory() as tmp:
    built = K.compile_pure(tc, ["PinnedTrust.kt"], Path(tmp) / "out", harness=[HERE / "tlspin/PinHarness.kt"])
    check("PinnedTrust.kt compiles on the JVM", built.ok)
    args = ["127.0.0.1"]
    for _label, chain, pinned, _want, version in CASES:
        args += [str(serve(tmp, chain, version)), "pin:" + pinned]
    result = K.run(tc, Path(tmp) / "out", "PinHarnessKt", args) if built.ok else None
    lines = result.stdout.splitlines() if result else []
    if len(lines) != len(CASES) + 3:
        print((result or built).stderr[-1500:])
    for (label, _c, _p2, want, _v), line in zip(CASES, lines):
        check(label, line == "OK" if want else line.startswith("REFUSED SSL"))
    rest = dict(line.split(" ", 1) for line in lines[len(CASES):])
    for key, label in (("EMPTYCHAIN", "no certificate"), ("NULLCHAIN", "a missing chain"), ("CLIENT", "a client certificate")):
        check(f"{label} is refused", rest.get(key) == "CertificateException")

sources = {p.name: p.read_text() for p in K.ANDROID_SRC.glob("*.kt")}
check("there is one trust manager in the app, and no host name verifier or default-trust override",
      [n for n, s in sources.items() if ": X509TrustManager" in s or "object : X509" in s] == ["PinnedTrust.kt"]
      and not any(w in s for s in sources.values()
                  for w in ("HostnameVerifier", "setDefaultSSLSocketFactory", "setDefaultHostnameVerifier", "ALLOW_ALL")))
conn = sources["Connection.kt"]
check("the one TLS context, used direct and through the relay, is given the pinning manager",
      sum(s.count("SSLContext.getInstance") for s in sources.values()) == 1
      and "ctx.init(null, arrayOf(PinningTrustManager(pc.certFingerprint)), null)" in conn
      and conn.count("ctx.socketFactory.createSocket") == 2)
pc = "".join(p.read_text() for p in (HERE.parent / "phonebridge").rglob("*.py"))
check("nothing in the PC app switches certificate checking off",
      not any(w in pc for w in ("CERT_NONE", "check_hostname = False", "_create_unverified_context")))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
