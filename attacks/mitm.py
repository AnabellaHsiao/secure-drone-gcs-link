"""The attacker in the middle: sits between a drone and the GCS and sees every byte.

It has no keys. The attack scripts share it.
"""
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GCS_PORT = 18443     # the real GCS
MITM_PORT = 19443    # the attacker: the drone connects here


class Mitm:
    """Passes bytes along both ways, and keeps a copy of all of them."""

    def __init__(self, change=None, change_down=None):
        self._server = None 
        self.change = change            # alters what the drone sends
        self.change_down = change_down  # alters what the GCS sends
        self.connections = 0            # how many times the drone has connected
        self.up = bytearray()    # drone -> GCS
        self.down = bytearray()  # GCS -> drone
        self.to_drone = None     # the open connection to the drone

    async def start(self):
        self._server = await asyncio.start_server(self._on_drone, "127.0.0.1", MITM_PORT)
    def stop(self):
        self._server.close()

    async def _on_drone(self, drone_r, drone_w):
        try:
            gcs_r, gcs_w = await asyncio.open_connection("127.0.0.1", GCS_PORT)
        except OSError:
            drone_w.close()
            return
        self.connections += 1
        self.to_drone = drone_w  # so an attack can send its own bytes to the drone
        await asyncio.gather(self._pass_on(drone_r, gcs_w, self.up),
                             self._pass_on(gcs_r, drone_w, self.down))

    async def _pass_on(self, reader, writer, copy):
        try:
            while data := await reader.read(4096):
                copy += data          # the attack: keep a copy
                if self.change and copy is self.up:
                    data = self.change(data)
                if self.change_down and copy is self.down:
                    data = self.change_down(data)
                writer.write(data)    # pass it on, so nobody notices
                await writer.drain()
        except OSError:
            pass
        finally:
            writer.close()


async def start_gcs(link, *extra, keys="keys/gcs"):
    """Starts the real gcs_sim. -u = print straight away, so we can read its output."""
    return await asyncio.create_subprocess_exec(
        sys.executable, "-u", "gcs_sim/gcs_sim.py", "--listen", f"127.0.0.1:{GCS_PORT}",
        "--link", link, "--keys", str(keys), "--netem", "none", *extra, cwd=ROOT,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)

async def start_drone(link, port=MITM_PORT):
    """Starts the real drone_sim, but pointed at the attacker."""
    return await asyncio.create_subprocess_exec(
        str(ROOT / "drone_sim/build/drone_sim"), "--id", "1", "--gcs", f"127.0.0.1:{port}",
        "--link", link, "--keys", "keys/drone1", cwd=ROOT,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)


async def stop(process):
    """Stops a program and returns everything it printed."""
    if process.returncode is None:
        process.terminate()
    output, _ = await process.communicate()
    return output.decode(errors="replace")
