#!/usr/bin/env bash
# Compares this driver with ConnectorX: bench/run.sh [ROWS] [RUNS]. Needs what tests/live/run.sh needs.
# Or: bench/run.sh adbc|allocations [--rows N] [--runs N] [--output results.jsonl] (also needs Go and Git).
set -euo pipefail
caller=$PWD
repo=$(cd "$(dirname "$0")/.." && pwd)
case $(uname) in Darwin) ext=dylib ;; *) ext=so ;; esac
export ADBC_DRIVER=$repo/build/libadbc_driver_mysql.$ext
mkdir -p "$repo/build"
if [[ ${1:-} != allocations ]]; then
    (cd "$repo" && blood pkg fetch && blood build adbc.cabi --emit cdylib -o "$ADBC_DRIVER")
fi
cd "$repo/tests/live"
./certs.sh
trap 'cd "$repo/tests/live" && docker compose down -v >/dev/null 2>&1' EXIT
docker compose up -d --wait
uv venv -q --allow-existing --python 3.12 .cache/venv
if [[ ${1:-} == adbc || ${1:-} == allocations ]]; then
    mode=$1
    shift
    # ADBC Driver Foundry MySQL go/v0.9.0, built with its pinned module dependencies.
    commit=daa1ac20d1708b24d892051a032671e3d379fb39
    src=$repo/tests/live/.cache/mysql-go-$commit
    if [[ ! -d "$src" ]]; then
        git clone --quiet --depth 1 --branch go/v0.9.0 https://github.com/adbc-drivers/mysql.git "$src"
    fi
    [[ $(git -C "$src" rev-parse HEAD) == "$commit" && -z $(git -C "$src" status --porcelain) ]] || {
        echo "Unexpected Go checkout in $src" >&2; exit 1
    }
    if [[ $mode == allocations ]]; then
        # Probe builds use committed sources and never replace either timing library.
        dest=$repo/build/probes
        .cache/venv/bin/python "$repo/bench/probes.py" blood "$repo" "$dest/blood"
        .cache/venv/bin/python "$repo/bench/probes.py" go "$src" "$dest/go"
        export ADBC_DRIVER=$dest/blood/libadbc_driver_mysql.$ext
        go_lib=$dest/go/libadbc_driver_mysql.$ext
        set -- --allocations "$@"
    else
        mkdir -p "$repo/build/go"
        go_lib=$repo/build/go/libadbc_driver_mysql.$ext
        (cd "$src/go" && go version && go build -mod=readonly -tags driverlib -buildmode=c-shared -trimpath -ldflags='-s -w' -o "$go_lib" ./pkg)
    fi
    uv pip install -q -p .cache/venv -r requirements.txt
    # Resolve output and optional baseline paths from the caller's directory.
    cd "$caller"
    "$repo/tests/live/.cache/venv/bin/python" "$repo/bench/adbc.py" --go "$go_lib" "$@"
else
    uv pip install -q -p .cache/venv -r requirements.txt connectorx==0.4.6
    .cache/venv/bin/python "$repo/bench/bench.py" "$@"
fi
