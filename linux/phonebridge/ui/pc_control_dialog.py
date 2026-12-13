"""What a phone may do on this PC, and for how long: the approval prompt, the Device page's permissions window and the
Security page."""
from __future__ import annotations

from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from .. import pairing
from ..security.capabilities import MAX_SESSION_SECONDS, PC_CAPS, PERSISTABLE

_UNITS = (("minutes", 1), ("hours", 60), ("days", 24 * 60))


def add_choices(dialog: Adw.MessageDialog, refuse_id: str, refuse_label: str, cap: str | None = None
                ) -> Callable[[str], int]:
    """Adds the time choices to `dialog`. Returns a function turning the dialog's response into minutes:
    0 = refused, pairing.PC_CONTROL_FOREVER = until revoked. Closing the dialog refuses."""
    # `cap` is the one capability being asked about; None means several (the chooser), each cut to its own limit.
    storable = cap in PERSISTABLE
    max_minutes = (pairing.PC_CONTROL_MAX_SECONDS if storable else
                   MAX_SESSION_SECONDS.get(cap, max(MAX_SESSION_SECONDS.values()))) // 60
    units = [u for u in _UNITS if u[1] <= max_minutes]
    box = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
    amount = Gtk.SpinButton.new_with_range(1, max_minutes, 1)
    amount.set_value(min(max_minutes, pairing.pc_control_ttl_seconds() // 60))
    unit = Gtk.DropDown.new_from_strings([name for name, _ in units])
    # The most the field takes follows the unit, so "60 days" is cut to 30 in view, not silently after the answer.
    unit.connect("notify::selected", lambda *_a: amount.set_range(1, max_minutes // units[unit.get_selected()][1]))
    box.append(Gtk.Label(label="Custom time:"))
    box.append(amount)
    box.append(unit)
    dialog.set_extra_child(box)
    dialog.custom_amount, dialog.custom_unit = amount, unit
    dialog.add_response(refuse_id, refuse_label)
    dialog.add_response("15", "Allow 15 minutes")
    dialog.add_response("custom", "Allow for the custom time")
    if storable:
        dialog.add_response("forever", "Allow forever")
        dialog.set_response_appearance("forever", Adw.ResponseAppearance.DESTRUCTIVE)
    dialog.set_default_response(refuse_id)
    dialog.set_close_response(refuse_id)

    def minutes_for(response: str) -> int:
        if response == "forever" and storable:
            return pairing.PC_CONTROL_FOREVER
        if response == "custom":
            amount.update()   # take over a number that was typed but not yet confirmed with Enter
            return min(amount.get_value_as_int() * units[unit.get_selected()][1], max_minutes)
        return 15 if response == "15" else 0

    return minutes_for


def lifetime_text(cap: str) -> str:
    if cap in PERSISTABLE:
        return "A timed approval switches itself off; \"forever\" lasts, also after restarts, until you revoke it."
    return (f"It ends after at most {MAX_SESSION_SECONDS[cap] // 60} minutes, and sooner if the phone disconnects or "
            "PhoneBridge restarts.")


def request_text(device, cap: str) -> tuple[str, str]:
    """Heading and body of the prompt for a phone's request: one capability, said in full."""
    name, text = PC_CAPS[cap]
    return (f"Allow: {name}?",
            f"“{device.name}” is asking to: {text}\n\nOnly this is granted. Allow it only if you just asked for it on "
            "the phone. {lifetime_text(cap)}")


def _ask(dialog: Adw.MessageDialog, cap: str, on_granted: Callable[[int], None],
         on_closed: Callable[[], None]) -> Adw.MessageDialog:
    minutes_for = add_choices(dialog, "cancel", "Cancel", cap)

    def done(_dialog, response: str) -> None:
        minutes = minutes_for(response)
        if minutes:
            on_granted(minutes)
        on_closed()

    dialog.connect("response", done)
    dialog.present()
    return dialog


def ask_how_long(parent, device, cap: str, on_granted: Callable[[int], None],
                 on_closed: Callable[[], None]) -> Adw.MessageDialog:
    """For the person switching one capability on by hand: calls on_granted(minutes) unless they cancel, then
    on_closed()."""
    name, text = PC_CAPS[cap]
    return _ask(Adw.MessageDialog(
        transient_for=parent, heading=f"How long: {name}?",
        body=f"“{device.name}” will be able to: {text} {lifetime_text(cap)}"),
        cap, on_granted, on_closed)


def choose(parent, device, on_apply: Callable[[set, int], None], on_closed: Callable[[], None]) -> Adw.MessageDialog:
    """Every capability with its own switch, showing what is on now. Applying calls on_apply(chosen, minutes): minutes
    is for the newly ticked ones (0 if none were ticked); unticked ones are to be revoked."""
    dialog = Adw.MessageDialog(
        transient_for=parent, heading="PC permissions",
        body=f"What may “{device.name}” do on this PC? Each is separate. The time applies to newly ticked ones; "
             "mouse, keyboard, clipboard, apps and Docker are limited to 15 minutes, screen and system details to 60, "
             "and all but shared files end when the phone disconnects.")
    minutes_for = add_choices(dialog, "cancel", "Cancel")
    time_row = dialog.get_extra_child()
    dialog.set_extra_child(None)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    dialog.checks = {}
    for cap, (name, text) in PC_CAPS.items():
        check = Gtk.CheckButton(label=name, active=device.pc_active(cap), tooltip_text=text)
        rows.append(check)
        rows.append(Gtk.Label(label=text, xalign=0, wrap=True, margin_start=28, css_classes=["dim-label", "caption"]))
        dialog.checks[cap] = check
    box.append(Gtk.ScrolledWindow(child=rows, min_content_height=300, hscrollbar_policy=Gtk.PolicyType.NEVER))
    box.append(time_row)
    dialog.set_extra_child(box)
    dialog.add_response("apply", "Apply removals only")

    def done(_dialog, response: str) -> None:
        if response != "cancel":
            chosen = {cap for cap, check in dialog.checks.items() if check.get_active()}
            on_apply(chosen, 0 if response == "apply" else minutes_for(response))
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
