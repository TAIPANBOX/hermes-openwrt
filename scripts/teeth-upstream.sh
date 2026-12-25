#!/bin/sh
# teeth-upstream.sh -- every gate-upstream check fails on its own fault, and only then.
#
# Each fault is planted in a fresh copy of the assembled tree and stands for a real way
# the package could go wrong; the list, with the check each one must fail, is in
# docs/checks.md. Then the untouched copy must pass every check, and a missing tree must be
# reported as "measured nothing", not as a pass.
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
ARCH=${ARCH:-aarch64_generic}
RELEASE=${RELEASE:-25.12.4}
LINE=${RELEASE%%.*}.$(echo "$RELEASE" | cut -d. -f2)
SRC_TREE="$ROOT/build/$LINE/$ARCH/tree"
[ -d "$SRC_TREE/usr/lib/hermes-agent/site-packages" ] || {
	echo "teeth-upstream: no assembled tree at $SRC_TREE; build it first" >&2; exit 1; }

WORK=$(mktemp -d "${TMPDIR:-/tmp}/teeth-upstream.XXXXXX")
trap 'rm -rf "$WORK"' EXIT
SITE=usr/lib/hermes-agent/site-packages

fresh() { rm -rf "$WORK/tree"; cp -R "$SRC_TREE" "$WORK/tree"; }
run_gate() { TREE="$WORK/tree" ARCH="$ARCH" RELEASE="$RELEASE" "$ROOT/scripts/gate-upstream.sh" >"$WORK/out" 2>&1; }

# expect_red <check> <description>: the gate must fail, and fail on <check>.
expect_red() {
	if run_gate; then
		cat "$WORK/out"; echo "teeth-upstream: $2 did not make the gate fail" >&2; exit 1
	fi
	if ! grep -q "^FAIL \[[0-9]*/[0-9]*\] $1" "$WORK/out"; then
		cat "$WORK/out"; echo "teeth-upstream: $2 failed the gate, but not on $1" >&2; exit 1
	fi
	echo "teeth ok: $2 -> $1"
}

n=0
fresh; sed -i.bak 's/^commit=.*/commit=0000000000000000000000000000000000000000/' "$WORK/tree/usr/lib/hermes-agent/upstream"
expect_red check_upstream_pinned "recorded commit changed"; n=$((n + 1))

fresh; grep -q '^library_fixes=' "$WORK/tree/usr/lib/hermes-agent/upstream" || {
	echo "teeth-upstream: the record has no library_fixes line; retarget the fault" >&2; exit 1; }
sed -i.bak '/^library_fixes=/d' "$WORK/tree/usr/lib/hermes-agent/upstream"
expect_red check_upstream_pinned "record without the library fixes"; n=$((n + 1))

fresh; d=$(ls -d "$WORK/tree/$SITE"/hermes_agent-*.dist-info)
mv "$d" "$WORK/tree/$SITE/hermes_agent-0.21.4.dist-info"
expect_red check_version_is_upstream "agent metadata says 0.21.4"; n=$((n + 1))

fresh; meta=$(ls "$WORK/tree/$SITE"/pyyaml-*.dist-info/METADATA)
sed -i.bak 's/^Version: .*/Version: 5.4.1/' "$meta"
expect_red check_versions_follow_lock "pyyaml not at its locked version"; n=$((n + 1))

# Since 1.0 the version comes from the install stamp, which must name the pinned commit.
fresh; st="$WORK/tree/$SITE/install-stamp.json"
grep -q '"commit": "[0-9a-f]\{40\}"' "$st" || {
	echo "teeth-upstream: install-stamp.json names no commit; retarget the fault" >&2; exit 1; }
sed -i.bak 's/"commit": "[0-9a-f]\{40\}"/"commit": "1111111111111111111111111111111111111111"/' "$st"
expect_red check_version_is_upstream "the install stamp names another commit"; n=$((n + 1))

fresh; mkdir -p "$WORK/tree/$SITE/nemo_relay" "$WORK/tree/$SITE/nemo_relay-1.0.0.dist-info"
printf 'Metadata-Version: 2.1\nName: nemo-relay\nVersion: 1.0.0\n' > "$WORK/tree/$SITE/nemo_relay-1.0.0.dist-info/METADATA"
expect_red check_excluded_absent "nemo-relay back in the package"; n=$((n + 1))

fresh; mkdir -p "$WORK/tree/$SITE/browser_harness"
expect_red check_excluded_absent "browser-harness back in the package"; n=$((n + 1))

fresh; mkdir -p "$WORK/tree/$SITE/quickjs_ng.libs"
expect_red check_excluded_absent "quickjs-ng back in the package"; n=$((n + 1))

fresh; mkdir -p "$WORK/tree/usr/share/hermes-agent/optional-skills/creative"
echo x > "$WORK/tree/usr/share/hermes-agent/optional-skills/creative/SKILL.md"
expect_red check_assets_resolve "optional skills back in the package"; n=$((n + 1))

fresh; cp "$WORK/tree/usr/share/hermes-agent/locales/en.yaml" "$WORK/tree/usr/share/hermes-agent/locales/de.yaml"
expect_red check_assets_resolve "a third locale in the package"; n=$((n + 1))

fresh; f="$WORK/tree/$SITE/agent/relay_runtime.py"
grep -q 'host = NoopRelayRuntime(profile_key=key, reason=str(exc))' "$f" || {
	echo "teeth-upstream: the fallback line moved in relay_runtime.py; retarget fault 5" >&2; exit 1; }
sed -i.bak 's/host = NoopRelayRuntime(profile_key=key, reason=str(exc))/raise/' "$f"
rm -f "$WORK/tree/$SITE/agent/__pycache__"/relay_runtime.*.pyc
expect_red check_relay_falls_back "the Relay fallback raises"; n=$((n + 1))

fresh; grep -q HERMES_BUNDLED_LOCALES "$WORK/tree/usr/lib/hermes-agent/hermes-env" || {
	echo "teeth-upstream: hermes-env no longer names HERMES_BUNDLED_LOCALES; retarget fault 6" >&2; exit 1; }
sed -i.bak '/HERMES_BUNDLED_LOCALES/d' "$WORK/tree/usr/lib/hermes-agent/hermes-env"
expect_red check_assets_resolve "env fragment forgets the locales"; n=$((n + 1))

fresh; rm -f "$WORK/tree/$SITE/plugins/platforms/telegram"/plugin.y*ml
expect_red check_platform_plugins_ship "Telegram plugin manifest missing"; n=$((n + 1))

fresh; grep -q '^[[:space:]]*export HERMES_INSTALL_STATE_DIR' "$WORK/tree/usr/lib/hermes-agent/hermes-env" || {
	echo "teeth-upstream: hermes-env names no install-state folder; retarget the fault" >&2; exit 1; }
sed -i.bak '/^[[:space:]]*export HERMES_INSTALL_STATE_DIR/d' "$WORK/tree/usr/lib/hermes-agent/hermes-env"
expect_red check_install_state_named "the launcher forgets the install-state folder"; n=$((n + 1))

fresh; grep -q 'perm 0700' "$WORK/tree/usr/lib/hermes-agent/hermes-env" || {
	echo "teeth-upstream: hermes-env no longer checks the folder's mode; retarget the fault" >&2; exit 1; }
sed -i.bak 's/mkdir -m 0700/mkdir -m 0777/; s/-perm 0700/-perm 0777/' "$WORK/tree/usr/lib/hermes-agent/hermes-env"
expect_red check_install_state_named "the install-state folder made writable by anyone"; n=$((n + 1))

fresh; grep -q 'mv -f "$_hs_dir" "$_hs_aside/"' "$WORK/tree/usr/lib/hermes-agent/hermes-env" || {
	echo "teeth-upstream: hermes-env no longer replaces a planted entry; retarget the fault" >&2; exit 1; }
sed -i.bak 's/		_hs_aside=$(mktemp .*/		:/' "$WORK/tree/usr/lib/hermes-agent/hermes-env"
expect_red check_install_state_named "hermes-env keeps and takes a planted link"; n=$((n + 1))

fresh; printf 'def f():\n    match x:\n        case 1 if:\n            pass\n' > "$WORK/tree/$SITE/tools/zz_teeth_syntax.py"
expect_red check_code_compiles_and_imports "an upstream module that does not compile"; n=$((n + 1))

fresh; rm -rf "$WORK/tree/$SITE/tools/mcp/handlers.py" "$WORK/tree/$SITE/tools/mcp/__pycache__"/handlers.*
expect_red check_code_compiles_and_imports "a module our files import is gone"; n=$((n + 1))

fresh; grep -q '^export PYTHONNOUSERSITE=1' "$WORK/tree/usr/lib/hermes-agent/hermes-env" && grep -q 'python3 -s ' "$WORK/tree/usr/bin/hermes" || {
	echo "teeth-upstream: the user site is no longer turned off where expected; retarget the fault" >&2; exit 1; }
sed -i.bak '/^export PYTHONNOUSERSITE=1/d' "$WORK/tree/usr/lib/hermes-agent/hermes-env"
sed -i.bak 's/python3 -s /python3 /g' "$WORK/tree/usr/bin/hermes"
expect_red check_install_state_named "the start reads Python's per-user site"; n=$((n + 1))

fresh; grep -q "is not this user's own folder" "$WORK/tree/usr/lib/hermes-agent/hermes-env" || {
	echo "teeth-upstream: hermes-env no longer refuses another user's start; retarget the fault" >&2; exit 1; }
sed -i.bak "/is not this user's own folder/{n;s/exit 1/:/;}" "$WORK/tree/usr/lib/hermes-agent/hermes-env"
expect_red check_install_state_named "another user's start takes a planted link"; n=$((n + 1))

# The untouched tree passes: faults that fail a gate which fails anyway prove nothing.
fresh
run_gate || { cat "$WORK/out"; echo "teeth-upstream: the untouched tree fails the gate" >&2; exit 1; }
grep -q '^gate-upstream: all 9 checks passed' "$WORK/out" || { cat "$WORK/out"; exit 1; }
echo "teeth ok: the untouched tree passes"

# And a missing subject is "measured nothing", never a pass.
if TREE="$WORK/none" ARCH="$ARCH" RELEASE="$RELEASE" "$ROOT/scripts/gate-upstream.sh" >"$WORK/out" 2>&1; then
	cat "$WORK/out"; echo "teeth-upstream: a missing tree passed the gate" >&2; exit 1
fi
grep -q 'measured nothing' "$WORK/out" || { cat "$WORK/out"; exit 1; }
echo "teeth ok: a missing tree is measured nothing"

echo "teeth-upstream: $n faults on 9 checks"
