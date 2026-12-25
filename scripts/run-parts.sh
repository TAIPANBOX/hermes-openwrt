#!/bin/sh
# run-parts.sh N COMMAND [ARG...] -- runs N copies of a gate at once in one CI job, each with
# PART=j/N (0-based) saying which share is its own, and fails unless every copy succeeded.
#
# For the gates that spend their time waiting on containers: gate-runtime.sh and teeth-luci.sh.
# The runner has four cores and a share does not fill one of them, so shares on one runner take a
# fraction of the time without taking more of the account's concurrent jobs, and the check keeps
# its name. That the shares together are the whole is gate-ci-parts.sh's to prove.
#
# Each copy after the first gets its own copy of APK_CACHE: apk writes into it.
set -u
N=${1:-}
case "$N" in ''|*[!0-9]*|0) echo "run-parts: usage: run-parts.sh N command..." >&2; exit 2 ;; esac
shift
[ $# -ge 1 ] || { echo "run-parts: usage: run-parts.sh N command..." >&2; exit 2; }
W=$(mktemp -d "${TMPDIR:-/tmp}/run-parts.XXXXXX") || exit 1
pids=""
# A part left running after this script is gone would keep its container.
trap 'kill $pids 2>/dev/null; rm -rf "$W" 2>/dev/null' EXIT
trap 'exit 130' INT TERM
j=0
while [ "$j" -lt "$N" ]; do
	cache=${APK_CACHE:-}
	if [ -n "$cache" ] && [ "$j" -gt 0 ]; then
		cp -R "$cache" "$W/apk-cache-$j" || exit 1
		cache=$W/apk-cache-$j
	fi
	PART=$j/$N APK_CACHE=$cache "$@" >"$W/part-$j.log" 2>&1 &
	pids="$pids $!"
	j=$((j + 1))
done
echo "run-parts: $N parts of '$*' started; each log follows when its part ends"
j=0 bad=0
for pid in $pids; do
	rc=0; wait "$pid" || rc=$?
	echo "==================== part $j/$N (exit $rc) ===================="
	cat "$W/part-$j.log"
	[ "$rc" -eq 0 ] || bad=$((bad + 1))
	j=$((j + 1))
done
pids=""
[ "$bad" -eq 0 ] || { echo "run-parts: FAIL: $bad of $N parts failed" >&2; exit 1; }
echo "run-parts: all $N parts passed"
