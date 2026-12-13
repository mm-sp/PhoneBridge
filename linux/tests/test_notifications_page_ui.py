#!/usr/bin/env python3
"""The Notifications tab: a reply being typed survives the updates a chat notification gets with every new message.
Run: `xvfb-run -a python3 tests/test_notifications_page_ui.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
tmp = Path(tempfile.mkdtemp())
os.environ["HOME"] = str(tmp)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from phonebridge.ui.notifications_page import NotificationsPage  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def chat(notif_id: str, text: str, reply: bool = True) -> dict:
    actions = [{"id": "action:0", "label": "Reply", "is_reply": True}] if reply else []
    return {"id": notif_id, "app": "Chat", "title": notif_id, "text": text, "actions": actions}


def settle() -> None:
    context = GLib.MainContext.default()
    for _ in range(50):
        context.iteration(False)


def drafts(app) -> None:
    sent = []
    page = NotificationsPage(lambda *a: sent.append(a), lambda: None)
    window = Gtk.ApplicationWindow(application=app, child=page, default_width=600, default_height=500)
    window.present()
    page.set_all([chat("anna", "hi"), chat("ben", "yo")])
    settle()

    def entry(notif_id):
        return page._entries[notif_id]

    def focused(notif_id) -> bool:
        focus = window.get_focus()
        return focus is not None and (focus is entry(notif_id) or focus.is_ancestor(entry(notif_id)))

    entry("anna").grab_focus()
    entry("anna").set_text("on my wy")
    entry("anna").set_position(7)
    before = entry("anna")
    page.add_notification(chat("anna", "hi\nare you there?"))
    settle()
    check("the notification is rebuilt with the new text", entry("anna") is not before)
    check("the half-typed reply is still there", entry("anna").get_text() == "on my wy")
    check("…with the keyboard and the cursor where they were", focused("anna") and entry("anna").get_position() == 7)

    page.add_notification(chat("ben", "yo again"))
    settle()
    check("another notification updating leaves the keyboard where it is", focused("anna"))
    check("…and gets no one else's text", entry("ben").get_text() == "")

    page.set_all([chat("ben", "yo"), chat("anna", "hi")])
    settle()
    check("a refresh from the phone keeps the typed reply", entry("anna").get_text() == "on my wy" and focused("anna"))

    entry("anna").emit("activate")
    check("the reply that is sent is the typed one", sent == [("anna", "reply", "on my wy")])
    page.add_notification(chat("anna", "ok"))
    settle()
    check("a sent reply doesn't come back", entry("anna").get_text() == "")

    entry("ben").set_text("later")
    page.add_notification(chat("ben", "bye", reply=False))
    check("a notification that no longer takes a reply has no reply box", "ben" not in page._entries)
    page.add_notification(chat("ben", "back"))
    entry("ben").set_text("draft")
    page.remove_notification("ben")
    page.add_notification(chat("ben", "new one"))
    check("a dismissed notification's draft is gone", entry("ben").get_text() == "")

    entry("ben").set_text("for the old phone")
    page.clear()
    page.set_all([chat("ben", "hello")])
    check("clearing the tab (link lost, other phone) forgets typed replies", entry("ben").get_text() == "")
    window.destroy()


def main() -> int:
    app = Adw.Application(application_id="dev.phonebridge.notificationstest")

    def run(_a):
        try:
            drafts(app)
        finally:
            app.quit()

    app.connect("activate", run)
    app.run([])
    print(f"\n{PASS} passed, {FAIL} failed")
    shutil.rmtree(tmp, ignore_errors=True)
    return 1 if FAIL or not PASS else 0


if __name__ == "__main__":
    sys.exit(main())
