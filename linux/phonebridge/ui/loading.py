"""Progress bar shown while a tab waits for data from the phone.

The phone reports `load.progress {what, done, total}` while it reads its databases (see
PROTOCOL.md section 4b); main_window routes those, plus the request/response pair for
each `what`, to the owning page's LoadingMixin methods.
"""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

NO_ANSWER_SECONDS = 60

# what -> (label, unit counted in `done/total`)
LABELS = {
    "sms.threads": ("Loading conversations", "messages"),
    "sms.thread": ("Loading messages", "messages"),
    "calls.history": ("Loading call history", "calls"),
    "contacts": ("Loading contacts", "numbers"),
    "files": ("Loading folder", "items"),
    "photos": ("Loading photos", "photos"),
    "apps": ("Loading apps", "apps"),
}


class LoadingBar(Gtk.Revealer):
    def __init__(self, what: str, **kwargs) -> None:
        super().__init__(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN, **kwargs)
        self._what = what
        self._timeout_id = 0
        self._hide_id = 0
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_top=6, margin_bottom=6)
        self._label = Gtk.Label(xalign=0, css_classes=["caption"])
        self._bar = Gtk.ProgressBar()
        box.append(self._label)
        box.append(self._bar)
        self.set_child(box)

    def start(self) -> None:
        self._label.set_label(f"{LABELS[self._what][0]}… waiting for phone")
        self._bar.set_fraction(0.0)
        self._label.remove_css_class("error")
        self._cancel_hide()
        self.set_reveal_child(True)
        self._arm_timeout()

    def progress(self, done: int, total: int) -> None:
        self._cancel_hide()
        if not self.get_reveal_child():
            self.set_reveal_child(True)
        title, unit = LABELS[self._what]
        frac = min(1.0, done / total) if total else 1.0
        self._bar.set_fraction(frac)
        self._label.set_label(f"{title}… {int(frac * 100)}%  ({done:,} of {total:,} {unit})")
        self._arm_timeout()

    def done(self) -> None:
        self._bar.set_fraction(1.0)
        self._cancel_timeout()
        self._cancel_hide()
        self._hide_id = GLib.timeout_add(250, self._hide)

    def _hide(self) -> bool:
        self._hide_id = 0
        self.set_reveal_child(False)
        return False

    def _cancel_hide(self) -> None:
        """A new request, progress or a refusal right after an answer: the bar that is about to go is needed again."""
        if self._hide_id:
            GLib.source_remove(self._hide_id)
            self._hide_id = 0

    def refused(self, message: str) -> None:
        """The phone answered, but with "no": say that instead of waiting for data that won't come."""
        self._cancel_timeout()
        self._cancel_hide()
        self._bar.set_fraction(0.0)
        self._label.set_label(message)
        self._label.set_wrap(True)
        self._label.add_css_class("error")
        self.set_reveal_child(True)

    def _arm_timeout(self) -> None:
        self._cancel_timeout()
        self._timeout_id = GLib.timeout_add_seconds(NO_ANSWER_SECONDS, self._on_timeout)

    def _cancel_timeout(self) -> None:
        if self._timeout_id:
            GLib.source_remove(self._timeout_id)
            self._timeout_id = 0

    def _on_timeout(self) -> bool:
        self._timeout_id = 0
        self._label.set_label("The phone didn't answer — check it's connected, then press refresh.")
        self._label.add_css_class("error")
        return False


class LoadingMixin:
    """Pages keep `self._loading_bars: dict[what, LoadingBar]`."""

    _loading_bars: dict[str, LoadingBar]

    def loading_started(self, what: str) -> None:
        bar = self._loading_bars.get(what)
        if bar is not None:
            bar.start()

    def loading_progress(self, what: str, done: int, total: int) -> None:
        bar = self._loading_bars.get(what)
        if bar is not None:
            bar.progress(done, total)

    def loading_done(self, what: str) -> None:
        bar = self._loading_bars.get(what)
        if bar is not None:
            bar.done()

    def loading_refused(self, what: str, message: str) -> None:
        bar = self._loading_bars.get(what)
        if bar is not None:
            bar.refused(message)
        self.after_refusal(what)

    def loading_failed(self, what: str, message: str) -> None:
        """The phone tried and couldn't: like a refusal, nothing more is coming."""
        self.loading_refused(what, message)

    def after_refusal(self, what: str) -> None:
        """Pages undo whatever "a request is on its way" state they hold."""
