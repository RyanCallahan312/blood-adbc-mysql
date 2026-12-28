#!/usr/bin/env bash
# Builds the driver, starts one MySQL server in Docker and runs everything that needs one.
#   tests/live/run.sh [8.4.10|8.0.32]
# Needs blood, clang, docker, openssl, curl, git and uv.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
export MYSQL_VERSION=${1:-${MYSQL_VERSION:-8.4.10}}
export MYSQL_PORT=${MYSQL_PORT:-33060} MYSQL_RELAY_PORT=${MYSQL_RELAY_PORT:-33070}
case $(uname) in Darwin) ext=dylib ;; *) ext=so ;; esac
export ADBC_DRIVER=$repo/build/libadbc_driver_mysql.$ext

validation=e679886ef6a1d3d9ed7f57922b6d44e96c0aff37 # github.com/adbc-drivers/validation
queries=20c7d565ab7846c4fbcc62a26cac81ddbd18e58b    # github.com/adbc-drivers/mysql, for its test queries

step() { printf '\n== %s\n' "$*"; }
pinned() { # URL COMMIT DIRECTORY
    [ "$(git -C "$3" rev-parse HEAD 2>/dev/null)" = "$2" ] && return
    rm -rf "$3" && git init -q "$3"
    git -C "$3" fetch -q --depth 1 "$1" "$2"
    git -C "$3" checkout -q FETCH_HEAD
}

step "build the driver"
mkdir -p "$repo/build"
(cd "$repo" && blood pkg fetch && blood build adbc.cabi --emit cdylib -o "$ADBC_DRIVER")

step "MySQL $MYSQL_VERSION"
"$here/certs.sh"
cd "$here"
trap 'docker compose down -v >/dev/null 2>&1' EXIT
docker compose down -v >/dev/null 2>&1 || true
docker compose up -d --wait

step "Python environments"
uv venv -q --allow-existing --python 3.12 .cache/venv
uv pip install -q -p .cache/venv -r requirements.txt
pinned https://github.com/adbc-drivers/validation "$validation" .cache/validation
pinned https://github.com/adbc-drivers/mysql "$queries" .cache/queries
uv venv -q --allow-existing --python 3.13 .cache/conformance
uv pip install -q -p .cache/conformance ./.cache/validation numpy==2.5.5
py=$here/.cache/venv/bin/python

step "sessions and values"
"$py" -m pytest -q test_values.py test_session.py test_objects.py

step "the roots built in for RDS"
./rds.sh "$here/.cache/rds.$ext"
RDS_DRIVER=$here/.cache/rds.$ext "$py" -m pytest -q test_rds.py

step "a driver that fails on purpose"
./trap.sh "$here/.cache/trap.$ext"
ADBC_DRIVER=$here/.cache/trap.$ext "$py" -m pytest -q test_trap.py

step "the C ABI, called from C"
uri="mysql://root:synthetic-root@localhost:$MYSQL_PORT/fixture?tls_ca_file=$here/certs/ca.pem"
for t in capi_test race_test unload_test; do cc -D_GNU_SOURCE -O1 -o ".cache/$t" "c/$t.c" -ldl -lpthread; done
.cache/capi_test "$ADBC_DRIVER" "$uri"
.cache/race_test "$ADBC_DRIVER" "$uri" 2000
.cache/unload_test "$ADBC_DRIVER"

step "cancels at random moments"
"$py" cancel_stress.py 400

step "ADBC conformance"
export MYSQL_DSN="mysql://root:synthetic-root@localhost:$MYSQL_PORT/db?tls_ca_file=$here/certs/ca.pem"
export VALIDATION_QUERIES=$here/.cache/queries/go/validation/queries/mysql
for decimals in float64 decimal128; do
    echo "decimals as $decimals"
    rm -f .cache/conformance.xml
    (cd conformance && DECIMALS=$decimals ../.cache/conformance/bin/python -m pytest tests -q --tb=line -p no:cacheprovider --junitxml=../.cache/conformance.xml >../.cache/conformance.txt 2>&1) || { rc=$?; if [ "$rc" != 1 ]; then tail -40 .cache/conformance.txt; exit "$rc"; fi; }
    "$py" conformance/check.py .cache/conformance.xml || { tail -40 .cache/conformance.txt; exit 1; }
done

step "checks complete on MySQL $MYSQL_VERSION (two known conformance failures)"