#!/usr/bin/env bash
# Creates a virtualenv on first run, installs dependencies, launches Rama.
cd "$(dirname "$0")" || exit 1
if [ ! -d .venv ]; then
  python3 -m venv .venv || exit 1
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements.txt || exit 1
fi
exec .venv/bin/python main.py "$@"
