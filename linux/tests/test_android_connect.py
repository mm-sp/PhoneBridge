#!/usr/bin/env python3
"""How the Android app tries its routes to the PC (ConnectAttempt.kt, compiled on a plain JVM): an unreachable route
moves on to the next, but the PC's own "not paired" / "busy with another phone" answer reaches the service. Also checks
that the service connects through that helper, which partial file each incoming transfer writes (PartFiles.kt), which
screen-capture prompt still counts (ConsentPrompt.kt), and some privacy guards in the sources. Skips the JVM checks without the Kotlin toolchain.
Run: python3 tests/test_android_connect.py"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import _kotlin as K  # noqa: E402

ANDROID = K.ANDROID_SRC
PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def main():
    try:
        tc = K.find()
    except K.ToolchainError as exc:
        print(f"SKIP: {exc}")
        return 0
    with K.Workdir() as tmp:
        built = K.compile(tc, [ANDROID / "ConnectAttempt.kt", HERE / "connect/Harness.kt"], Path(tmp) / "out")
        check("Android ConnectAttempt.kt compiles on the JVM", built.ok)
        if not built.ok:
            print((built.stdout + built.stderr)[-1500:])
        else:
            ran = K.run(tc, Path(tmp) / "out", "HarnessKt")
            d = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
            check("the harness ran", ran.ok)
            check("a route that works is used", d.get("SUCCESS") == "returned link")
            check("an unreachable route is just a failed route", d.get("UNREACHABLE") == "returned null")
            check("…and so is a failed handshake", d.get("BAD_HANDSHAKE") == "returned null")
            check("ordinary failures are reported to the caller", d.get("REPORTED") == "refused,handshake")
            check("'not paired' is passed on", d.get("UNPAIRED") == "unpaired")
            check("'busy' is passed on with the other phone's name", d.get("BUSY") == "busy Other Phone")
            check("after 'not paired' no further route is tried", d.get("ROUTES_UNPAIRED") == "usb,wifi UnpairedException")
            check("after 'busy' no further route is tried", d.get("ROUTES_BUSY") == "usb,wifi BusyException")

        # Partial files of PC -> phone transfers (PartFiles.kt): no two running transfers ever write the same one.
        built = K.compile(tc, [ANDROID / "PartFiles.kt", HERE / "connect/PartsHarness.kt"], Path(tmp) / "parts")
        check("Android PartFiles.kt compiles on the JVM", built.ok)
        if not built.ok:
            print((built.stdout + built.stderr)[-1500:])
        else:
            ran = K.run(tc, Path(tmp) / "parts", "PartsHarnessKt")
            d = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
            check("the parts harness ran", ran.ok)
            check("a transfer gets the resumable partial", d.get("FIRST") == ".pb-key1.part true null")
            check("the same file again meanwhile gets its own", d.get("TWIN") == ".pb-key1-t2.part false null")
            check("another file is unaffected", d.get("OTHER") == ".pb-key2.part true null")
            check("both may write theirs", d.get("BOTH_WRITE") == "yes,yes")
            check("the twin ending doesn't free the first one's partial",
                  d.get("TWIN_GONE") == ".pb-key1-t4.part false null")
            check("a retry after a reconnect takes the partial over and names the old transfer",
                  d.get("RETRY") == ".pb-key1.part true t1")
            check("…after which only the retry can write it", d.get("AFTER_TAKEOVER") == "no,yes")
            check("the old transfer ending doesn't free the retry's hold", d.get("OLD_RELEASE") == "true")
            check("a released partial can be resumed", d.get("FREE_AGAIN") == ".pb-key1.part true null")
            check("hostile ids stay inside the folder", d.get("HOSTILE") == "true .pb-k.part"
                  and d.get("HOSTILE_TWIN") == ".pb-k-xy.part")
            check("without a resume key the transfer id names the partial", d.get("NO_KEY") == ".pb-t7.part")
            check("a verified partial is set aside before saving, so a retry can't change it",
                  d.get("SEALED") == ".pb-k.part-a1.done first .pb-k.part")
            check("…and a transfer that was taken over can't set the retry's partial aside",
                  d.get("SEAL_TAKEN_OVER") == "no 14")
            check("saving never overwrites an earlier file",
                  d.get("SAVED") == "a.tar.gz=first|a.tar (1).gz=first|a.tar (2).gz=first"
                  and d.get("SAVED_PLAIN") == "notes=first|notes (1)=first")
            check("transfers finishing together get separate, whole files", d.get("TOGETHER") == "16 true")
            check("a failed copy leaves no file behind", d.get("FAILED_COPY") == "failed false")

        # Android's screen-capture prompt (ConsentPrompt.kt): only an answer nobody called off starts a capture.
        built = K.compile(tc, [ANDROID / "ConsentPrompt.kt", HERE / "connect/ConsentHarness.kt"], Path(tmp) / "consent")
        check("Android ConsentPrompt.kt compiles on the JVM", built.ok)
        if not built.ok:
            print((built.stdout + built.stderr)[-1500:])
        else:
            ran = K.run(tc, Path(tmp) / "consent", "ConsentHarnessKt")
            d = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
            check("the consent harness ran", ran.ok)
            check("a second request doesn't stack a second prompt", d.get("OPEN") == "1 1 null")
            check("an answer counts once", d.get("ANSWER") == "true false")
            check("an older prompt's answer doesn't count", d.get("OLD") == "false true")
            check("a called-off prompt can't start a capture afterwards", d.get("CANCEL") == "true false false")
            check("…and the next request gets a new one", d.get("AFTER_CANCEL") == "2")
            check("a prompt left open too long may be replaced, and still counts until then",
                  d.get("TIMED_OUT") == "true false true")
            check("…unless it was called off", d.get("LATE_CANCEL") == "true false")
            check("an earlier prompt's timer leaves the new one alone", d.get("OLD_TIMER") == "false null")
            check("a replaced prompt's answer no longer counts", d.get("REPLACED") == "true 3 false")

        # What the phone's clipboard sends (ClipRoute.kt).
        built = K.compile(tc, [ANDROID / "ClipRoute.kt", HERE / "connect/ClipHarness.kt"], Path(tmp) / "clip")
        check("Android ClipRoute.kt compiles on the JVM", built.ok)
        if not built.ok:
            print((built.stdout + built.stderr)[-1500:])
        else:
            ran = K.run(tc, Path(tmp) / "clip", "ClipHarnessKt")
            d = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
            check("the clipboard harness ran", ran.ok)
            check("text goes as text", d.get("TEXT") == "TEXT" and d.get("NOTHING") == "TEXT")
            check("a picture goes only as a picture, never as its address",
                  d.get("IMAGE") == "IMAGE" and d.get("MIXED") == "IMAGE")
            check("other clips keep the text route", d.get("NO_URI") == "TEXT" and d.get("FILE") == "TEXT")
            check("what the PC put on the clipboard is never sent back",
                  d.get("OWN_TEXT") == "SKIP" and d.get("OWN_IMAGE") == "SKIP")

        # When a text the PC sent counts as sent (SmsOutcome.kt).
        built = K.compile(tc, [ANDROID / "SmsOutcome.kt", HERE / "connect/SmsHarness.kt"], Path(tmp) / "sms")
        check("Android SmsOutcome.kt compiles on the JVM", built.ok)
        if not built.ok:
            print((built.stdout + built.stderr)[-1500:])
        else:
            ran = K.run(tc, Path(tmp) / "sms", "SmsHarnessKt")
            d = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
            check("the texting harness ran", ran.ok)
            check("a text counts as sent once the radio confirms it, only once", d.get("ONE") == "true null false")
            check("a long text needs every part confirmed", d.get("ALL") == "null null true")
            check("one failed part fails the message, once", d.get("FAILED") == "null false null null")
            check("without an answer nothing is claimed either way", d.get("SILENT") == "null true null false")
            check("the usual causes are named", d.get("REASONS") ==
                  "no mobile service|the phone's mobile radio is off (airplane mode?)|the phone couldn't send it (code 1)")

        # What the PC is told about a call (CallEvents.kt).
        built = K.compile(tc, [ANDROID / "CallEvents.kt", HERE / "connect/CallHarness.kt"], Path(tmp) / "call")
        check("Android CallEvents.kt compiles on the JVM", built.ok)
        if not built.ok:
            print((built.stdout + built.stderr)[-1500:])
        else:
            ran = K.run(tc, Path(tmp) / "call", "CallHarnessKt")
            d = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
            check("the call harness ran", ran.ok)
            check("nothing is reported while no call was ever there", d.get("START") == "-")
            check("an answered call stays incoming, and each report keeps its own number",
                  d.get("INCOMING") == "RINGING/111/ OFFHOOK/111/incoming OFFHOOK/111/incoming IDLE/111/ -")
            check("a dialled call is outgoing and doesn't inherit the previous number",
                  d.get("OUTGOING") == "OFFHOOK//outgoing IDLE//")
            check("a missed call ends, and the next caller starts clean",
                  d.get("MISSED") == "RINGING/222/ IDLE/222/ RINGING//")
            check("a PC that connects during a call hears the current state, and nothing once it is over",
                  d.get("CURRENT") == "- RINGING/333/ OFFHOOK/333/incoming -")

        # No message the phone sends may exceed what the PC takes (FrameLimit.kt).
        built = K.compile(tc, [ANDROID / "FrameLimit.kt", HERE / "connect/LimitHarness.kt"], Path(tmp) / "limit")
        check("Android FrameLimit.kt compiles on the JVM", built.ok)
        if not built.ok:
            print((built.stdout + built.stderr)[-1500:])
        else:
            ran = K.run(tc, Path(tmp) / "limit", "LimitHarnessKt")
            d = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
            crypto = (HERE.parent / "phonebridge/crypto.py").read_text(encoding="utf-8")
            pc_limit = re.search(r"^MAX_FRAME_BYTES = 8 \* 1024 \* 1024$", crypto, re.M)
            check("the limit harness ran", ran.ok)
            check("the phone's largest message, sealed, is one the PC takes",
                  pc_limit is not None and 0 < int(d.get("LIMIT", "0")) + 12 + 16 <= 8 * 1024 * 1024)
            check("…and pictures leave room for the rest of it",
                  int(d.get("LIMIT", "0")) - int(d.get("PREVIEWS", "0")) >= 2 * 1024 * 1024)
            check("an oversized answer names the request the PC is waiting for", d.get("REQUESTS") ==
                  "sms.list_threads,sms.get_thread,calls.history_request,contacts.list_request,photos.list,files.list,"
                  "apps.list_request" and d.get("NO_REQUEST") == "[]")
            check("pictures are given until their room is used up", d.get("TAKEN") == "4,6,0 made=2")
            check("…and none are made once one didn't fit", d.get("OVER") == "8,0,0 made=2")
            check("a page full of large previews stays within its room",
                  0 < int(d.get("PAGE", "0")) <= int(d.get("PREVIEWS", "0")))

        # Which picture messages go with each page of a conversation's texts (MmsWindow.kt).
        built = K.compile(tc, [ANDROID / "MmsWindow.kt", HERE / "connect/PagingHarness.kt"], Path(tmp) / "paging")
        check("Android MmsWindow.kt compiles on the JVM", built.ok)
        if not built.ok:
            print((built.stdout + built.stderr)[-1500:])
        else:
            ran = K.run(tc, Path(tmp) / "paging", "PagingHarnessKt")
            d = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
            check("the paging harness ran", ran.ok)
            check("every picture message is on exactly one page, also those between two pages",
                  d.get("TWO") == "500,550,700|300,350,450|50,150,250")
            check("a conversation on one page has them all", d.get("ALL") == d.get("EXACT")
                  == "50,150,250,300,350,450,500,550,700" and d.get("ONLY_PICTURES") == d.get("ALL"))
            check("a page beyond the last text takes none", d.get("BEYOND") == "true")

        # The PCs found by mDNS are resolved one after another (OneAtATime.kt).
        built = K.compile(tc, [ANDROID / "OneAtATime.kt", HERE / "connect/ResolveHarness.kt"], Path(tmp) / "resolve")
        check("Android OneAtATime.kt compiles on the JVM", built.ok)
        if not built.ok:
            print((built.stdout + built.stderr)[-1500:])
        else:
            ran = K.run(tc, Path(tmp) / "resolve", "ResolveHarnessKt")
            d = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
            check("the resolve harness ran", ran.ok)
            check("only one runs at a time", d.get("FIRST") == "a" and d.get("NEXT") == "a,b")
            check("every one gets its turn, in order", d.get("DRAINED") == "a,b,c" and d.get("IDLE_AGAIN") == "a,b,c,d")
            check("one that can't be started doesn't hold up the rest",
                  d.get("PASSED_OVER") == "a,b,c,d,e" and d.get("AFTER_FAILURE") == "a,b,c,d,e,f")
            check("an immediate answer is handled", d.get("IMMEDIATE") == "0,1,2,3,4")

        # The phone's new identity key while the PC hasn't acknowledged it (PendingRotation.kt).
        built = K.compile(tc, [ANDROID / "PendingRotation.kt", HERE / "connect/RotationHarness.kt"], Path(tmp) / "rotation")
        check("Android PendingRotation.kt compiles on the JVM", built.ok)
        if not built.ok:
            print((built.stdout + built.stderr)[-1500:])
        else:
            ran = K.run(tc, Path(tmp) / "rotation", "RotationHarnessKt")
            d = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
            check("the rotation harness ran", ran.ok)
            check("a waiting key goes over a link once", d.get("FIRST") == "key1" and d.get("AGAIN") == "null")
            check("a new link gets the same key, never a replacement the PC wouldn't acknowledge",
                  d.get("NEW_LINK") == "key1" and d.get("WRONG_ACK") == "0 key1")
            check("the acknowledged key is installed once, and the next rotation makes a new one",
                  d.get("ACKED") == "key1" and d.get("NEXT") == "key2")
            check("another PC gets a key of its own", d.get("OTHER_PC") == "key3")
            check("a key that couldn't be stored keeps waiting", d.get("AFTER_FAILURE") == "key3")

        built = K.compile(tc, [ANDROID / "PendingRotation.kt", HERE / "rotation/Harness.kt"], Path(tmp) / "rule")
        check("the phone's rotation rule compiles on the JVM", built.ok)
        if built.ok:
            ran = K.run(tc, Path(tmp) / "rule", "HarnessKt")
            d = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
            check("the next notice, signed by the trusted key, is applied", d.get("next") == "apply")
            check("test_rotation_replay_rejected (phone): replayed, skipped and forged notices are refused",
                  d.get("replay") == d.get("skipped") == d.get("forged") == "refuse")
            check("a repeat of the applied notice is only acknowledged", d.get("repeat") == "ack_again")
            check("test_rotation_old_key_cannot_rotate (phone)", d.get("oldkey") == "refuse")

        # Uploads that can no longer finish (TransferWatch.kt): the link is gone, or the PC takes nothing more.
        built = K.compile(tc, [ANDROID / "TransferWatch.kt", HERE / "connect/UploadHarness.kt"], Path(tmp) / "upload")
        check("Android TransferWatch.kt compiles on the JVM", built.ok)
        if not built.ok:
            print((built.stdout + built.stderr)[-1500:])
        else:
            ran = K.run(tc, Path(tmp) / "upload", "UploadHarnessKt")
            d = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
            check("the upload harness ran", ran.ok)
            check("an offer takes the first answer", d.get("ANSWERED") == "accept")
            check("a lost link answers its own waiting offers, and no other link's", d.get("LOST") == "accept lost -")
            check("a finished offer takes no more answers", d.get("CLOSED") == "-")
            check("only a write is timed, each one afresh",
                  d.get("IDLE") == "false" and d.get("READING") == "false" and d.get("MOVING") == "false,false,false")
            check("a write that fails by itself keeps its reason", d.get("OWN_FAILURE") == "reset")
            check("a write that takes too long is reported once", d.get("STALLED") == "true false")
            check("…and the failure that ending it causes says why",
                  d.get("REASON") == "IOException the PC stopped receiving the file")
            check("another thread can end a blocked write", d.get("THREADS") == "the PC stopped receiving the file")

        # A photo stored sideways is turned the way its EXIF orientation says (ExifTurn.kt).
        built = K.compile(tc, [ANDROID / "ExifTurn.kt", HERE / "connect/TurnHarness.kt"], Path(tmp) / "turn")
        check("Android ExifTurn.kt compiles on the JVM", built.ok)
        if not built.ok:
            print((built.stdout + built.stderr)[-1500:])
        else:
            ran = K.run(tc, Path(tmp) / "turn", "TurnHarnessKt")
            d = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
            check("the turn harness ran", ran.ok)
            check("a picture stored upright, or with no usable note, is left alone",
                  [d.get(f"O{n}") for n in (0, 1, 9)] == ["-", "-", "-"])
            wide, high = 3, 2
            # Where the EXIF standard shows the stored pixel in column c, row r, for each orientation value.
            shown = {2: lambda c, r: (wide - 1 - c, r), 3: lambda c, r: (wide - 1 - c, high - 1 - r),
                     4: lambda c, r: (c, high - 1 - r), 5: lambda c, r: (r, c), 6: lambda c, r: (high - 1 - r, c),
                     7: lambda c, r: (high - 1 - r, wide - 1 - c), 8: lambda c, r: (r, wide - 1 - c)}

            def turned(c: int, r: int, degrees: int, mirror: bool):
                w, h = wide, high
                for _ in range(degrees // 90):   # a quarter turn clockwise
                    c, r, w, h = h - 1 - r, c, h, w
                return (w - 1 - c, r) if mirror else (c, r)

            for n, where in shown.items():
                parts = d.get(f"O{n}", "-").split()
                check(f"EXIF orientation {n} puts every pixel where the standard shows it",
                      len(parts) == 2 and all(turned(c, r, int(parts[0]), parts[1] == "true") == where(c, r)
                                              for c in range(wide) for r in range(high)))

        # An address that accepts and then says nothing (Connection.kt itself; android.jar only to compile it).
        try:
            full = K.find(need_bc=True, need_android=True)
        except K.ToolchainError as exc:
            print(f"  (not run: a silent address, needs {exc})")
        else:
            sources = [ANDROID / n for n in ("Connection.kt", "PinnedTrust.kt", "RateLimits.kt", "RelayAddressPolicy.kt", "ConnectAttempt.kt", "SecureSession.kt", "Crypto.kt",
                                             "FrameLimit.kt", "RelayAuth.kt", "RelayApproval.kt", "Correlation.kt", "LocalIntent.kt")]
            built = K.compile(full, sources + [HERE / "connect/SilentPeerHarness.kt", HERE / "v4/android/util/Base64.kt", HERE / "v4/GateStub.kt", HERE / "connect/AuditStub.kt"],
                              Path(tmp) / "silent", bc=True, android=True)
            check("Android Connection.kt compiles on the JVM", built.ok)
            if not built.ok:
                print((built.stdout + built.stderr)[-1500:])
            else:
                ran = K.run(full, Path(tmp) / "silent", "dev.phonebridge.SilentPeerHarnessKt", bc=True)
                d = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
                check("a silent address ends the attempt, so the next route can be tried",
                      ran.ok and d.get("OUTCOME") == "SocketTimeoutException")
                if d.get("OUTCOME") != "SocketTimeoutException":
                    print(ran.stdout, ran.stderr[-800:])

    link = (ANDROID / "Connection.kt").read_text(encoding="utf-8")
    service = (ANDROID / "BridgeService.kt").read_text(encoding="utf-8")
    sending = service[service.find("    fun send(type: String"):service.find("    fun connection()")]
    check("an oversized message is refused before anything is written, and the link stays up",
          0 <= link.find("throw MessageTooLarge(type, bytes.size)") < link.find("writeLock.withLock { writeBlob(bytes) }")
          and 0 <= sending.find("catch (e: MessageTooLarge)") < sending.find("catch (e: Exception)")
          and 'put("request", FrameLimit.requestFor(type))' in sending and sending.count("c.close()") == 1)
    check("picture previews and app icons are kept within that limit",
          "previews.take { mmsThumb(ctx, p.getString(0)) }" in (ANDROID / "Sms.kt").read_text(encoding="utf-8")
          and "icons.take { runCatching { iconPng(" in (ANDROID / "Media.kt").read_text(encoding="utf-8"))

    paste = service[service.find("    private fun setClipboardFromPc("):service.find("private val batteryReceiver")]
    check("text the phone's clipboard won't take is reported instead of ending the app",
          0 <= paste.find("runCatching {") < paste.find(".setPrimaryClip(") < paste.find("if (set.isFailure)")
          < paste.find('send("error"') < paste.find("Clipboard.scheduleClear(this)"))

    handlers = service[service.find("    private fun dispatchAllowed("):service.find("    private fun bg(")]
    check("work a PC request does on the main thread can't end the app: its failure is reported",
          "fun onMain(block: () -> Unit) = main.post {" in handlers and "reportFailures(block)" in handlers
          and all(f'"{t}" -> onMain' in handlers for t in ("call.dial", "call.action", "apps.launch", "mirror.start",
                                                           "mirror.stop", "webcam.start", "webcam.switch", "webcam.stop"))
          and not re.search(r'-> main\.post \{ (?!pcListener)(calls|video|Apps|ScreenControl|Clipboard)', handlers))

    mdns = (ANDROID / "Mdns.kt").read_text(encoding="utf-8")
    check("each mDNS resolve has a listener of its own and waits its turn",
          mdns.count("nsd.resolveService(") == 1 and "OneAtATime<NsdServiceInfo>" in mdns
          and "nsd.resolveService(found, object : NsdManager.ResolveListener" in mdns
          and "resolving.add(info)" in mdns and mdns.count("finished()") == 2)

    calls = (ANDROID / "Calls.kt").read_text(encoding="utf-8")
    watching = calls[calls.find("private val events"):calls.find("fun startListening(")]
    check("the app sends call changes one at a time, in order, from the snapshot taken when they happened",
          "newSingleThreadExecutor()" in watching and "val event = events.onState(change, number)" in watching
          and "notices.execute" in watching and '"call.ringing"' in watching
          and 'svc.send("call.state", about.put("state", "ended"))' in watching)

    service = (ANDROID / "BridgeService.kt").read_text(encoding="utf-8")
    connected = service[service.find("private fun onConnected()"):service.find("fun isConnected()")]
    check("a new connection reports a call that is already there, from the thread the call listener uses",
          "main.post { calls.reportCurrent() }" in connected and "events.current()?.let { queue(it) }" in watching)

    sms = (ANDROID / "Sms.kt").read_text(encoding="utf-8")
    sending = sms[sms.find("fun send(svc"):sms.find("private fun failed(")]
    check("the app asks the radio for each part's result and says 'sent' only after it",
          "sendTextMessage(number, null, text, intents[0], null)" in sending
          and "sendMultipartTextMessage(number, null, parts, intents, null)" in sending
          and '"sms.sent"' not in sending and "if (sent) svc.later { runCatching { confirm(svc, number) } }" in sending)

    thread = sms[sms.find("    fun thread(ctx"):sms.find("    private fun mms(")]
    check("a page of a conversation reads where the newer page ended and takes its picture messages from that window",
          "c.moveToPosition(offset - 1)) oldestOfNewer = c.getLong(3)" in thread
          and "MmsWindow.of(offset, smsCount, total, msgs.lastOrNull()?.getLong(\"ts\"), oldestOfNewer)" in thread
          and "mms(ctx, threadId, window.first, window.second)" in thread)

    panels = (ANDROID / "PcPanels.kt").read_text(encoding="utf-8")
    picked =panels[panels.find("fun sendPicked("):panels.find("const val REQUEST_PICK")]
    check("a picked file whose size is unknown is explained, not skipped in silence",
          "if (!it.isNull(1)) size" in picked and "if (size < 0) {" in picked and "doesn't give its size" in picked
          and "if (size < 0) continue" not in picked)

    clipboard = (ANDROID / "Clipboard.kt").read_text(encoding="utf-8")
    sending = clipboard[clipboard.find("fun sendIfNew("):clipboard.find("fun allowed(")]
    check("the app decides the route before reading any clip as text",
          0 <= sending.find("ClipRoute.of(") < sending.find("coerceToText")
          and "ClipRoute.Kind.IMAGE -> return" in sending)

    video = (ANDROID / "Video.kt").read_text(encoding="utf-8")

    def member(text: str, head: str) -> str:
        """The source of one 4-space indented function, empty if it isn't there."""
        start = text.find(f"    {head}")
        end = text.find("\n    }\n", start)
        return text[start:end] if start >= 0 and end > start else ""

    check("stopping the mirror calls off an open capture prompt", "consent.cancel()" in member(video, "fun stopMirror()"))
    result = member(video, "fun onProjectionResult(")
    check("a prompt's result is checked before any capture starts",
          "if (!consent.answer(gen))" in result and result.index("consent.answer(gen)") < result.index("startMirror("))
    start = member(video, "private fun startMirror(")
    check("a capture that fails to start leaves no encoder or projection running",
          "stream?.stop()" in start and "proj.stop()" in start)
    camera = member(video, "private fun openCamera()")
    check("a failing camera query is reported, not thrown on the main thread",
          0 <= camera.find("try {") < camera.find("cm.cameraIdList") < camera.find('refuse("Couldn\'t use'))

    # Late callbacks (an MMS result, the call log after a call) must not hit workers that shut down with the service.
    service = (ANDROID / "BridgeService.kt").read_text(encoding="utf-8")
    later = member(service, "fun later(")
    destroy = member(service, "override fun onDestroy()")
    in_order = member(service, "fun inOrder(")
    check("work for a destroyed service is dropped instead of crashing the app",
          "RejectedExecutionException" in later and "RejectedExecutionException" in in_order
          and "inOrder { send(type, payload, re) }" in member(service, "fun send(type: String"))
    check("destroying the service cancels its delayed callbacks", "main.removeCallbacksAndMessages(null)" in destroy)
    check("the call listener and notification relay submit work the same way",
          all("worker.execute" not in (ANDROID / name).read_text(encoding="utf-8")
              for name in ("Calls.kt", "NotificationRelay.kt")))

    relay = (ANDROID / "NotificationRelay.kt").read_text(encoding="utf-8")
    check("what the PC must hear in order leaves on one thread of its own",
          "private val outbox = Executors.newSingleThreadExecutor()" in service
          and "outbox.execute" in in_order and "outbox.shutdownNow()" in destroy)
    listed = member(relay, "fun sendAll()")
    check("a notification, its updates and its removal can't overtake each other or the full list",
          'svc.inOrder { svc.send("notification.posted", out) }' in relay
          and 'svc.inOrder { svc.send("notification.removed"' in relay
          and 0 <= listed.find("svc.inOrder {") < listed.find("activeNotifications")
          < listed.find('svc.send("notifications.all"')
          and ".later {" not in relay and "execute" not in relay)
    copied = (ANDROID / "Clipboard.kt").read_text(encoding="utf-8")
    check("copies and new texts reach the PC in the order they happened",
          copied.count('svc.send("clipboard.update"') == 2 and copied.count("svc.inOrder {") == 2
          and "worker.execute" not in copied and 'inOrder { send("sms.new"' in service)
    check("a notification reply that can't be delivered is reported to the PC",
          "getOrDefault(false)" in member(relay, "fun handleAction(") and 'send("error"' in member(relay, "fun handleAction(")
          and member(relay, "private fun reply(").count("return false") == 2)
    fetch = member(service, "private fun fetch(")
    check("a file or photo that can't be sent is reported with the request it belongs to, on its own link only",
          'fetch(c, JSONObject().put("source_path"' in service and 'fetch(c, JSONObject().put("photo_id"' in service
          and 'if (c === conn) send("error", about.put("message", it))' in fetch)
    check("a request that fails on the phone is reported with its type, for the PC's loading bar",
          'put("message", it).put("request", request)' in member(service, "private fun bg(")
          and "fun bg(block: () -> Unit) = bg(type, block)" in member(service, "private fun dispatchAllowed("))
    media = (ANDROID / "Media.kt").read_text(encoding="utf-8")
    sends =media[media.find("    fun sendPhoto("):media.find("\nobject Files")] + member(media, "fun sendFile(")
    check("…and neither send gives up silently", "?: return" not in sends and "return\n" not in sends)
    launching = media[media.find("\nobject Apps"):]
    launching = member(launching, "fun launch(")
    gone = launching[launching.find("if (intent == null)"):launching.find("canDrawOverlays")]
    check("an app that can no longer be opened is reported to the PC, not ignored",
          'svc.send("error"' in gone and "?: return" not in launching)

    # The phone's PC-control tabs (Android views, checked in the source): a refusal is shown, never left "Loading…".
    panels = (ANDROID / "PcPanels.kt").read_text(encoding="utf-8")
    sections = {m.group(1): m.group(0) for m in
                re.finditer(r"^class (\w+Panel)\(.*?(?=^class |\Z)", panels, re.S | re.M)}
    for name in ("DevicePanel", "FilesPanel", "ScreenPanel", "AppsPanel", "PortsPanel", "ServersPanel"):
        check(f"{name} shows why the PC refused", "override fun onDenied(" in sections.get(name, ""))
    refused = member(sections.get("DevicePanel", ""), "override fun onDenied(")
    check("the Device tab stops asking after a refusal, so the PC's owner isn't asked over and over",
          "handler.removeCallbacks(poll)" in refused and 'button("Try again") { onShow() }' in refused
          and "handler.post" not in refused)
    route = member((ANDROID / "MainActivity.kt").read_text(encoding="utf-8"), "private fun routePcMessage(")
    check("a refusal and an approval from the PC reach the open tab",
          "current?.onDenied(" in route and 'p.optBoolean("approved")' in route and "current?.onShow()" in route)

    # A link that goes away takes the live PC view with it: no touches through a frozen picture, no tab left loading.
    activity = (ANDROID / "MainActivity.kt").read_text(encoding="utf-8")
    follow = member(activity, "private fun followLink(")
    resume = member(activity, "override fun onResume()")
    check("the tabs hear when their connection is gone, and the open one loads again over a new one",
          "if (link === shownLink) return" in follow
          and "if (shownLink != null) panels.forEach { it.onLinkLost() }" in follow
          and "if (reload && link != null) current?.onShow()" in follow
          and "runOnUiThread { refresh(); followLink() }" in resume
          and 0 <= resume.find("followLink(reload = false)") < resume.find("current?.onShow()"))
    screen = sections.get("ScreenPanel", "")
    lost = member(screen, "override fun onLinkLost()")
    halt = member(screen, "private fun stop(")
    check("a lost link ends the PC view without a goodbye over the new one", "stop(tellPc = false)" in lost)
    check("a stopped PC view clears its last frame and takes no more touches",
          "image.setImageDrawable(null)" in halt and "TouchControl(act, image) { if (streaming) input(it) }" in screen)
    check("the list of PC apps is dropped with the connection it came from",
          "apps = JSONArray()" in member(sections.get("AppsPanel", ""), "override fun onLinkLost()"))

    # Keys typed on the phone for the PC (pc.input) carry the names the PC knows (pc_remote.KEYSYMS).
    remote = (HERE.parent / "phonebridge/pc_remote.py").read_text(encoding="utf-8")
    table = remote[remote.find("KEYSYMS = {"):remote.find('"AudioMute"')]
    known = set(re.findall(r'"(\w+)": Gdk\.', table))
    emitted = set(re.findall(r'onKey\("(\w+)"\)', (ANDROID / "InAppKeyboard.kt").read_text(encoding="utf-8")))
    capture = panels[panels.find("class KeyCaptureView("):panels.find("class PortsPanel(")]
    emitted |= set(re.findall(r'onKey\("(\w+)"\)', capture))
    check("the PC knows every key name the phone's keyboards emit",
          {"BackSpace", "Return"} <= emitted and emitted <= known)
    full = panels[panels.find("class FullScreenView("):panels.find("class TouchControl(")]
    check("the full-screen PC view sends those names unchanged",
          full.count('.put("kind", "key").put("key", k)') == 2 and full.count('.put("kind", "key")') == 2)

    upload = media[media.find("    fun send(svc: BridgeService"):media.find("    fun onAnswer(")]
    check("every write of an upload's data connection is watched, and the watch ends with the connection",
          upload.count("dc.sendRaw(") == 3 and upload.count("watch.write { dc.sendRaw(") == 3
          and "if (watch.expired()) Thread({ dc.close() }" in upload
          and 0 <= upload.find("watching.cancel(false)") < upload.find("offers.close(id)"))
    check("an offer is tied to the link it went out on",
          0 <= upload.find("val answer = offers.open(id, c)") < upload.find('c.send("file.offer", offer, re = re)'))
    looped = service[service.find("    private fun connectionLoop()"):service.find("    private fun stopQuietly(")]
    ending = looped[looped.find("} finally {"):]
    check("a lost control link fails the uploads still waiting on it",
          0 <= ending.find("c.close()") < ending.find("Transfer.onLinkLost(c)"))
    check("the goodbye of a stopping service is not written on the main thread",
          'Thread({ c.endSession("app_stopped") }' in destroy and "goodbye.join(GOODBYE_WAIT_MS)" in destroy
          and destroy.count("endSession(") == 1 and destroy.find("goodbye.join(") < destroy.find("c.close()"))
    sync = (ANDROID / "ScreenSync.kt").read_text(encoding="utf-8")
    check("latency probes are shared safely between threads and drop the oldest",
          "Collections.synchronizedMap(object : LinkedHashMap<Long, Long>()" in sync
          and "removeEldestEntry" in sync and "probes.keys" not in sync)

    receive = (ANDROID / "Media.kt").read_text(encoding="utf-8")
    receive = receive[receive.find("    fun receive(svc: BridgeService"):receive.find("\nobject Apps")]
    check("receiving writes the partial only while holding it, and releases it",
          receive.count("out.write(") == 1 and "parts.whileHeld(claim) { out.write(chunk) }" in receive
          and "parts.release(claim)" in receive and '".pb-' not in receive)
    check("receiving saves a set-aside copy under a reserved name",
          "parts.seal(claim)" in receive and "PartFiles.saveCopy(verified, destDir, name)" in receive
          and "part.copyTo(" not in receive)

    # The service itself needs Android to run, so check its source: every connection attempt goes through the helper.
    service = (ANDROID / "BridgeService.kt").read_text(encoding="utf-8")
    body = re.search(r"private fun tryOpen\(.*?\n    }\n", service, re.S)
    check("tryOpen exists", body is not None)
    text = body.group(0) if body else ""
    check("every Connection.open in tryOpen goes through tryRoute (no catch-all can swallow the PC's answer)",
          text.count("Connection.open(") >= 4 and text.count("tryRoute") == text.count("Connection.open(") and "catch" not in text)
    loop = re.search(r"val c = try \{\s*tryOpen\(pc\).*?if \(c == null\)", service, re.S)
    check("the connection loop handles both answers from the connection attempt",
          loop is not None and "catch (e: BusyException)" in loop.group(0) and "catch (e: UnpairedException)" in loop.group(0))
    check("pairing anew ends the link to the previously paired PC",
          "later { dropIfRepaired() }" in service and "!= connectedTo) c.endSession(" in service)
    repaired = service.find("if (!stillPaired(pc))")
    check("…also one that was still being set up, and its address never lands in the new PC's record",
          0 <= repaired < service.find("connectedTo = pc.fingerprint")
          and "if (stillPaired(pc)) Store.updateLan(" in text)

    def kotlin_function(file: str, head: str) -> str:
        """The source of one function (4-space indented member), empty if it isn't there."""
        text = (ANDROID / file).read_text(encoding="utf-8")
        start = text.find(f"    {head}")
        end = text.find("\n    }\n", start)
        return text[start:end] if start >= 0 and end > start else ""

    # Privacy switches that guard code paths needing Android: check the guard comes before the data leaves.
    for file, head, guard in (
        ("InputService.kt", "private fun sendToPc(", "Clipboard.allowed("),
        ("InputService.kt", "fun copySelection()", "Clipboard.allowed("),
        ("NotificationRelay.kt", "override fun onNotificationRemoved(", "shareable("),
        ("NotificationRelay.kt", "private fun outgoing(", "shareable("),
    ):
        text = kotlin_function(file, head)
        send = text.find(".send(")
        check(f"{file} {head.split('(')[0].split()[-1]}: the privacy setting is checked before anything is sent",
              guard in text and (send < 0 or text.index(guard) < send))

    expiry = kotlin_function("Clipboard.kt", "fun scheduleClear(")
    called_off = expiry.find("removeCallbacks(")
    check("a newer clip from the PC calls off the earlier one's expiry, so it keeps its full time",
          0 <= called_off < expiry.find("if (seconds <= 0) return") and "postDelayed(" in expiry[called_off:]
          and expiry.count("Handler(") == 0)

    # Screen-sync commands arrive on the connection thread, which has no Looper: a window added there fails, and one
    # added on the main thread can only be removed there.
    dim = kotlin_function("DisplayPower.kt", "fun dim(")
    undo = kotlin_function("DisplayPower.kt", "fun restore(")
    check("the dim overlay is added on the main thread, and the caller learns whether that worked",
          "main.post(added)" in dim and "added.get(" in dim and "added.cancel(" in dim and "addView(" not in dim
          and "addView(" in kotlin_function("DisplayPower.kt", "private fun addDimOverlay("))
    check("…and doesn't swallow the touches that go through it (Android 12+ untrusted-touch rule)",
          "alpha = MAX_PASS_THROUGH_ALPHA" in kotlin_function("DisplayPower.kt", "private fun addDimOverlay(")
          and "MAX_PASS_THROUGH_ALPHA = 0.8f" in (ANDROID / "DisplayPower.kt").read_text(encoding="utf-8"))
    check("a restore calls off a dim that is still waiting for the main thread, so the phone can't be left dark",
          0 <= undo.find("adding?.cancel(false)") < undo.find("removeDimOverlay") and "adding = added" in dim)
    check("…and removed there",
          "removeView(" not in undo and "removeDimOverlay" in undo
          and "removeView(" in kotlin_function("DisplayPower.kt", "private fun removeDimOverlay(")
          and "Looper.getMainLooper()" in (ANDROID / "DisplayPower.kt").read_text(encoding="utf-8"))

    check("with notifications off, the mirror request doesn't tell the PC to tap one",
          "areNotificationsEnabled()" in video and "PhoneBridge notifications are off on the phone" in video)
    pairing = (ANDROID / "Pairing.kt").read_text(encoding="utf-8")
    saved = pairing.find("Store.save(ctx, pc)")
    check("a new pairing forgets the relay an earlier one named (the new PC sends its own)",
          0 <= saved < pairing.find("Relay.remove(ctx)", saved))
    receive_guard = receive.find("if (!destDir.isDirectory)")
    check("a folder the phone can't create is reported as that, not as a lack of space",
          0 <= receive.find("destDir.mkdirs()") < receive_guard < receive.find("destDir.usableSpace")
          and "allow Storage permission" in receive[receive_guard:receive.find("destDir.usableSpace")])
    # Re-encoding a picture drops the file's orientation note: each place that does so turns the pixels first.
    pictures = (ANDROID / "Pictures.kt").read_text(encoding="utf-8")
    turn = member(pictures, "fun upright(")
    check("the note is read from JPEG files only (the decoder turns HEIF itself), rotating before mirroring",
          "it.read() == 0xFF && it.read() == 0xD8" in turn and "ExifTurn.of(" in turn
          and 0 <= turn.find("postRotate(") < turn.find("postScale(-1f, 1f)"))
    shrink = member((ANDROID / "Mms.kt").read_text(encoding="utf-8"), "private fun fitImage(")
    thumb = member((ANDROID / "Sms.kt").read_text(encoding="utf-8"), "private fun mmsThumb(")
    clip = member((ANDROID / "Clipboard.kt").read_text(encoding="utf-8"), "private fun sendImageIfNew(")
    check("a picture shrunk for MMS is turned the right way up before it is compressed",
          0 <= shrink.find("Pictures.upright(stored)") < shrink.find(".compress("))
    check("…as are message previews and pictures copied to the PC",
          all(0 <= f.find("Pictures.upright(") < f.find(".compress(") for f in (thumb, clip)))
    rotate = member((ANDROID / "BridgeService.kt").read_text(encoding="utf-8"), "fun rotateIdentity()")
    check("the app doesn't call a new identity key sent without a connection, and offers a waiting one again",
          0 <= rotate.find("conn ?: return false") < rotate.find("pendingIdentity.offer(") < rotate.find('send("identity.rotate"')
          and rotate.count("Identity.generate()") == 1
          # a new key is made only when none waits, in memory or on disk, and is on disk before it is sent
          and "Store.pendingIdentity(this) ?: SecureSession.Identity.generate().also { Store.setPendingIdentity(this, it) }" in rotate)
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
