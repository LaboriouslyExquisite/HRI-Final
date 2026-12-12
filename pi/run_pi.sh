#!/usr/bin/env bash
# Start the Dr. H3-A1TH sensor node on the Raspberry Pi.
#   ./pi/run_pi.sh LAPTOP_IP          e.g. ./pi/run_pi.sh 100.101.12.34
#   ./pi/run_pi.sh monitor            live sensor readings (no server)
#   ./pi/run_pi.sh calibrate wound    set the "covered at ~1 inch" threshold
#   ./pi/run_pi.sh calibrate epipen   set "straight up and down" for the pen
set -e
cd "$(dirname "$0")/.."
if [ ! -x .venv/bin/python ]; then
  python3 -m venv --system-site-packages .venv
  .venv/bin/pip install -q -r pi/requirements.txt
fi
PY=".venv/bin/python -u"   # -u: unbuffered, so logs show up immediately
case "${1:-}" in
  "") echo "usage: $0 LAPTOP_IP | monitor | scan | calibrate wound|epipen"; exit 1 ;;
  monitor) exec $PY pi/sensor_node.py --monitor ;;
  scan) exec $PY pi/sensor_node.py --scan ;;
  calibrate) exec $PY pi/sensor_node.py --calibrate "$2" ;;
  *) exec $PY pi/sensor_node.py --server "ws://$1:8090/ws/sensors?source=pi" "${@:2}" ;;
esac
