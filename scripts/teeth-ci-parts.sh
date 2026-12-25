#!/bin/sh
# teeth-ci-parts.sh -- prove gate-ci-parts.sh can fail, and fail at the right check. Each fault is
# planted in a copy of the files the gate reads; the repository is never written.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
W=$(mktemp -d "${TMPDIR:-/tmp}/teeth-ci-parts.XXXXXX")
trap 'rm -rf "$W"' EXIT
fresh() {
	rm -rf "$W/t"; mkdir -p "$W/t/.github/workflows" "$W/t/package"
	cp "$ROOT/.github/workflows/ci.yml" "$W/t/.github/workflows/"
	cp -R "$ROOT/scripts" "$W/t/scripts"
	cp -R "$ROOT/package/luci-app-hermes" "$W/t/package/"
}
# plant FILE FROM TO: replace the first occurrence, and refuse if it is not there exactly once.
plant() {
	python3 -I -c 'import sys
path, old, new = sys.argv[1:]
text = open(path).read()
if text.count(old) != 1:
    sys.exit("measured nothing: %r occurs %d times in %s" % (old, text.count(old), path))
open(path, "w").write(text.replace(old, new))' "$W/t/$1" "$2" "$3"
}
red() { # $1 what, $2 the check that must catch it
	if "$W/t/scripts/gate-ci-parts.sh" "$W/t" >"$W/out" 2>&1; then echo "TEETH FAIL: $1 left the gate green"; cat "$W/out"; exit 1; fi
	grep -q "^FAIL $2:" "$W/out" || { echo "TEETH FAIL: $1 went red, but not at $2"; tail -5 "$W/out"; exit 1; }
	echo "teeth ok: $1 -> $2"
}
C=.github/workflows/ci.yml

fresh
"$W/t/scripts/gate-ci-parts.sh" "$W/t" >"$W/out" 2>&1 || { echo "TEETH FAIL: the unchanged copy is not green"; cat "$W/out"; exit 1; }

fresh; plant scripts/run-parts.sh '[ "$rc" -eq 0 ] || bad=$((bad + 1))' ':'
red "run-parts.sh ignoring a red part" check_red_part_is_red
fresh; plant scripts/run-parts.sh 'while [ "$j" -lt "$N" ]; do' 'while [ "$j" -lt "$((N - 1))" ]; do'
red "run-parts.sh losing the last part" check_red_part_is_red
fresh; plant scripts/run-parts.sh 'for pid in $pids; do' 'for pid in ${pids% *}; do'
red "run-parts.sh not waiting for the last part" check_red_part_is_red

fresh; plant scripts/runtime-parts.py 'return [sorted(part) for part in share]' 'return [sorted(part)[1:] for part in share]'
red "a runtime test in no part" check_runtime_parts
fresh; plant scripts/runtime-parts.py 'return [sorted(part) for part in share]' 'return [sorted(set(part) | {names[0]}) for part in share]'
red "a runtime test in every part" check_runtime_parts
fresh; plant scripts/runtime-parts.py 'return [sorted(part) for part in share]' 'return [[] for part in share]'
red "empty runtime parts" check_runtime_parts
fresh; plant scripts/teeth-runtime.py 'mutant[4] in SHARE]' 'mutant[4] in SHARE[1:]]'
red "a part leaving out a test's faults" check_runtime_parts
fresh; plant scripts/teeth-runtime.py "pins = not SHARE or PINS_TEST in SHARE" "pins = not SHARE"
red "the companion pins' faults in no part" check_runtime_parts
fresh; plant scripts/gate-runtime.sh 'TEETH_TESTS="$PART_TESTS" python3 /src/scripts/teeth-runtime.py' ':'
red "a runtime part planting no fault" check_runtime_parts
fresh; plant "$C" './scripts/run-parts.sh 3 ./scripts/gate-runtime.sh' 'PART=0/3 ./scripts/gate-runtime.sh'
red "the workflow running one runtime part alone" check_runtime_parts

fresh; plant "$C" 'luci-teeth-2, luci-teeth-3,' 'luci-teeth-2,'
red "the matrix without the last LuCI shard" check_luci_parts
fresh; plant "$C" '/4 ./scripts/run-parts.sh 2 ./scripts/teeth-luci.sh' '/5 ./scripts/run-parts.sh 2 ./scripts/teeth-luci.sh'
red "more LuCI shards than the matrix has" check_luci_parts
fresh; plant scripts/teeth-luci.sh 'SHARD_I=$((SHARD_I + SHARD_N * part_j))' 'SHARD_I=$SHARD_I'
red "both parts of a LuCI shard taking the same faults" check_luci_parts
fresh; plant "$C" './scripts/run-parts.sh 2 ./scripts/teeth-luci.sh' './scripts/teeth-luci.sh'
red "the workflow no longer splitting the LuCI teeth" check_luci_parts

# a comment reworded is no fault
fresh; plant scripts/run-parts.sh '# A part left running after this script is gone would keep its container.' '# Reworded.'
"$W/t/scripts/gate-ci-parts.sh" "$W/t" >"$W/out" 2>&1 || { echo "TEETH FAIL: a reworded comment turned the gate red"; cat "$W/out"; exit 1; }
echo "teeth ok: a reworded comment stays green"
echo "teeth-ci-parts: 14 faults caught, 1 non-fault passed"
