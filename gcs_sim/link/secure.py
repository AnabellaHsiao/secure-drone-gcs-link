"""SecureLink (GCS side): WebSocket over TLS 1.3, with certificates on both sides.

A drone must present a certificate signed by our CA. The DRONE_ID in every frame
must match the name in that certificate (drone1 -> 1).
"""
from __future__ import annotations

import asyncio
import re
import ssl
import struct
from pathlib import Path

from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from .base import Link, LinkConfig, LinkState


def _tls_context(keys_dir: str | None) -> ssl.SSLContext:
    """Takes keys directory keys_dir if exists and uses Path class to get constructed paths
    of all keys. Creates an SSL context and store it on ctx.

    Roles on our secure connection
        - refuse anything older than TLSv1_3 [version is refreshed on July 2026 ]
        - create our ID card (cert.pem, key.pem)
        - only verifiable with our own CA signature
        - drone with no certificate is refused

    Sets up the checklist on ctx and returns it 

    """
    if not keys_dir:
        raise ValueError("SecureLink needs --keys, for example --keys keys/gcs")
    keys = Path(keys_dir)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(keys / "cert.pem", keys / "key.pem")  # who we are
    ctx.load_verify_locations(keys / "ca.crt")                # who we trust
    ctx.verify_mode = ssl.CERT_REQUIRED                       # drones MUST show a certificate
    return ctx


def _cert_drone_id(ws: ServerConnection) -> int | None:
    """Reads the drone number from the verified certificate's common name.
    provision.sh:  issue drone1  →  CN=drone1 inside cert.pem
    connection:    drone shows cert.pem  →  TLS verifies it
    secure.py:     "drone1"  →  1
    """
    cert = ws.transport.get_extra_info("ssl_object").getpeercert()
    for rdn in cert.get("subject", ()):
        for key, value in rdn:
            match = re.fullmatch(r"drone(\d+)", value)
            if key == "commonName" and match:
                return int(match.group(1))
    return None

STAMP_LEN = 4 
class SecureLink(Link):
    """Lets verified ones in, passes their messages to the ground station, and throws out rule breakers.
    Looks after one drone's connection
    """
    def __init__(self, cfg: LinkConfig) -> None:
        """Sets up attributes:
            connected drones
            rejected drones
            an async inbox for incoming message to prevent long waiting(switch tasks on thread)

        """
        self.cfg = cfg
        self._server = None
        self._conns: dict[int, ServerConnection] = {}
        self._rejected: set[int] = set()
        self._rx: asyncio.Queue[tuple[int, bytes]] = asyncio.Queue(maxsize=4096)
        self._stamp:dict[int,bytes]={}

    async def start(self) -> None:
        """Starts the Connection
        ping-interval is set to None for later personal set up on heartbeat
        ping_interval is 20 s by default, we want to set the heartbeat as 1s
        and drops connection after 3s 
        """
       
        self._server = await serve(
            self._handle,
            self.cfg.listen_host,
            self.cfg.listen_port,
            ssl=_tls_context(self.cfg.keys_dir),
            max_size=64 * 1024,
            ping_interval=None,  # the protocol has its own heartbeat
            compression=None,
        )

    async def stop(self) -> None:
        """
        Stops the entire ground station link and waits until everything is closed
        """
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def _handle(self, ws: ServerConnection) -> None:
        """Serves one drone's connection from start to finish.

        Runs once per connection, after TLS has verified the certificate.
        Reads the drone ID from the certificate and closes the connection if
        it is not a drone's, or if any frame claims a different ID. Valid
        frames go to the receive queue. A newer connection from the same
        drone replaces the older one.
        """
        drone_id = _cert_drone_id(ws)
        if drone_id is None:
            await ws.close(1008, "not a drone certificate")
            return
        registered = False
        try:
            async for msg in ws:
                # if not isinstance(msg, bytes) or len(msg) < 6:
                #     continue
                # (claimed,) = struct.unpack_from("<H", msg, 4)  
                if not isinstance(msg, bytes) or len(msg) < STAMP_LEN + 6:
                    continue
                stamp, msg = msg[:STAMP_LEN], msg[STAMP_LEN:]  # split the stamp from the frame
                (claimed,) = struct.unpack_from("<H", msg, 4)
                if claimed != drone_id:
                    self._rejected.add(drone_id)
                    await ws.close(1008, "drone ID does not match certificate")
                    break
                if not registered:
                    registered = True
                    self._rejected.discard(drone_id)
                    old = self._conns.get(drone_id)
                    self._conns[drone_id] = ws
                    # The drone is back on a new connection, but the old one is still open.
                    # Don't wait for a goodbye: hang up now, so we can read the
                    # heartbeats on the new connection straight away.
                    if old is not None:
                        old.transport.abort()
                if self._conns.get(drone_id) is not ws:
                    break  # dropped or replaced: ignore anything left over
                self._stamp[drone_id] = stamp
                if self._rx.full():
                    self._rx.get_nowait()  # drop the oldest rather than block the socket
                self._rx.put_nowait((drone_id, msg))
        except ConnectionClosed:
            pass
        finally:
            if self._conns.get(drone_id) is ws:
                del self._conns[drone_id]

    async def send(self, drone_id: int, frame: bytes) -> bool:
        """GSC sends particular msg to particular drone
        """
        ws = self._conns.get(drone_id)
        if ws is None:
            return False
        try:
            #last time stamp we got from this drone + frame
            await ws.send(self._stamp[drone_id] + frame)  # newest drone time + frame
            return True
        except ConnectionClosed:
            return False

    async def receive(self) -> tuple[int, bytes]:
        """Hands the next inbox message to the ground station
        """
        return await self._rx.get()

    def state(self, drone_id: int) -> LinkState:
        """Reports three states: SECURE, REJECTED or RECONNECTING
        """
        if drone_id in self._conns:
            return LinkState.SECURE
        if drone_id in self._rejected:
            return LinkState.REJECTED
        return LinkState.RECONNECTING

    def drop(self, drone_id: int) -> None:
        """If wifi dropped more than 3 sec, close the open connection with drone drone_id
        """
        ws = self._conns.pop(drone_id, None)
        if ws is not None:
            #throws the queue out, no running on old commands
            ws.transport.abort()