#!/usr/bin/env bash
# trap.sh DRIVER: builds a driver that traps for the queries test_trap.py sends.
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
copy=$repo/tests/live/.cache/trap
rm -rf "$copy" && mkdir -p "$copy"
cp -R "$repo/pkg" "$repo/workspace.blood" "$repo/package.lock" "$copy"
cp "$repo"/blood-lint.json "$copy" 2>/dev/null || true
at=$copy/pkg/adbc/cabi/objects.blood
sed -i.bak \
    -e "s/^    let changed: u64 = c.conn.execute(statement)?\$/&\n    assert statement.sql != \"SELECT 'trap'\"/" \
    -e 's/^    let got: Result<Option<arrow.RecordBatch>, adbc.Error> = try { c.conn.next()? }$/&\n    assert c.conn.schema().fields[0].name != "trap_later"/' \
    -e 's/^            c.conn.finish()?$/    assert c.conn.schema().fields[0].name != "trap_release"\n&/' "$at"
[ "$(diff "$at" "$at.bak" | grep -c '^<')" = 3 ] || { echo "trap.sh: the code to change has moved"; exit 1; }
rm "$at.bak"
(cd "$copy" && blood pkg fetch && blood build adbc.cabi --emit cdylib -o "$1")
