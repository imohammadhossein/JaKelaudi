#!/bin/sh
# Starts the app on this machine only. Change the port with PORT=...
cd "$(dirname "$0")" || exit 1
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt; } || exit 1
exec .venv/bin/uvicorn server.app:app --host 127.0.0.1 --port "${PORT:-8455}" --no-access-log
