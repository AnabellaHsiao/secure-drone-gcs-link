#!/usr/bin/env python3
"""gcs_sim: a simulated ground control station (GCS).

    python3 gcs_sim/gcs_sim.py --listen 0.0.0.0:8443 [--keys keys/gcs] [--link plain|secure]
                               [--mission mission_01.json] [--netem 127.0.0.1:9444]

The link is plain by default, and secure when --keys is given without --link.

Mission and display code live in this file. The network lives in link/. Only link/ is yours to change.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import frame as fr  # noqa: E402
from frame import Command, Mode, Type  # noqa: E402
from link import LinkConfig, LinkState, make_link  # noqa: E402

HB_PERIOD = 1.0
HB_TIMEOUT = 3.0
ACK_TIMEOUT = 1.0
STATUS_PERIOD = 2.0

T0 = time.monotonic()


def now() -> float:
    return time.monotonic() - T0


def log(msg: str) -> None:
    print(f"[gcs     {now():8.3f}] {msg}", flush=True)


@dataclass
class Drone:
    drone_id: int
    telem: fr.Telem | None = None
    last_hb: float = 0.0
    last_rx: float = 0.0
    up: bool = False


@dataclass
class Pending:
    cmd_id: int
    command: Command
    sent_at: float
    future: asyncio.Future = field(repr=False)


class Gcs:
    def __init__(self, link, netem: tuple[str, int] | None) -> None:
        self.link = link
        self.netem = netem
        self.drones: dict[int, Drone] = {}
        self.seq = 0
        self.next_cmd_id = 1
        self.pending: dict[int, Pending] = {}
        self.abandoned: dict[int, Pending] = {}
        self.stats = {"sent": 0, "accepted": 0, "rejected": 0, "abandoned": 0, "late": 0}

    # ---- sending ----

    async def send(self, drone_id: int, ftype: Type, payload: bytes) -> bool:
        buf = fr.encode(ftype, drone_id, self.seq, int(now() * 1000), payload)
        self.seq += 1
        return await self.link.send(drone_id, buf)

    async def command(self, drone_id: int, command: Command, p1=0.0, p2=0.0, p3=0.0) -> int | None:
        """Sends a command and waits up to ACK_TIMEOUT for the ACK. Returns the result, or None if abandoned."""
        cmd_id = self.next_cmd_id
        self.next_cmd_id += 1
        fut = asyncio.get_running_loop().create_future()
        p = Pending(cmd_id, command, now(), fut)
        self.pending[cmd_id] = p
        self.stats["sent"] += 1
        ok = await self.send(drone_id, Type.CMD, fr.make_cmd(cmd_id, command, p1, p2, p3))
        log(f"CMD {cmd_id} {command.name} ({p1:.1f}, {p2:.1f}, {p3:.1f}) -> drone {drone_id}" + ("" if ok else " (link down)"))
        try:
            result = await asyncio.wait_for(asyncio.shield(fut), ACK_TIMEOUT)
        except asyncio.TimeoutError:
            self.pending.pop(cmd_id, None)
            self.abandoned[cmd_id] = p
            self.stats["abandoned"] += 1
            log(f"CMD {cmd_id} {command.name}: no ACK within {ACK_TIMEOUT:.0f} s, abandoned")
            return None
        self.stats["accepted" if result == fr.AckResult.ACCEPTED else "rejected"] += 1
        return result

    # ---- receiving ----

    async def rx_loop(self) -> None:
        while True:
            drone_id, buf = await self.link.receive()
            f = fr.decode(buf)
            if f is None or f.drone_id != drone_id:
                continue
            d = self.drones.setdefault(drone_id, Drone(drone_id))
            d.last_rx = now()
            if not d.up:
                d.up = True
                d.last_hb = now()
                log(f"drone {drone_id} link up ({self.link.state(drone_id).name})")
            if f.type == Type.TELEM:
                d.telem = fr.parse_telem(f.payload)
                late = self.abandoned.pop(d.telem.last_cmd_id, None)
                if late is not None:  # the ACK was lost, but telemetry shows the drone ran it
                    self.report_late(drone_id, late, "seen in telemetry")
            elif f.type == Type.HB:
                d.last_hb = now()
            elif f.type == Type.ACK:
                self.on_ack(drone_id, *fr.parse_ack(f.payload))

    def on_ack(self, drone_id: int, cmd_id: int, result: int, mode: int) -> None:
        p = self.pending.pop(cmd_id, None)
        if p is not None:
            log(f"ACK {cmd_id} {p.command.name}: {fr.result_name(result)}, mode {fr.mode_name(mode)}")
            if not p.future.done():
                p.future.set_result(result)
            return
        p = self.abandoned.pop(cmd_id, None)
        if p is not None:
            if result == fr.AckResult.ACCEPTED:
                self.report_late(drone_id, p, "ACK arrived late")
            else:
                log(f"ACK {cmd_id} {p.command.name} arrived after it was abandoned: {fr.result_name(result)}")
            return
        log(f"ACK {cmd_id} from drone {drone_id} for a command this GCS never sent ({fr.result_name(result)})")

    def report_late(self, drone_id: int, p: Pending, how: str) -> None:
        self.stats["late"] += 1
        log(
            f"LATE: drone {drone_id} ran CMD {p.cmd_id} {p.command.name} after the GCS had abandoned it "
            f"({how}, {now() - p.sent_at:.1f} s after it was sent)"
        )

    # ---- housekeeping ----

    async def hb_loop(self) -> None:
        while True:
            for d in list(self.drones.values()):
                if d.up:
                    await self.send(d.drone_id, Type.HB, fr.make_hb(0, int(self.link.state(d.drone_id))))
            await asyncio.sleep(HB_PERIOD)

    async def watchdog_loop(self) -> None:
        while True:
            for d in self.drones.values():
                if d.up and now() - d.last_hb > HB_TIMEOUT:
                    d.up = False
                    log(f"drone {d.drone_id} link lost: no heartbeat for {HB_TIMEOUT:.0f} s")
                    self.link.drop(d.drone_id)
            await asyncio.sleep(0.2)

    async def status_loop(self) -> None:
        while True:
            await asyncio.sleep(STATUS_PERIOD)
            for d in sorted(self.drones.values(), key=lambda d: d.drone_id):
                t = d.telem
                if t is None:
                    continue
                age = now() - d.last_rx
                stale = f"  (no data for {age:.1f} s)" if age > 0.5 else ""
                log(
                    f"drone {d.drone_id}  {self.link.state(d.drone_id).name:<12} {fr.mode_name(t.mode):<8} "
                    f"x={t.x:5.2f} y={t.y:5.2f} z={t.z:4.2f} yaw={t.yaw:5.1f} batt={t.battery}%{stale}"
                )

    # ---- link proxy control ----

    async def netem_cmd(self, line: str) -> None:
        if self.netem is None:
            log(f"netem: no --netem given, skipping '{line}'")
            return
        try:
            r, w = await asyncio.wait_for(asyncio.open_connection(*self.netem), 1.0)
            w.write((line + "\n").encode())
            await w.drain()
            reply = (await asyncio.wait_for(r.readline(), 1.0)).decode().strip()
            w.close()
            log(f"netem: {line} -> {reply}")
        except (OSError, asyncio.TimeoutError):
            log(f"netem: control port {self.netem[0]}:{self.netem[1]} not reachable, skipping '{line}'")


class MissionError(Exception):
    pass


async def run_mission(gcs: Gcs, path: Path, drone_override: int | None) -> bool:
    spec = json.loads(path.read_text())
    drone_id = drone_override or int(spec.get("drone", 1))
    steps = spec["steps"]
    log(f"mission '{spec.get('name', path.stem)}': {len(steps)} steps, drone {drone_id}")

    async def wait_until(pred, timeout: float, what: str) -> None:
        end = now() + timeout
        while not pred():
            if now() > end:
                raise MissionError(f"timed out after {timeout:.0f} s waiting for {what}")
            await asyncio.sleep(0.05)

    def drone() -> Drone | None:
        return gcs.drones.get(drone_id)

    def link_up() -> bool:
        d = drone()
        return d is not None and d.up and d.telem is not None and now() - d.last_rx < 0.5

    try:
        for i, s in enumerate(steps, 1):
            kind = s["do"]
            note = f"  ({s['note']})" if "note" in s else ""
            log(f"step {i}/{len(steps)}: {kind} {json.dumps({k: v for k, v in s.items() if k not in ('do', 'note')})}{note}")
            if kind == "wait_link":
                await wait_until(link_up, float(s.get("timeout", 30)), f"drone {drone_id} link")
            elif kind == "command":
                cmd = Command[s["command"]]
                p = (float(s.get("x", 0)), float(s.get("y", 0)), float(s.get("z", s.get("alt", 0))))
                result = await gcs.command(drone_id, cmd, *p)
                if result is not None and result != fr.AckResult.ACCEPTED and s.get("must_accept", True):
                    raise MissionError(f"{cmd.name} was {fr.result_name(result)}")
                if result is None and s.get("must_ack", True):
                    raise MissionError(f"{cmd.name} was never acknowledged")
            elif kind == "wait_mode":
                want = Mode[s["mode"]]
                await wait_until(lambda: link_up() and drone().telem.mode == want, float(s.get("timeout", 30)), f"mode {want.name}")
            elif kind == "wait_position":
                x, y, z, tol = float(s["x"]), float(s["y"]), float(s["z"]), float(s.get("tolerance", 0.2))

                def there() -> bool:
                    t = drone().telem if drone() else None
                    return link_up() and t is not None and abs(t.x - x) < tol and abs(t.y - y) < tol and abs(t.z - z) < tol

                await wait_until(there, float(s.get("timeout", 30)), f"position ({x}, {y}, {z})")
            elif kind == "hold":
                await asyncio.sleep(float(s["seconds"]))
            elif kind == "link":
                await gcs.netem_cmd(f"{s['action']} {s.get('seconds', '')}".strip())
            else:
                raise MissionError(f"unknown step '{kind}'")
    except MissionError as e:
        log(f"MISSION FAILED at step {i}: {e}")
        return False

    st = gcs.stats
    log(
        f"MISSION COMPLETE: {st['sent']} commands, {st['accepted']} accepted, {st['rejected']} rejected, "
        f"{st['abandoned']} abandoned, {st['late']} ran late after being abandoned"
    )
    return True


def parse_hostport(v: str, default_host: str) -> tuple[str, int]:
    host, _, port = v.rpartition(":")
    return (host or default_host), int(port)


async def main() -> int:
    ap = argparse.ArgumentParser(description="Simulated ground control station")
    ap.add_argument("--listen", default="0.0.0.0:8443", help="address to listen on (default 0.0.0.0:8443)")
    ap.add_argument("--keys", default=None, help="folder with the GCS keys (passed to the link)")
    ap.add_argument("--link", default=None, help="which Link to use (default secure with --keys, plain without)")
    ap.add_argument("--mission", type=Path, default=None, help="mission file to fly, then exit")
    ap.add_argument("--drone", type=int, default=None, help="drone that flies the mission (default: from the file)")
    ap.add_argument("--netem", default="127.0.0.1:9444", help="link proxy control address, or 'none'")
    args = ap.parse_args()
    if args.link is None:
        args.link = "secure" if args.keys else "plain"

    # The websockets library prints a full traceback for every half-open or garbage connection.
    # Keep the console readable; set this to logging.INFO to debug handshakes.
    logging.getLogger("websockets").setLevel(logging.CRITICAL)

    host, port = parse_hostport(args.listen, "0.0.0.0")
    link = make_link(args.link, LinkConfig(host, port, args.keys))
    if link is None:
        print(f"unknown link '{args.link}'", file=sys.stderr)
        return 2
    netem = None if args.netem == "none" else parse_hostport(args.netem, "127.0.0.1")

    gcs = Gcs(link, netem)
    await link.start()
    log(f"listening on {host}:{port}, link={args.link}")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    tasks = [asyncio.create_task(c) for c in (gcs.rx_loop(), gcs.hb_loop(), gcs.watchdog_loop(), gcs.status_loop())]
    rc = 0
    if args.mission:
        mission = asyncio.create_task(run_mission(gcs, args.mission, args.drone))
        waiter = asyncio.create_task(stop.wait())
        done, _ = await asyncio.wait({mission, waiter}, return_when=asyncio.FIRST_COMPLETED)
        if mission in done:
            rc = 0 if mission.result() else 1
            await asyncio.sleep(1.5)  # let late ACKs arrive before exiting
        else:
            mission.cancel()
            rc = 130
        waiter.cancel()
    else:
        await stop.wait()

    for t in tasks:
        t.cancel()
    await link.stop()
    log("stopped")
    return rc


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
