"""A TLS listener that counts connections before TLS starts.

asyncio's own server hands a connection over only after the handshake, so anyone on the network could hold any number of
sockets that never start one and use up this process's file descriptors. Here each is counted at accept, closed at once
when there are too many, and given HANDSHAKE_SECONDS to finish."""
from __future__ import annotations

import asyncio
import logging
import socket

log = logging.getLogger("phonebridge.transport")

HANDSHAKE_SECONDS = 10.0
MAX_PER_ADDRESS, MAX_TOTAL = 16, 64


class CappedTLSServer:
    def __init__(self, sock: socket.socket, ssl_context, on_client) -> None:
        self.sockets = [sock]
        self._sock, self._ssl, self._on_client = sock, ssl_context, on_client
        self.handshaking: dict[str, int] = {}
        self._tasks: set = set()
        self._accepting = asyncio.get_running_loop().create_task(self._accept())

    @classmethod
    async def start(cls, host: str, port: int, ssl_context, on_client) -> "CappedTLSServer":
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            sock.listen(100)
        except OSError:
            sock.close()
            raise
        sock.setblocking(False)
        return cls(sock, ssl_context, on_client)

    async def _accept(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            await asyncio.sleep(0)   # accepting from a full backlog never yields by itself: a flood would stall the loop
            try:
                conn, address = await loop.sock_accept(self._sock)
            except OSError as exc:
                if self._sock.fileno() < 0:
                    return
                log.warning("could not accept a connection: %s", exc.strerror)
                await asyncio.sleep(0.5)   # out of descriptors, say: don't spin
                continue
            ip = address[0]
            if self.handshaking.get(ip, 0) >= MAX_PER_ADDRESS or sum(self.handshaking.values()) >= MAX_TOTAL:
                conn.close()   # not logged: a flood must not fill the log
                continue
            self.handshaking[ip] = self.handshaking.get(ip, 0) + 1
            task = loop.create_task(self._handshake(conn, ip))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _handshake(self, conn: socket.socket, ip: str) -> None:
        loop = asyncio.get_running_loop()

        def protocol():
            reader = asyncio.StreamReader(loop=loop)
            return asyncio.StreamReaderProtocol(reader, self._on_client, loop=loop)

        try:
            await loop.connect_accepted_socket(protocol, conn, ssl=self._ssl, ssl_handshake_timeout=HANDSHAKE_SECONDS)
        except Exception:  # noqa: BLE001 - not TLS, too slow, reset
            conn.close()
        finally:
            self.handshaking[ip] -= 1
            if not self.handshaking[ip]:
                del self.handshaking[ip]

    def close(self) -> None:
        self._accepting.cancel()
        for task in list(self._tasks):
            task.cancel()
        self._sock.close()

    async def wait_closed(self) -> None:
        await asyncio.gather(self._accepting, *self._tasks, return_exceptions=True)

    async def serve_forever(self) -> None:
        await self._accepting

    async def __aenter__(self) -> "CappedTLSServer":
        return self

    async def __aexit__(self, *_exc) -> None:
        self.close()
        await self.wait_closed()
