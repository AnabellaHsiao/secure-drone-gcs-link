"""The starter link: a WebSocket server over plain TCP. No encryption, no authentication.

A drone is identified by the DRONE_ID field of the frames it sends. Anyone can put any number there.
"""
from __future__ import annotations

import asyncio
import struct

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from .base import Link, LinkConfig, LinkState


class PlainLink(Link):
    def __init__(self, cfg: LinkConfig) -> None:
        self.cfg = cfg
        self._server = None
        self._conns: dict[int, ServerConnection] = {}
        self._rx: asyncio.Queue[tuple[int, bytes]] = asyncio.Queue(maxsize=4096)

    async def start(self) -> None:
        self._server = await serve(
            self._handle,
            self.cfg.listen_host,
            self.cfg.listen_port,
            max_size=64 * 1024,
            ping_interval=None,  # the protocol has its own heartbeat
            compression=None,
        )

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def _handle(self, ws: ServerConnection) -> None:
        drone_id = None
        try:
            async for msg in ws:
                if not isinstance(msg, bytes) or len(msg) < 6:
                    continue
                (claimed,) = struct.unpack_from("<H", msg, 4)  # DRONE_ID field of the frame
                if drone_id != claimed:
                    drone_id = claimed
                    old = self._conns.get(drone_id)
                    self._conns[drone_id] = ws
                    if old is not None and old is not ws:
                        await old.close()
                if self._rx.full():
                    self._rx.get_nowait()  # drop the oldest rather than block the socket
                self._rx.put_nowait((drone_id, msg))
        except ConnectionClosed:
            pass
        finally:
            if drone_id is not None and self._conns.get(drone_id) is ws:
                del self._conns[drone_id]

    async def send(self, drone_id: int, frame: bytes) -> bool:
        ws = self._conns.get(drone_id)
        if ws is None:
            return False
        try:
            await ws.send(frame)
            return True
        except ConnectionClosed:
            return False

    async def receive(self) -> tuple[int, bytes]:
        return await self._rx.get()

    def state(self, drone_id: int) -> LinkState:
        return LinkState.INSECURE if drone_id in self._conns else LinkState.RECONNECTING

    def drop(self, drone_id: int) -> None:
        ws = self._conns.pop(drone_id, None)
        if ws is not None:
            asyncio.ensure_future(ws.close())
