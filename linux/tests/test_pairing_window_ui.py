#!/usr/bin/env python3
"""The Pair dialog swaps in a fresh QR code/PIN when the current one is spent (one-minute life, single use) and keeps the
countdown honest. Needs a display or xvfb-run: `xvfb-run -a python3 tests/test_pairing_window_ui.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
tmp = Path(tempfile.mkdtemp())
os.environ["HOME"] = str(tmp)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib  # noqa: E402

from phonebridge import pairing, qr, tls_identity, wifi_pairing  # noqa: E402
from phonebridge.ui.pairing_window import PairingWindow  # noqa: E402

tempfile.tempdir = str(tmp / "temp")   # the dialog's own temporary files, counted below
Path(tempfile.tempdir).mkdir()


def qr_dirs() -> list:
    return sorted(Path(tempfile.tempdir).glob("phonebridge-qr-*"))

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


class FakeServer:
    port = 28100
    cert_fingerprint = "ab" * 32


def pump(seconds: float) -> None:
    context = GLib.MainContext.default()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        context.iteration(False)
        time.sleep(0.01)


def wifi_offer_key() -> str | None:
    """What a phone connecting over Wi-Fi right now is offered: the code's public key, or None if nobody listens."""
    pump(0.8)   # the old code's listeners take up to half a second to let go of the port
    try:
        with socket.create_connection(("127.0.0.1", wifi_pairing.PAIR_PORT), timeout=2) as sock:
            return json.loads(sock.makefile("rb").readline())["pub"]
    except (OSError, ValueError, KeyError):
        return None


def during_handshake(win):
    """A listener whose phone was allowed is still busy: the code is spent, but nothing may be swapped yet."""
    win._cancel.set()                      # end the real listeners
    current, cancel = win._pending, threading.Event()
    current.used = True
    seen = {}
    context = GLib.MainContext.default()

    def phone_still_confirming(*_a, **kwargs):
        answers = threading.Timer(0.3, lambda: seen.__setitem__("asked", True))
        answers.start()
        win._busy = threading.current_thread()   # what _confirm does once the question is up
        seen["entered"] = True
        release.wait(10)
        raise pairing.PairingError("the phone cancelled")

    release = threading.Event()
    real = wifi_pairing.accept_one_pairing_wifi
    wifi_pairing.accept_one_pairing_wifi = phone_still_confirming
    try:
        listener = threading.Thread(target=win._listen, args=("wifi", current, cancel), daemon=True)
        listener.start()
        for _ in range(200):
            if seen.get("entered"):
                break
            time.sleep(0.02)
        win._tick()
        check("while the phone is still confirming, the spent code is not swapped", win._pending is current)
        release.set()
        listener.join(5)
        # Back to the real listener before the main loop runs: the dialog's own timer may swap the code during it, and a
        # new listener on the stand-in would mark the dialog busy again.
        wifi_pairing.accept_one_pairing_wifi = real
        while context.iteration(False):
            pass
        check("when that handshake ends the dialog is free again", win._busy is None and not listener.is_alive())
        win._tick()
        check("…and the next tick brings a new code", win._pending is not current)
    finally:
        wifi_pairing.accept_one_pairing_wifi = real


def main():
    pairing.DEVICES_DIR = tmp / "devices"
    pairing.PAIRING_TTL_SECONDS = 2          # shrink the minute so the test is quick
    wifi_pairing.PAIR_PORT = 28192
    app = Adw.Application(application_id="dev.phonebridge.pairtest")
    seen = []

    def run(_a):
        host = Adw.ApplicationWindow(application=app)
        host.present()
        win = PairingWindow(host, on_paired=lambda d: None, server=FakeServer())
        win.present()

        state = {"first": None, "t": 0}

        def poll():
            state["t"] += 0.25
            p = win._pending
            if state["first"] is None:
                if p is not None and win._pin_label.get_label():
                    state["first"] = (p, p.token, win._pin_label.get_label(), win._timer_label.get_label())
                elif state["t"] > 20:
                    check("a code was shown at all", False); app.quit(); return False
                return True
            p1, t1, pin1, timer1 = state["first"]
            if p is p1 and state["t"] < 30:
                return True            # not replaced yet (2 s life + up to 1 s tick)
            pin2 = win._pin_label.get_label()
            check("a code is shown with a countdown", bool(pin1) and "refreshes in" in timer1)
            check("when the code expires a NEW one replaces it", p is not p1 and p.token != t1)
            check("the displayed PIN changed with it", pin1 != pin2 and p.token in pin2.replace(" ", ""))
            check("the expired code can no longer pair anyone", p1.is_spent())
            check("the new code is fresh", not p.is_spent())
            pairing.PAIRING_TTL_SECONDS = 60   # seen to expire: from here a slow machine must not swap codes mid-check
            check("a phone can reach the new code over Wi-Fi", wifi_offer_key() == win._pending.keypair.public_b64())
            for _ in range(2):
                pump(0.2)   # the current code's listener is back in accept() after the probe above
                win._start_pairing()
                check("…and the one after it, with no gap in the listening",
                      wifi_offer_key() == win._pending.keypair.public_b64()
                      and "unavailable" not in win._status_label.get_label())
            check("only the current code's picture is on disk", qr_dirs() == [win._qr_tmp_path.parent]
                  and win._qr_tmp_path.is_file())
            during_handshake(win)
            real_render = qr.render_qr

            def no_qrcode(*_a):
                raise ImportError("No module named 'qrcode'")

            qr.render_qr = no_qrcode
            try:
                win._start_pairing()
                check("without a QR code the dialog still offers the PIN", win._pin_label.get_label() == win._pending.token)
            finally:
                qr.render_qr = real_render
            pairing.PAIRING_TTL_SECONDS = 2
            win._start_pairing()
            last = win._pending
            win.close()
            check("closing the dialog leaves no picture or folder behind", qr_dirs() == [])
            pump(pairing.PAIRING_TTL_SECONDS + 2.5)   # past the code's life and the dialog's next ticks
            check("a closed dialog makes no new code once the last one expires",
                  win._pending is last and qr_dirs() == [])
            check("…nothing listens for a phone, and none is told a pairing is open",
                  wifi_offer_key() is None and wifi_pairing.active_pairing is None)
            early = PairingWindow(host, on_paired=lambda d: None, server=FakeServer())
            early.present()
            early.close()   # closed before it had started its first code
            pump(0.3)
            check("a dialog closed at once never starts listening",
                  early._pending is None and wifi_pairing.active_pairing is None and wifi_offer_key() is None)
            app.quit()
            return False

        GLib.timeout_add(250, poll)

    app.connect("activate", run)
    app.run([])
    print(f"\n{PASS} passed, {FAIL} failed")
    shutil.rmtree(tmp, ignore_errors=True)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
