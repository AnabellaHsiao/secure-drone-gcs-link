"""Attack 1, sniffing: record the traffic and try to read it.

PlainLink must be readable, which proves the sniffer works. SecureLink must not be.
"""
import asyncio
import struct
import sys

from mitm import Mitm, start_drone, start_gcs, stop


def crc16(data):
    """CRC-16/CCITT-FALSE, from SPEC.md."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021 if crc & 0x8000 else crc << 1) & 0xFFFF
    return crc


def websocket_payload(data, pos):
    """Reads the bytes at pos as a WebSocket message. Returns None if they can't be one."""
    if data[pos] != 0x82 or pos + 2 > len(data):  # 0x82 = one whole binary message
        return None
    length = data[pos + 1] & 0x7F
    start = pos + 2
    if length == 126:
        length = int.from_bytes(data[start:start + 2], "big")
        start += 2
    if not data[pos + 1] & 0x80:                  # GCS -> drone: not masked
        return data[start:start + length]
    mask = data[start:start + 4]                  # drone -> GCS: the mask is sent along
    if len(mask) < 4:
        return None
    start += 4
    return bytes(b ^ mask[i % 4] for i, b in enumerate(data[start:start + length]))


def is_frame(frame):
    """A real frame starts with BW, version 1, and its CRC matches."""
    return (len(frame) >= 18 and frame[:3] == b"BW\x01"
            and crc16(frame[2:-2]) == int.from_bytes(frame[-2:], "little"))


def find_frames(data):
    """Tries every position in the recording, so nothing can hide."""
    data = bytes(data)
    found = []
    for pos in range(len(data) - 1):
        payload = websocket_payload(data, pos)
        if payload is None:
            continue
        for frame in (payload, payload[4:]):      # SecureLink puts a 4-byte stamp in front
            if is_frame(frame):
                found.append(frame)
    return found


async def record(link):
    """Runs a drone and a GCS through the attacker for a few seconds."""
    mitm = Mitm()
    await mitm.start()
    gcs = await start_gcs(link)
    await asyncio.sleep(1)
    drone = await start_drone(link)
    await asyncio.sleep(4)
    await stop(drone)
    connected = "link up" in await stop(gcs)
    mitm._server.close()
    return mitm.up + mitm.down, connected


async def main():
    ok = True
    for link in ("plain", "secure"):
        data, connected = await record(link)
        frames = find_frames(data)
        print(f"{link:6}  connected={connected}  recorded {len(data)} bytes  readable frames: {len(frames)}")
        telemetry = [f for f in frames if f[3] == 0x01]
        if telemetry:
            x, y, z = struct.unpack_from("<fff", telemetry[-1], 16)
            print(f"        attacker sees the drone at x={x:.2f} y={y:.2f} z={z:.2f}")
        ok &= connected and len(data) > 5000                       # there was something to steal
        ok &= bool(telemetry) if link == "plain" else not frames
    print("PASS: sniffing works on PlainLink and fails on SecureLink" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
