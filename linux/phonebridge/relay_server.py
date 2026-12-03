"""Optional self-hosted relay (protocol/PROTOCOL.md section 1g) so a phone can reach its PC when the two are not
on the same network. Run it on any machine both can reach:

    python3 -m phonebridge.relay_server --host 0.0.0.0 --port 28200

It has no accounts and stores nothing. Both ends must sign the relay's challenge with the key their pairing gives them,
so knowing or watching a room name is not enough to take a place in it. The PC keeps a few idle outbound connections open per pairing ("slots");
when the phone connects to the same room the relay tells the PC, then copies bytes between the two sockets. Those
bytes are the normal TLS + AES-GCM PhoneBridge traffic (the phone still pins the PC's certificate), so the relay
can see who connected when and how much data moved, never what it says.

Wire:  first line  `PBRELAY2 pc <room>`  or  `PBRELAY2 phone <room>`  (room = 32 hex, crypto.relay_room()).
  relay -> `CHALLENGE <32 hex>`; client -> `AUTH <public key> <signature>` (crypto.relay_auth_line). The relay checks
  that the room is the hash of the public key and that the signature covers role, room and this challenge.
  pc    -> parked until a phone arrives; the relay then sends `GO`, the PC answers `READY` and starts TLS.
  phone -> `OK` once the PC is ready (then bytes flow both ways), or `NOPC` if no PC is waiting.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import logging
import re
import secrets
import socket
import time
from collections import deque
from dataclasses import dataclass

from . import crypto

log = logging.getLogger("phonebridge.relay")

MAX_SLOTS_PER_ROOM = 8
MAX_ROOMS = 10_000
FIRST_LINE_TIMEOUT = 10
READY_TIMEOUT = 8
REAP_SECONDS = 15.0   # how often a parked connection is checked for having been closed by the PC
_LINE = re.compile(rb"^PBRELAY2 (pc|phone) ([0-9a-f]{32})$")
_AUTH = re.compile(rb"^AUTH ([A-Za-z0-9+/]{43}=) ([A-Za-z0-9+/]{86}==)$")


@dataclass
class Limits:
    max_connections: int = 2000            # all connections open at once
    max_per_address: int = 64              # open at once from one address (a PC parks three per paired phone)
    new_per_minute: int = 120              # new connections from one address
    idle_seconds: float = 300.0            # a joined pair that carries nothing for this long is closed
    max_bytes: int = 8 * 1024 ** 3         # per direction of one joined pair


def _signed_by_room_owner(role: str, room: str, nonce: str, line: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    m = _AUTH.match(line.rstrip(b"\r\n"))
    if not m:
        return False
    try:
        public, signature = base64.b64decode(m.group(1)), base64.b64decode(m.group(2))
        if crypto.relay_room_of(public) != room:
            return False
        Ed25519PublicKey.from_public_bytes(public).verify(signature, crypto.relay_signed_text(role, room, nonce))
    except (InvalidSignature, ValueError):
        return False
    return True


class Slot:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.reader, self.writer = reader, writer
        self.finished: asyncio.Future = asyncio.get_running_loop().create_future()

    def alive(self) -> bool:
        return not self.writer.is_closing() and not self.reader.at_eof()


class RelayServer:
    def __init__(self, limits: Limits | None = None) -> None:
        self.limits = limits or Limits()
        self._rooms: dict[str, deque[Slot]] = {}
        self.server: asyncio.AbstractServer | None = None
        self._open = 0
        self._per_address: dict[str, int] = {}
        self._recent: dict[str, deque[float]] = {}

    async def start(self, host: str, port: int) -> int:
        self.server = await asyncio.start_server(self._handle, host, port, limit=4096)
        return self.server.sockets[0].getsockname()[1]

    def _admit(self, address: str) -> bool:
        now = time.monotonic()
        if len(self._recent) > 10_000:   # forget addresses that have been quiet
            self._recent = {a: q for a, q in self._recent.items() if q and now - q[-1] < 60}
        recent = self._recent.setdefault(address, deque())
        while recent and now - recent[0] >= 60:
            recent.popleft()
        if (len(recent) >= self.limits.new_per_minute or self._open >= self.limits.max_connections
                or self._per_address.get(address, 0) >= self.limits.max_per_address):
            return False
        recent.append(now)
        return True

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        address = peer[0] if peer else "?"
        if not self._admit(address):
            writer.close()
            return
        self._open += 1
        self._per_address[address] = self._per_address.get(address, 0) + 1
        try:
            await self._serve(reader, writer)
        finally:
            writer.close()
            self._open -= 1
            self._per_address[address] -= 1
            if not self._per_address[address]:
                del self._per_address[address]

    async def _register(self, reader, writer) -> tuple[str, str] | None:
        """(role, room) once the peer has proven it owns the room; None to hang up."""
        line = await reader.readline()
        m = _LINE.match(line.rstrip(b"\r\n"))
        if not m:
            return None
        role, room = m.group(1).decode(), m.group(2).decode()
        nonce = secrets.token_hex(16)
        writer.write(f"CHALLENGE {nonce}\n".encode())
        await writer.drain()
        if not _signed_by_room_owner(role, room, nonce, await reader.readline()):
            log.warning("refused a registration that was not signed for its room")
            return None
        return role, room

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        sock = writer.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        try:   # one limit for the whole registration, however slowly it arrives
            registered = await asyncio.wait_for(self._register(reader, writer), FIRST_LINE_TIMEOUT)
        except (asyncio.TimeoutError, ConnectionError, ValueError):
            return
        if registered is None:
            return
        role, room = registered
        try:
            if role == "pc":
                await self._park(room, Slot(reader, writer))
            else:
                await self._connect_phone(room, reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass

    async def _park(self, room: str, slot: Slot) -> None:
        if room not in self._rooms and len(self._rooms) >= MAX_ROOMS:
            slot.writer.close()
            return
        slots = self._rooms.setdefault(room, deque())
        while len(slots) >= MAX_SLOTS_PER_ROOM:
            oldest = slots.popleft()
            oldest.writer.close()
            if not oldest.finished.done():   # or its task waits for ever and stays counted against its address
                oldest.finished.set_result(None)
        slots.append(slot)
        try:
            while not slot.finished.done():   # stays parked until a phone takes it or it dies
                await asyncio.wait([slot.finished], timeout=REAP_SECONDS)
                if slot in slots and not slot.alive():
                    break   # the PC went away while parked: don't keep its slot (and room) until a phone happens to ask
        finally:
            if slot in slots:
                slots.remove(slot)
            if not slots:
                self._rooms.pop(room, None)
            slot.writer.close()

    def _take(self, room: str) -> Slot | None:
        slots = self._rooms.get(room)
        while slots:
            slot = slots.popleft()
            if slot.alive():
                return slot
            slot.writer.close()
            if not slot.finished.done():
                slot.finished.set_result(None)
        return None

    async def _connect_phone(self, room: str, p_reader: asyncio.StreamReader, p_writer: asyncio.StreamWriter) -> None:
        while True:
            slot = self._take(room)
            if slot is None:
                p_writer.write(b"NOPC\n")
                await p_writer.drain()
                return
            try:
                slot.writer.write(b"GO\n")
                await slot.writer.drain()
                ready = await asyncio.wait_for(slot.reader.readline(), READY_TIMEOUT)
            except (asyncio.TimeoutError, ConnectionError, ValueError):   # ValueError: a line without end
                ready = b""
            if ready.strip() == b"READY":
                break
            slot.writer.close()
            if not slot.finished.done():
                slot.finished.set_result(None)
        try:   # from here the slot is ours: whatever happens to the phone, it must be let go
            p_writer.write(b"OK\n")
            await p_writer.drain()
            log.info("relayed a connection in room %s…", room[:6])
            used = [time.monotonic()]
            await asyncio.gather(_pipe(p_reader, slot.writer, self.limits, used),
                                 _pipe(slot.reader, p_writer, self.limits, used))
        finally:
            slot.writer.close()
            if not slot.finished.done():
                slot.finished.set_result(None)


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, limits: Limits, used: list) -> None:
    """Copies one direction until it ends, passes the byte limit, or neither direction has carried anything for the
    idle limit (`used` is shared by the two)."""
    carried = 0
    try:
        while True:
            try:
                data = await asyncio.wait_for(reader.read(65536), max(0.05, used[0] + limits.idle_seconds - time.monotonic()))
            except asyncio.TimeoutError:
                if time.monotonic() - used[0] >= limits.idle_seconds:
                    break
                continue
            carried += len(data)
            if not data or carried > limits.max_bytes:
                break
            used[0] = time.monotonic()
            writer.write(data)
            await asyncio.wait_for(writer.drain(), limits.idle_seconds)   # a peer that stops reading is idle too
    except (ConnectionError, asyncio.CancelledError, asyncio.TimeoutError):
        pass
    finally:
        writer.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="PhoneBridge relay (no accounts, forwards encrypted bytes only)")
    parser.add_argument("--host", default="0.0.0.0")  # nosec B104 - the relay is meant to be reachable
    parser.add_argument("--port", type=int, default=28200)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")

    async def run() -> None:
        relay = RelayServer()
        port = await relay.start(args.host, args.port)
        log.info("relay listening on %s:%d", args.host, port)
        await asyncio.Event().wait()

    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
