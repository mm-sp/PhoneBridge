"""The name this PC gives phones. Never the machine's host name, which often names its owner: what the owner wrote in
~/.config/phonebridge/display_name, else a generic name with four characters of the (public) certificate fingerprint
so that two PCs can be told apart."""
from __future__ import annotations

from pathlib import Path

MAX_LENGTH = 40


def display_name(cert_fingerprint: str = "") -> str:
    try:
        text = (Path.home() / ".config" / "phonebridge" / "display_name").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        text = ""
    chosen = "".join(ch for ch in text.split("\n", 1)[0] if ch.isprintable()).strip()[:MAX_LENGTH]
    if chosen:
        return chosen
    return f"Linux PC {cert_fingerprint[:4]}".strip()
