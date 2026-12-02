"""Kernel-enforced path resolution for the PC's shared folders (`SafeRoot`).

Every path that comes from a phone is resolved by the kernel with `openat2(2)` relative to an open directory
descriptor, with RESOLVE_BENEATH | RESOLVE_NO_XDEV | RESOLVE_NO_SYMLINKS | RESOLVE_NO_MAGICLINKS. Python 3.12 has no
`os.openat2`, so the syscall is made through `ctypes` (number 437, kernel 5.6 or newer).

There is deliberately NO fallback resolver: no `realpath`, no component-by-component walk, no path-string checks that
stand in for the kernel. When `openat2` is missing, blocked, or fails its self-test, `SafeRoot` cannot be created and
every shared-folder operation must stay off (`ResolverUnavailable`, with a reason the UI can show and audit).

The shared folder's layout and the move that never overwrites are in `shared_layout.py`.
"""
from __future__ import annotations

import ctypes
import errno
import os
import stat
import tempfile
import threading
from dataclasses import dataclass

__all__ = ["SafeRoot", "OpenedFile", "PathRejected", "ResolverUnavailable", "FileChanged", "engine_status",
           "MAX_FILE_SIZE", "MAX_LIST_ENTRIES"]

MAX_FILE_SIZE = 2 * 1024 ** 3
MAX_LIST_ENTRIES = 2000
MAX_COMPONENT_BYTES = 255
MAX_PATH_BYTES = 4096

RESOLVE_NO_XDEV = 0x01
RESOLVE_NO_MAGICLINKS = 0x02
RESOLVE_NO_SYMLINKS = 0x04
RESOLVE_BENEATH = 0x08
RESOLVE_ALL = RESOLVE_BENEATH | RESOLVE_NO_XDEV | RESOLVE_NO_SYMLINKS | RESOLVE_NO_MAGICLINKS

_SYS_OPENAT2 = 437  # the same number on every architecture that has the call
_O_PATH = getattr(os, "O_PATH", 0o10000000)


class PathRejected(ValueError):
    """The path, or what it leads to, is not allowed. `reason` is a short code; the text is safe to send to a phone."""

    def __init__(self, reason: str, message: str | None = None):
        super().__init__(message or reason)
        self.reason = reason


class ResolverUnavailable(OSError):
    """`openat2` cannot be used here, so no shared-folder operation may run."""


class FileChanged(OSError):
    """The file's size or modification time changed while it was being served."""


class _OpenHow(ctypes.Structure):
    _fields_ = [("flags", ctypes.c_uint64), ("mode", ctypes.c_uint64), ("resolve", ctypes.c_uint64)]


_libc = ctypes.CDLL(None, use_errno=True)
_libc.syscall.restype = ctypes.c_long
_libc.syscall.argtypes = [ctypes.c_long, ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t]


def _raw_openat2(dirfd: int, path: bytes, flags: int, mode: int, resolve: int) -> int:
    """The one place a path is resolved. Returns a descriptor or raises OSError."""
    if b"\0" in path:
        raise PathRejected("nul", "The path is not valid")
    how = _OpenHow(flags | os.O_CLOEXEC, mode, resolve)
    fd = _libc.syscall(_SYS_OPENAT2, dirfd, path, ctypes.byref(how), ctypes.sizeof(how))
    if fd < 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))
    return fd


def _open_dir_nofollow(path: str | bytes) -> int:
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)


# ---------------------------------------------------------------------------------------------- self-test

_status_lock = threading.Lock()
_status: tuple[bool, str] | None = None
_MOUNT_PROBES = ("/proc", "/dev", "/sys", "/dev/shm", "/run")


def _self_test() -> tuple[bool, str]:
    """Check that the kernel really enforces all four flags. Any doubt means unavailable."""
    try:
        with tempfile.TemporaryDirectory(prefix="pb-selftest-") as tmp:
            base = os.path.join(tmp, "base")
            os.mkdir(base)
            os.mkdir(os.path.join(base, "d"))
            with open(os.path.join(base, "d", "f"), "wb") as fh:
                fh.write(b"x")
            os.symlink("d", os.path.join(base, "inner_link"))
            os.symlink(tmp, os.path.join(base, "escape_link"))
            with open(os.path.join(tmp, "outside"), "wb") as fh:
                fh.write(b"y")
            dfd = _open_dir_nofollow(base)
            try:
                def attempt(rel: bytes, flags: int = os.O_RDONLY) -> bool:
                    try:
                        os.close(_raw_openat2(dfd, rel, flags, 0, RESOLVE_ALL))
                        return True
                    except OSError as exc:
                        if exc.errno in (errno.ENOSYS, errno.EPERM, errno.EINVAL):
                            raise ResolverUnavailable(exc.errno, f"openat2 is not usable ({errno.errorcode[exc.errno]})")
                        return False

                if not attempt(b"d/f"):
                    return False, "openat2 cannot open an ordinary file"
                if attempt(b"inner_link/f"):
                    return False, "openat2 followed an in-tree symlink"
                if attempt(b"escape_link/outside"):
                    return False, "openat2 followed a symlink out of the folder"
                if attempt(b"../outside"):
                    return False, "openat2 allowed a .. escape"
                if attempt(os.path.join(tmp, "outside").encode()):
                    return False, "openat2 allowed an absolute path"
            finally:
                os.close(dfd)
        probed = 0
        for mount in _MOUNT_PROBES:
            if not os.path.ismount(mount):
                continue
            parent, name = os.path.split(mount)
            try:
                pfd = _open_dir_nofollow(parent)
            except PermissionError:
                continue  # this mount's parent can't be read here (a sandbox): try the next candidate
            try:
                try:
                    os.close(_raw_openat2(pfd, name.encode(), os.O_RDONLY | os.O_DIRECTORY, 0, RESOLVE_ALL))
                except OSError as exc:
                    if exc.errno in (errno.ENOSYS, errno.EPERM, errno.EINVAL):
                        raise ResolverUnavailable(exc.errno, f"openat2 is not usable ({errno.errorcode[exc.errno]})")
                    probed += 1
                    continue
                return False, "openat2 crossed a mount point"
            finally:
                os.close(pfd)
        if not probed:
            return False, "no mount point is available to prove that openat2 refuses mount crossings"
        return True, ""
    except ResolverUnavailable as exc:
        return False, str(exc)
    except OSError as exc:
        where = f" at {exc.filename}" if exc.filename else ""
        return False, f"the openat2 self-test could not run ({errno.errorcode.get(exc.errno, exc.errno)}{where})"


def engine_status() -> tuple[bool, str]:
    """(usable, reason when not). The self-test runs once per process."""
    global _status
    with _status_lock:
        if _status is None:
            _status = _self_test()
        return _status


def _reset_self_test() -> None:
    """For tests only: forget the cached self-test result."""
    global _status
    with _status_lock:
        _status = None


def _require_engine() -> None:
    ok, reason = engine_status()
    if not ok:
        raise ResolverUnavailable(errno.ENOSYS, reason or "openat2 is not available")


# ---------------------------------------------------------------------------------------------- path rules

def _lexical(rel: object, *, allow_empty: bool = False) -> bytes:
    """Reject anything the kernel should never be asked about. Returns the relative path as bytes."""
    if not isinstance(rel, str):
        raise PathRejected("type", "The path is not valid")
    if rel == "":
        if allow_empty:
            return b"."
        raise PathRejected("empty", "The path is empty")
    if "\0" in rel:
        raise PathRejected("nul", "The path is not valid")
    if rel.startswith("/"):
        raise PathRejected("absolute", "The path must be relative")
    try:
        raw = rel.encode("utf-8")
    except UnicodeEncodeError:
        raise PathRejected("encoding", "The path is not valid") from None
    if len(raw) > MAX_PATH_BYTES:
        raise PathRejected("too_long", "The path is too long")
    for part in rel.split("/"):
        if part in ("", ".", ".."):
            raise PathRejected("component", "The path is not valid")
        if part.startswith("."):
            raise PathRejected("hidden", "Hidden names are not available")
        if len(part.encode("utf-8")) > MAX_COMPONENT_BYTES:
            raise PathRejected("too_long", "A name in the path is too long")
        if any(ord(c) < 0x20 or ord(c) == 0x7F for c in part):
            raise PathRejected("control", "The path is not valid")
    return raw


@dataclass
class OpenedFile:
    """A regular file opened through `SafeRoot`. Serve from `fd`; never re-open by path."""
    fd: int
    size: int
    mtime_ns: int
    ino: int
    dev: int

    def verify_unchanged(self) -> None:
        """Call while streaming: raises FileChanged if the file was modified or replaced underneath."""
        st = os.fstat(self.fd)
        if (st.st_size, st.st_mtime_ns, st.st_ino, st.st_dev, st.st_nlink) != (self.size, self.mtime_ns, self.ino,
                                                                                 self.dev, 1):
            raise FileChanged(errno.ESTALE, "The file changed while it was being sent")

    def close(self) -> None:
        if self.fd >= 0:
            fd, self.fd = self.fd, -1
            os.close(fd)

    def __enter__(self) -> "OpenedFile":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


class SafeRoot:
    """A shared directory held open by descriptor. All access goes through the kernel's `openat2`."""

    def __init__(self, path: str, *, owner_uid: int | None = None):
        _require_engine()
        self.uid = os.getuid() if owner_uid is None else owner_uid
        try:
            self._fd = _open_dir_nofollow(path)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                raise PathRejected("root", "The shared folder is not a plain directory") from None
            raise
        try:
            st = os.fstat(self._fd)
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != self.uid:
                raise PathRejected("root", "The shared folder is not owned by this user")
            if st.st_mode & 0o022:
                raise PathRejected("root", "The shared folder can be changed by other users")
        except BaseException:
            os.close(self._fd)
            raise

    def close(self) -> None:
        if self._fd >= 0:
            fd, self._fd = self._fd, -1
            os.close(fd)

    def __enter__(self) -> "SafeRoot":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # -- resolution --------------------------------------------------------------------------

    def _resolve(self, rel: bytes, flags: int) -> int:
        _require_engine()
        if self._fd < 0:
            raise ValueError("the shared folder is closed")
        try:
            return _raw_openat2(self._fd, rel, flags, 0, RESOLVE_ALL)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.EXDEV, errno.ENOTDIR) and not isinstance(exc, FileNotFoundError):
                raise PathRejected("refused", "The path is not available") from None
            raise

    def open_file(self, rel: str) -> OpenedFile:
        """Open a regular file below the root for reading. Raises PathRejected for anything unsafe."""
        raw = _lexical(rel)
        fd = self._resolve(raw, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_NOFOLLOW)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise PathRejected("not_regular", "Only regular files are available")
            if st.st_nlink != 1:
                raise PathRejected("hardlink", "The file is not available")
            if st.st_uid != self.uid:
                raise PathRejected("owner", "The file is not available")
            if st.st_size > MAX_FILE_SIZE:
                raise PathRejected("too_big", "The file is too large")
            os.set_blocking(fd, True)
            return OpenedFile(fd, st.st_size, st.st_mtime_ns, st.st_ino, st.st_dev)
        except BaseException:
            os.close(fd)
            raise

    def list_dir(self, rel: str = "") -> tuple[list[dict], bool]:
        """List a directory below the root: (entries, truncated).

        Skips dotfiles, symlinks, mount points, hard-linked files and anything that is not a regular file or a
        directory. Reports no symlink targets and no entry counts for sub-directories."""
        raw = _lexical(rel, allow_empty=True)
        dfd = self._resolve(raw, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            dst = os.fstat(dfd)
            if dst.st_uid != self.uid:
                raise PathRejected("owner", "The folder is not available")
            entries: list[dict] = []
            truncated = False
            with os.scandir(dfd) as it:
                names = sorted(e.name for e in it)
            for name in names:
                if name.startswith("."):
                    continue
                try:
                    name.encode("utf-8")
                except UnicodeEncodeError:
                    continue
                if any(ord(c) < 0x20 or ord(c) == 0x7F for c in name) or len(name.encode()) > MAX_COMPONENT_BYTES:
                    continue
                try:
                    pfd = _raw_openat2(dfd, name.encode(), _O_PATH | os.O_NOFOLLOW, 0, RESOLVE_ALL)
                except OSError:
                    continue  # a symlink, a mount point, or gone
                try:
                    st = os.fstat(pfd)
                finally:
                    os.close(pfd)
                if st.st_uid != self.uid:
                    continue
                if stat.S_ISDIR(st.st_mode):
                    entry = {"name": name, "kind": "dir", "mtime": int(st.st_mtime)}
                elif stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
                    entry = {"name": name, "kind": "file", "size": st.st_size, "mtime": int(st.st_mtime)}
                else:
                    continue
                if len(entries) >= MAX_LIST_ENTRIES:
                    truncated = True
                    break
                entries.append(entry)
            return entries, truncated
        finally:
            os.close(dfd)
