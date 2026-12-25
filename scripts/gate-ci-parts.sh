#!/bin/sh
# gate-ci-parts.sh [root] -- the gates CI cuts into parts still run everything, once, and a red
# part is a red check.
#
# Invariant:
#
#   "The parts of gate-runtime.sh and of the LuCI teeth, as ci.yml starts them, together run every
#   test and every fault exactly once, and the job fails if any part fails."
#
# Nothing here builds or starts a container: the lists are asked of the scripts themselves
# (runtime-parts.py, TEETH_LIST=1), with the part counts and the matrix read out of ci.yml.
set -eu
if [ "${1:-}" = --selftest ]; then
	printf '%s\n' check_red_part_is_red check_runtime_parts check_luci_parts
	exit 0
fi
ROOT=${1:-$(cd "$(dirname "$0")/.." && pwd)}
CI="$ROOT/.github/workflows/ci.yml"
W=$(mktemp -d "${TMPDIR:-/tmp}/gate-ci-parts.XXXXXX")
trap 'rm -rf "$W"' EXIT
fail() { echo "FAIL $1: $2"; exit 1; }
# same NAME WHOLE PARTS: PARTS (concatenated) holds every line of WHOLE once and nothing else.
same() {
	[ -s "$2" ] || fail "$1" "measured nothing: the whole list is empty"
	LC_ALL=C sort "$2" >"$W/a"; LC_ALL=C sort "$3" >"$W/b"
	cmp -s "$W/a" "$W/b" || {
		echo "< in the whole, > in the parts:"; diff "$W/a" "$W/b" | head -10
		fail "$1" "the parts are not the whole, each once"; }
}

# ---- what CI starts ----
runtime_n=$(sed -n 's|^ *run: .*\./scripts/run-parts\.sh \([0-9][0-9]*\) \./scripts/gate-runtime\.sh *$|\1|p' "$CI")
case "$runtime_n" in ''|*[!0-9]*|0) fail check_runtime_parts "ci.yml does not start gate-runtime.sh through run-parts.sh exactly once" ;; esac
luci=$(sed -n 's|^ *run: .*SHARD=${MATRIX_SUITE#luci-teeth-}/\([0-9][0-9]*\) \./scripts/run-parts\.sh \([0-9][0-9]*\) \./scripts/teeth-luci\.sh *$|\1 \2|p' "$CI")
case "$luci" in [1-9]*' '[1-9]*) ;; *) fail check_luci_parts "ci.yml does not start teeth-luci.sh as a share of luci-teeth-<i> through run-parts.sh" ;; esac
[ "$(echo "$luci" | wc -l | tr -d ' ')" = 1 ] || fail check_luci_parts "ci.yml starts teeth-luci.sh more than once"
shards=${luci% *}; parts=${luci#* }

# ---- 1. run-parts.sh starts every part, and one red part is a red run ----
cat >"$W/probe" <<'P'
#!/bin/sh
: >"$1/ran-${PART%/*}-of-${PART#*/}"
[ "${PART%/*}" != "${2:-none}" ]
P
chmod 755 "$W/probe"
mkdir "$W/green"
"$ROOT/scripts/run-parts.sh" 3 "$W/probe" "$W/green" >"$W/rp.out" 2>&1 || { cat "$W/rp.out"; fail check_red_part_is_red "three green parts were not green"; }
[ "$(ls "$W/green" | tr '\n' ' ')" = 'ran-0-of-3 ran-1-of-3 ran-2-of-3 ' ] || fail check_red_part_is_red "not every part ran: $(ls "$W/green" | tr '\n' ' ')"
for bad in 0 1 2; do
	mkdir "$W/red-$bad"
	if "$ROOT/scripts/run-parts.sh" 3 "$W/probe" "$W/red-$bad" "$bad" >"$W/rp.out" 2>&1; then
		fail check_red_part_is_red "part $bad failed and the run passed"
	fi
	[ "$(ls "$W/red-$bad" | wc -l | tr -d ' ')" = 3 ] || fail check_red_part_is_red "a part was not waited for when $bad failed"
done
echo "PASS check_red_part_is_red"

# ---- 2. the runtime suite's parts ----
python3 -I - "$ROOT/scripts/test-runtime.py" >"$W/tests" <<'P'
import ast, sys
for node in ast.walk(ast.parse(open(sys.argv[1]).read())):
    if isinstance(node, ast.FunctionDef) and node.name.startswith('test_'):
        print(node.name)
P
PRODUCT_FILES=$W TEETH_LIST=1 TEETH_TESTS='' TEETH_ONLY='' python3 "$ROOT/scripts/teeth-runtime.py" >"$W/faults"
: >"$W/part-tests"; : >"$W/part-faults"
j=0
while [ "$j" -lt "$runtime_n" ]; do
	python3 "$ROOT/scripts/runtime-parts.py" "$j/$runtime_n" >"$W/one" || fail check_runtime_parts "part $j/$runtime_n has no list"
	[ -s "$W/one" ] || fail check_runtime_parts "part $j/$runtime_n is empty"
	cat "$W/one" >>"$W/part-tests"
	PRODUCT_FILES=$W TEETH_LIST=1 TEETH_ONLY='' TEETH_TESTS="$(tr '\n' ' ' <"$W/one")" \
		python3 "$ROOT/scripts/teeth-runtime.py" >>"$W/part-faults"
	j=$((j + 1))
done
same check_runtime_parts "$W/tests" "$W/part-tests"
# A fault naming a test that does not exist would be in the whole list and in no part.
same check_runtime_parts "$W/faults" "$W/part-faults"
# gate-runtime.sh hands a part's list to both the tests and the faults.
grep -q 'runtime-parts\.py" "\$PART"' "$ROOT/scripts/gate-runtime.sh" || fail check_runtime_parts "gate-runtime.sh does not ask for its part's tests"
grep -q "test-runtime\.py \$(printf 'RuntimeTests\.%s ' \$PART_TESTS)" "$ROOT/scripts/gate-runtime.sh" || fail check_runtime_parts "gate-runtime.sh does not run its part's tests"
grep -q 'TEETH_TESTS="\$PART_TESTS" python3 /src/scripts/teeth-runtime\.py' "$ROOT/scripts/gate-runtime.sh" || fail check_runtime_parts "gate-runtime.sh does not plant its part's faults"
echo "PASS check_runtime_parts ($(wc -l <"$W/tests" | tr -d ' ') tests and $(wc -l <"$W/faults" | tr -d ' ') fault entries in $runtime_n parts)"

# ---- 3. the LuCI teeth: the matrix's shards, each cut in parts ----
legs=$(sed -n 's/^ *suite: \[\(.*\)\] *$/\1/p' "$CI" | tr ',' '\n' | tr -d ' ' | sed -n 's/^luci-teeth-//p' | tr '\n' ' ')
want=""; i=0
while [ "$i" -lt "$shards" ]; do want="$want$i "; i=$((i + 1)); done
[ "$legs" = "$want" ] || fail check_luci_parts "the matrix has luci-teeth- $legs, the shards are $want"
# teeth-luci.sh wants a built tree; the same files, laid out as build.sh lays them.
APP="$ROOT/package/luci-app-hermes"
T="$W/luci/tree"
mkdir -p "$T/www" "$T/usr/share/rpcd/acl.d" "$T/usr/libexec/rpcd"
cp -R "$APP/htdocs/." "$T/www/"
cp "$APP/root/usr/share/rpcd/acl.d/luci-app-hermes.json" "$T/usr/share/rpcd/acl.d/"
cp "$APP/root/usr/libexec/rpcd/hermes" "$T/usr/libexec/rpcd/hermes"
list() { # $1 SHARD, $2 PART or empty
	LUCI_WORK="$W/luci" TEETH_LIST=1 SHARD=$1 PART=$2 "$ROOT/scripts/teeth-luci.sh" >"$W/list.out" 2>&1 \
		|| { cat "$W/list.out"; fail check_luci_parts "share $1 part ${2:-none} did not list"; }
	sed -n 's/^list: //p' "$W/list.out"
}
list 0/1 '' >"$W/luci-whole"
: >"$W/luci-parts"
i=0
while [ "$i" -lt "$shards" ]; do
	j=0
	while [ "$j" -lt "$parts" ]; do
		list "$i/$shards" "$j/$parts" >"$W/one"
		[ -s "$W/one" ] || fail check_luci_parts "luci-teeth-$i part $j/$parts gates no fault"
		cat "$W/one" >>"$W/luci-parts"
		j=$((j + 1))
	done
	i=$((i + 1))
done
same check_luci_parts "$W/luci-whole" "$W/luci-parts"
echo "PASS check_luci_parts ($(wc -l <"$W/luci-whole" | tr -d ' ') faults in $shards jobs of $parts parts)"
