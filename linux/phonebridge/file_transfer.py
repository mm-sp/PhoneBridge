"""File transfer v2 — see protocol/PROTOCOL.md section 1c.

Every transfer gets its own TLS connection (like the video connection), so a big file never
blocks the control channel. The phone always opens that connection (the PC is the server):

    phone -> PC   "<fp>:file:<transfer_id>:<offset>\\n", then one frame  b"PBFILE:<transfer_id>"
                  (proves the phone holds the session key before anything is streamed)
    sender        AES-GCM frames of up to CHUNK bytes, starting at <offset>, then one trailer
                  frame  b"SHA256:<hex of the WHOLE file>"
    receiver      one frame  b"OK"  or  b"BAD"  (hash verified / not)

Control-channel messages: file.offer {transfer_id, filename, size, mime, resume_key, data_conn}
from the sender; file.accept {transfer_id, offset} / file.reject {transfer_id, reason} from the
receiver. A retried transfer of the same file (same resume_key) continues from the partial
file left by the interrupted attempt.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import mimetypes
import os
import shutil
import stat
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .netutil import spawn
from . import crypto, shared_files, shared_layout
from .security import ratelimit
from .transport import DeviceConnection

log = logging.getLogger("phonebridge.file_transfer")
_pace = ratelimit.RateLimiter(limits=ratelimit.SEND_PACE)   # unasked offers, per phone

CHUNK_SIZE = 256 * 1024
OFFER_TIMEOUT = 120  # seconds the receiver has to answer / connect
STALL_TIMEOUT = 120  # a transfer in which the phone sends nothing, or takes nothing, for this long is over
MAX_NAME_BYTES = 255  # the longest file name Linux file systems take
# Limits for files coming from a phone (not configurable in this release).
MAX_UPLOAD_BYTES = 2 * 1024 ** 3
INCOMING_QUOTA_BYTES = 4 * 1024 ** 3
MAX_UPLOADS_PER_DEVICE = 2
MIN_FREE_BYTES = 1024 ** 3      # the free space kept on the volume is this or MIN_FREE_FRACTION of it, if larger
MIN_FREE_FRACTION = 0.05
RECHECK_BYTES = 64 << 20        # while receiving, quota and free space are counted again this often
AUTH_PREFIX = b"PBFILE:"
HASH_PREFIX = b"SHA256:"


class TransferError(Exception):
    pass


@dataclass
class _Outbound:
    path: Path
    size: int
    device_fp: str
    on_progress: object = None
    cancelled: bool = False
    writer: object = None   # the data connection, so a cancel can close it
    opened: object = None   # a shared_files.OpenedFile: served from its descriptor, the path is never opened again
    grant: str = ""         # "pc_control" for a file the phone fetched from this PC: it ends when that grant ends
    started: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())
    done: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())


@dataclass
class _Inbound:
    payload: dict
    device_fp: str
    dest_dir: Path
    part_path: Path
    offset: int
    on_progress: object = None
    cancelled: bool = False
    writer: object = None
    session_id: str | None = None   # the control session the offer arrived on
    replaced: bool = False   # a retry for the same phone file took over: its outcome is the one to report
    done: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())


_OUT: dict[str, _Outbound] = {}
_IN: dict[str, _Inbound] = {}


def _open_part(path: Path):
    """Opens (creating if needed) a partial-download file readable by this user only (0600): half-received data must
    not be visible to other local users or to apps that can read the download folder. A link or anything but a plain,
    singly linked file of ours is refused."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid():
            raise TransferError("the PC can't use the partial file")
        os.fchmod(fd, 0o600)
    except BaseException:
        os.close(fd)
        raise
    return os.fdopen(fd, "r+b")


STALE_PARTIAL_SECONDS = 24 * 3600


def purge_stale_partials(dest_dir: Path, max_age: float = STALE_PARTIAL_SECONDS) -> int:
    """Deletes abandoned partial downloads (.pb-*.part) older than `max_age`, so interrupted transfers don't linger."""
    n = 0
    in_use = {i.part_path for i in _IN.values() if not i.done.done()}
    for p in dest_dir.glob(".pb-*.part"):
        try:
            if p not in in_use and time.time() - p.lstat().st_mtime > max_age:
                p.unlink()
                n += 1
        except OSError:
            pass
    return n


def _part_prefix(device_fp: str) -> str:
    """How one phone's partial files are named: another phone can't resume them, and revoking finds them."""
    return f".pb-{hashlib.sha256(device_fp.encode()).hexdigest()[:12]}-"


# Folders besides the shared one that uploads are written into (the app adds the requested-photos folder).
PARTIAL_DIRS: list[Path] = []


def partial_folders() -> list[Path]:
    """Everywhere a partial upload can be: the shared folder's Temporary, `PARTIAL_DIRS`, the mounted-folder cache."""
    from . import phone_fs

    folders = [*PARTIAL_DIRS, *(d for d in phone_fs.CACHE_ROOT.glob("*/*") if d.is_dir())]
    try:
        folders.insert(0, shared_layout.layout().temporary)
    except (OSError, shared_files.PathRejected) as exc:
        log.warning("the shared folder can't be used: %s", getattr(exc, "strerror", None) or type(exc).__name__)
    return folders


def purge_all_stale_partials() -> int:
    return sum(purge_stale_partials(folder) for folder in partial_folders())


def _discard_partials(fingerprint: str | None) -> None:
    """Deletes what an interrupted upload left for a later retry; `fingerprint` None means every phone's."""
    for folder in partial_folders():
        try:
            for part in folder.glob(f"{_part_prefix(fingerprint) if fingerprint else '.pb-'}*.part"):
                part.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("could not delete partial uploads: %s", exc.strerror)


def _partial_dir(dest_dir: Path) -> Path:
    """Where partials for `dest_dir` are written: the shared folder keeps them out of Incoming, in Temporary."""
    shared = shared_layout.layout()
    return shared.temporary if dest_dir == shared.incoming else dest_dir


def _files_size(folder: Path) -> int:
    total = 0
    for root, _dirs, names in os.walk(folder):
        for name in names:
            try:
                st = os.lstat(os.path.join(root, name))
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                total += st.st_size
    return total


def _free_space_short(dest_dir: Path, needed: int) -> bool:
    usage = shutil.disk_usage(dest_dir)
    return usage.free - needed < max(MIN_FREE_BYTES, int(usage.total * MIN_FREE_FRACTION))


def _quota_exceeded(dest_dir: Path, coming: int) -> bool:
    """The quota covers the shared Incoming folder only (not requested photos or the mounted folder's cache)."""
    return dest_dir == shared_layout.layout().incoming and _files_size(dest_dir) + coming > INCOMING_QUOTA_BYTES


_QUOTA_REASON = "the PC's Incoming folder is full: move or delete files there"
_SPACE_REASON = "not enough free space on the PC"


def _stop(out, inb, reason: str) -> None:
    """Ends a transfer now: no further byte is sent or saved, and a partial download is deleted."""
    target = out or inb
    target.cancelled = True
    if target.writer is not None:
        try:
            if out is not None:
                target.writer.transport.abort()   # close() would first wait for a phone that may not be reading
            else:
                target.writer.close()
        except Exception:  # noqa: BLE001
            pass
    if inb is not None:
        inb.part_path.unlink(missing_ok=True)
        if not inb.done.done():
            inb.done.set_exception(TransferError(reason))
    if out is not None and not out.done.done():
        out.done.set_exception(TransferError(reason))
        if not out.started.done():   # not accepted yet: send_file is waiting on this and must end now, not at the timeout
            out.done.exception()     # nobody will await `done`, so mark its error as seen
            out.started.set_exception(TransferError(reason))


REVOKED_REASON = "access was revoked on the PC"


def revoke_transfers(fingerprint: str | None = None, kind: str | None = None) -> list[str]:
    """Stops running transfers when the access they rest on is taken away; call on the server's event loop.
    `fingerprint` None means every phone. `kind` None ends everything (revoke, "Disconnect all"); "files" or "photos"
    ends what the phone is sending under that permission; "pc_control" ends what it is fetching from this PC.
    A file the PC's owner is sending to the phone ends only with `kind` None. Returns the transfer ids."""
    stopped = []
    for table in (_OUT, _IN):
        for tid, t in list(table.items()):
            if (fingerprint is not None and t.device_fp != fingerprint) or t.done.done():
                continue
            if kind == "pc_control":
                if table is not _OUT or t.grant != kind:
                    continue
            elif kind is not None:
                if table is not _IN or ("photos" if t.payload.get("photo_id") else "files") != kind:
                    continue
            _stop(t if table is _OUT else None, t if table is _IN else None, REVOKED_REASON)
            stopped.append(tid)
    if kind is None:   # the access itself is gone: nothing may wait to be resumed either
        _discard_partials(fingerprint)
    return stopped


async def cancel_transfer(conn, tid: str, notify: bool = True) -> bool:
    """Cancels a running transfer in either direction: stops the stream, closes the data connection, deletes the partial
    download and (if `notify`) tells the other side. Returns False if there was no such transfer."""
    out, inb = _OUT.get(tid), _IN.get(tid)
    target = out or inb
    if target is None or target.device_fp != conn.fingerprint:
        return False
    _stop(out, inb, "cancelled")
    if notify:
        try:
            await conn.send("control", "file.cancel", {"transfer_id": tid})
        except Exception:  # noqa: BLE001
            pass
    return True


def _audit(conn, direction: str, size: int, ok: bool, error: str = "") -> None:
    """Ledger entry for a transfer: direction, size and outcome only — never the file name or contents."""
    server = getattr(conn, "server", None)
    if server is not None:
        from .security import ledger

        server.audit(ledger.FILE_TRANSFER, conn.fingerprint, direction=direction, bytes=size, ok=ok,
                     **({"error": error[:80]} if error else {}))


def _key_for(name: str, size: int, mtime_ns: int) -> str:
    return hashlib.sha1(f"{name}|{size}|{mtime_ns}".encode(), usedforsecurity=False).hexdigest()[:24]


def resume_key(path: Path) -> str:
    st = path.stat()
    return _key_for(path.name, st.st_size, st.st_mtime_ns)


def _safe_key(key: str) -> str:
    return "".join(ch for ch in key if ch.isalnum())[:40]


def _claim_part(dest_dir: Path, device_fp: str, key: str, tid: str, session_id: str | None,
                source_path) -> tuple[Path, bool]:
    """(partial file, may a later attempt resume it) for a new incoming transfer. Two transfers must never write one
    partial: each checks only the bytes it received, so the mix would be saved as a good file."""
    stem = _part_prefix(device_fp) + key
    part = dest_dir / f"{stem}.part"
    for other in list(_IN.values()):
        if other.part_path != part or other.done.done():
            continue
        if other.session_id == session_id:   # the same file twice at once: the second gets a partial of its own
            return dest_dir / f"{stem}-{_safe_key(tid)}.part", False
        # Left over from a link that has since been replaced: this is the retry, so end the old one and resume.
        other.cancelled = True
        other.replaced = bool(source_path) and other.payload.get("source_path") == source_path
        if other.writer is not None:
            other.writer.close()
        other.done.set_exception(TransferError("the connection to the phone was lost"))
    return part, True


async def _read_frame(reader: asyncio.StreamReader, cipher: crypto.SessionCipher) -> bytes:
    n = crypto.unpack_frame_len(await reader.readexactly(crypto.FRAME_LEN_BYTES))
    return cipher.decrypt(await reader.readexactly(n))


async def _write_frame(writer: asyncio.StreamWriter, cipher: crypto.SessionCipher, data: bytes) -> None:
    writer.write(crypto.pack_frame(cipher.encrypt(data)))
    await writer.drain()


# ----------------------------------------------------------------------- sending (PC -> phone)

async def _send_outgoing(writer: asyncio.StreamWriter, cipher: crypto.SessionCipher, data: bytes) -> None:
    """The next frame of an outgoing file. A phone that has gone (or stopped reading) must not leave the transfer
    "Sending…" until TCP itself gives up, many minutes later."""
    try:
        await asyncio.wait_for(_write_frame(writer, cipher, data), STALL_TIMEOUT)
    except asyncio.TimeoutError as exc:
        writer.transport.abort()   # close() would first wait for the unsent data to leave
        raise TransferError("the phone stopped receiving") from exc
    except ConnectionError as exc:
        raise TransferError("the connection to the phone was lost") from exc


async def send_file(conn: DeviceConnection, path: Path, on_progress=None, extra_offer_fields: dict | None = None,
                    on_offer=None, opened: "shared_files.OpenedFile | None" = None, grant: str = "", re: str | None = None) -> None:
    """Offers `path` to the phone and returns once the phone has stored it and the hash matched.
    With `opened`, the content comes from that descriptor and `path` only supplies the file's name.
    Raises TransferError if the phone rejects it or never connects for the data."""
    size = opened.size if opened is not None else path.stat().st_size
    transfer_id = uuid.uuid4().hex
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    out = _Outbound(path=path, size=size, device_fp=conn.fingerprint, on_progress=on_progress, opened=opened,
                    grant=grant)
    _OUT[transfer_id] = out
    offer = {"transfer_id": transfer_id, "filename": path.name, "size": size, "mime": mime,
             "resume_key": resume_key(path) if opened is None else _key_for(path.name, size, opened.mtime_ns),
             "data_conn": True}
    offer.update(extra_offer_fields or {})
    try:
        while not re and (wait := _pace.delay(conn.fingerprint, "file.offer")) > 0:
            await asyncio.sleep(wait)
        await conn.send("control", "file.offer", offer, **({"re": re} if re else {}))
        if on_offer:
            on_offer(transfer_id)   # lets a UI offer a Cancel button for this transfer
        try:
            await asyncio.wait_for(asyncio.shield(out.started), OFFER_TIMEOUT)
        except asyncio.TimeoutError as exc:
            raise TransferError("the phone didn't accept the file in time") from exc
        await out.done
        _audit(conn, "out", size, True)
    except Exception as exc:
        _audit(conn, "out", size, False, str(exc))
        raise
    finally:
        _OUT.pop(transfer_id, None)


async def _stream_outbound(out: _Outbound, offset: int, reader, writer, cipher) -> None:
    if offset < 0 or offset > out.size:
        offset = 0
    digest = hashlib.sha256()
    loop = asyncio.get_running_loop()
    if out.opened is None:
        source = out.path.open("rb")
    else:
        source = os.fdopen(os.dup(out.opened.fd), "rb")
        source.seek(0)
    with source as f:
        remaining = offset
        while remaining:  # the hash covers the whole file, including the part the phone already has
            block = await loop.run_in_executor(None, f.read, min(1 << 20, remaining))
            if not block:
                raise TransferError("file shrank while sending")
            digest.update(block)
            remaining -= len(block)
        sent = offset
        while True:
            if out.cancelled:
                raise TransferError("cancelled")
            chunk = await loop.run_in_executor(None, f.read, CHUNK_SIZE)
            if not chunk:
                break
            if out.opened is not None:
                try:
                    out.opened.verify_unchanged()
                except shared_files.FileChanged as exc:
                    raise TransferError("file changed while sending") from exc
            digest.update(chunk)
            await _send_outgoing(writer, cipher, chunk)
            sent += len(chunk)
            if out.on_progress:
                out.on_progress(sent, out.size)
    if sent != out.size:
        raise TransferError("file changed while sending")
    await _send_outgoing(writer, cipher, HASH_PREFIX + digest.hexdigest().encode())
    try:
        verdict = await asyncio.wait_for(_read_frame(reader, cipher), 120)
    except asyncio.TimeoutError as exc:
        raise TransferError("the phone didn't confirm that it received the file") from exc
    except (asyncio.IncompleteReadError, ConnectionError) as exc:
        raise TransferError("the connection to the phone was lost") from exc
    if verdict != b"OK":
        raise TransferError("the phone says the file arrived damaged")


# ---------------------------------------------------------------- receiving (phone -> PC)

def _numbered(name: str, n: int) -> str:
    """"name (n).ext", with the name part shortened if the whole would be longer than a file system takes."""
    stem, suffix = Path(name).stem, Path(name).suffix
    mark = f" ({n})"
    if len((mark + suffix).encode("utf-8", "replace")) > MAX_NAME_BYTES // 2:   # no real extension: shorten the whole
        stem, suffix = name, ""
    room = MAX_NAME_BYTES - len((mark + suffix).encode("utf-8", "replace"))
    if len(stem.encode("utf-8", "replace")) > room:
        stem = stem.encode("utf-8", "replace")[:room].decode("utf-8", "ignore")   # never half a character
    return stem + mark + suffix


# Characters that reorder or hide what a name looks like ("exe.pdf" for "fdp.exe"): direction marks and overrides, the
# zero-width space and the byte-order mark. Joiners stay: emoji and several scripts need them.
_DISGUISES = frozenset("\u061c\u200b\u200e\u200f\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff")


def _safe_name(name: str) -> str:
    """The name a received file is saved under: no path, no control or direction characters, not hidden, at most 255
    bytes."""
    name = unicodedata.normalize("NFC", str(name).encode("utf-8", "replace").decode("utf-8"))
    name = Path(name).name   # strip any path components the sender included
    name = "".join("_" if unicodedata.category(c) == "Cc" or c == "/" or c in _DISGUISES else c for c in name)
    bare = name.lstrip(".")
    name = "_" * (len(name) - len(bare)) + bare
    if not name:
        return "file"
    if len(name.encode("utf-8")) > MAX_NAME_BYTES:
        suffix = Path(name).suffix
        if len(suffix.encode("utf-8")) > MAX_NAME_BYTES // 2:
            suffix = ""
        stem = name[:len(name) - len(suffix)] if suffix else name
        stem = stem.encode("utf-8")[:MAX_NAME_BYTES - len(suffix.encode("utf-8"))].decode("utf-8", "ignore")
        name = stem + suffix
    return name


def _unique_dest(dest_dir: Path, name: str) -> Path:
    """A name that is free right now. `_store` is what guarantees nothing is overwritten."""
    safe = _safe_name(name)
    dest = dest_dir / safe
    n = 1
    while os.path.lexists(dest):
        dest = dest_dir / _numbered(safe, n)
        n += 1
    return dest


def _store(part: Path, dest_dir: Path, name: str) -> Path:
    for _ in range(1000):
        dest = _unique_dest(dest_dir, name)
        try:
            shared_layout.move_no_replace(part, dest)
            return dest
        except FileExistsError:   # taken between looking and moving
            continue
        except OSError as exc:
            raise TransferError(f"the PC can't save the file safely ({exc.strerror})") from exc
    raise TransferError("the PC can't find a free name for the file")


_UNSUPPORTED = "unsupported transfer; update PhoneBridge"
MAX_ID_CHARS = 128


def offer_problem(p: dict) -> str | None:
    """Why a file.offer can't be used, or None. Everything later code reads from an offer is checked here, once: an
    offer is the phone's word, and a missing or mistyped field must refuse that offer and nothing else."""
    tid = p.get("transfer_id")
    if not isinstance(tid, str) or not 0 < len(tid) <= MAX_ID_CHARS:
        return "transfer_id"
    if p.get("data_conn") is not True:
        return "data_conn"
    size = p.get("size")
    if type(size) is not int or size < 0:   # not bool, not float, not a number in a string
        return "size"
    for key in ("filename", "resume_key", "source_path", "mime", "dest_path"):
        if key in p and not isinstance(p[key], str):
            return key
    if "photo_id" in p and type(p["photo_id"]) not in (str, int):
        return "photo_id"
    return None


async def _refuse_malformed(conn, p: dict, field: str, on_failed) -> None:
    log.warning("refused a file offer with an unusable %s", field)
    # Only well-formed text goes on to the callbacks: they read the same fields.
    known = {k: v for k, v in p.items() if k in ("transfer_id", "filename", "source_path", "_fingerprint") and isinstance(v, str)}
    _fail_fetch(known, _UNSUPPORTED)
    if on_failed:
        on_failed(known, _UNSUPPORTED)
    tid = p.get("transfer_id")
    await conn.send("control", "file.reject",
                    {"transfer_id": tid[:MAX_ID_CHARS] if isinstance(tid, str) else "", "reason": _UNSUPPORTED})


async def accept_offer(conn: DeviceConnection, envelope, dest_dir: Path, on_progress=None, on_done=None,
                       on_failed=None) -> None:
    """Handler body for an incoming file.offer: checks space, picks the resume offset, answers
    file.accept/file.reject and then (in a background task) waits for the data connection.
    Ends in exactly one of on_done(path, size, payload) and on_failed(payload, reason)."""
    p = envelope.payload
    field = offer_problem(p)
    if field is not None:
        await _refuse_malformed(conn, p, field, on_failed)
        return
    tid, size = p["transfer_id"], p["size"]
    if tid in _IN and not _IN[tid].done.done():
        # Taking it would replace the running transfer's state. No reject either: it would name the running one.
        log.warning("ignored a second file offer for a transfer that is running")
        return

    def failed(reason: str) -> None:
        _fail_fetch(p, reason)
        if on_failed:
            on_failed(p, reason)

    async def refuse(reason: str) -> None:
        failed(reason)
        await conn.send("control", "file.reject", {"transfer_id": tid, "reason": reason})

    if size > MAX_UPLOAD_BYTES:
        await refuse("the file is larger than 2 GiB")
        return
    key = _safe_key(str(p.get("resume_key", ""))) or _safe_key(tid)
    session_id = getattr(conn, "session_id", None)
    fingerprint = getattr(conn, "fingerprint", "")
    try:
        shared = shared_layout.layout()
        if dest_dir == shared.incoming:
            shared_layout.ensure_layout(shared.base)
        else:
            dest_dir.mkdir(parents=True, exist_ok=True)
        part_dir = _partial_dir(dest_dir)
        purge_stale_partials(part_dir)
        part, resumable = _claim_part(part_dir, fingerprint, key, tid, session_id, p.get("source_path"))
        # Transfers of an older link that this one replaces were ended by _claim_part and don't count.
        running = [i for i in _IN.values() if not i.done.done()]
        if sum(i.device_fp == fingerprint for i in running) >= MAX_UPLOADS_PER_DEVICE:
            await refuse("too many files are being sent at once")
            return
        offset = part.lstat().st_size if os.path.lexists(part) else 0
        if offset >= size:  # stale/complete leftovers: start over
            part.unlink(missing_ok=True)
            offset = 0
        others = [i for i in running if i.dest_dir == dest_dir]
        if _quota_exceeded(dest_dir, size + sum(int(i.payload["size"]) for i in others)):
            await refuse(_QUOTA_REASON)
            return
        if _free_space_short(dest_dir, size - offset):
            await refuse(_SPACE_REASON)
            return
    except (OSError, shared_files.PathRejected) as exc:
        # A download folder that can't be used (no permission, a file in its place, a read-only disk) refuses this file.
        # Left to propagate, it ended the whole connection to the phone. The reason leaves out this PC's paths.
        log.warning("can't receive into %s: %s", dest_dir, exc)
        reason = getattr(exc, "strerror", None) or type(exc).__name__
        await refuse(f"the PC can't use its download folder ({reason})")
        return
    inb = _Inbound(payload=p, device_fp=conn.fingerprint, dest_dir=dest_dir, part_path=part, offset=offset,
                   on_progress=on_progress, session_id=session_id)
    _IN[tid] = inb
    await conn.send("control", "file.accept", {"transfer_id": tid, "offset": offset})

    async def finish() -> None:
        try:
            # The limit is for the data connection to show up. A running transfer may take as long as it keeps
            # delivering (STALL_TIMEOUT in _stream_inbound ends one that doesn't).
            await asyncio.wait({inb.done}, timeout=OFFER_TIMEOUT)
            if not inb.done.done() and inb.writer is None:
                raise TransferError("the phone didn't send the file")
            dest = await inb.done
            _audit(conn, "in", size, True)
            if on_done:
                on_done(dest, size, p)
        except Exception as exc:  # noqa: BLE001
            _audit(conn, "in", size, False, str(exc))
            log.warning("incoming transfer %s failed: %s", p.get("filename"), exc)
            if not resumable:
                part.unlink(missing_ok=True)   # no later attempt would look for it
            if not inb.replaced:   # else whoever waits for that file is now waiting for the retry
                failed(str(exc) or "transfer failed")
        finally:
            _IN.pop(tid, None)

    spawn(finish())


async def _read_incoming(reader: asyncio.StreamReader, cipher: crypto.SessionCipher) -> bytes:
    """The next frame of an incoming file, with failures worded for the person waiting for it."""
    try:
        return await asyncio.wait_for(_read_frame(reader, cipher), STALL_TIMEOUT)
    except asyncio.TimeoutError as exc:
        raise TransferError("the phone stopped sending") from exc
    except (asyncio.IncompleteReadError, ConnectionError) as exc:
        raise TransferError("the connection to the phone was lost") from exc


async def _stream_inbound(inb: _Inbound, reader, writer, cipher) -> None:
    size = int(inb.payload["size"])
    digest = hashlib.sha256()
    loop = asyncio.get_running_loop()
    inb.dest_dir.mkdir(parents=True, exist_ok=True)
    check_at = inb.offset + RECHECK_BYTES

    def limits(received: int) -> None:
        if _quota_exceeded(inb.dest_dir, received):
            raise TransferError(_QUOTA_REASON)
        if _free_space_short(inb.dest_dir, 0):
            raise TransferError(_SPACE_REASON)

    with _open_part(inb.part_path) as f:
        f.truncate(inb.offset)
        f.seek(0)
        remaining = inb.offset
        while remaining:
            block = await loop.run_in_executor(None, f.read, min(1 << 20, remaining))
            digest.update(block)
            remaining -= len(block)
        f.seek(inb.offset)
        received = inb.offset
        while received < size:
            chunk = await _read_incoming(reader, cipher)
            if inb.cancelled:
                raise TransferError("cancelled")
            if received + len(chunk) > size:
                raise TransferError("sender sent more bytes than it offered")
            digest.update(chunk)
            await loop.run_in_executor(None, f.write, chunk)
            received += len(chunk)
            if inb.on_progress:
                inb.on_progress(received, size)
            if received >= check_at:
                f.flush()
                try:
                    limits(received)
                except TransferError:
                    inb.part_path.unlink(missing_ok=True)
                    raise
                check_at = received + RECHECK_BYTES
        trailer = await _read_incoming(reader, cipher)
    if inb.cancelled:   # revoked or cancelled after the last chunk: nothing is saved
        raise TransferError("cancelled")
    ok = trailer == HASH_PREFIX + digest.hexdigest().encode()
    await _write_frame(writer, cipher, b"OK" if ok else b"BAD")
    if inb.cancelled:
        raise TransferError("cancelled")
    if not ok:
        inb.part_path.unlink(missing_ok=True)  # corrupt: don't resume from garbage
        raise TransferError("checksum mismatch")
    try:
        limits(size)   # other uploads may have filled the folder meanwhile
        dest = _store(inb.part_path, inb.dest_dir, str(inb.payload.get("filename", "file")))
    except TransferError:
        inb.part_path.unlink(missing_ok=True)
        raise
    log.info("received %s (%d bytes, sha256 ok)", dest.name, size)
    inb.done.set_result(dest)


# ------------------------------------------------------------------ server-side plumbing

async def handle_data_connection(device, tid: str, offset: int, reader, writer, cipher, authenticated=lambda: None) -> None:
    """Called by the control server for an ident of the form "<fp>:file:<tid>:<offset>"; `cipher` is the key the
    control session derives for this transfer (secure_session.Session.data_cipher)."""
    out = _OUT.get(tid)
    inb = _IN.get(tid)
    try:
        auth = await asyncio.wait_for(_read_frame(reader, cipher), 15)
        if auth != AUTH_PREFIX + tid.encode():
            raise TransferError("bad data-connection handshake")
        authenticated()   # from here it no longer counts among the unauthenticated connections
        if out is not None and out.device_fp == device.fingerprint and not out.started.done():
            out.started.set_result(True)
            out.writer = writer
            try:
                await _stream_outbound(out, offset, reader, writer, cipher)
                if not out.done.done():
                    out.done.set_result(True)
            except Exception as exc:  # noqa: BLE001
                if not out.done.done():   # a cancel may already have settled it
                    out.done.set_exception(exc if isinstance(exc, TransferError) else TransferError(str(exc) or repr(exc)))
        elif inb is not None and inb.device_fp == device.fingerprint and not inb.done.done():
            inb.writer = writer
            try:
                await _stream_inbound(inb, reader, writer, cipher)
            except Exception as exc:  # noqa: BLE001
                if not inb.done.done():
                    inb.done.set_exception(exc if isinstance(exc, TransferError) else TransferError(str(exc) or repr(exc)))
        else:
            raise TransferError("unknown transfer")
    except Exception as exc:  # noqa: BLE001
        log.info("file data connection for %s ended: %s", tid, exc)
    finally:
        writer.close()


def on_reject(_conn, envelope) -> None:
    """The receiver turned an offered file down (file.reject)."""
    tid = str(envelope.payload.get("transfer_id", ""))
    out = _OUT.get(tid)
    if out is not None and not out.started.done():
        out.started.set_exception(TransferError(str(envelope.payload.get("reason") or "the phone rejected the file")))


def on_denied(conn, envelope) -> None:
    """The phone's permission manager refused a request (permission.denied); a refused file.offer gets no file.reject.
    Older phone apps don't say which offer: then it is only ended if it is the single one waiting."""
    p = envelope.payload
    if p.get("type") != "file.offer":
        return
    waiting = {tid: out for tid, out in _OUT.items() if out.device_fp == conn.fingerprint and not out.started.done()}
    tid = str(p.get("transfer_id", ""))
    if not tid and len(waiting) == 1:
        tid = next(iter(waiting))
    out = waiting.get(tid)
    if out is not None:
        out.started.set_exception(TransferError(
            "the phone didn't allow it: check the “Files” permission in PhoneBridge on the phone"))


# Files the phone-side file-manager mount asked for (files.get -> source_path): they are saved in the
# mount's cache instead of Downloads, and the waiting reader is released when they arrive.
# Keyed by (phone it was asked of, path): another phone can neither answer nor fail it.
_FETCHES: dict[tuple[str, str], tuple[Path, "asyncio.Future"]] = {}


def _fetch_key(payload: dict) -> tuple[str, str]:
    return str(payload.get("_fingerprint", "")), str(payload.get("source_path", ""))


def expect_fetch(fingerprint: str, source_path: str, cache_dir: Path) -> "asyncio.Future":
    """Call on the server's event loop before sending files.get; the future resolves to the saved Path."""
    fut = asyncio.get_running_loop().create_future()
    _FETCHES[(fingerprint, source_path)] = (cache_dir, fut)
    return fut


def cancel_fetch(fingerprint: str, source_path: str) -> None:
    _FETCHES.pop((fingerprint, source_path), None)


def _fail_fetch(payload: dict, reason: str) -> None:
    pending = _FETCHES.pop(_fetch_key(payload), None)
    if pending is not None and not pending[1].done():
        pending[1].set_exception(TransferError(reason))


def _fail_unoffered_fetches(fingerprint: str) -> None:
    """A link to the phone was lost or replaced: a file only asked for over it will never be offered. One that is already
    arriving has its own data connection and reports itself."""
    arriving = {str(i.payload.get("source_path", "")) for i in _IN.values()
                if i.device_fp == fingerprint and not i.done.done()}
    for fp, source_path in [k for k in _FETCHES if k[0] == fingerprint and k[1] not in arriving]:
        _fail_fetch({"_fingerprint": fp, "source_path": source_path}, "the connection to the phone was lost")


def register(server, dest_dir_for, on_progress_for=None, on_done=None, on_failed=None) -> None:
    """Wires file.offer / file.reject / file.cancel / permission.denied / error into a ControlChannelServer.
    dest_dir_for(payload) -> Path; on_progress_for(payload) -> callable|None; on_done(path, size, payload);
    on_failed(payload, reason) for an incoming file that won't arrive."""

    def done(path, size, payload) -> None:
        pending = _FETCHES.pop(_fetch_key(payload), None)
        if pending is not None:
            if not pending[1].done():
                pending[1].set_result(path)
            return
        if on_done:
            on_done(path, size, payload)

    async def offer(conn, envelope) -> None:
        payload = envelope.payload
        payload["_fingerprint"] = conn.fingerprint   # so a UI can address a Cancel to the right phone
        field = offer_problem(payload)
        if field is not None:   # before anything else reads it (the folder, the progress row)
            await _refuse_malformed(conn, payload, field, on_failed)
            return
        routed = _FETCHES.get(_fetch_key(payload))
        await accept_offer(conn, envelope, routed[0] if routed else dest_dir_for(payload),
                           on_progress=None if routed else (on_progress_for(payload) if on_progress_for else None),
                           on_done=done, on_failed=None if routed else on_failed)

    async def reject(conn, envelope) -> None:
        on_reject(conn, envelope)

    async def cancel(conn, envelope) -> None:
        await cancel_transfer(conn, str(envelope.payload.get("transfer_id", "")), notify=False)

    async def denied(conn, envelope) -> None:
        on_denied(conn, envelope)

    async def error(conn, envelope) -> None:
        # The phone couldn't send a file the mounted folder is waiting for (files.get): end that wait now.
        p = envelope.payload
        if p.get("source_path"):
            _fail_fetch({**p, "_fingerprint": conn.fingerprint}, str(p.get("message") or "the phone couldn't send the file"))

    # Both ends of a link matter: a phone that reconnects before the PC noticed is only announced as "connected".
    server.on_connection_change(lambda conn, _connected: _fail_unoffered_fetches(conn.fingerprint))
    server.on("error", error)
    server.on("file.cancel", cancel)
    server.on("file.offer", offer)
    server.on("file.reject", reject)
    server.on("permission.denied", denied)
