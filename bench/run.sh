#!/usr/bin/env bash
# Compares this driver with ConnectorX: bench/run.sh [ROWS] [RUNS]. Needs what tests/live/run.sh needs.
set -euo pipefail
repo=$(cd "$(dirname "$0")/.." && pwd)
case $(uname) in Darwin) ext=dylib ;; *) ext=so ;; esac
export ADBC_DRIVER=$repo/build/libadbc_driver_mysql.$ext
mkdir -p "$repo/build"
(cd "$repo" && blood pkg fetch && blood build adbc.cabi --emit cdylib -o "$ADBC_DRIVER")
cd "$repo/tests/live"
./certs.sh
trap 'docker compose down -v >/dev/null 2>&1' EXIT
docker compose up -d --wait
uv venv -q --allow-existing --python 3.12 .cache/venv
uv pip install -q -p .cache/venv -r requirements.txt connectorx==0.4.6
.cache/venv/bin/python "$repo/bench/bench.py" "$@"