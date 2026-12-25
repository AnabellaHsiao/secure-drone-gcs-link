# Secure Link take-home: starter kit

This kit is a working drone and ground control station (GCS) that talk over plain `ws://`, with no security at all. Your job is to secure that link. The brief (the slide deck) explains what "secure" means here and what to hand in.
> **This repo contains my solution.** See [My solution](#my-solution-how-to-run-it) for the new files and how to run it. The text below is the original starter kit README.

## What's in the kit

```
drone_sim/            simulated drone, C++17 + CMake
  src/                flight code: leave as is
  link/               the network: yours to change
    link.h            the Link interface
    plain_link.*      the starter PlainLink (plain WebSocket client)
gcs_sim/              simulated GCS, Python
  gcs_sim.py          GCS, mission runner and display: leave as is
  frame.py            frame encoding: leave as is
  link/               the network: yours to change
    base.py           the Link interface
    plain.py          the starter PlainLink (plain WebSocket server)
mission_01.json       the test mission, with two link drops: use as is
netem.sh              link proxy that breaks the link on cue: use as is
tools/netem.py        the proxy itself, used by netem.sh
run_demo.sh           builds everything and flies mission_01 with two drones
SPEC.md               frame layout, payloads, commands and timing rules
```

## Requirements

- Linux (Ubuntu 22.04 or 24.04 recommended). macOS and WSL2 also work.
- CMake 3.16 or newer and a C++17 compiler (GCC 9+ or Clang 10+)
- Python 3.10 or newer

## Set up

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r gcs_sim/requirements.txt

cmake -S drone_sim -B drone_sim/build -DCMAKE_BUILD_TYPE=Release
cmake --build drone_sim/build -j
```

## Fly the demo

```bash
./run_demo.sh
```

This starts the link proxy, the GCS and two drones, then flies `mission_01.json` with drone 1. It takes about 30 seconds. Drone 2 stays connected on the ground the whole time. The last line should look like this:

```
MISSION COMPLETE: 7 commands, 6 accepted, 0 rejected, 1 abandoned, 1 ran late after being abandoned
```

Logs go to `logs/`. Look for the `LATE:` line in `logs/gcs.log`. That is the starter doing something it shouldn't.

## Run the pieces by hand

Each in its own terminal, from the kit folder:

```bash
./netem.sh proxy                                         # 127.0.0.1:9443 -> 127.0.0.1:8443
python3 gcs_sim/gcs_sim.py --listen 127.0.0.1:8443       # add --mission mission_01.json to fly it
drone_sim/build/drone_sim --id 1 --gcs 127.0.0.1:9443
drone_sim/build/drone_sim --id 2 --gcs 127.0.0.1:9443
```

Drones can also connect straight to the GCS on 8443, without the proxy. The mission's link drops then do nothing.

While the proxy runs you can break the link yourself:

```bash
./netem.sh stall 2.5    # freeze traffic, then deliver it all late
./netem.sh cut 5        # drop connections and refuse new ones for 5 s
./netem.sh delay 50     # add 50 ms to everything (0 turns it off)
./netem.sh status
```

## What you change, and what you don't

**Yours to change:**

- `drone_sim/link/` and `gcs_sim/link/`: write `SecureLink` on both sides and register it in `make_link()` (in `link_factory.cpp` and `link/__init__.py`).
- The `drone_link` section of `drone_sim/CMakeLists.txt`, to add your sources and libraries.
- `gcs_sim/requirements.txt`, to add Python packages.
- New files: `provision.sh`, `attacks/`, `metrics.csv`, your documents.

**Leave as is:** `drone_sim/src/`, `gcs_sim/gcs_sim.py`, `gcs_sim/frame.py`, `mission_01.json`, `netem.sh` and `tools/`.

If you find you must change something outside `link/`, do it, and explain why in DESIGN.md.

## Switching links

Both programs take `--link NAME` and `--keys DIR`. `PlainLink` ignores `--keys`. Without `--link`, the link is `plain`, or `secure` when `--keys` is given, so once you have registered `SecureLink` the brief's commands work as written:

```bash
drone_sim/build/drone_sim --id 1 --keys keys/drone1      # SecureLink, straight to the GCS on 8443
python3 gcs_sim/gcs_sim.py --keys keys/gcs                # SecureLink
./run_demo.sh secure                                      # the whole mission, through the proxy
```

`run_demo.sh` always names the link with `--link`, and passes `--keys keys/gcs`, `keys/drone1` and `keys/drone2`, so `provision.sh` should create those folders. It rebuilds `drone_sim` before every run (only what changed), and the build output goes to `logs/build.log`.

## Ports

| Port | What |
|------|------|
| 8443 | GCS |
| 9443 | link proxy, for drones |
| 9444 | link proxy control |

## My solution: how to run it
What I added:

```
drone_sim/link/secure_link.*   SecureLink on the drone (C++)
gcs_sim/link/secure.py         SecureLink on the GCS (Python)
provision.sh                   creates every key, and adds a new GCS
attacks/                       five attacks, run_all.sh runs them all
measure.py                     measures latency and CPU
metrics.csv                    the results, measured on Ubuntu
THREAT_MODEL.md                who I defend against, and what isn't covered
DESIGN.md                      protocol, key setup, lost-drone plan, limits
AI_USAGE.md                    where I used AI
```

SecureLink also needs OpenSSL. On Ubuntu:

```bash
sudo apt update
sudo apt install git cmake g++ python3-venv libssl-dev openssl
```

After the setup above, run these in order:

```bash
./provision.sh              # makes all the keys (none are in git)
./run_demo.sh secure        # builds the drone and flies mission_01
./attacks/run_all.sh        # runs every attack and prints PASS or FAIL
python measure.py           # about 2 minutes, writes metrics.csv
```

With SecureLink, the mission should end with **0 ran late**.

Read next: `THREAT_MODEL.md`, `DESIGN.md` and `AI_USAGE.md`.
