#!/usr/bin/env python3
"""Builds the Security page against a real ControlChannelServer and drives its buttons (needs a display or xvfb-run).
Run: `xvfb-run -a python3 tests/test_security_ui.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import json
import os
import shutil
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

from phonebridge import pairing, tls_identity, transport  # noqa: E402
from phonebridge.app import PhoneBridgeApp  # noqa: E402
from phonebridge.net_thread import NetThread  # noqa: E402
from phonebridge.security import anchor, keystore, ledger as L, permissions as P  # noqa: E402
from phonebridge.ui.security_page import SecurityPage  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def texts(widget, out=None):
    out = [] if out is None else out
    for attr in ("get_title", "get_subtitle", "get_label"):
        fn = getattr(widget, attr, None)
        if fn:
            try:
                v = fn()
                if v:
                    out.append(v)
            except Exception:  # noqa: BLE001
                pass
    child = widget.get_first_child()
    while child is not None:
        texts(child, out)
        child = child.get_next_sibling()
    return out


def wait_for(condition, seconds: float = 5.0) -> bool:
    """Runs the GTK loop until condition() holds (what a background thread reports arrives through it)."""
    end = time.monotonic() + seconds
    context = GLib.MainContext.default()
    while not condition():
        if time.monotonic() > end:
            return False
        if not context.iteration(False):
            time.sleep(0.01)
    return True


def main():
    pairing.DEVICES_DIR = tmp / "devices"
    tls_identity.CONFIG_DIR, tls_identity.CERT_PATH, tls_identity.KEY_PATH = tmp, tmp / "c.pem", tmp / "k.pem"
    keystore.DEFAULT_CONFIG_DIR = tmp
    dev = pairing.PairedDevice(fingerprint="abcd1234abcd1234", name="UI Phone", session_key=os.urandom(32))
    dev.save()
    net = NetThread(); net.start()
    server = transport.ControlChannelServer(port=0)
    server.ledger = L.LocalLedger(tmp / "audit.jsonl", keystore.for_config_dir(tmp))
    server.audit(L.AUTH_FAIL, "zzzz", reason="unknown_device")
    net.run_coro(server.start()).result(10)
    toasts = []
    revoked = []
    app = Adw.Application(application_id="dev.phonebridge.test")

    def run(_app):
        win = Adw.ApplicationWindow(application=app)
        page = SecurityPage(server, net, on_toast=toasts.append, on_revoked=revoked.append)
        win.set_content(page); win.present()
        t = texts(page)
        check("page shows the verified ledger", any("Audit ledger verified" in x for x in t))
        check("page shows the paired device and its fingerprint", "UI Phone" in t and any("abcd 1234 abcd 1234" in x for x in t))
        check("page lists every feature", all(label in t for label in P.FEATURES.values()))
        check("page shows the failed-auth event", any("Authentication FAILED" in x for x in t))
        check("keystore status is shown honestly (file fallback is flagged as not protected)",
              any("NOT PROTECTED" in x for x in t) or any("Keys are held" in x for x in t))

        # flip a permission through the UI model
        P.on_change.append(lambda d, f, m: server.audit(L.PERMISSION, d.fingerprint, feature=f, mode=m))
        P.set_mode(pairing.PairedDevice.load(dev.fingerprint), "sms", P.DENY)
        check("a UI permission change persists", pairing.PairedDevice.load(dev.fingerprint).permissions["sms"] == "deny")
        check("…and is recorded in the ledger via the app's hook",
              any(r["type"] == L.PERMISSION and r["meta"] == {"feature": "sms", "mode": "deny"} for r in server.ledger.records()))

        allow = type("Combo", (), {"get_selected": lambda self: 0})()   # "Allow" picked for a PC capability
        for answer, label in (("cancel", "cancel leaves it off"), ("15", "15 minutes is granted")):
            page._on_mode_changed(allow, None, dev.fingerprint, "pc.screen")
            check("Allow for a PC capability asks how long before switching on",
                  not pairing.PairedDevice.load(dev.fingerprint).pc_control_active())
            check("the screen is never offered \"forever\"", not page._chooser.has_response("forever"))
            page._chooser.response(answer)
            stored = pairing.PairedDevice.load(dev.fingerprint)
            check(label, list(stored.pc_grants) == (["pc.screen"] if answer == "15" else []))
        P.set_mode(stored, "pc.screen", P.DENY)

        class Offline(anchor.AnchorBackend):
            def blocks(self, _pub):
                raise OSError("connection refused")

        class Garbage(anchor.AnchorBackend):
            def __init__(self, blocks):
                self.answer = blocks

            def blocks(self, _pub):
                return self.answer

        local = server.ledger
        server.ledger = anchor.PrivateBlockchain(local, Offline(), every_records=10 ** 6, every_seconds=10 ** 9)
        page.refresh()
        check("an anchor check that could not be made is said, not passed over", wait_for(lambda: any(
            "anchor service unreachable" in x and "local ledger verified only" in x for x in texts(page))))
        # A source that is always ready, below the default priority: what continuous redrawing does to the loop.
        busy = GLib.idle_add(lambda: True, priority=GLib.PRIORITY_HIGH_IDLE)
        for what, backend, expected in (("unreachable", Offline(), "anchor service unreachable"),
                                        ("failed", Garbage([{}]), "FAILED VERIFICATION")):
            server.ledger = anchor.PrivateBlockchain(local, backend, every_records=10 ** 6, every_seconds=10 ** 9)
            page.refresh()
            check(f"the anchors' verdict ({what}) is shown even while redraws keep the loop busy",
                  wait_for(lambda: any(expected in x for x in texts(page))))
        GLib.source_remove(busy)
        for what, answer in (("a block without its fields", [{}]), ("something that is no list", 7),
                             ("a list of numbers", [1])):
            server.ledger = anchor.PrivateBlockchain(local, Garbage(answer), every_records=10 ** 6,
                                                     every_seconds=10 ** 9)
            try:
                page.refresh()
                shown = wait_for(lambda: any("FAILED VERIFICATION" in x for x in texts(page)))
            except Exception:  # noqa: BLE001
                shown = False
            check(f"an anchor service answering with {what} fails verification instead of breaking the page", shown)

        class Silent(anchor.AnchorBackend):
            """A service that takes its time: it answers (with nothing) only once released."""

            def __init__(self):
                self.release, self.asked = threading.Event(), 0

            def blocks(self, _pub):
                self.asked += 1
                self.release.wait(20)
                return []

        slow = Silent()
        server.ledger = anchor.PrivateBlockchain(local, slow, every_records=10 ** 6, every_seconds=10 ** 9)
        started = time.monotonic()
        page.refresh()
        t = texts(page)
        check("a slow anchor service doesn't hold up the page, which shows what the log itself proves meanwhile",
              time.monotonic() - started < 5 and "Audit ledger verified" in t
              and any("checking the anchors" in x for x in t))
        page.refresh()   # rebuilt while the first check is still out
        first_row = page._ledger_shown  # noqa: SLF001
        slow.release.set()
        check("…and the anchors' answer replaces that note when it arrives", wait_for(
            lambda: any("no anchors yet" in x for x in texts(page))) and page._ledger_shown is first_row  # noqa: SLF001
              and not any("checking the anchors" in x for x in texts(page)))

        started = time.monotonic()
        held = Silent()
        slow_app = PhoneBridgeApp()
        slow_app._maybe_anchor = lambda made, _cfg: anchor.PrivateBlockchain(  # noqa: SLF001
            made, held, every_records=10 ** 6, every_seconds=10 ** 9)
        hooks = len(P.on_change)
        slow_app._start_security_engine()  # noqa: SLF001
        check("starting the app doesn't wait for the anchor service either",
              time.monotonic() - started < 5 and wait_for(lambda: held.asked == 1))
        held.release.set()
        del P.on_change[hooks:]

        tampered = L.LocalLedger(tmp / "tampered.jsonl", keystore.for_config_dir(tmp))
        tampered.append(L.AUTH_FAIL, "zzzz")
        with (tmp / "tampered.jsonl").open("ab") as fh:
            fh.write(b"\xff\xfe not text\n")
        try:
            server.ledger = tampered
            page.refresh()
            shown = any("FAILED VERIFICATION" in x for x in texts(page))
            L.LocalLedger(tmp / "tampered.jsonl", keystore.for_config_dir(tmp))   # and the app can still start with it
        except Exception:  # noqa: BLE001
            shown = False
        check("a log with bytes that aren't text fails verification instead of breaking the page or the ledger", shown)
        reported = L.LocalLedger(tmp / "tampered.jsonl", keystore.for_config_dir(tmp))
        server.ledger = reported
        slow_app.server.ledger = reported
        slow_app._verify_ledger(reported)  # noqa: SLF001
        check("the start-up check records a failed verification in the ledger",
              b"ledger_verification_failed" in (tmp / "tampered.jsonl").read_bytes())
        # A tampered log is what this page is there to report: lines that parse but aren't records must not break it.
        broken = L.LocalLedger(tmp / "broken.jsonl", keystore.for_config_dir(tmp))
        broken.append(L.AUTH_FAIL, "zzzz", reason="unknown_device")
        with (tmp / "broken.jsonl").open("a") as fh:
            fh.write('7\n{"hash": "x"}\n[1]\n{"type": "auth.failed", "ts": "soon", "meta": 3}\n')
        server.ledger = broken
        try:
            page.refresh()
            shown = texts(page)
        except Exception as exc:  # noqa: BLE001
            shown = [repr(exc)]
        check("a log with lines that aren't records fails verification on the page instead of breaking it",
              any("FAILED VERIFICATION" in x for x in shown) and any("Authentication FAILED" in x for x in shown))
        check("…and the page's switches still work afterwards", page._building is False)  # noqa: SLF001
        for text in ('7\n', '[1]\n'):
            (tmp / "odd.jsonl").write_text(text)
            try:
                L.LocalLedger(tmp / "odd.jsonl", keystore.for_config_dir(tmp)).append(L.AUTH_FAIL, "zzzz")
                started = True
            except Exception:  # noqa: BLE001 - this left the app without any audit ledger
                started = False
            check(f"a log starting with {text.strip()!r} still gets new events recorded", started)
        server.ledger = local

        config = tmp / "anchorcfg"
        config.mkdir()
        check("no anchor.json: the plain ledger", PhoneBridgeApp._maybe_anchor(local, config) is local)
        for bad in ("[1]", '{"url": 5}', '{"url": "http://x", "service_pub": 3}', '{"file": ["a"]}', "{}", "not json"):
            (config / "anchor.json").write_text(bad)
            try:
                kept = PhoneBridgeApp._maybe_anchor(local, config) is local
            except Exception:  # noqa: BLE001 - this used to leave the app without any audit ledger
                kept = False
            check(f"an unusable anchor.json ({bad}) keeps the plain ledger", kept)
        for good, backend in (('{"url": "http://nas.local:8480"}', anchor.HttpAnchor),
                              (json.dumps({"file": str(config / "a.jsonl")}), anchor.FileAnchor)):
            (config / "anchor.json").write_text(good)
            made = PhoneBridgeApp._maybe_anchor(local, config)
            check(f"a usable anchor.json gives an anchored ledger ({backend.__name__})",
                  isinstance(made, anchor.PrivateBlockchain) and isinstance(made.backend, backend))

        page._on_disconnect_all(None)
        check("DISCONNECT ALL puts the server in lockdown", server.locked_down and toasts and "blocked" in toasts[-1])
        check("…and the page now offers to resume", any("Resume connections" in x for x in texts(page)))
        page._on_resume(None)

        def after_resume():
            check("resume lifts the lockdown", not server.locked_down)
            asyncio.run_coroutine_threadsafe(server.revoke(dev.fingerprint), net.loop).result(5)
            page.refresh()
            check("revoked device disappears from the dashboard", "UI Phone" not in texts(page))
            check("ledger on the page still verifies after all of it", server.ledger.verify().ok)
            app.quit()
            return False
        GLib.timeout_add(600, after_resume)

    app.connect("activate", run)
    app.run([])
    print(f"\n{PASS} passed, {FAIL} failed")
    shutil.rmtree(tmp, ignore_errors=True)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
