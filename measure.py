"""Measures what the security costs, and writes metrics.csv.
start clock → CMD → drone → ACK → stop clock      2000 times, 50 per second

Runs the real drone_sim against this small GCS, once with PlainLink and once with SecureLink.

  CMD_ACK  round trip: from sending a command until its ACK is back, 50 commands a second
  TELEM    telemetry, 50 a second: how much later a message arrives than the fastest one
  cpu_pct  CPU time used by drone_sim, as a share of one core

Usage: python measure.py [commands per link, default 2000 = 40 s]
"""
import asyncio
import binascii
import csv
import random
import resource
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "gcs_sim"))
from link import LinkConfig, make_link  # noqa: E402  pylint: disable=import-error,wrong-import-position

PORT = 28443
PERIOD = 0.020                       # 50 Hz
TELEM, CMD, ACK, HB = 1, 2, 3, 4
LAND = 4                             # on the ground it is refused, but still answered


def build_frame(kind, seq, payload):
    """Builds a frame as in SPEC.md. crc_hqx with 0xFFFF is CRC-16/CCITT-FALSE."""
    uptime = int(time.monotonic() * 1000) & 0xFFFFFFFF
    body = struct.pack("<BBHIIH", 1, kind, 1, seq, uptime, len(payload)) + payload
    return b"BW" + body + struct.pack("<H", binascii.crc_hqx(body, 0xFFFF))


def percentile(values, percent):
    values = sorted(values)
    return values[min(len(values) - 1, int(len(values) * percent / 100))]


async def measure(name, count):
    link = make_link(name, LinkConfig("127.0.0.1", PORT, str(ROOT / "keys/gcs")))
    await link.start()

    cpu_before = resource.getrusage(resource.RUSAGE_CHILDREN)
    started = time.monotonic()
    drone = subprocess.Popen(
        [ROOT / "drone_sim/build/drone_sim", "--id", "1", "--gcs", f"127.0.0.1:{PORT}",
         "--link", name, "--keys", ROOT / "keys/drone1"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    sent, round_trips, telemetry = {}, [], []

    async def receive():
        while True:
            _, frame = await link.receive()
            now = time.monotonic()
            if frame[3] == ACK:
                (cmd_id,) = struct.unpack_from("<I", frame, 16)
                if cmd_id in sent:
                    round_trips.append((now - sent.pop(cmd_id)) * 1000)
            elif frame[3] == TELEM:
                (uptime,) = struct.unpack_from("<I", frame, 10)
                telemetry.append(now * 1000 - uptime)   # delay + unknown difference between the clocks

    receiver = asyncio.create_task(receive())
    try:
        for _ in range(100):                            # wait for the drone, at most 10 s
            if telemetry:
                break
            await asyncio.sleep(0.1)
        else:
            sys.exit(f"{name}: the drone never connected")
        await asyncio.sleep(1)
        telemetry.clear()                               # leave out the start-up

        begin = time.monotonic()
        for i in range(count):
            # Both sides run at 50 Hz. A random moment in each 20 ms slot stops us from
            # always hitting the same point of the drone's loop.
            at = begin + (i + random.random()) * PERIOD
            await asyncio.sleep(max(0, at - time.monotonic()))
            if i % 50 == 0:
                await link.send(1, build_frame(HB, 2 * i, bytes(4)))
            sent[i + 1] = time.monotonic()
            await link.send(1, build_frame(CMD, 2 * i + 1, struct.pack("<IB3xfff", i + 1, LAND, 0, 0, 0)))
        await asyncio.sleep(0.5)
    finally:
        receiver.cancel()
        drone.terminate()
        drone.wait()
        wall = time.monotonic() - started
        await link.stop()

    cpu_after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = (cpu_after.ru_utime + cpu_after.ru_stime) - (cpu_before.ru_utime + cpu_before.ru_stime)
    fastest = min(telemetry)
    if not round_trips:
        sys.exit(f"{name}: no command got an ACK, so there is nothing to measure")
    if sent:
        print(f"{name}: {len(sent)} of {count} commands got no ACK")
    return [(f"{name}_CMD_ACK", round_trips, cpu / wall * 100),
            (f"{name}_TELEM", [t - fastest for t in telemetry], cpu / wall * 100)]


async def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 2000
    rows = await measure("plain", count) + await measure("secure", count)
    with open(ROOT / "metrics.csv", "w", newline="") as file:
        out = csv.writer(file)
        out.writerow(["msg", "n", "p50_ms", "p99_ms", "cpu_pct"])
        for msg, values, cpu in rows:
            out.writerow([msg, len(values), f"{percentile(values, 50):.2f}",
                          f"{percentile(values, 99):.2f}", f"{cpu:.2f}"])
    print((ROOT / "metrics.csv").read_text())


if __name__ == "__main__":
    asyncio.run(main())
