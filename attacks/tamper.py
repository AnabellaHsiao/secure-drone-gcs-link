"""Attack 2, tampering: change a message on its way.

PlainLink: the attacker moves the drone to x = 99 and fixes the CRC, and the GCS believes it.
SecureLink: one changed byte must end the connection, and the drone must reconnect by itself.
"""
import asyncio
import re
import struct
import sys

from mitm import Mitm, start_drone, start_gcs, stop
from sniff import crc16, is_frame, websocket_payload


def fake_position(data):
    """PlainLink: rewrites x in a telemetry message, then makes the CRC match again."""
    if len(data) < 6 or data[0] != 0x82:
        return data
    frame = websocket_payload(data, 0)
    if frame is None or not is_frame(frame) or frame[3] != 0x01:
        return data
    lie = bytearray(frame)
    struct.pack_into("<f", lie, 16, 99.0)                      # x = 99
    struct.pack_into("<H", lie, len(lie) - 2, crc16(lie[2:-2]))  # the CRC formula is public
    mask = data[2:6]
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(lie))
    return data[:6] + masked + data[6 + len(lie):]


class FlipOneByte:
    """SecureLink: changes one byte of one encrypted message, once."""

    def __init__(self):
        self.armed = False
        self.done = False

    def __call__(self, data):
        if not self.armed or self.done:
            return data
        self.done = True
        changed = bytearray(data)
        changed[len(changed) // 2] ^= 0x01
        return bytes(changed)


async def attack_plain():
    mitm = Mitm(change=fake_position)
    await mitm.start()
    gcs = await start_gcs("plain")
    await asyncio.sleep(1)
    drone = await start_drone("plain")
    await asyncio.sleep(5)
    await stop(drone)
    output = await stop(gcs)
    mitm.stop()
    believed = re.search(r"x=\s*99\.00", output) is not None
    print(f"plain          GCS believes the drone is at x=99: {believed}")
    return believed


async def attack_secure(direction, name):
    flip = FlipOneByte()
    mitm = Mitm(change=flip) if direction == "up" else Mitm(change_down=flip)
    await mitm.start()
    gcs = await start_gcs("secure")
    await asyncio.sleep(1)
    drone = await start_drone("secure")
    await asyncio.sleep(2)
    before = mitm.connections      # must be 1: the link was fine until now
    flip.armed = True
    await asyncio.sleep(4)
    after = mitm.connections       # 2 = hung up once, then came back
    running = drone.returncode is None
    await stop(drone)
    connected = "link up" in await stop(gcs)
    mitm.stop()
    print(f"secure {name}  changed one byte: {flip.done}  connections before: {before}, after: {after}")
    return connected and flip.done and before == 1 and after == 2 and running


async def main():
    ok = await attack_plain()
    ok &= await attack_secure("up", "to GCS  ")
    ok &= await attack_secure("down", "to drone")
    print("PASS: tampering fools PlainLink, and SecureLink hangs up and reconnects" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
