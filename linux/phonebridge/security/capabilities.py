"""What a paired phone can be allowed to do on this PC, one switch each. Every one is off until granted on the PC, for a
limited time or until revoked, and none implies another.

Files a phone sends to this PC ("files") and the PC clipboard being set by, or sent to, a phone ("clipboard",
"clipboard_out") are separate per-phone features in security/permissions.py.
"""
from __future__ import annotations

# id -> (name, what granting it lets the phone do)
PC_CAPS: dict[str, tuple[str, str]] = {
    "pc.files": ("Browse and download shared files", "List and copy the files in PhoneBridge-Shared/Outgoing."),
    "pc.screen": ("View this PC's screen", "See the window or screen you pick on this PC. No touching or typing."),
    "pc.mouse": ("Control the mouse", "Move the pointer, click and scroll on this PC."),
    "pc.keyboard": ("Type on this PC", "Send key presses and text. In a terminal window this can run any command."),
    "pc.clipboard.read": ("Read this PC's clipboard", "Fetch whatever is on the clipboard when the phone asks."),
    "pc.apps": ("Open applications", "List the installed applications and start one."),
    "pc.docker": ("Control Docker containers", "Start, stop and restart containers on this PC."),
    "pc.system": ("See system details", "Hardware, network addresses, open ports, running services and containers."),
}
