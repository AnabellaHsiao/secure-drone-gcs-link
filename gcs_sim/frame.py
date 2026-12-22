"""Frame encoding and decoding. See SPEC.md for the layout."""
from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum

MAGIC = b"BW"
VERSION = 1
HEADER = struct.Struct("<2sBBHIIH")  # magic, ver, type, drone_id, seq, uptime_ms, len
HEADER_SIZE = HEADER.size  # 16
MAX_PAYLOAD = 256


class Type(IntEnum):
    TELEM = 0x01
    CMD = 0x02
    ACK = 0x03
    HB = 0x04


class Mode(IntEnum):
    DISARMED = 0
    ARMED = 1
    TAKEOFF = 2
    HOLD = 3
    GOTO = 4
    LANDING = 5
    RETURN = 6


class Command(IntEnum):
    ARM = 1
    TAKEOFF = 2
    GOTO = 3
    LAND = 4
    RETURN = 5


class AckResult(IntEnum):
    ACCEPTED = 0
    REJECTED_STATE = 1
    REJECTED_LINK = 2
    REJECTED_UNKNOWN = 3
    REJECTED_PARAM = 4


TELEM = struct.Struct("<ffffBBBBI")  # 24
CMD = struct.Struct("<IB3xfff")  # 20
ACK = struct.Struct("<IBBH")  # 8
HB = struct.Struct("<BBH")  # 4
PAYLOAD_SIZE = {Type.TELEM: TELEM.size, Type.CMD: CMD.size, Type.ACK: ACK.size, Type.HB: HB.size}


def crc16_ccitt_false(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


@dataclass
class Frame:
    type: Type
    drone_id: int
    seq: int
    uptime_ms: int
    payload: bytes


def encode(ftype: Type, drone_id: int, seq: int, uptime_ms: int, payload: bytes) -> bytes:
    body = HEADER.pack(MAGIC, VERSION, int(ftype), drone_id, seq & 0xFFFFFFFF, uptime_ms & 0xFFFFFFFF, len(payload)) + payload
    return body + struct.pack("<H", crc16_ccitt_false(body[2:]))


def decode(buf: bytes) -> Frame | None:
    """Returns None for anything that isn't a valid frame."""
    if len(buf) < HEADER_SIZE + 2:
        return None
    magic, ver, ftype, drone_id, seq, uptime_ms, plen = HEADER.unpack_from(buf)
    if magic != MAGIC or ver != VERSION or plen > MAX_PAYLOAD or len(buf) != HEADER_SIZE + plen + 2:
        return None
    try:
        ftype = Type(ftype)
    except ValueError:
        return None
    if PAYLOAD_SIZE[ftype] != plen:
        return None
    (crc,) = struct.unpack_from("<H", buf, HEADER_SIZE + plen)
    if crc != crc16_ccitt_false(buf[2 : HEADER_SIZE + plen]):
        return None
    return Frame(ftype, drone_id, seq, uptime_ms, bytes(buf[HEADER_SIZE : HEADER_SIZE + plen]))


@dataclass
class Telem:
    x: float
    y: float
    z: float
    yaw: float
    battery: int
    mode: int
    link: int
    flags: int
    last_cmd_id: int


def parse_telem(p: bytes) -> Telem:
    return Telem(*TELEM.unpack(p))


def parse_ack(p: bytes) -> tuple[int, int, int]:
    cmd_id, result, mode, _ = ACK.unpack(p)
    return cmd_id, result, mode


def make_cmd(cmd_id: int, command: Command, p1: float = 0.0, p2: float = 0.0, p3: float = 0.0) -> bytes:
    return CMD.pack(cmd_id, int(command), p1, p2, p3)


def make_hb(mode: int, link: int) -> bytes:
    return HB.pack(mode, link, 0)


def mode_name(m: int) -> str:
    try:
        return Mode(m).name
    except ValueError:
        return f"?{m}"


def result_name(r: int) -> str:
    try:
        return AckResult(r).name
    except ValueError:
        return f"?{r}"
