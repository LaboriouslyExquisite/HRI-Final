#!/usr/bin/env bash
# Start the Dr. H3-A1TH game on the Reachy Mini: game server (dashboard) + robot client.
#
#   ./run_robot.sh              # server + robot client (normal use)
#   ./run_robot.sh server       # only the game server / dashboard
#   ./run_robot.sh robot        # only the robot client (server already running)
#   ./run_robot.sh test         # headless whole-game test (server must be running)
#   ./run_robot.sh stop         # stop everything started by this script
#
# Dashboard: http://<robot-ip>:8090   (port is set in config.json)
set -u
cd "$(dirname "$0")"
MODE="${1:-all}"
mkdir -p logs

find_python() {
  # A Python that already has the Reachy Mini SDK (which brings fastapi/uvicorn/websockets/numpy).
  for p in "${DRH3_PYTHON:-}" /venvs/*/bin/python ~/.venv/bin/python ~/venv/bin/python ~/*/.venv/bin/python \
           ~/HRILab2-main/.venv/bin/python "$(command -v python3)"; do
    [ -n "$p" ] && [ -x "$p" ] || continue
    if "$p" -c "import reachy_mini, fastapi, uvicorn, websockets, numpy" 2>/dev/null; then echo "$p"; return 0; fi
  done
  return 1
}

stop_all() {
  pkill -f "game.server" 2>/dev/null
  pkill -TERM -f "robot/reachy_client.py" 2>/dev/null; sleep 1; pkill -KILL -f "robot/reachy_client.py" 2>/dev/null
  sleep 0.5
}

if [ "$MODE" = "stop" ]; then stop_all; echo "stopped"; exit 0; fi

PY="$(find_python)" || {
  echo "Could not find a Python with reachy_mini + fastapi + uvicorn + websockets."
  echo "Set it explicitly, e.g.:  DRH3_PYTHON=/venvs/apps_venv/bin/python ./run_robot.sh"
  echo "Pythons that exist here:"; ls -1 /venvs/*/bin/python 2>/dev/null
  exit 1
}
echo "Using $PY"
IP="$(hostname -I 2>/dev/null | awk '{print $1}')"

if [ "$MODE" = "test" ]; then exec "$PY" tools/test_game.py "${@:2}"; fi

if [ "$MODE" = "all" ] || [ "$MODE" = "server" ]; then
  stop_all
  "$PY" -m game.server > logs/server.out 2>&1 &
  SERVER_PID=$!
  for i in $(seq 1 30); do
    curl -s -o /dev/null "http://localhost:8090/api/state" && break; sleep 0.3
  done
  echo
  echo "  Dashboard:  http://${IP:-<robot-ip>}:8090"
  echo
fi

if [ "$MODE" = "server" ]; then wait "$SERVER_PID"; exit; fi

# robot client in the foreground so Ctrl+C stops everything
trap 'stop_all; exit 0' INT TERM
"$PY" -u robot/reachy_client.py "${@:2}"
stop_all
