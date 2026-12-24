"""Attack 4, rogue GCS: a fake ground station waits for the drone to connect.

PlainLink: the drone accepts anyone. SecureLink: it must say REJECTED, even if the
attacker copies our setup exactly, or has stolen the keys of another drone.
"""
import asyncio
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from mitm import GCS_PORT, ROOT, start_drone, start_gcs, stop


def make_fake_fleet(folder):
    """The attacker runs our own provision.sh: same names, same address, but a different CA."""
    shutil.copy(ROOT / "provision.sh", folder)
    subprocess.run(["bash", "provision.sh"], cwd=folder, check=True, capture_output=True)
    return Path(folder) / "keys" / "gcs"


async def try_gcs(name, link, keys, should_accept):
    """Points the real drone straight at a GCS that uses these keys."""
    gcs = await start_gcs(link, keys=keys)
    await asyncio.sleep(1)
    drone = await start_drone(link, port=GCS_PORT)
    await asyncio.sleep(3)
    drone_output = await stop(drone)
    linked = "link up" in await stop(gcs)
    rejected = "REJECTED" in drone_output
    print(f"{link:6}  {name:34}  link up: {str(linked):5}  drone says REJECTED: {rejected}")
    return (linked and not rejected) if should_accept else (rejected and not linked)


async def main():
    with tempfile.TemporaryDirectory() as folder:
        fake = make_fake_fleet(folder)
        ok = await try_gcs("rogue GCS", "plain", fake, should_accept=True)
        ok &= await try_gcs("real GCS, to check the test", "secure", "keys/gcs", should_accept=True)
        ok &= await try_gcs("rogue GCS with its own CA", "secure", fake, should_accept=False)
        ok &= await try_gcs("rogue GCS with stolen drone2 keys", "secure", "keys/drone2", should_accept=False)
    print("PASS: a rogue GCS fools PlainLink, and SecureLink rejects it" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
