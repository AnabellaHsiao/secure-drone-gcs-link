#!/usr/bin/env bash
# Runs every attack against the real drone_sim and gcs_sim, then prints a summary.
# The exit code is 0 only if every attack behaves as expected.
set -uo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"

[ -e keys ] || { echo "No keys yet. Run ./provision.sh first."; exit 1; }
[ -x drone_sim/build/drone_sim ] || { echo "Not built yet. Run ./run_demo.sh secure first."; exit 1; }

failed=0
summary=""
for attack in sniff tamper replay rogue_gcs identity; do
  echo "== $attack"
  if "$PY" "attacks/$attack.py"; then
    summary+="PASS  $attack"$'\n'
  else
    summary+="FAIL  $attack"$'\n'
    failed=1
  fi
  echo
done

echo "== summary"
printf "%s" "$summary"
exit $failed
