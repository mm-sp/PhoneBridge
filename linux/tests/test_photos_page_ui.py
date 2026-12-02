#!/usr/bin/env python3
"""The Photos tab loads a page at a time, and starts over after the phone reconnects, also if the link dropped while a
page was still loading. Run: `xvfb-run -a python3 tests/test_photos_page_ui.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
tmp = Path(tempfile.mkdtemp())
os.environ["HOME"] = str(tmp)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib  # noqa: E402

from phonebridge.ui.loading import LoadingBar  # noqa: E402
from phonebridge.ui.photos_page import PAGE_SIZE, PhotosPage  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def tiles(page) -> int:
    n, child = 0, page._flow.get_first_child()
    while child is not None:
        n, child = n + 1, child.get_next_sibling()
    return n


def answer(page, offset, count, total):
    page.set_photos({"offset": offset, "total": total,
                     "photos": [{"id": offset + i, "name": f"{offset + i}.jpg"} for i in range(count)]})


def main():
    app = Adw.Application(application_id="dev.phonebridge.photostest")

    def run(_a):
        asked = []
        page = PhotosPage(on_request_list=lambda offset, limit: asked.append(offset), on_request_photo=lambda _i: None)
        page.on_shown()
        check("opening the tab asks for the first page", asked == [0])
        page.on_shown()
        check("…only once while it is loading", asked == [0])
        answer(page, 0, PAGE_SIZE, 120)
        page._load_next()
        check("the next page continues where the first ended", asked == [0, PAGE_SIZE] and tiles(page) == PAGE_SIZE)

        page.reset()                       # the link dropped during that load and the phone reconnected
        check("after a reconnect no spinner is left", not page._spinner.get_visible())
        page.on_shown()
        check("opening the tab loads again from the start", asked == [0, PAGE_SIZE, 0] and tiles(page) == 0)
        answer(page, PAGE_SIZE, PAGE_SIZE, 120)
        check("a late page from before the reconnect is ignored", tiles(page) == 0)
        answer(page, 0, 3, 3)
        check("the new answer is shown", tiles(page) == 3)

        page.reset()
        page.on_shown()
        answer(page, 0, 2, 2)
        check("a phone with fewer photos replaces the old grid", tiles(page) == 2)

        # The loading bar every tab uses goes away shortly after an answer, but not if it is needed again by then.
        def wait(seconds: float) -> None:
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                GLib.MainContext.default().iteration(False)
                time.sleep(0.005)

        bar = LoadingBar("photos")
        bar.start(), bar.done()
        wait(0.45)
        check("after an answer the loading bar goes away", not bar.get_reveal_child())
        for what, again in (("a new request", lambda: bar.start()), ("progress", lambda: bar.progress(1, 2)),
                            ("a refusal", lambda: bar.refused("not allowed"))):
            bar.start(), bar.done()
            again()
            wait(0.45)
            check(f"{what} right after an answer keeps the bar on screen", bar.get_reveal_child())
        bar.start(), bar.done(), bar.done()
        wait(0.45)
        check("two answers in a row still hide it", not bar.get_reveal_child())
        app.quit()

    app.connect("activate", run)
    app.run([])
    print(f"\n{PASS} passed, {FAIL} failed")
    shutil.rmtree(tmp, ignore_errors=True)
    return 1 if FAIL or not PASS else 0


if __name__ == "__main__":
    sys.exit(main())
