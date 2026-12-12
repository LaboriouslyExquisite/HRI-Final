#!/usr/bin/env bash
# Dr. H3-A1TH game server + dashboard on a Mac/Linux laptop.
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements-laptop.txt
fi
echo "Dashboard on this laptop: http://localhost:8090"
exec .venv/bin/python -m game.server
