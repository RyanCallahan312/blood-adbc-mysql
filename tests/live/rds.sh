#!/usr/bin/env bash
# rds.sh DRIVER: builds a driver whose built-in RDS roots are the test server's, since nobody but Amazon
# can make a certificate that the real ones accept.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
copy=$repo/tests/live/.cache/rds
rm -rf "$copy" && mkdir -p "$copy"
cp -R "$repo/pkg" "$repo/tools" "$repo/workspace.blood" "$repo/package.lock" "$copy"
"$copy/tools/rds_roots.sh" "$repo/tests/live/certs/ca.pem"
(cd "$copy" && blood pkg fetch && blood build adbc.cabi --emit cdylib -o "$1")
