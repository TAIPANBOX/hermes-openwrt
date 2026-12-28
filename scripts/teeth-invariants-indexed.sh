#!/bin/sh
# teeth-invariants-indexed.sh -- gate-invariants-indexed.sh has to fail on each way CLAUDE.md
# and docs/invariants/ can part, for that reason, pass a title reworded in both, and refuse to
# pass when there is no list to read. Every fault is planted in a copy, never in this tree.
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
GATE=$ROOT/scripts/gate-invariants-indexed.sh
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
fail=0 n=0
LINE='- 13 The service runs at nice 10,'
# $1 the case, $2 the exit wanted, $3 text the output has to hold, $4 the fault, as python over the copy
expect() {
	n=$((n + 1)); t=$T/$n
	mkdir -p "$t/docs"
	cp "$ROOT/CLAUDE.md" "$ROOT/README.md" "$t/" && cp -R "$ROOT/docs/invariants" "$t/docs/"
	(cd "$t" && LINE=$LINE python3 -c '
import os, sys
def edit(p, a, b):
    s = open(p, encoding="utf-8").read()
    assert s.count(a) == 1, "%s stands %d times in %s" % (a, s.count(a), p)
    open(p, "w", encoding="utf-8").write(s.replace(a, b))
line = [l for l in open("CLAUDE.md", encoding="utf-8") if l.startswith(os.environ["LINE"])][0]
exec(sys.argv[1])' "$4" && git init -q && git add -A) || { echo "TEETH FAILED: $1 (the fault was not planted)"; fail=1; return; }
	out=$("$GATE" "$t" 2>&1); rc=$?
	if [ "$rc" -eq "$2" ] && case "$out" in *"$3"*) true ;; *) false ;; esac; then
		echo "teeth ok: $1"
	else
		echo "TEETH FAILED: $1 (exit $rc, wanted $2)"; printf '%s\n' "$out" | sed 's/^/  /'; fail=1
	fi
}

expect "this tree passes" 0 "PASS: check_claude_md_is_an_index" 'pass'
expect "a text no line names fails" 1 "13.md is not listed" 'edit("CLAUDE.md", line, "")'
expect "a line with no text behind it fails" 1 "999.md does not hold it" 'edit("CLAUDE.md", line, line + "- 999 A rule nobody wrote down.\n")'
expect "an invariant listed twice fails" 1 "lists invariant 13 twice" 'edit("CLAUDE.md", line, line + line)'
expect "a title that differs from its file fails" 1 "the title of invariant 13 differs" 'edit("CLAUDE.md", line, line.replace("nice 10", "nice 5"))'
expect "a text that opens with another number fails" 1 "13.md does not open with" 'edit("docs/invariants/13.md", "13. **", "14. **")'
expect "a citation of an invariant nobody wrote fails" 1 "which does not exist" 'open("README.md", "a").write("\nSee CLAUDE" + ".md, invariant 999.\n")'
expect "CLAUDE.md over its ceiling fails" 1 "over its ceiling" 'open("CLAUDE.md", "a").write("a long rule " * 3400)'
expect "no list to read refuses" 1 "measured nothing" 'edit("CLAUDE.md", "\n## Invariants\n", "\n## Rules\n")'
expect "a title reworded in both places passes" 0 "PASS: check_claude_md_is_an_index" 'edit("CLAUDE.md", line, line.replace("runs at", "keeps to")); edit("docs/invariants/13.md", "**The service runs at", "**The service keeps to")'

[ "$fail" -eq 0 ] && echo "teeth-invariants-indexed: $n cases held"
exit "$fail"
