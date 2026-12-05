"""Per-device, per-feature permissions: allow / deny / ask.

These gate what a paired phone may push to or do on this PC. A device being paired never implies any of them
(zero-trust): every incoming message is mapped to a feature and checked against the device's policy before a
handler runs. What a phone may do ON this PC is split into capabilities (capabilities.py), each off until granted
here and each ending by itself unless "forever" was chosen.

"ask" means: the PC raises a prompt (the GUI registers `ask_callback`) the first time a feature is used in a
connection; the answer lasts for that connection only. With no prompt available, "ask" behaves as "deny".
"""
from __future__ import annotations

from .capabilities import MAX_SESSION_SECONDS, PC_CAPS, PERSISTABLE

ALLOW, DENY, ASK = "allow", "deny", "ask"
MODES = (ALLOW, DENY, ASK)

FEATURES = {
    "files": "File transfer (uploads from this phone)",
    "photos": "Photo access",
    "videos": "Video access",
    "notifications": "Notification sync",
    "sms": "SMS / messages",
    "calls": "Call management",
    "clipboard": "Phone may set this PC's clipboard",
    "clipboard_out": "Send this PC's clipboard to the phone",
    "screen": "Screen mirroring and camera",
    "apps": "Application integration",
    "remote": "Connect from other networks (through your relay)",
}
# These two are decided before anything could be asked (the clipboard is sent as it changes, the relay session as it
# arrives), so they are on or off. A stored "ask" from before counts as "deny".
NO_ASK = ("clipboard_out", "remote")
# What a phone may write to this PC (a file, its clipboard) is asked about until the owner chooses otherwise.
ASK_BY_DEFAULT = ("files", "clipboard")
DEFAULTS = {f: ASK if f in ASK_BY_DEFAULT else ALLOW for f in FEATURES} | {c: DENY for c in PC_CAPS}
FEATURES |= {cap: name for cap, (name, _) in PC_CAPS.items()}
# Not a feature: the name under which set_mode switches every capability at once ("Revoke now") and under which the
# transport leaves pc.* messages to PcControl.
ALL_PC = "remote_control"

# Message types that need no permission (connection housekeeping and status the user must always see).
EXEMPT = {"ping", "pong", "device.info", "device.unpair", "error", "load.progress", "file.accept", "file.reject", "file.cancel", "identity.rotate", "identity.rotated", "session.end",
          "file.saved", "relay.config", "relay.status", "hotspot.state", "screen.state", "volume.state", "permission.denied"}


def feature_for(msg_type: str, payload: dict | None = None) -> str | None:
    """The feature a phone->PC message belongs to, or None if it is exempt/unknown (unknown types have no
    handler registered, so they do nothing anyway)."""
    if msg_type in EXEMPT:
        return None
    if msg_type in ("file.offer", "file.chunk", "files.list_result"):
        return "photos" if (payload or {}).get("photo_id") else "files"
    if msg_type.startswith(("photo.", "photos.")):
        return "photos"
    if msg_type.startswith(("notification.", "notifications.")):
        return "notifications"
    if msg_type.startswith(("sms.", "mms.")):
        return "sms"
    if msg_type.startswith(("call.", "calls.", "contacts.")):
        return "calls"
    if msg_type == "clipboard.update":
        return "clipboard"
    if msg_type.startswith(("video.", "mirror.", "webcam.", "sync.")):   # sync.* = screen-sync session commands
        return "screen"
    if msg_type.startswith(("pc.", "pcfiles.")):
        return "remote_control"
    if msg_type.startswith("apps."):
        return "apps"
    return None


def has_rule(msg_type: str) -> bool:
    """False for a type that nothing here covers: it is refused, whether or not something would handle it."""
    return msg_type in EXEMPT or feature_for(msg_type) is not None


def mode_of(device, feature: str) -> str:
    if feature in PC_CAPS:
        return ALLOW if device.pc_active(feature) else DENY
    if feature == ALL_PC:
        return ALLOW if device.pc_control_active() else DENY
    mode = device.permissions.get(feature, DEFAULTS[feature])
    return DENY if mode == ASK and feature in NO_ASK else mode


# Called as hook(device, feature, mode) after every change, so the app can record it in the audit ledger.
on_change: list = []


def set_mode(device, feature: str, mode: str, duration: int | None = None) -> None:
    if feature not in FEATURES and feature != ALL_PC:
        raise ValueError(f"unknown feature {feature!r}")
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    if mode == ASK and feature in NO_ASK:
        raise ValueError(f"{feature} is either on or off")
    from ..pairing import PairedDevice

    if feature in PC_CAPS or feature == ALL_PC:
        if mode == ASK:
            raise ValueError("a PC capability is either on or off")
        import time

        from ..pairing import (PC_CONTROL_FOREVER, PC_CONTROL_MAX_SECONDS, PC_CONTROL_NO_DEADLINE,
                               pc_control_ttl_seconds, set_session_grants)

        caps = list(PC_CAPS) if feature == ALL_PC else [feature]
        forever = duration == PC_CONTROL_FOREVER
        if mode == ALLOW and forever and any(c not in PERSISTABLE for c in caps):
            raise ValueError("only shared-file access can be granted until revoked")
        if mode == DENY:
            ends = {c: None for c in caps}
        else:
            asked = duration if duration and not forever else pc_control_ttl_seconds()
            ends = {c: PC_CONTROL_NO_DEADLINE if forever else
                    time.time() + min(asked, MAX_SESSION_SECONDS.get(c, PC_CONTROL_MAX_SECONDS)) for c in caps}
        for cap in caps:
            set_session_grants(device.fingerprint, [cap], ends[cap])

        def change(d) -> None:
            rest = {k: v for k, v in d.pc_grants.items() if k not in caps}
            d.pc_grants = rest | {c: t for c, t in ends.items() if t is not None}

        updated = PairedDevice.mutate(device.fingerprint, change)
        if updated is None:
            change(device)
        else:
            device.pc_grants = dict(updated.pc_grants)
    else:
        def change(d) -> None:
            if feature == "clipboard":   # the other direction keeps what it was (see pairing._clipboard_split)
                d.permissions.setdefault("clipboard_out", ALLOW)
            d.permissions[feature] = mode

        updated = PairedDevice.mutate(device.fingerprint, change)
        if updated is None:
            change(device)
        else:
            device.permissions = dict(updated.permissions)
    if updated is None:   # an unsaved/foreign object (tests, a record deleted meanwhile): fall back to saving it
        device.save()
    for hook in on_change:
        try:
            hook(device, feature, mode)
        except Exception:  # noqa: BLE001 - auditing must never block a permission change
            pass
