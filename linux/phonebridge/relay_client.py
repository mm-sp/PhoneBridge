"""PC side of the optional relay (protocol/PROTOCOL.md section 1g; server in relay_server.py).

For every paired phone the PC keeps a few idle outbound connections ("slots") parked at the relay in that
pairing's room. When the phone connects through the relay, the relay says GO; we answer READY, upgrade the
socket to TLS as the *server* (the phone pins our certificate exactly as on the LAN) and hand it to the
normal connection handler, then park a replacement slot.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import socket
from pathlib import Path
from typing import TYPE_CHECKING

from . import crypto
from .pairing import PairedDevice
from .security import permissions

if TYPE_CHECKING:
    from .transport import ControlChannelServer

log = logging.getLogger("phonebridge.relay_client")

CONFIG_PATH = Path.home() / ".config" / "phonebridge" / "relay.json"
SLOTS_PER_DEVICE = 3
DEVICE_REFRESH_SECONDS = 20
RETRY_SECONDS = 5.0        # first wait before a failed parked connection is retried (doubles, up to a minute)
DEFAULT_PORT = 28200


def parse_address(text: str) -> tuple[str, int]:
    """(host, port) from "host[:port]"; ValueError, worded for the person who typed it, if it isn't one."""
    host, colon, port_text = text.strip().partition(":")
    host, port_text = host.strip(), port_text.strip()
    if not host or any(c.isspace() or c == "/" for c in host):
        raise ValueError("Enter the relay as host or host:port, e.g. relay.example.com:28200")
    if colon and port_text and not (port_text.isascii() and port_text.isdigit()):
        raise ValueError("The port must be a number, e.g. relay.example.com:28200")
    port = int(port_text) if port_text else DEFAULT_PORT
    if not 0 < port < 65536:
        raise ValueError("The port must be between 1 and 65535")
    return host, port


def load_config() -> tuple[str, int] | None:
    """(host, port) from $PHONEBRIDGE_RELAY ("host[:port]") or ~/.config/phonebridge/relay.json; None = relay off.
    A setting that is not a usable address leaves the relay off (with a warning) instead of stopping the app."""
    env = os.environ.get("PHONEBRIDGE_RELAY", "").strip()
    try:
        if env:
            return parse_address(env)
        obj = json.loads(CONFIG_PATH.read_text())
        if isinstance(obj, dict) and obj.get("host"):
            return parse_address(f"{obj['host']}:{obj.get('port') or DEFAULT_PORT}")
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        log.warning("relay setting ignored: %s", exc)
    return None


def switched_off() -> bool:
    """True once the relay was switched off here (and not set again): a phone that was away at the time still holds its
    address and has to be told. False for a PC that never had one."""
    if os.environ.get("PHONEBRIDGE_RELAY", "").strip():
        return False
    try:
        obj = json.loads(CONFIG_PATH.read_text())
    except (OSError, ValueError):
        return False
    return isinstance(obj, dict) and obj.get("host") == ""


def save_config(host: str | None, port: int = DEFAULT_PORT) -> None:
    """Stores the relay setting; host None stores "switched off" (see switched_off)."""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps({"host": host or "", "port": port}))


class RelayClient:
    def __init__(self, server: "ControlChannelServer", host: str, port: int, slots: int = SLOTS_PER_DEVICE) -> None:
        self._server = server
        self.host, self.port, self._slots = host, port, slots
        self._tasks: dict[str, set[asyncio.Task]] = {}    # room -> slot tasks (parked or serving)
        self._idle: dict[str, int] = {}                   # room -> slots currently parked/connecting
        self._runner: asyncio.Task | None = None
        self._keys: dict[str, bytes] = {}                 # room -> the pairing key that owns it

    def start(self) -> None:
        self._runner = asyncio.ensure_future(self._run())

    def stop(self) -> None:
        if self._runner:
            self._runner.cancel()
        for tasks in self._tasks.values():
            for task in tasks:
                task.cancel()
        self._tasks.clear()
        self._idle.clear()

    def refresh(self) -> None:
        """Parks or withdraws connections now, after a phone's remote access was switched."""
        if self._runner is not None:
            self._runner.cancel()
            self._runner = asyncio.ensure_future(self._run())

    async def _run(self) -> None:
        """Keeps slots parked for every currently paired phone (new pairings are picked up within seconds)."""
        while True:
            rooms = {}
            for d in PairedDevice.list_all():
                if permissions.mode_of(d, "remote") == permissions.DENY:
                    continue   # no parked connection: the relay answers this phone "no PC"
                rooms[crypto.relay_room(d.session_key)] = d.session_key
            self._keys = rooms
            for room in rooms:
                self._topup(room)
            for room in set(self._tasks) - set(rooms):     # unpaired phone
                for task in self._tasks.pop(room):
                    task.cancel()
                self._idle.pop(room, None)
            await asyncio.sleep(DEVICE_REFRESH_SECONDS)

    def _topup(self, room: str) -> None:
        """Make sure `slots` connections are parked for this room (called on a timer and right after a phone
        takes a slot, since a phone opens extra connections for file transfers and video)."""
        tasks = self._tasks.setdefault(room, set())
        while self._idle.get(room, 0) < self._slots:
            self._idle[room] = self._idle.get(room, 0) + 1
            task = asyncio.ensure_future(self._slot(room))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    async def _slot(self, room: str) -> None:
        """One parked connection: wait for a phone, serve it, finish."""
        state = {"idle": True}
        backoff = RETRY_SECONDS
        try:
            while True:
                try:
                    await self._park_and_serve(room, state)
                    return
                except asyncio.CancelledError:
                    raise
                # asyncio.TimeoutError (a connect that took too long) is not an OSError before Python 3.11
                except (OSError, asyncio.IncompleteReadError, ConnectionError, asyncio.TimeoutError) as exc:
                    log.warning("relay slot failed: %r", exc)
                if not state["idle"]:
                    return   # a phone had taken this slot and its replacement is already parked: retrying would add one
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
        finally:
            if state["idle"]:                    # died while still parked
                self._idle[room] = max(0, self._idle.get(room, 1) - 1)

    async def _park_and_serve(self, room: str, state: dict) -> None:
        loop = asyncio.get_running_loop()
        reader = asyncio.StreamReader()
        transport, protocol = await asyncio.wait_for(
            loop.create_connection(lambda: asyncio.StreamReaderProtocol(reader), self.host, self.port), 10)
        sock = transport.get_extra_info("socket")
        if sock is not None:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        writer = asyncio.StreamWriter(transport, protocol, reader, loop)
        try:
            await self._serve(room, state, loop, reader, writer, transport, protocol)
        finally:
            writer.close()          # also when cancelled (relay turned off), so the relay drops the parked slot

    async def _serve(self, room, state, loop, reader, writer, transport, protocol) -> None:
        writer.write(f"PBRELAY2 pc {room}\n".encode())
        challenge = (await asyncio.wait_for(reader.readline(), 10)).split()
        key = self._keys.get(room)
        if (key is None or len(challenge) != 2 or challenge[0] != b"CHALLENGE"
                or not re.fullmatch(rb"[0-9a-f]{32}", challenge[1])):
            raise ConnectionError("the relay did not send a challenge (an older relay server? update it)")
        writer.write(crypto.relay_auth_line(key, "pc", room, challenge[1].decode()))
        line = await reader.readline()                     # blocks until a phone arrives
        if line.strip() != b"GO":
            raise ConnectionError("relay closed the slot")
        log.info("a phone is connecting through the relay")
        state["idle"] = False
        self._idle[room] = max(0, self._idle.get(room, 1) - 1)
        self._topup(room)                                  # park a replacement right away
        writer.write(b"READY\n")
        # No await between READY and start_tls: loop.start_tls pauses reading first, so the phone's TLS
        # ClientHello (which the relay only forwards after READY) can't be eaten by the plain reader.
        tls = await loop.start_tls(transport, protocol, self._server.ssl_context, server_side=True,
                                   ssl_handshake_timeout=15)
        tls_writer = asyncio.StreamWriter(tls, protocol, reader, loop)
        await self._server.handle_stream(reader, tls_writer, relayed=True)
