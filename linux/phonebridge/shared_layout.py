"""The PC's shared folder, `~/PhoneBridge-Shared`: its layout and the rules a root must meet. Phone-supplied paths are never handled here: that is `shared_files.SafeRoot`."""
from __future__ import annotations

import errno
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from .shared_files import PathRejected

SHARED_NAME = "PhoneBridge-Shared"
_PROTECTED = (".ssh", ".config", ".local/share/phonebridge")   # a root may not be, contain or sit inside these


def shared_base() -> Path:
    return Path.home() / SHARED_NAME


@dataclass(frozen=True)
class SharedLayout:
    base: Path
    outgoing: Path    # the PC user puts files here; the phone can only read it
    incoming: Path    # uploads from the phone; the phone can't read it back
    temporary: Path   # partial uploads


def layout(base: Path | None = None) -> SharedLayout:
    base = Path(base) if base else shared_base()
    return SharedLayout(base, base / "Outgoing", base / "Incoming", base / "Temporary")


def check_root(path: Path, home: Path | None = None) -> None:
    """Raises PathRejected unless `path` is acceptable as a shared root."""
    home = Path(home) if home else Path.home()
    path = Path(os.path.abspath(path))

    def refuse(why: str):
        raise PathRejected("root", f"{path} can't be shared: {why}")

    if path == Path("/") or path == home:
        refuse("it is too broad")
    for name in _PROTECTED:
        private = home / name
        if path == private or path in private.parents or private in path.parents:
            refuse("it holds private keys or settings")
    below = path.relative_to(home).parts if home in path.parents else path.parts[1:]
    if any(part.startswith(".") for part in below):
        refuse("it is a hidden folder")
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISDIR(st.st_mode):
        refuse("it is not a plain directory (a link or a file)")
    if st.st_uid != os.getuid():
        refuse("it belongs to another user")


def ensure_layout(base: Path | None = None) -> SharedLayout:
    """Creates the shared folder (0700) if needed and returns it. Raises PathRejected or OSError."""
    result = layout(base)
    for folder in (result.base, result.outgoing, result.incoming, result.temporary):
        check_root(folder)
        try:
            os.mkdir(folder, 0o700)
        except FileExistsError:
            check_root(folder)
        if stat.S_IMODE(os.lstat(folder).st_mode) != 0o700:
            os.chmod(folder, 0o700)
    if os.stat(result.incoming).st_dev != os.stat(result.temporary).st_dev:
        raise PathRejected("root", "Incoming and Temporary must be on the same file system")
    return result
