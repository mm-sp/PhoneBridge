#!/usr/bin/env python3
"""The Messages tab's open conversation: history loaded with "Load older messages" survives the refresh the phone sends
after a new message, and writing a new message never mixes two conversations.
Run: `xvfb-run -a python3 tests/test_messages_page_ui.py`"""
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
from gi.repository import Adw, Gio  # noqa: E402

from phonebridge.ui.messages_page import MessagesPage  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def message(n: int, mms: bool = False) -> dict:
    m = {"id": f"mms-{n}" if mms else str(n), "from_me": False, "text": f"m{n}", "ts": n * 1000}
    return m | {"mms": True} if mms else m


def conversation(first: int, last: int, offset: int, has_more: bool, thread="1", address="5550100", extra=()) -> dict:
    page = sorted([message(n) for n in range(first, last + 1)] + list(extra), key=lambda m: m["ts"])
    return {"thread_id": thread, "address": address, "offset": offset, "has_more": has_more, "messages": page}


def shown(page) -> list[str]:
    return [m["text"] for m in page._thread_msgs]


def texts(widget, out=None) -> list[str]:
    out = [] if out is None else out
    if hasattr(widget, "get_label") and isinstance(widget.get_label(), str):
        out.append(widget.get_label())
    child = widget.get_first_child()
    while child is not None:
        texts(child, out)
        child = child.get_next_sibling()
    return out


def span(first: int, last: int) -> list[str]:
    return [f"m{n}" for n in range(first, last + 1)]


def history() -> None:
    asked = []
    page = MessagesPage(lambda _o: None, lambda tid, offset: asked.append((tid, offset)), lambda _n, _t: True,
                        lambda *_a: True)
    page.set_threads({"offset": 0, "threads": [{"id": "1", "address": "5550100"}, {"id": "2", "address": "5550200"}]})
    page._open_thread("1")
    page.set_messages(conversation(21, 30, 0, True))
    page.set_messages(conversation(11, 20, 10, True))
    check("older messages are put before the newest", shown(page) == span(11, 30))
    page.set_messages(conversation(22, 31, 0, True))
    check("a refresh after a new message keeps the older ones already loaded", shown(page) == span(11, 31))
    page._on_load_older(page._messages_box.get_first_child())
    check("…and the next older page continues from there", asked[-1] == ("1", 21))
    page.set_messages(conversation(1, 10, 21, False))
    page.set_messages(conversation(23, 32, 0, True))
    check("once everything is loaded a refresh doesn't offer older messages again",
          shown(page) == span(1, 32) and not page._thread_has_more and "Load older messages" not in texts(page))
    gone = conversation(23, 33, 0, True)
    gone["messages"] = [m for m in gone["messages"] if m["id"] != "30"]
    page.set_messages(gone)
    check("a message deleted on the phone leaves the part that was refreshed", "m30" not in shown(page)
          and len(shown(page)) == 32)
    page.set_messages(conversation(60, 69, 0, True))
    check("a page that doesn't reach what is shown replaces it (nothing may be missing in between)",
          shown(page) == span(60, 69) and page._thread_has_more)

    def picture(name: str, ts: int) -> dict:   # the phone adds those that fall into the page's time span
        return {"id": f"mms-{name}", "mms": True, "from_me": False, "text": name, "ts": ts}

    old, new = picture("old picture", 55_500), picture("new picture", 66_500)
    page.set_messages(conversation(60, 69, 0, True, extra=[new]))
    page.set_messages(conversation(50, 59, 10, True, extra=[old]))
    page.set_messages(conversation(61, 70, 0, True, extra=[new]))
    texts_shown = shown(page)
    check("picture messages are neither doubled nor lost, and stay in order",
          texts_shown == span(50, 55) + ["old picture"] + span(56, 66) + ["new picture"] + span(67, 70))


def paging_offset() -> None:
    """The phone counts back through its own texts: a bubble that exists only here must not move the next page."""
    asked = []
    page = MessagesPage(lambda _o: None, lambda tid, offset: asked.append((tid, offset)), lambda _n, _t: True,
                        lambda *_a: True)
    page.set_threads({"offset": 0, "threads": [{"id": "1", "address": "5550100"}]})
    page._open_thread("1")
    page.set_messages(conversation(21, 30, 0, True))
    page._entry.set_text("not allowed")
    page._on_send_clicked(None)
    page.send_refused(False, None, "refused")
    page.add_incoming_message({"thread_id": "1", "address": "5550100", "message": {"text": "just in", "ts": 31_000}})
    page._on_load_older(page._messages_box.get_first_child())
    check("a text that never reached the phone doesn't count, one that just arrived does", asked[-1] == ("1", 11))


def composing() -> None:
    sent = []
    page = MessagesPage(lambda _o: None, lambda _t, _o: None, lambda n, t: sent.append((n, t)), lambda *_a: True)
    page.set_threads({"offset": 0, "threads": [{"id": "1", "address": "5550100"}]})
    page._open_thread("1")
    page.set_messages(conversation(1, 3, 0, True))

    def write(text: str, to: str | None = None) -> None:
        if to is not None:
            page._to_entry.set_text(to)
        page._entry.set_text(text)
        page._on_send_clicked(None)

    page.open_compose("", "")
    check("a new message starts empty", shown(page) == [] and not page._thread_has_more)
    write("hello", to="5550300")
    page.text_failed("5550300", "no mobile service")
    check("answering it shows nothing of the previous conversation",
          shown(page) == ["hello"] and "m1" not in texts(page) and "Load older messages" not in texts(page))
    write("again", to="5550300")
    check("a second message to the same number stays with the first", shown(page) == ["hello", "again"])
    write("other", to="5550400")
    check("writing to another number starts over", shown(page) == ["other"] and "hello" not in texts(page))
    page.set_messages(conversation(90, 91, 0, False, thread="7", address="5550400"))
    check("the new conversation then replaces the pending bubble", shown(page) == span(90, 91))


def attaching() -> None:
    page = MessagesPage(lambda _o: None, lambda _t, _o: None, lambda _n, _t: True, lambda *_a: True)
    loaded = []

    class Picked:
        """A chosen file, noting whether its contents were read."""

        def __init__(self, name: str, size: int) -> None:
            path = tmp / name
            with path.open("wb") as fh:
                fh.truncate(size)
            self.file = Gio.File.new_for_path(str(path))

        def load_contents(self, cancellable):
            loaded.append(self.file.get_basename())
            return self.file.load_contents(cancellable)

        def __getattr__(self, name):
            return getattr(self.file, name)

    gone = Picked("gone.png", 10)
    (tmp / "gone.png").unlink()
    chosen = [Picked("huge.mkv", page.MAX_ATTACH_BYTES + 1), Picked("a.png", 1000), gone,
              Picked("b.png", page.MAX_ATTACH_BYTES - 500), Picked("c.png", 2000)]

    class Dialog:
        def open_multiple_finish(self, _result):
            return chosen

    page._on_attach_chosen(Dialog(), None)
    check("the files that fit are attached", [a["name"] for a in page._attachments] == ["a.png", "c.png"])
    check("a file over the limit is never read into memory", loaded == ["a.png", "c.png"])
    note = page._attach_label.get_label()
    check("the others are named", all(n in note for n in ("huge.mkv", "gone.png", "b.png")))


def main() -> int:
    app =Adw.Application(application_id="dev.phonebridge.messagestest")

    def run(_a):
        history()
        paging_offset()
        composing()
        attaching()
        app.quit()

    app.connect("activate", run)
    app.run([])
    print(f"\n{PASS} passed, {FAIL} failed")
    shutil.rmtree(tmp, ignore_errors=True)
    return 1 if FAIL or not PASS else 0


if __name__ == "__main__":
    sys.exit(main())
