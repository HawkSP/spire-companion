#!/usr/bin/env bash
# Spire Companion for Linux / macOS / Steam Deck: sets up a Python environment on first run, then opens the app.
#   ./start.sh          your own saves
#   ./start.sh --demo   the bundled sample run and history
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "First run: setting up the Python environment..."
  python3 -m venv .venv
  .venv/bin/python -m pip install -q -r requirements.txt
fi
exec .venv/bin/python webapp.py --browser "$@"
