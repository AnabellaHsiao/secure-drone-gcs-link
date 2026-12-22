#!/usr/bin/env bash
# Breaks the drone-to-GCS link on cue, so you can test link loss without touching your network settings.
#
#   ./netem.sh proxy [--listen 127.0.0.1:9443] [--upstream 127.0.0.1:8443] [--control 127.0.0.1:9444]
#       Runs a TCP proxy. Point drones at 9443 instead of the GCS's 8443.
#
#   ./netem.sh stall SECONDS   freeze traffic both ways, then deliver everything that queued up, late
#   ./netem.sh cut SECONDS     drop every connection and refuse new ones until the time is up
#   ./netem.sh delay MS        add a fixed delay to all traffic (0 turns it off)
#   ./netem.sh status          show the current state
#
# gcs_sim sends these commands itself when mission_01.json reaches a "link" step.
# Use this file as is.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${PYTHON:-python3}"

case "${1:-}" in
  proxy)
    shift
    exec "$PY" "$HERE/tools/netem.py" proxy "$@"
    ;;
  stall|cut|delay|status)
    exec "$PY" "$HERE/tools/netem.py" ctl --control "${NETEM_CONTROL:-127.0.0.1:9444}" "$@"
    ;;
  *)
    sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac
