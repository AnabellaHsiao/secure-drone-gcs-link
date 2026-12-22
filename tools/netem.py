#!/usr/bin/env python3
"""A TCP proxy that sits between the drones and the GCS and breaks the link on cue.

    drone_sim --> 127.0.0.1:9443 (this proxy) --> 127.0.0.1:8443 (gcs_sim)

Control it with one line of text on the control port (default 9444):

    stall SECONDS   freeze traffic both ways, then deliver everything that queued up, late
    cut SECONDS     drop every connection and refuse new ones until the time is up
    delay MS        add a fixed delay to every chunk (0 turns it off)
    status          report the current state

Use it through ../netem.sh rather than directly.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time

T0 = time.monotonic()


def log(msg: str) -> None:
    print(f"[netem   {time.monotonic() - T0:8.3f}] {msg}", flush=True)


class Proxy:
    def __init__(self, upstream: tuple[str, int]) -> None:
        self.upstream = upstream
        self.flowing = asyncio.Event()
        self.flowing.set()
        self.cut_until = 0.0
        self.delay = 0.0
        self.writers: set[asyncio.StreamWriter] = set()
        self.timer: asyncio.TimerHandle | None = None

    # ---- data path ----

    async def handle(self, c_reader: asyncio.StreamReader, c_writer: asyncio.StreamWriter) -> None:
        peer = c_writer.get_extra_info("peername")
        if time.monotonic() < self.cut_until:
            c_writer.transport.abort()
            return
        try:
            u_reader, u_writer = await asyncio.open_connection(*self.upstream)
        except OSError as e:
            log(f"upstream {self.upstream[0]}:{self.upstream[1]} unreachable for {peer}: {e}")
            c_writer.transport.abort()
            return
        self.writers |= {c_writer, u_writer}
        log(f"connection from {peer[0]}:{peer[1]}")
        tasks = [asyncio.create_task(self.pipe(c_reader, u_writer)), asyncio.create_task(self.pipe(u_reader, c_writer))]
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in tasks:
            t.cancel()
        for w in (c_writer, u_writer):
            self.writers.discard(w)
            w.transport.abort()

    async def pipe(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        queue: asyncio.Queue[tuple[float, bytes]] = asyncio.Queue()

        async def pump_in() -> None:
            while True:
                chunk = await reader.read(65536)
                if not chunk:
                    await queue.put((0.0, b""))
                    return
                await queue.put((time.monotonic(), chunk))

        async def pump_out() -> None:
            while True:
                ts, chunk = await queue.get()
                if not chunk:
                    return
                wait = ts + self.delay - time.monotonic()
                if wait > 0:
                    await asyncio.sleep(wait)
                await self.flowing.wait()
                writer.write(chunk)
                await writer.drain()

        tasks = [asyncio.create_task(pump_in()), asyncio.create_task(pump_out())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()

    # ---- control ----

    def _end_stall(self) -> None:
        self.flowing.set()
        log("stall over, releasing queued traffic")

    def _end_cut(self) -> None:
        log("cut over, accepting connections again")

    def command(self, line: str) -> str:
        parts = line.split()
        if not parts:
            return "error: empty command"
        op, args = parts[0], parts[1:]
        try:
            if op == "stall":
                secs = float(args[0])
                self.flowing.clear()
                if self.timer:
                    self.timer.cancel()
                self.timer = asyncio.get_running_loop().call_later(secs, self._end_stall)
                log(f"stall for {secs:g} s: traffic frozen both ways")
                return f"ok stalled for {secs:g} s"
            if op == "cut":
                secs = float(args[0])
                self.cut_until = time.monotonic() + secs
                n = len(self.writers) // 2
                for w in list(self.writers):
                    w.transport.abort()
                asyncio.get_running_loop().call_later(secs, self._end_cut)
                log(f"cut for {secs:g} s: dropped {n} connection(s)")
                return f"ok cut for {secs:g} s, dropped {n} connection(s)"
            if op == "delay":
                self.delay = max(0.0, float(args[0]) / 1000.0)
                log(f"delay set to {self.delay * 1000:g} ms")
                return f"ok delay {self.delay * 1000:g} ms"
            if op == "status":
                cut_left = max(0.0, self.cut_until - time.monotonic())
                return (
                    f"ok flowing={self.flowing.is_set()} cut_left={cut_left:.1f}s delay={self.delay * 1000:g}ms "
                    f"connections={len(self.writers) // 2}"
                )
        except (IndexError, ValueError):
            return f"error: bad arguments for '{op}'"
        return f"error: unknown command '{op}'"

    async def control(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = (await asyncio.wait_for(reader.readline(), 2.0)).decode(errors="replace").strip()
            writer.write((self.command(line) + "\n").encode())
            await writer.drain()
        except (asyncio.TimeoutError, ConnectionError):
            pass
        finally:
            writer.close()


def hostport(v: str, default_host: str) -> tuple[str, int]:
    host, _, port = v.rpartition(":")
    return (host or default_host), int(port)


async def serve(args: argparse.Namespace) -> None:
    proxy = Proxy(hostport(args.upstream, "127.0.0.1"))
    lh, lp = hostport(args.listen, "127.0.0.1")
    ch, cp = hostport(args.control, "127.0.0.1")
    data = await asyncio.start_server(proxy.handle, lh, lp)
    ctl = await asyncio.start_server(proxy.control, ch, cp)
    log(f"proxy {lh}:{lp} -> {args.upstream}, control on {ch}:{cp}")
    async with data, ctl:
        await asyncio.gather(data.serve_forever(), ctl.serve_forever())


async def send_control(addr: str, line: str) -> int:
    try:
        r, w = await asyncio.wait_for(asyncio.open_connection(*hostport(addr, "127.0.0.1")), 2.0)
    except (OSError, asyncio.TimeoutError):
        print(f"proxy control port {addr} not reachable. Is './netem.sh proxy' running?", file=sys.stderr)
        return 1
    w.write((line + "\n").encode())
    await w.drain()
    reply = (await r.readline()).decode().strip()
    w.close()
    print(reply)
    return 0 if reply.startswith("ok") else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("proxy", help="run the proxy")
    p.add_argument("--listen", default="127.0.0.1:9443")
    p.add_argument("--upstream", default="127.0.0.1:8443")
    p.add_argument("--control", default="127.0.0.1:9444")
    c = sub.add_parser("ctl", help="send one control command")
    c.add_argument("--control", default="127.0.0.1:9444")
    c.add_argument("line", nargs="+")
    args = ap.parse_args()
    try:
        if args.cmd == "proxy":
            asyncio.run(serve(args))
            return 0
        return asyncio.run(send_control(args.control, " ".join(args.line)))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
