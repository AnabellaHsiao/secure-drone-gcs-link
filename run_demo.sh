#!/usr/bin/env bash
# Builds drone_sim (only what changed), then flies mission_01 with two drones through the link proxy.
#
#   ./run_demo.sh [plain|secure]
#
# Logs go to logs/. The exit code is 0 if the mission completes.
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"
LINK="${1:-plain}"
PY="${PYTHON:-python3}"
mkdir -p logs

# Always build: it is incremental, so it costs nothing when nothing changed,
# and it means a run never uses a drone_sim older than your link/ code.
if [[ ! -f drone_sim/build/CMakeCache.txt ]]; then
  cmake -S drone_sim -B drone_sim/build -DCMAKE_BUILD_TYPE=Release >logs/build.log 2>&1 \
    || { echo "drone_sim configure failed, see logs/build.log"; exit 1; }
fi
cmake --build drone_sim/build -j >>logs/build.log 2>&1 \
  || { echo "drone_sim build failed, see logs/build.log"; exit 1; }

pids=()
cleanup() { for p in "${pids[@]}"; do kill "$p" 2>/dev/null; done; wait 2>/dev/null; }
trap cleanup EXIT
trap 'exit 130' INT TERM  # exit runs cleanup, which stops every process this script started

./netem.sh proxy >logs/netem.log 2>&1 & pids+=($!)
sleep 0.5
# Redirect into tee rather than piping, so $! is the GCS itself and cleanup can stop it.
"$PY" gcs_sim/gcs_sim.py --listen 127.0.0.1:8443 --link "$LINK" --keys keys/gcs \
  --mission mission_01.json > >(tee logs/gcs.log) 2>&1 &
gcs_pid=$!
pids+=($gcs_pid)
sleep 1
drone_sim/build/drone_sim --id 1 --gcs 127.0.0.1:9443 --link "$LINK" --keys keys/drone1 >logs/drone1.log 2>&1 & pids+=($!)
drone_sim/build/drone_sim --id 2 --gcs 127.0.0.1:9443 --link "$LINK" --keys keys/drone2 >logs/drone2.log 2>&1 & pids+=($!)

wait "$gcs_pid"  # gcs_sim exits 0 only if the mission completed
rc=$?
echo
echo "drone 1 log: logs/drone1.log   drone 2 log: logs/drone2.log   proxy log: logs/netem.log"
exit $rc
