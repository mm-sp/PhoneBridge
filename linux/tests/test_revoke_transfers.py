#!/usr/bin/env python3
"""Taking access away stops running transfers: revoke, "Disconnect all", a denied permission, PC control ending.
Run directly: `python3 tests/test_revoke_transfers.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import hashlib
import sys
import tempfile
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phonebridge import file_transfer as ft, pairing, shared_layout, transport  # noqa: E402
from phonebridge.pc_control import PcControl  # noqa: E402
from phonebridge.security import permissions  # noqa: E402

PASS = FAIL = 0
ft.MIN_FREE_BYTES, ft.MIN_FREE_FRACTION = 0, 0.0
PHONE, OTHER = "cafe", "beef"


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


class Wire:
    """Stands in for one data connection: frames in through a queue, frames out into a list."""

    def __init__(self):
        self.incoming, self.sent, self.closed = asyncio.Queue(), [], False
        self.transport = types.SimpleNamespace(abort=self.close)

    def close(self):
        if not self.closed:
            self.closed = True
            self.incoming.put_nowait(None)


async def read_frame(wire, _cipher):
    frame = await wire.incoming.get()
    if frame is None:
        raise ConnectionError("closed")
    return frame


async def write_frame(wire, _cipher, data):
    if wire.closed:
        raise ConnectionError("closed")
    wire.sent.append(data)
    await asyncio.sleep(0.005)


ft._read_frame, ft._write_frame = read_frame, write_frame


class Conn:
    def __init__(self, fingerprint):
        self.fingerprint, self.session_id, self.server, self.messages = fingerprint, "s1", None, []

    async def send(self, _channel, type_, payload):
        self.messages.append((type_, payload))

    async def end_session(self, _how):
        pass


async def settle():
    for _ in range(20):
        await asyncio.sleep(0.005)


async def upload(fingerprint, name, extra=None):
    """An upload half way through: (connection, transfer id, wire, folder, failures, saved)."""
    conn, wire, folder = Conn(fingerprint), Wire(), Path(tempfile.mkdtemp())
    tid, failures, saved = f"in-{name}", [], []
    envelope = types.SimpleNamespace(payload={"transfer_id": tid, "size": 8, "filename": name, "data_conn": True,
                                              "resume_key": name, **(extra or {})})
    await ft.accept_offer(conn, envelope, folder, on_done=lambda *a: saved.append(a),
                          on_failed=lambda _p, reason: failures.append(reason))
    wire.incoming.put_nowait(ft.AUTH_PREFIX + tid.encode())
    wire.incoming.put_nowait(b"half")
    task = asyncio.ensure_future(ft.handle_data_connection(conn, tid, 0, wire, wire, None))
    await settle()
    return conn, tid, wire, folder, failures, saved, task


def rest(wire):
    wire.incoming.put_nowait(b"more")
    wire.incoming.put_nowait(ft.HASH_PREFIX + hashlib.sha256(b"halfmore").hexdigest().encode())


async def download(fingerprint, grant):
    """A download from the PC that has started: (connection, wire, send task)."""
    conn, wire = Conn(fingerprint), Wire()
    source = Path(tempfile.mkdtemp()) / "big"
    source.write_bytes(b"x" * (ft.CHUNK_SIZE * 40))
    sending = asyncio.ensure_future(ft.send_file(conn, source, grant=grant))
    await settle()
    tid = conn.messages[0][1]["transfer_id"]
    wire.incoming.put_nowait(ft.AUTH_PREFIX + tid.encode())
    asyncio.ensure_future(ft.handle_data_connection(conn, tid, 0, wire, wire, None))
    await asyncio.sleep(0.02)
    return conn, wire, sending


async def ended_revoked(task) -> bool:
    try:
        await asyncio.wait_for(task, 3)
    except ft.TransferError as exc:
        return str(exc) == ft.REVOKED_REASON
    return False


async def stopped_upload(label, revoke):
    _c, _t, wire, folder, failures, saved, task = await upload(PHONE, label.replace(" ", "_"))
    other = await upload(OTHER, "other_" + label.replace(" ", "_"))
    check(f"{label}: the upload is under way", any(folder.glob(".pb-*.part")))
    await revoke()
    rest(wire)
    await asyncio.wait_for(task, 3)
    await settle()
    check(f"{label}: the connection is closed, nothing is saved, no partial is left",
          wire.closed and list(folder.iterdir()) == [] and not saved)
    check(f"{label}: the reason is the revocation", failures == [ft.REVOKED_REASON])
    return other


async def finish(other) -> bool:
    rest(other[2])
    await asyncio.wait_for(other[6], 3)
    await settle()
    return len(other[5]) == 1


async def main() -> None:
    server = transport.ControlChannelServer(port=0)
    loop = asyncio.get_running_loop()
    pc = PcControl(server, loop, clipboard_text=lambda: "")

    other = await stopped_upload("revoke", lambda: server.revoke(PHONE))
    check("revoke: another phone's upload goes on", await finish(other))

    other = await stopped_upload("disconnect all", lambda: server.disconnect_all(True))
    check("disconnect all: every phone's upload ends", other[2].closed and not other[5])
    server.lift_lockdown()

    device = pairing.PairedDevice(fingerprint=PHONE, name="Phone", session_key=b"k" * 32)
    device.save()

    async def deny_files():
        permissions.set_mode(device, "files", permissions.DENY)
        await settle()

    other = await stopped_upload("files denied", deny_files)
    check("files denied: another phone's upload goes on", await finish(other))

    photo = await upload(PHONE, "photo", {"photo_id": "1"})
    await deny_files()
    check("denying files leaves a photo being fetched alone", await finish(photo))

    async def deny_photos():
        permissions.set_mode(device, "photos", permissions.DENY)
        await settle()

    photo = await upload(PHONE, "photo2", {"photo_id": "2"})
    await deny_photos()
    rest(photo[2])
    await settle()
    check("denying photos stops it", photo[2].closed and not photo[5])

    late = await upload(PHONE, "late")
    late[2].incoming.put_nowait(b"more")
    await settle()   # every byte is here; only the closing hash is still to come
    ft.revoke_transfers(PHONE)
    await asyncio.wait_for(late[6], 3)
    check("revoked after the last chunk: still nothing is saved", list(late[3].iterdir()) == [])

    permissions.set_mode(device, "remote_control", permissions.ALLOW, duration=600)
    _conn, fetch_wire, fetching = await download(PHONE, "pc_control")
    _conn2, own_wire, own = await download(PHONE, "")
    permissions.set_mode(device, "remote_control", permissions.DENY)
    check("PC control switched off: the file the phone is fetching stops", await ended_revoked(fetching))
    check("…part way through", 0 < sum(map(len, fetch_wire.sent)) < ft.CHUNK_SIZE * 40)
    check("…while a file the owner is sending goes on", not own.done() and not own_wire.closed)
    ft.revoke_transfers(PHONE)
    check("revoking the phone ends that one too", await ended_revoked(own))

    permissions.set_mode(device, "remote_control", permissions.ALLOW, duration=600)
    _conn, _wire, fetching = await download(PHONE, "pc_control")
    pairing.PairedDevice.update(PHONE, pc_grants={"pc.files": 1.0})
    pc._sweep_expired()
    check("PC control running out stops the fetch at the next sweep", await ended_revoked(fetching))

    conn = Conn(PHONE)
    server._connections[PHONE] = conn
    permissions.set_mode(device, "remote_control", permissions.ALLOW, duration=600)
    _c, _w, fetching = await download(PHONE, "pc_control")
    permissions.set_mode(device, "remote_control", permissions.DENY)
    await ended_revoked(fetching)
    await settle()
    check("the phone is told which transfer was cancelled", any(t == "file.cancel" for t, _p in conn.messages))
    permissions.set_mode(device, "remote_control", permissions.ALLOW, duration=600)
    opening = pc._open_shared

    def revoked_meanwhile(rel):
        permissions.set_mode(device, "remote_control", permissions.DENY)
        time.sleep(0.05)
        return opening(rel)

    (shared_layout.ensure_layout().outgoing / "f.txt").write_text("secret")
    pc._open_shared = revoked_meanwhile
    conn.messages.clear()
    await pc._on_files_get(conn, types.SimpleNamespace(payload={"path": "f.txt"}))
    await settle()
    check("control ended while the file was being opened: it is not offered",
          not any(t == "file.offer" for t, _p in conn.messages)
          and any(t == "pc.status" and ft.REVOKED_REASON in p.get("message", "") for t, p in conn.messages))

    check("nothing is left registered", not ft._IN and not ft._OUT)

    print(f"\n{PASS} passed, {FAIL} failed")


asyncio.run(main())
sys.exit(1 if FAIL else 0)
