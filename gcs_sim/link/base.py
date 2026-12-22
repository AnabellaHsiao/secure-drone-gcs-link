"""The link between the ground control station (GCS) and its drones.

This folder is yours. The starter ships PlainLink (plain ws://, no security).
Your job is to write SecureLink and switch the GCS to it with --link secure.
The rest of gcs_sim only talks to the network through this interface.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import IntEnum


class LinkState(IntEnum):
    # Numbered as in the brief: states 00, 01 and 02. INSECURE is the starter's extra.
    SECURE = 0  # connected, and the drone has proven who it is
    RECONNECTING = 1  # not connected right now
    REJECTED = 2  # the drone failed authentication
    INSECURE = 3  # connected without security. Only PlainLink may report this.


@dataclass
class LinkConfig:
    listen_host: str = "0.0.0.0"
    listen_port: int = 8443
    keys_dir: str | None = None  # from --keys; PlainLink ignores it


class Link(ABC):
    @abstractmethod
    async def start(self) -> None:
        """Starts listening for drones."""

    @abstractmethod
    async def stop(self) -> None:
        """Closes every connection and stops listening."""

    @abstractmethod
    async def send(self, drone_id: int, frame: bytes) -> bool:
        """Sends one frame to one drone. Returns False if that drone isn't connected."""

    @abstractmethod
    async def receive(self) -> tuple[int, bytes]:
        """Waits for the next frame from any drone. Returns (drone_id, frame)."""

    @abstractmethod
    def state(self, drone_id: int) -> LinkState:
        """Link state for one drone."""

    @abstractmethod
    def drop(self, drone_id: int) -> None:
        """Drops one drone's connection. The GCS calls this after 3 seconds without a heartbeat."""
