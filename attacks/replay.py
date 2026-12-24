"""Attack 3, replay: record a real command and send the same bytes again later.

The drone flies to x=3 and back to x=0. Then the attacker resends the old "GOTO x=3".
PlainLink: the drone obeys. SecureLink: it must not, in the same connection or in a new one.
"""
import asyncio
import re
import sys

from mitm import Mitm, start_drone, start_gcs, stop
from sniff import is_frame, websocket_payload

MISSION = "attacks/mission_replay.json"
GOTO_X3 = 2                          # commands in order: ARM, TAKEOFF, GOTO x=3, GOTO x=0
# An encrypted command can't be read, but its size gives it away:
# WebSocket header 2 + stamp 4 + frame 38 + TLS type 1 + TLS tamper check 16
TLS_COMMAND_LENGTH = 61


def commands_plain(data):
    """PlainLink: finds every command the GCS sent, as raw bytes."""
    found, pos = [], 0
    while (pos := data.find(b"\x82\x26", pos)) >= 0:   # binary message, 38 bytes long
        payload = websocket_payload(data, pos)
        if is_frame(payload) and payload[3] == 0x02:
            found.append(data[pos:pos + 2 + 38])
        pos += 1
    return found


def commands_secure(data):
    """SecureLink: walks through the TLS records and picks the ones the size of a command."""
    found, pos = [], 0
    while pos + 5 <= len(data):
        end = pos + 5 + int.from_bytes(data[pos + 3:pos + 5], "big")
        if data[pos] == 0x17 and end - pos - 5 == TLS_COMMAND_LENGTH:
            found.append(data[pos:end])
        pos = end
    return found


async def collect(stream, lines):
    while line := await stream.readline():
        lines.append(line.decode(errors="replace"))


async def attack(link, reconnect_first=False):
    find_commands = commands_plain if link == "plain" else commands_secure
    mitm = Mitm()
    await mitm.start()
    gcs = await start_gcs(link, "--mission", MISSION)
    lines = []
    reader = asyncio.create_task(collect(gcs.stdout, lines))
    await asyncio.sleep(1)
    drone = await start_drone(link)
    drone_output = asyncio.create_task(drone.stdout.read())  # keep its output pipe empty

    # Record until all four commands have gone past, then let the drone fly back to x=0.
    for _ in range(200):
        commands = find_commands(bytes(mitm.down))
        if len(commands) >= 4:
            break
        await asyncio.sleep(0.1)
    await asyncio.sleep(5)

    if reconnect_first:              # cut the line: the drone makes a new connection
        mitm.to_drone.close()
        await asyncio.sleep(3)

    before, seen = mitm.connections, len(lines)
    replayed = len(commands) >= 4
    if replayed:
        mitm.to_drone.write(commands[GOTO_X3])      # the attack
    await asyncio.sleep(6)
    after = mitm.connections

    positions = [float(x) for line in lines[seen:] for x in re.findall(r"drone 1 .*x=\s*(-?[\d.]+)", line)]
    farthest = max(positions, default=0.0)
    drone.terminate()
    await drone_output
    reader.cancel()
    await asyncio.gather(reader, return_exceptions=True)
    await stop(gcs)
    mitm.stop()

    name = f"{link}, {'new connection' if reconnect_first else 'same connection'}"
    print(f"{name:24}  replayed: {replayed}  farthest x afterwards: {farthest:.2f}  "
          f"connections before: {before}, after: {after}")
    if not (replayed and positions):
        return False
    if link == "plain":
        return farthest > 1.5                       # the drone obeyed the old command
    return farthest < 0.5 and after == before + 1   # it did not move, and it hung up


async def main():
    ok = await attack("plain")
    ok &= await attack("secure")
    ok &= await attack("secure", reconnect_first=True)
    print("PASS: replay moves the drone on PlainLink, and SecureLink refuses it" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
