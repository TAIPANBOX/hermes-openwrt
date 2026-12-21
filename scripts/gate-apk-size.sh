#!/bin/sh
# gate-apk-size.sh -- every package the feed will serve fits under GitHub's file limit, with room.
#
# The feed is served from git (gh-pages) and GitHub refuses a pushed file over 100 MiB. At Hermes
# 1.0.8 the agent's package reached 100.74 MB and the push of a signed, gated feed was refused at
# publish time (2026-12-21). This reads the built packages in CI, so the next upstream jump stops
# the build instead of the publish. The limit sits 2 MiB under GitHub's, so a package close to it is
# seen while there is still time to trim.
#
#   scripts/gate-apk-size.sh [package.apk ...]   (default: the built packages in the tree)
#   APK_SIZE_LIMIT=<bytes>                       (default 102760448 = 98 MiB)
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
LIMIT=${APK_SIZE_LIMIT:-102760448}
GITHUB=104857600
if [ $# -eq 0 ]; then
	set -- $(ls "$ROOT"/build/*/*/*.apk "$ROOT"/build/*/*.apk 2>/dev/null | grep -v mutant || true)
fi
[ $# -gt 0 ] || { echo "FAIL: no package to read; measured nothing"; exit 1; }
bad=0
for apk in "$@"; do
	[ -f "$apk" ] || { echo "FAIL $apk: not a file; measured nothing"; bad=1; continue; }
	size=$(wc -c < "$apk" | tr -d ' ')
	slack=$((LIMIT - size))
	if [ "$size" -gt "$LIMIT" ]; then
		echo "FAIL $(basename "$apk"): $size bytes, over the $LIMIT limit (GitHub refuses over $GITHUB)"; bad=1
	else
		echo "PASS $(basename "$apk"): $size bytes, $slack to spare under $LIMIT"
	fi
done
[ "$bad" = 0 ] || exit 1
echo "gate-apk-size: $# packages, each under $LIMIT bytes"
