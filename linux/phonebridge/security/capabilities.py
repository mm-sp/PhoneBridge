"""What a paired phone can be allowed to do on this PC, one switch each. Every one is off until granted on the PC and none
implies another.

Only the shared-files capability may be stored: for a time or until revoked. Every other one is held in memory, for a
capped time, and ends with the connection, a restart or a crash.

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
    "pc.info.basic": ("See basic system details", "The PC's PhoneBridge name, operating system, memory and storage space."),
    "pc.info.detailed": ("See detailed system details",
                         "Kernel, processor, user name, uptime, network addresses, open ports, services and programs."),
}

# Read-only access to one folder the owner fills by hand: the only grant that may outlive a connection or be "forever".
PERSISTABLE = ("pc.files",)
# Longest grant, in seconds, for each of the others.
MAX_SESSION_SECONDS = {"pc.screen": 3600, "pc.info.basic": 3600, "pc.info.detailed": 3600, "pc.mouse": 900, "pc.keyboard": 900,
                       "pc.clipboard.read": 900, "pc.apps": 900, "pc.docker": 900}
assert set(MAX_SESSION_SECONDS) | set(PERSISTABLE) == set(PC_CAPS)
