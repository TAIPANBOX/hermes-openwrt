#!/bin/sh
# teeth-apk-size.sh -- gate-apk-size.sh goes red on a package over its limit, and only then.
#
# Sparse files stand in for packages: the gate reads sizes, not contents, so a 99 MiB file costs
# no disk. One over the limit must be refused for its size, one just under must pass, a missing
# package must be "measured nothing", and the real 1.0.8-r1 size (98,679,504 bytes) must pass.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=$(mktemp -d); trap 'rm -rf "$OUT"' EXIT
sparse() { dd if=/dev/zero of="$1" bs=1 count=0 seek="$2" 2>/dev/null; }
G="$ROOT/scripts/gate-apk-size.sh"

sparse "$OUT/big.apk" 102760449
if "$G" "$OUT/big.apk" >"$OUT/log" 2>&1; then echo "TEETH FAIL: a package one byte over the limit passed"; cat "$OUT/log"; exit 1; fi
grep -q 'over the 102760448 limit' "$OUT/log" || { echo "TEETH FAIL: red, but not for the size"; cat "$OUT/log"; exit 1; }
echo "teeth ok: one byte over the limit -> refused for its size"

sparse "$OUT/edge.apk" 102760448
"$G" "$OUT/edge.apk" >"$OUT/log" 2>&1 || { echo "TEETH FAIL: a package exactly at the limit was refused"; cat "$OUT/log"; exit 1; }
echo "teeth ok: exactly at the limit -> passes"

sparse "$OUT/real.apk" 98679504
"$G" "$OUT/real.apk" >"$OUT/log" 2>&1 || { echo "TEETH FAIL: the 1.0.8-r1 size was refused"; cat "$OUT/log"; exit 1; }
echo "teeth ok: the 1.0.8-r1 size -> passes"

if "$G" "$OUT/none.apk" >"$OUT/log" 2>&1; then echo "TEETH FAIL: a missing package passed"; cat "$OUT/log"; exit 1; fi
grep -q 'measured nothing' "$OUT/log" || { echo "TEETH FAIL: a missing package red, but not as measured nothing"; cat "$OUT/log"; exit 1; }
echo "teeth ok: a missing package -> measured nothing"
