#!/usr/bin/env python3
"""The Android security log (AuditChain) and permission mapping (PcAccess) run on a JVM; a separate Python verifier
re-checks the log's hashes and Ed25519 signatures, so the format is proven interoperable and tamper-evident.
Run: `python3 tests/test_android_audit.py` (skips without java/kotlinc/bcprov/org.json/android.jar)"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import base64
import glob
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
HERE = Path(__file__).resolve().parent
ANDROID = HERE.parents[1] / "android/app/src/main/java/dev/phonebridge"
PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def python_verify(path: Path, pub: str):
    """Independent re-implementation of the log check (no Android code involved)."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    prev, n = None, 0
    for line in path.read_text().splitlines():
        rec = json.loads(line)
        if hashlib.sha256(rec["body"].encode()).hexdigest() != rec["hash"]:
            return False, n
        body = json.loads(rec["body"])
        if prev is not None and body["prev"] != prev:
            return False, n
        Ed25519PublicKey.from_public_bytes(base64.b64decode(body["pub"])).verify(base64.b64decode(rec["sig"]), rec["hash"].encode())
        prev, n = rec["hash"], n + 1
    return True, n


def main():
    java = subprocess.run(["which", "java"], capture_output=True, text=True).stdout.strip()
    libs = sorted(l for l in glob.glob(os.path.expanduser("~/.gradle/wrapper/dists/gradle-*/*/gradle-*/lib"))
                  if glob.glob(f"{l}/kotlin-stdlib-2*.jar"))
    bc = [j for j in sorted(glob.glob(os.path.expanduser("~/.gradle/caches/modules-2/files-2.1/org.bouncycastle/bcprov-jdk18on/*/*/bcprov-jdk18on-*.jar"))) if "sources" not in j]
    js = sorted(glob.glob(os.path.expanduser("~/.gradle/caches/modules-2/files-2.1/org.json/json/*/*/json-*.jar")))
    sdk = sorted(glob.glob(os.path.expanduser("~/Android/Sdk/platforms/android-*/android.jar")))
    if not (java and libs and bc and js and sdk):
        print("SKIP: need java, Gradle's Kotlin compiler, bcprov, org.json and an Android SDK android.jar")
        return 0
    lib = libs[0]
    jars = lambda *pats: [j for p in pats for j in sorted(glob.glob(f"{lib}/{p}"))]
    kcp = ":".join(jars("kotlin-*.jar", "trove4j*.jar", "annotations*.jar", "kotlinx-coroutines-core-jvm*.jar"))
    stdlib = jars("kotlin-stdlib-2*.jar")[0]
    run_cp = f"{stdlib}:{bc[-1]}:{js[-1]}"
    with tempfile.TemporaryDirectory() as tmp:
        srcs = [str(ANDROID / n) for n in ("PhoneAudit.kt", "PcAccess.kt", "PromptText.kt", "PendingPrompts.kt", "SecureSession.kt", "Crypto.kt", "Privacy.kt", "RelayAuth.kt", "PanelCatalog.kt", "PermissionSetup.kt", "PermissionRegistry.kt", "LocalIntent.kt")]
        # PhoneAudit/PcAccess reference Store and BridgeService; v4/Stubs.kt stands in for them (never called here).
        r = subprocess.run([java, "-cp", kcp, "org.jetbrains.kotlin.cli.jvm.K2JVMCompiler", "-no-stdlib", "-no-reflect",
                            "-cp", f"{run_cp}:{sdk[-1]}", "-d", f"{tmp}/out", *srcs, str(HERE / "v4/Stubs.kt"), str(HERE / "v4/GateStub.kt"),
                            str(HERE / "v4/AuditHarness.kt"), str(HERE / "v4/android/util/Base64.kt")], capture_output=True, text=True)
        if r.returncode:
            print("compile output (tail):", (r.stdout + r.stderr)[-1500:])
            check("Android audit/permission sources compile on the JVM", False)
            return 1
        check("Android PhoneAudit.kt / PcAccess.kt compile", True)
        work = Path(tmp) / "work"
        p = subprocess.run([java, "-cp", f"{tmp}/out:{run_cp}", "AuditHarnessKt", str(work)], capture_output=True, text=True, timeout=60)
        if p.returncode:
            print(p.stdout[-800:], p.stderr[-800:])
        out = [ln.split(" ", 1) for ln in p.stdout.splitlines() if " " in ln]
        d = {k: v for k, v in out if k not in ("FEATURE", "SHARED")}
        feats = dict(v.split(" ", 1) for k, v in out if k == "FEATURE")
        shared = dict(v.split(" ", 1) for k, v in out if k == "SHARED")
        check("the harness ran", p.returncode == 0 and "CLEAN" in d)
        print("1. audit chain")
        check("a clean log verifies on Android (5 records)", d.get("CLEAN") == "true 5")
        ok, n = python_verify(work / "audit.log", d["PUB"])
        check("a SEPARATE Python verifier also accepts it (hashes and Ed25519 signatures)", ok and n == 5)
        check("editing a record is detected", d.get("TAMPER_EDIT") == "false")
        check("deleting a record is detected", d.get("TAMPER_DELETE") == "false")
        check("reordering records is detected", d.get("TAMPER_REORDER") == "false")
        check("a swapped signature is detected", d.get("TAMPER_SIG") == "false")
        check("lines that aren't records fail verification without breaking what the Security tab reads",
              d.get("FOREIGN") == "5 false")
        check("a log being written and trimmed is never read as damaged or shortened", d.get("BUSY") == "true 0")
        check("…and a trimmed log verifies, keeps its newest records and leaves no second file",
              d.get("TRIMMED") == "true true true")
        print("2a. privacy: what counts as a sensitive notification")
        sens = {int(k): v for k, v in (ln.split(" ")[1:3] for ln in p.stdout.splitlines() if ln.startswith("SENSITIVE"))}
        labels = ["verification code message", "Google-style verification code", "OTP for a transfer", "password reset mail",
                  "authenticator app", "password manager app"]
        for i, label in enumerate(labels):
            check(f"sensitive: {label}", sens.get(i) == "true")
        for i, label in zip(range(6, 10), ["'Lunch at 1?'", "an address containing digits", "an order number", "plain chat text"]):
            check(f"not sensitive: {label}", sens.get(i) == "false")
        for i, label in zip(range(10, 13), ["'Your code is …'", "'… is your Example code'", "'Your PIN is …'"]):
            check(f"sensitive: {label}", sens.get(i) == "true")
        for i, label in zip(range(13, 15), ["a code review time", "a postal code"]):
            check(f"not sensitive: {label}", sens.get(i) == "false")
        print("2. permission mapping")
        expect = {"file.offer": "files_upload", "files.get": "files_download", "files.list": "files_browse", "photos.list": "photos", "sms.send": "sms", "sms.list_threads": "sms",
                  "call.dial": "calls", "contacts.list_request": "calls", "mirror.start": "screen", "webcam.start": "webcam",
                  "mirror.input": "remote_control", "hotspot.request": "hotspot", "lock": "remote_control",
                  "apps.launch": "apps", "clipboard.update": "clipboard", "notifications.sync": "notifications"}
        expect.update({"sms.send": "sms_send", "sms.send_mms": "sms_send", "call.dial": "call_dial", "call.action": "calls",
                       "sms.get_thread": "sms"})
        for t, f in expect.items():
            check(f"{t} is gated as '{f}'", feats.get(t) == f)
        for t in ("ping", "relay.config", "link.disconnect", "rekey", "identity.rotate", "session.end"):
            check(f"{t} (housekeeping) needs no permission", feats.get(t) == "null")
        for t in ("mirror.stop", "webcam.stop"):
            check(f"{t} is never blocked (it only takes access away)", feats.get(t) == "null")
        check("asking for the phone's status needs its own permission", feats.get("device.info_request") == "device_status")
        check("webcam.switch is gated as 'webcam', apart from the screen", feats.get("webcam.switch") == "webcam")
        print("2b. what the phone may send the PC is covered by the same permissions")
        for t in ("sms.new", "sms.thread_list", "sms.thread_messages"):
            check(f"{t} stays on the phone when 'Messages (read)' is Deny", shared.get(t) == "sms")
        for t in ("call.ringing", "call.state", "calls.history", "contacts.list"):
            check(f"{t} stays on the phone when 'Calls and contacts' is Deny", shared.get(t) == "calls")
        for t in ("device.info", "screen.state", "volume.state"):
            check(f"{t} is covered by the phone-status permission", shared.get(t) == "device_status")
        check("phone status leaves only on Allow or after a yes, never while the question is unanswered",
              d.get("STRICT") == "true false false false true false" and d.get("NEEDS_YES") == "device_status,sms,calls,clipboard,notifications"
              and d.get("STATUS_DEFAULT") == "ASK")
        check("the PC acts only on notifications it was sent, that may still be shared, with buttons only if sent",
              d.get("ACT") == "true true false false false")
        for t in ("sms.sent", "sms.mms_status", "permission.denied", "error", "ping"):
            check(f"{t} (the answer to something the PC did) is not held back", shared.get(t) == "null")
        check("Allow shares", d.get("MAY_ALLOW") == "true true true")
        check("Deny never does, whatever was answered before", d.get("MAY_DENY") == "false false false")
        check("Ask shares until its prompt is refused", d.get("MAY_ASK") == "true true false")
        service = (ANDROID / "BridgeService.kt").read_text(encoding="utf-8")
        send = service[service.find("    fun send(type: String, payload"):]
        send = send[:send.find("\n    }\n")]
        check("every message goes through that check before it is sent",
              "if (!maySend(type)) return" in send and send.index("maySend") < send.index("c.send(")
              and "PcAccess.sharedFeature(type)?.let { mayShare(it) }" in service
              and 'askAnswers.get(conn?.session?.sessionId ?: "", feature)' in service)
        mms = service[service.find("    private fun announceNewestMms("):]
        mms = mms[:mms.find("\n    }\n")]
        check("a new picture message is not announced either (it names the sender)",
              '!mayShare("sms")) return' in mms and mms.index('!mayShare("sms")') < mms.index("send("))
        check("the announcement is marked, so the PC doesn't take it as 'your text was sent'",
              'send("sms.sent",' in mms and '.put("mms", true))' in mms)
        for name, feature in (("NotificationRelay.kt", "notifications"), ("Clipboard.kt", "clipboard")):
            check(f"{name}: a refused prompt stops what is pushed too",
                  f'mayShare("{feature}") != false' in (ANDROID / name).read_text(encoding="utf-8"))
        print("3. what 'Ask' remembers for one connection")
        check("a yes is remembered", d.get("ANSWER_YES") == "true")
        check("a no is remembered", d.get("ANSWER_NO") == "false")
        check("no answer is not remembered", d.get("ANSWER_NONE") == "null")
        check("sending messages and placing calls ask every time", d.get("ANSWER_EVERY_TIME") == "null null")
        check("a new connection starts with nothing remembered", d.get("ANSWER_OTHER_SESSION") == "null null")
        print("4. requests that arrive while a prompt is open, and what a refusal says")
        check("reads the PC sends in bursts can wait for the answer", d.get("CAN_WAIT") == "true")
        check("sends, calls, input and other actions never wait", d.get("MUST_NOT_WAIT") == "true")
        check("without an open prompt nothing is held", d.get("WAIT_NO_PROMPT") == "false false")
        check("an open prompt holds requests, up to its limit", d.get("WAIT_HELD") == "true true false")
        check("…only for its own connection and permission", d.get("WAIT_OTHER_KEY") == "false")
        check("the answer releases them in order", d.get("WAIT_RELEASED") == "a,b")
        check("…and nothing is held afterwards", d.get("WAIT_CLOSED") == "false 0")
        check("nothing chosen: listing, copying, saving and photos all ask", d.get("FILES_NEW") == "ASK,ASK,ASK,ASK")
        for old, new in (("ALLOW", "ASK"), ("ASK", "ASK"), ("DENY", "DENY")):
            check(f"an older 'Files: {old.lower()}' makes all three parts {new.lower()}, and leaves photos alone",
                  d.get(f"FILES_OLD_{old}") == f"{new},{new},{new},ASK")
        for old, rest in (("ALLOW", "ASK"), ("DENY", "DENY")):
            check(f"setting one part after 'Files: {old.lower()}' doesn't move the other two, then or after a restart",
                  d.get(f"MIGRATED_{old}") == d.get(f"AGAIN_{old}") == f"ALLOW,{rest},{rest},ASK")
        check("a choice made on a part itself wins over the older one", d.get("OWN_CHOICE") == "DENY,DENY,ALLOW,ASK")
        check("denying one part keeps the others and leaves older versions the strictest",
              d.get("FILES_SET") == "files_browse=ASK,files_download=ASK,files_upload=DENY,files=DENY")
        check("allowing one part never allows the others",
              d.get("FILES_SET_NEW") == "files_browse=ALLOW,files_download=ASK,files_upload=ASK,files=ASK")
        check("camera and screen, apps, clipboard writes and notification replies start at Ask, device details at Deny",
              d.get("DEFAULT_SENSITIVE") == "ASK,ASK,ASK,ASK,DENY")
        check("an explicit choice is never changed by the new defaults", d.get("CHOSEN_KEPT") == ",".join(["ALLOW"] * 5))
        check("denied notifications deny replying too; allowed ones don't allow it", d.get("REPLY_DENY") == "DENY ASK")
        check("text from the PC can't add lines or turn the writing around in a question",
              d.get("DETAIL") == "“aAllow lasts: neverbc”")
        check("a changed permission forgets its earlier 'yes' only", d.get("FORGET") == "null true")
        check("a refused offer is named by its transfer id, not its file name",
              d.get("DENIAL_OFFER") == "feature,transfer_id,type t1")
        check("a refusal never repeats a number or message text", d.get("DENIAL_SMS") == "feature,type")
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
