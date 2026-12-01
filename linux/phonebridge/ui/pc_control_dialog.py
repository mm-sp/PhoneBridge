"""The "how long may this phone control this PC?" choices, shared by the approval prompt, the Device page's checkbox and
the Security page."""
from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from .. import pairing

_UNITS = (("minutes", 1), ("hours", 60), ("days", 24 * 60))


def add_choices(dialog: Adw.MessageDialog, refuse_id: str, refuse_label: str) -> Callable[[str], int]:
    """Adds the time choices to `dialog`. Returns a function turning the dialog's response into minutes:
    0 = refused, pairing.PC_CONTROL_FOREVER = until revoked. Closing the dialog refuses."""
    max_minutes = pairing.PC_CONTROL_MAX_SECONDS // 60
    box = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
    amount = Gtk.SpinButton.new_with_range(1, max_minutes, 1)
    amount.set_value(pairing.pc_control_ttl_seconds() // 60)
    unit = Gtk.DropDown.new_from_strings([name for name, _ in _UNITS])
    # The most the field takes follows the unit, so "60 days" is cut to 30 in view, not silently after the answer.
    unit.connect("notify::selected", lambda *_a: amount.set_range(1, max_minutes // _UNITS[unit.get_selected()][1]))
    box.append(Gtk.Label(label="Custom time:"))
    box.append(amount)
    box.append(unit)
    dialog.set_extra_child(box)
    dialog.custom_amount, dialog.custom_unit = amount, unit
    dialog.add_response(refuse_id, refuse_label)
    dialog.add_response("15", "Allow 15 minutes")
    dialog.add_response("custom", "Allow for the custom time")
    dialog.add_response("forever", "Allow forever")
    dialog.set_default_response(refuse_id)
    dialog.set_close_response(refuse_id)
    dialog.set_response_appearance("forever", Adw.ResponseAppearance.DESTRUCTIVE)

    def minutes_for(response: str) -> int:
        if response == "forever":
            return pairing.PC_CONTROL_FOREVER
        if response == "custom":
            amount.update()   # take over a number that was typed but not yet confirmed with Enter
            return min(amount.get_value_as_int() * _UNITS[unit.get_selected()][1], max_minutes)
        return 15 if response == "15" else 0

    return minutes_for


def ask_how_long(parent, device, on_granted: Callable[[int], None], on_closed: Callable[[], None]) -> Adw.MessageDialog:
    """For the person switching control on by hand: calls on_granted(minutes) unless they cancel, then on_closed()."""
    dialog = Adw.MessageDialog(
        transient_for=parent, heading="How long should this phone control your PC?",
        body=f"“{device.name}” will get your files, mouse and keyboard, and a view of the screen. \"Forever\" lasts, "
             "also after restarts, until you revoke it.")
    minutes_for = add_choices(dialog, "cancel", "Cancel")

    def done(_dialog, response: str) -> None:
        minutes = minutes_for(response)
        if minutes:
            on_granted(minutes)
        on_closed()

    dialog.connect("response", done)
    dialog.present()
    return dialog


def time_left(until: float, now: float) -> str:
    """"5 min", "3 h 20 min" or "2 d 4 h", rounded up to the next whole minute."""
    minutes = max(1, int((until - now) // 60) + 1)
    if minutes <= 120:
        return f"{minutes} min"
    if minutes < 48 * 60:
        return f"{minutes // 60} h {minutes % 60} min"
    return f"{minutes // (24 * 60)} d {minutes % (24 * 60) // 60} h"
