#!/bin/sh
# teeth-luci.sh -- prove gate-luci.sh can fail, and fail at the right check.
#
# Sixty-five faults, each a change somebody could plausibly make to the rpcd backend, its ACL or
# the pages. Faults 19 to 31 are LuCI r13's, for the Security page and the PIN and phone behind it.
# Faults 32 and 33 are r14's, the factor announced to procd once; 34 and 35 are 0.21.5-r2's, the
# two states in which reload_config has nothing to tell and set_factor must, and 36 the PIN
# saved with no word about the factor's own Save. Faults 37 to 42 are LuCI r3's (0.21.5), the
# owner's opt-in to package installs from the official feed: the page's switch open with no
# factor, the page sending it anyway, the backend taking official with no factor or any value at
# all, the status not telling what is set, and the call left out of the write permission.
# Faults 49 to 65 are LuCI r6's: what the agent reaches and the failed tries, on the page and behind
# it, and the warning beside PIN alone.
# Faults 47 and 48 are LuCI r5's, the switch for the model from llm-gateway: the endpoint made to
# depend on it, which LuCI would remove from UCI on save while the switch is on, and the switch
# made a text field.
# The original eighteen: each a change somebody could plausibly make to the rpcd backend or its
# ACL. Faults 1 to 3 are each caught by a different one of the three checks gate-luci.sh
# added alongside them; fault 4 is the second side of fault 1's check, a grant beside the
# page's ubus object rather than inside it; fault 5 measures the free space on the data
# directory itself again, which a new install does not have yet.
# Faults 6 to 8 are the Providers page's: a crafted provider name, the sign-in status,
# and a sign-in that is not detached. Fault 9 leaves out the post-upgrade script.
# Faults 10 to 14 are LuCI r8's: the version read by running Hermes again, a provider
# deleted without its key, a message not kept across the reload, an old message shown
# anyway, and a Save & Apply message kept before the apply went through; the last four are in the page's own JavaScript, which gate-luci.sh runs
# Faults 15 to 17 are LuCI r9's, in the same JavaScript: a key-only Save & Apply that
# waits for an apply LuCI never announces, a leftover message shown beside the next one,
# and "Saved" beside a key that did not save.
# from the installed package. The faults are applied to a copy of the
# already-built LuCI tree and the result repackaged, the same shape as teeth-telegram.sh,
# and for the same reason: a rebuild from scratch per fault would quadruple the job and
# prove nothing extra, none of these is a build error.
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
ARCH=${ARCH:-aarch64_generic}
WORK=${LUCI_WORK:-$ROOT/build/luci-app-hermes-apk}
# This run's own scratch files, so two parts on one runner never read each other's.
TMP=$(mktemp -d "${TMPDIR:-/tmp}/teeth-luci.XXXXXX")
# SHARD=i/n runs every n-th fault starting at the i-th (0-based), so CI can run the faults on
# n runners at once. PART=j/m (run-parts.sh) splits that share again between m runs on one runner,
# each planting into its own copy of the built tree. TEETH_LIST=1 prints the faults this run would
# gate and stops short of packaging and gating, for gate-ci-parts.sh.
SHARD=${SHARD:-0/1}
SHARD_I=${SHARD%/*}; SHARD_N=${SHARD#*/}
case "$SHARD_I/$SHARD_N" in *[!0-9/]*|/*|*/) echo "teeth-luci: SHARD must be i/n, not '$SHARD'" >&2; exit 1 ;; esac
[ "$SHARD_N" -ge 1 ] && [ "$SHARD_I" -lt "$SHARD_N" ] || { echo "teeth-luci: SHARD $SHARD is out of range" >&2; exit 1; }
if [ -n "${PART:-}" ]; then
	part_j=${PART%/*}; part_m=${PART#*/}
	case "$part_j/$part_m" in *[!0-9/]*|/*|*/) echo "teeth-luci: PART must be j/m, not '$PART'" >&2; exit 1 ;; esac
	[ "$part_m" -ge 1 ] && [ "$part_j" -lt "$part_m" ] || { echo "teeth-luci: PART $PART is out of range" >&2; exit 1; }
	SHARD_I=$((SHARD_I + SHARD_N * part_j)); SHARD_N=$((SHARD_N * part_m)); SHARD=$SHARD_I/$SHARD_N
fi
if [ -n "${PART:-}${TEETH_LIST:-}" ]; then
	if [ -d "$WORK/tree" ]; then
		cp -R "$WORK" "$TMP/work" || { echo "teeth-luci: cannot copy the build tree for this part" >&2; exit 1; }
		WORK=$TMP/work
	fi
fi
ALPINE=${ALPINE:-alpine@sha256:020dfcbaaf4cc1078bf2d9c7ba31a8466e334061dcd2f248001d68f79e52c000}
ACL="$WORK/tree/usr/share/rpcd/acl.d/luci-app-hermes.json"
RPCD="$WORK/tree/usr/libexec/rpcd/hermes"
PROVIDERS="$WORK/tree/www/luci-static/resources/view/hermes/providers.js"
FLASH="$WORK/tree/www/luci-static/resources/hermes/flash.js"
SRC_PROVIDERS="$ROOT/package/luci-app-hermes/htdocs/luci-static/resources/view/hermes/providers.js"
SRC_FLASH="$ROOT/package/luci-app-hermes/htdocs/luci-static/resources/hermes/flash.js"
SETTINGS="$WORK/tree/www/luci-static/resources/view/hermes/settings.js"
SRC_SETTINGS="$ROOT/package/luci-app-hermes/htdocs/luci-static/resources/view/hermes/settings.js"
SECURITY="$WORK/tree/www/luci-static/resources/view/hermes/security.js"
SRC_SECURITY="$ROOT/package/luci-app-hermes/htdocs/luci-static/resources/view/hermes/security.js"
SRC_ACL="$ROOT/package/luci-app-hermes/root/usr/share/rpcd/acl.d/luci-app-hermes.json"
SRC_RPCD="$ROOT/package/luci-app-hermes/root/usr/libexec/rpcd/hermes"

[ -d "$WORK/tree" ] || { echo "teeth-luci: no tree at $WORK/tree; build the LuCI package first:"
	echo "  ./package/luci-app-hermes/build.sh"
	exit 1; }

# ---- refuse to start on a tree an earlier run left broken ----
#
# Same trap teeth-telegram.sh guards against: this script plants faults in a SHARED
# build tree, and a run that went red partway would otherwise leave its last fault
# behind for the next run to mistake for the original.
for pair in "$ROOT/package/luci-app-hermes/root/usr/share/rpcd/acl.d/luci-app-hermes.json:$ACL" \
            "$ROOT/package/luci-app-hermes/root/usr/libexec/rpcd/hermes:$RPCD" \
            "$SRC_PROVIDERS:$PROVIDERS" "$SRC_FLASH:$FLASH" "$SRC_SECURITY:$SECURITY" "$SRC_SETTINGS:$SETTINGS"; do
	src=${pair%%:*}; tree=${pair##*:}
	cmp -s "$src" "$tree" || {
		echo "teeth-luci: the build tree's $(basename "$tree") differs from the repository's." >&2
		echo "teeth-luci: an earlier run left a fault in it. Rebuild before running teeth:" >&2
		echo "teeth-luci:   ./package/luci-app-hermes/build.sh" >&2
		exit 1
	}
done

cleanup() {
	# Unconditional, on every exit path, including a fault that never got restored.
	cp "$ROOT/package/luci-app-hermes/root/usr/share/rpcd/acl.d/luci-app-hermes.json" "$ACL" 2>/dev/null || true
	cp "$ROOT/package/luci-app-hermes/root/usr/libexec/rpcd/hermes" "$RPCD" 2>/dev/null || true
	cp "$SRC_PROVIDERS" "$PROVIDERS" 2>/dev/null || true
	cp "$SRC_FLASH" "$FLASH" 2>/dev/null || true
	cp "$SRC_SECURITY" "$SECURITY" 2>/dev/null || true
	cp "$SRC_SETTINGS" "$SETTINGS" 2>/dev/null || true
	chmod 0644 "$ACL" "$PROVIDERS" "$FLASH" "$SECURITY" "$SETTINGS" 2>/dev/null || true
	chmod 0755 "$RPCD" 2>/dev/null || true
	# The mutant is a package a feed builder would otherwise collect from this
	# directory and sign. It does not outlive this script.
	rm -f "$WORK/mutant.apk"
	rm -rf "$TMP" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# 0.19.0-r99, not the version build.sh would use, so a stray mutant is unmistakable if
# it is ever found anywhere but here.
repack_luci() {
	# A failed or interrupted repack must never leave a PREVIOUS mutant.apk sitting
	# there to be silently reused as if it carried this fault: macOS Docker Desktop's
	# bind-mount sync has been seen to serve stale content to the packaging container
	# (recorded 2026-09-13), and the surest defense is to remove the old file before
	# asking for a new one rather than trust that mkpkg always overwrites cleanly.
	rm -f "$WORK/mutant.apk"
	[ -z "${TEETH_LIST:-}" ] || return 0
	docker run --rm -i -v "$WORK:/work" -v "$ROOT/scripts/mkpkg-root.sh:/mkpkg-root:ro" -e OWN="$(id -u):$(id -g)" -w /work "$ALPINE" sh /mkpkg-root \
		--info "name:luci-app-hermes" --info "version:0.19.0-r99" --info "arch:noarch" \
		--info "license:MIT" --info "origin:luci-app-hermes" \
		--info "description:deliberately broken build, teeth-luci.sh" \
		--info "depends:${LUCI_DEPENDS:-luci-base hermes-agent openwrt-mcp>=0.5.0.8}" \
		--script "post-install:/work/post-install" \
		--script "${UPGRADE_SCRIPT:-post-upgrade:/work/post-install}" \
		--script "pre-deinstall:/work/pre-deinstall" \
		--files /work/tree --output /work/mutant.apk >/dev/null 2>&1
}

run_gate() {
	ARCH="$ARCH" LUCI="$WORK/mutant.apk" "$ROOT/scripts/gate-luci.sh" >"$TMP/gate.out" 2>&1
}

# Every fault is planted in every share, which keeps each fault's own "planted nothing" guard live
# everywhere; only the packaging's gate run is skipped outside the share.
FAULT_K=0 RAN=0
expect_red() {
	name=$1; want=$2
	FAULT_K=$((FAULT_K + 1))
	if [ $(((FAULT_K - 1) % SHARD_N)) -ne "$SHARD_I" ]; then echo "teeth skip (shard $SHARD): $name"; return 0; fi
	RAN=$((RAN + 1))
	if [ -n "${TEETH_LIST:-}" ]; then echo "list: $FAULT_K $name"; return 0; fi
	if run_gate; then
		echo "TEETH FAIL: $name left the gate green"; cat "$TMP/gate.out"; exit 1
	fi
	# FAIL and the name, not the name alone: the view checks all run and print PASS for
	# the ones a fault did not reach, so the bare name would match a check that passed.
	if ! grep -q "^FAIL $want:" "$TMP/gate.out"; then
		echo "TEETH FAIL: $name went red, but not at $want"
		grep FAIL "$TMP/gate.out" | head -3; exit 1
	fi
	echo "teeth ok: $name -> $want"
}

# ---- fault 1: service.list is granted again ----
# The narrow read ACL is the whole point of the check; re-adding the grant is the exact
# regression a careless merge of an older acl.d file would reintroduce.
sed 's/"hermes": \[ "status", "logs", "security_status" \]/"hermes": [ "status", "logs", "security_status" ], "service": [ "list" ]/' \
	"$ACL" > "$TMP/acl.new"
grep -q '"service": \[ "list" \]' "$TMP/acl.new" || {
	echo "teeth-luci: fault 1 planted nothing; the read grant in the ACL no longer reads as expected" >&2
	exit 1; }
cp "$TMP/acl.new" "$ACL"
repack_luci
expect_red "service.list re-added to the read ACL" check_read_acl_is_narrow
# Restored here, not only in the exit trap: fault 2 and fault 3 repackage the SAME
# tree, and an ACL still carrying fault 1 would fail check_read_acl_is_narrow before
# either of their own checks ever ran, reporting the wrong check as the one that caught
# them.
cp "$ROOT/package/luci-app-hermes/root/usr/share/rpcd/acl.d/luci-app-hermes.json" "$ACL"

# ---- fault 2: a failed write is reported as ok ----
sed 's/if \[ "\$write_ok" -ne 1 \]; then/if false; then/' "$RPCD" > "$TMP/rpcd.new" && cp "$TMP/rpcd.new" "$RPCD"
repack_luci
expect_red "write-failure check removed from set_secret" check_secret_write_failure_reported
cp "$ROOT/package/luci-app-hermes/root/usr/libexec/rpcd/hermes" "$RPCD"

# ---- fault 3: a UCI path mismatch is no longer refused ----
sed 's/if \[ "\$svc" != "\$path" \]; then/if false; then/' "$RPCD" > "$TMP/rpcd.new" && cp "$TMP/rpcd.new" "$RPCD"
repack_luci
expect_red "path-mismatch refusal removed from set_secret" check_secret_path_mismatch_refused
cp "$ROOT/package/luci-app-hermes/root/usr/libexec/rpcd/hermes" "$RPCD"

# ---- fault 4: a file read grant beside the page's own calls ----
# Fault 1 adds a grant inside the one ubus object the check used to read. This one adds
# a grant beside it, where the check did not look until 2026-09-24: rpcd would hand the
# key file itself to any session with read access, while the ubus grants still read
# exactly status and logs. Both faults land on check_read_acl_is_narrow on purpose, one
# for each side of the same boundary.
sed 's|"comment": "status reports only whether a key is PRESENT, never its value or length; security_status[^"]*",|&  "file": { "/etc/hermes-agent/*": [ "read" ] },|' \
	"$ACL" > "$TMP/acl.new"
grep -q '"/etc/hermes-agent/\*": \[ "read" \]' "$TMP/acl.new" || {
	echo "teeth-luci: fault 4 planted nothing; the read comment in the ACL no longer reads as expected" >&2
	exit 1; }
cp "$TMP/acl.new" "$ACL"
repack_luci
expect_red "a file read grant beside the page's own calls" check_read_acl_is_narrow
cp "$ROOT/package/luci-app-hermes/root/usr/share/rpcd/acl.d/luci-app-hermes.json" "$ACL"

# ---- fault 5: free space measured on the missing data directory again ----
# The first version of status ran df on the configured path, which a new install does
# not have until the first start, and reported 0. Put back, only the check added for it
# may catch it.
sed 's|free_kb=$(df -k "$probe" 2>/dev/null|free_kb=$(df -k "$data_dir" 2>/dev/null|' "$RPCD" > "$TMP/rpcd.new"
grep -q 'free_kb=$(df -k "$data_dir" 2>/dev/null' "$TMP/rpcd.new" || {
	echo "teeth-luci: fault 5 planted nothing; the free space line in the backend no longer reads as expected" >&2
	exit 1; }
cp "$TMP/rpcd.new" "$RPCD"
repack_luci
expect_red "free space measured on the missing data directory" check_free_space_before_first_start
cp "$ROOT/package/luci-app-hermes/root/usr/libexec/rpcd/hermes" "$RPCD"

# ---- fault 6: a provider slot takes any name ----
sed 's/echo "$name" | grep -qE .\^\[a-z\]\[a-z0-9-\]{0,30}\$. || return 1/true/' "$RPCD" > "$TMP/rpcd.new"
grep -q 'provider_section' "$TMP/rpcd.new" && ! grep -q 'grep -qE .\^\[a-z\]\[a-z0-9-\]{0,30}\$. || return 1' "$TMP/rpcd.new" || {
	echo "teeth-luci: fault 6 planted nothing; the provider name check no longer reads as expected" >&2
	exit 1; }
cp "$TMP/rpcd.new" "$RPCD"
repack_luci
expect_red "a provider slot takes any name" check_provider_key_name_refused
cp "$ROOT/package/luci-app-hermes/root/usr/libexec/rpcd/hermes" "$RPCD"

# ---- fault 7: the page is told ChatGPT is signed in whatever auth.json says ----
sed "s/grep -qs '\"openai-codex\"' \"\$data_dir\/auth.json\"/true/" "$RPCD" > "$TMP/rpcd.new"
grep -q 'chatgpt_signed_in" "$(true && echo 1' "$TMP/rpcd.new" || {
	echo "teeth-luci: fault 7 planted nothing; the signed-in check no longer reads as expected" >&2
	exit 1; }
cp "$TMP/rpcd.new" "$RPCD"
repack_luci
expect_red "ChatGPT reported as signed in regardless" check_chatgpt_sign_in_from_the_page
cp "$ROOT/package/luci-app-hermes/root/usr/libexec/rpcd/hermes" "$RPCD"

# ---- fault 8: the sign-in runs in the foreground ----
# rpcd waits for the backend's output to end, so a sign-in that is not detached holds
# the call for as long as the owner takes to enter the code.
sed 's|( setsid "$LOGIN" chatgpt > "$LOGIN_LOG" 2>&1 < /dev/null & echo $! > "$LOGIN_PID" ) > /dev/null 2>&1|"$LOGIN" chatgpt > "$LOGIN_LOG" 2>\&1 < /dev/null|' "$RPCD" > "$TMP/rpcd.new"
grep -q '^		"$LOGIN" chatgpt > "$LOGIN_LOG" 2>&1 < /dev/null$' "$TMP/rpcd.new" || {
	echo "teeth-luci: fault 8 planted nothing; the detached sign-in no longer reads as expected" >&2
	exit 1; }
cp "$TMP/rpcd.new" "$RPCD"
repack_luci
expect_red "the sign-in runs in the foreground" check_chatgpt_sign_in_from_the_page
cp "$ROOT/package/luci-app-hermes/root/usr/libexec/rpcd/hermes" "$RPCD"

# ---- fault 9: no post-upgrade script ----
# The package as it was up to r6: rpcd restarted on an install only, so an upgrade left
# the previous method list in place.
printf '#!/bin/sh\nexit 0\n' > "$WORK/noop" && chmod 0755 "$WORK/noop"
# Set and unset explicitly: an assignment in front of a function call outlives the call
# in POSIX shells, and the green run below must repack with the real script again.
UPGRADE_SCRIPT="post-upgrade:/work/noop"
repack_luci
unset UPGRADE_SCRIPT
expect_red "the package without a post-upgrade script" check_upgrade_restarts_rpcd
rm -f "$WORK/noop"

# plant FILE FROM TO WHAT: replace one exact line fragment, and refuse if it is not
# there exactly once, so a fault that planted nothing cannot pass as caught.
plant() {
	n=$(grep -cF -- "$2" "$1" || true)
	[ "$n" = 1 ] || { echo "teeth-luci: $4 planted nothing; '$2' occurs $n times in $(basename "$1")" >&2; exit 1; }
	FROM=$2 TO=$3 awk 'BEGIN { f = ENVIRON["FROM"]; t = ENVIRON["TO"] }
		{ i = index($0, f); if (i) $0 = substr($0, 1, i - 1) t substr($0, i + length(f)); print }' "$1" > "$TMP/planted"
	cp "$TMP/planted" "$1"
}

# ---- fault 10: the version read by running Hermes again ----
# The line status had until r8: Python started, Hermes imported, upstream asked for a
# newer release, 4 s on every page load.
plant "$RPCD" 'version=$(sed -n '"'"'s/^Version: *//p'"'"' "$meta" | head -n1)' \
	'version=$(/usr/bin/hermes --version 2>/dev/null | head -n1 | sed '"'"'s/^Hermes Agent v//; s/ .*//'"'"')' "fault 10"
repack_luci
expect_red "the version read by running Hermes" check_status_reads_version_from_disk
cp "$ROOT/package/luci-app-hermes/root/usr/libexec/rpcd/hermes" "$RPCD"

# ---- fault 11: a provider deleted without its key ----
plant "$PROVIDERS" "callSetSecret('provider:' + section_id, '')" "Promise.resolve({ ok: true })" "fault 11"
repack_luci
expect_red "a provider deleted without its key" check_removed_provider_takes_its_key
cp "$SRC_PROVIDERS" "$PROVIDERS"

# ---- fault 12: a message not kept across the reload ----
plant "$FLASH" "window.sessionStorage.setItem(KEY, JSON.stringify(list));" "void list;" "fault 12"
repack_luci
expect_red "a message not kept across the reload" check_messages_survive_the_reload
cp "$SRC_FLASH" "$FLASH"

# ---- fault 13: an old message shown anyway ----
plant "$FLASH" "now - m.at < FRESH_MS" "true" "fault 13"
repack_luci
expect_red "an old message shown anyway" check_stale_message_not_shown
cp "$SRC_FLASH" "$FLASH"

# ---- fault 14: a Save & Apply message kept before the apply went through ----
# Kept at once instead of on 'uci-applied', an apply that was rolled back leaves "Saved"
# for the next visit.
plant "$FLASH" "onApply.push({ text: text, kind: kind });" "self.keep(text, kind);" "fault 14"
repack_luci
expect_red "a Save & Apply message kept before the apply went through" check_messages_survive_the_reload
cp "$SRC_FLASH" "$FLASH"

# ---- fault 15: a key-only Save & Apply waits for an apply LuCI never announces ----
# What LuCI r8 did: with nothing staged LuCI answers 204, neither announces nor reloads,
# and "Saved" was never shown.
plant "$FLASH" "if (!changed) {" "if (false) {" "fault 15"
repack_luci
expect_red "a key-only Save & Apply that never says it saved" check_saved_when_only_a_key_changed
cp "$SRC_FLASH" "$FLASH"

# ---- fault 16: what a rolled-back apply left waiting is shown beside the next one ----
plant "$FLASH" "this.dropPending();" "void 0;" "fault 16"
repack_luci
expect_red "a leftover Save & Apply message shown twice" check_saved_when_only_a_key_changed
cp "$SRC_FLASH" "$FLASH"

# ---- fault 17: "Saved" beside a key that did not save, with nothing else to apply ----
plant "$FLASH" "if (!failures.length)" "if (true)" "fault 17"
repack_luci
expect_red "\"Saved\" beside a key that did not save" check_saved_when_only_a_key_changed
cp "$SRC_FLASH" "$FLASH"

# ---- fault 18: the profile field puts the agent back to root on save ----
# The field writes hermes.main.profile on every save; defaulting it to the root profile
# would undo the package's own default the first time somebody saved the page.
plant "$SETTINGS" "o.default = 'owner';" "o.default = 'root';" "fault 18"
repack_luci
expect_red "the profile field defaulting to root" check_profile_field_defaults_to_owner
cp "$SRC_SETTINGS" "$SETTINGS"

# ---- fault 19: the status says a PIN is set whatever openwrt-mcp holds ----
plant "$RPCD" 'json_add_boolean "pin_set" "$PIN_SET"' 'json_add_boolean "pin_set" "1"' "fault 19"
repack_luci
expect_red "the status reporting a PIN that is not there" check_security_status_reports_facts_only
cp "$SRC_RPCD" "$RPCD"

# ---- fault 20: a factor chosen without what it needs ----
# The owner who picks PIN before setting one is refused every unlock by their own router.
plant "$RPCD" 'if ! sec_factor_ready "$factor"; then' 'if false; then' "fault 20"
repack_luci
expect_red "a factor accepted with what it needs missing" check_security_factor_never_outruns_what_exists
cp "$SRC_RPCD" "$RPCD"

# ---- fault 21: the commit takes another page's staged changes ----
# A plain `uci commit hermes` after the write, which is how the first version of set_factor did it.
plant "$RPCD" 'rm -rf "$d"' 'rm -rf "$d"; uci -q commit hermes' "fault 21"
repack_luci
expect_red "set_factor committing another page's staged changes" check_security_factor_never_outruns_what_exists
cp "$SRC_RPCD" "$RPCD"

# ---- fault 22: the Security calls answer in every profile ----
plant "$RPCD" 'if [ "$(sec_profile)" != owner ]; then' 'if false; then' "fault 22"
repack_luci
expect_red "the Security calls answering outside the owner profile" check_security_refused_outside_the_owner_profile
cp "$SRC_RPCD" "$RPCD"

# ---- fault 23: a call the page makes, left out of the permissions ----
# LuCI then answers "Access denied" on a page that renders fine.
plant "$ACL" '"enrol_activate", "set_factor",' '"enrol_activate",' "fault 23"
repack_luci
expect_red "set_factor left out of the write permission" check_security_page_calls_are_granted
cp "$SRC_ACL" "$ACL"

# ---- fault 24: the PIN field filled in with a mask ----
# The usual way a field comes to be prefilled: "so that it shows a PIN is set".
plant "$SECURITY" "'id': 'hermes-sec-pin', 'class': 'cbi-input-password', 'value': ''," \
	"'id': 'hermes-sec-pin', 'class': 'cbi-input-password', 'value': st.pin_set ? '********' : ''," "fault 24"
repack_luci
expect_red "the PIN field prefilled" check_security_pin_fields_never_prefilled
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 25: a PIN left in its fields once it is sent ----
plant "$SECURITY" 'wipePin();' 'void 0;' "fault 25"
repack_luci
expect_red "the PIN left in its fields after it is sent" check_security_pin_fields_never_prefilled
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 26: the QR still on a page that was left ----
plant "$SECURITY" "window.addEventListener('pagehide', function () { held = null; codeIn = null; paint(); });" 'void 0;' "fault 26"
repack_luci
expect_red "the QR kept when the page is left" check_security_qr_shown_once
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 27: the secret kept in the tab's storage ----
# So that it survives the reload: the message mechanism the other pages use is the obvious place.
plant "$SECURITY" 'held = { secret: r.secret, png: r.qr_png_base64 };' "held = { secret: r.secret, png: r.qr_png_base64 }; flash.keep(r.secret, 'info');" "fault 27"
repack_luci
expect_red "the phone's secret kept in the tab's storage" check_security_qr_shown_once
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 28: a choice open that has no PIN behind it ----
plant "$SECURITY" "if (!ok) attrs.disabled = 'disabled';" 'void 0;' "fault 28"
repack_luci
expect_red "every factor open whatever exists" check_security_factor_needs_its_prerequisite
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 29: Save letting a disabled choice through ----
plant "$SECURITY" 'if (!allowed(f, st)) return fail(' 'if (false) return fail(' "fault 29"
repack_luci
expect_red "Save sending a factor the router could not honour" check_security_factor_needs_its_prerequisite
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 30: the page offering its controls outside the owner profile ----
plant "$SECURITY" 'else if (st.applies !== true)' 'else if (false)' "fault 30"
repack_luci
expect_red "the page offering controls in the root profile" check_security_page_offers_nothing_it_cannot_do
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 31: a key read with jshn's own loader ----
# What set_secret did until LuCI r13: json_load puts the whole message, the key included, on a
# `jshn` command line, and json_get_var exports it to every program started afterwards.
plant "$RPCD" 'value=$(msg_get value)' 'json_load "$MSG"; json_get_var value value' "fault 31"
repack_luci
expect_red "a key read with json_load" check_secret_never_returned
cp "$SRC_RPCD" "$RPCD"

# ---- fault 32: only reload_config, as until LuCI r14 ----
# Its first run after a boot keeps a copy and tells procd nothing, so the first factor chosen
# after a boot stayed out of the openwrt-mcp policies until a restart.
plant "$RPCD" 'if [ "$reload_tells" != 1 ] || [ ! -x "$RELOAD" ]; then' 'if false; then' "fault 32"
repack_luci
expect_red "the first choice after a boot announced by nobody" check_security_factor_never_outruns_what_exists
cp "$SRC_RPCD" "$RPCD"

# ---- fault 33: announced as well as reloaded, every time ----
# Once reload_config has its copy it tells procd itself, so a second announcement restarts the
# agent twice for one choice.
plant "$RPCD" 'if [ "$reload_tells" != 1 ] || [ ! -x "$RELOAD" ]; then' 'if true; then' "fault 33"
repack_luci
expect_red "one choice announced twice" check_security_factor_never_outruns_what_exists
cp "$SRC_RPCD" "$RPCD"

# ---- fault 34: a copy read from the md5 file being there, as until LuCI 0.21.5-r2 ----
# A file without a line for hermes (reload_config ran while /etc/config/hermes did not exist) then
# reads as a copy reload_config will compare, so nobody tells procd.
plant "$RPCD" '[ -n "$old_sum" ] && [ "$old_sum" != "$new_sum" ] && reload_tells=1' \
	'[ -f "$CONFIG_MD5" ] && [ "$old_sum" != "$new_sum" ] && reload_tells=1' "fault 34"
repack_luci
expect_red "an md5 file without a hermes line taken for a copy" check_security_factor_announced_when_reload_cannot_tell
cp "$SRC_RPCD" "$RPCD"

# ---- fault 35: a copy whose sum already matches taken as one reload_config will tell ----
plant "$RPCD" '[ -n "$old_sum" ] && [ "$old_sum" != "$new_sum" ] && reload_tells=1' \
	'[ -n "$old_sum" ] && reload_tells=1' "fault 35"
repack_luci
expect_red "a hermes sum that already matches taken for a change" check_security_factor_announced_when_reload_cannot_tell
cp "$SRC_RPCD" "$RPCD"

# ---- fault 36: a PIN saved with the factor at none, and nothing said about the factor ----
# The page as it was until 0.21.5-r2: "PIN saved", and the router went on refusing every change
# because the factor's own Save was never pressed.
plant "$SECURITY" "if (st.factor === 'none')" 'if (false)' "fault 36"
repack_luci
expect_red "a saved PIN that does not point at the factor's Save" check_security_pin_saved_points_to_the_factor
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 37: the package switch open with no factor in force ----
plant "$SECURITY" "if (!pkgOpen && st.packages !== 'official') pkgAttrs.disabled = 'disabled';" 'void 0;' "fault 37"
repack_luci
expect_red "the package switch open with no factor" check_security_packages_switch_needs_a_factor
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 38: the page sending the opt-in with no factor anyway ----
plant "$SECURITY" "if (want === 'official' && !hasFactor(st))" 'if (false)' "fault 38"
repack_luci
expect_red "the opt-in sent with no factor" check_security_packages_switch_needs_a_factor
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 39: the backend taking official with no factor ----
# The switch would then promise installs no start honours: with no factor no package policy is written.
plant "$RPCD" '	if [ "$packages" = official ]; then' '	if false; then' "fault 39"
repack_luci
expect_red "official accepted with no factor" check_security_packages_written_only_with_a_factor
cp "$SRC_RPCD" "$RPCD"

# ---- fault 40: any value taken for packages ----
# The init refuses to start on a value that is neither off nor official, so this saves a broken router.
plant "$RPCD" 'case "$packages" in off|official) ;; *) sec_refuse' 'case "$packages" in *) ;; ZZZ) sec_refuse' "fault 40"
repack_luci
expect_red "any packages value accepted" check_security_packages_written_only_with_a_factor
cp "$SRC_RPCD" "$RPCD"

# ---- fault 41: the status saying off whatever is set ----
plant "$RPCD" 'json_add_string  "packages" "$(sec_packages)"' 'json_add_string  "packages" "off"' "fault 41"
repack_luci
expect_red "the status not telling what packages is set to" check_security_packages_written_only_with_a_factor
cp "$SRC_RPCD" "$RPCD"

# ---- fault 42: set_packages left out of the write permission ----
plant "$ACL" '"chatgpt_logout", "set_packages",' '"chatgpt_logout",' "fault 42"
repack_luci
expect_red "set_packages left out of the write permission" check_security_page_calls_are_granted
cp "$SRC_ACL" "$ACL"

# ---- fault 43: an approver who could never approve accepted ----
plant "$RPCD" '		sec_allowed_ids | grep -qx "$id" || {' '		true || {' "fault 43"
repack_luci
expect_red "an approver outside the allowlist accepted" check_security_approver_chosen_only_from_the_allowed_ids
cp "$SRC_RPCD" "$RPCD"

# ---- fault 44: the status naming no approver whatever is set ----
plant "$RPCD" '	json_add_string  "approver" "$approver"' '	json_add_string  "approver" ""' "fault 44"
repack_luci
expect_red "the status not telling who approves" check_security_approver_chosen_only_from_the_allowed_ids
cp "$SRC_RPCD" "$RPCD"

# ---- fault 45: set_approver left out of the write permission ----
plant "$ACL" '"set_packages", "set_approver",' '"set_packages",' "fault 45"
repack_luci
expect_red "set_approver left out of the write permission" check_security_page_calls_are_granted
cp "$SRC_ACL" "$ACL"

# ---- fault 46: the page sends whatever the select holds ----
plant "$SECURITY" "if (want !== '' && choices.indexOf(want) < 0)" "if (false)" "fault 46"
repack_luci
expect_red "the page sends an id that is not allowed" check_security_approver_offered_only_from_the_allowed_ids
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 47: the endpoint depends on the llm-gateway switch ----
# Shown only while the switch is off, the field would be removed from UCI on the first save with
# it on, and the owner's endpoint gone when it is turned off again.
plant "$SETTINGS" "o.default = 'https://openrouter.ai/api/v1';" "o.default = 'https://openrouter.ai/api/v1'; o.depends('llm_gateway', '0');" "fault 47"
repack_luci
expect_red "the endpoint depends on the llm-gateway switch" check_llm_gateway_switch_leaves_the_endpoint_alone
cp "$SRC_SETTINGS" "$SETTINGS"

# ---- fault 48: the llm-gateway switch made a text field ----
plant "$SETTINGS" "s.option(form.Flag, 'llm_gateway'," "s.option(form.Value, 'llm_gateway'," "fault 48"
repack_luci
expect_red "the llm-gateway switch made a text field" check_llm_gateway_switch_leaves_the_endpoint_alone
cp "$SRC_SETTINGS" "$SETTINGS"

# ---- fault 49: Reset offered with nothing to clear ----
plant "$SECURITY" "if (!st.failed_tries) resetAttrs.disabled = 'disabled';" 'void 0;' "fault 49"
repack_luci
expect_red "Reset offered with nothing on record" check_security_failed_tries_shown_with_a_reset
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 50: a line the agent cannot read sent all the same ----
plant "$SECURITY" "if (bad !== undefined) return fail(" "if (false) return fail(" "fault 50"
repack_luci
expect_red "a bad host line sent" check_security_network_limits_offered_on_the_page
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 51: the hosts on the router not shown ----
plant "$SECURITY" "netHosts.value = (st.lan_allow || []).join('\\n');" 'void 0;' "fault 51"
repack_luci
expect_red "the hosts set not shown" check_security_network_limits_offered_on_the_page
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 52: open not warned about ----
plant "$SECURITY" "else if (st.agent_network === 'open')" 'else if (false)' "fault 52"
repack_luci
expect_red "open not warned about" check_security_network_limits_offered_on_the_page
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 53: no warning beside PIN ----
plant "$SECURITY" "r.value === 'pin' ? pinAlone : ''" "''" "fault 53"
repack_luci
expect_red "no warning beside PIN" check_security_pin_alone_is_warned
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 54: PIN alone in force and no alert ----
plant "$SECURITY" "'class': st.factor === 'pin' ? 'alert-message warning' : 'cbi-value-description' }," "'class': 'cbi-value-description' }," "fault 54"
repack_luci
expect_red "PIN alone in force with no alert" check_security_pin_alone_is_warned
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 55: any value taken for the agent's network ----
# The init refuses to start on anything but limited or open, so this saves a broken router.
plant "$RPCD" 'case "$network" in limited|open) ;; *) sec_refuse' 'case "$network" in *) ;; ZZZ) sec_refuse' "fault 55"
repack_luci
expect_red "any agent_network accepted" check_security_network_limits_written_only_as_the_agent_reads_them
cp "$SRC_RPCD" "$RPCD"

# ---- fault 56: any host taken ----
plant "$RPCD" 'if ! echo "$host" | grep -Eq "$SEC_LAN_ALLOW" || [ "$port" -lt 1 ] || [ "$port" -gt 65535 ]; then' 'if false; then' "fault 56"
repack_luci
expect_red "any host accepted" check_security_network_limits_written_only_as_the_agent_reads_them
cp "$SRC_RPCD" "$RPCD"

# ---- fault 57: a port past the last one taken ----
plant "$RPCD" ' || [ "$port" -gt 65535 ]; then' '; then' "fault 57"
repack_luci
expect_red "a port past 65535 accepted" check_security_network_limits_written_only_as_the_agent_reads_them
cp "$SRC_RPCD" "$RPCD"

# ---- fault 58: the list added to, not replaced ----
plant "$RPCD" 'set -- agent_network="$network" -lan_allow' 'set -- agent_network="$network"' "fault 58"
repack_luci
expect_red "the hosts added to the old list" check_security_network_limits_written_only_as_the_agent_reads_them
cp "$SRC_RPCD" "$RPCD"

# ---- fault 59: the status saying limited whatever is set ----
plant "$RPCD" 'json_add_string  "agent_network" "$(sec_agent_network)"' 'json_add_string  "agent_network" "limited"' "fault 59"
repack_luci
expect_red "the status not telling what is set" check_security_network_limits_written_only_as_the_agent_reads_them
cp "$SRC_RPCD" "$RPCD"

# ---- fault 60: a reset asked of a binary that has none ----
plant "$RPCD" '	if [ "$TRIES_COUNTED" != 1 ]; then' '	if false; then' "fault 60"
repack_luci
expect_red "a reset asked of an openwrt-mcp with no count" check_security_failed_tries_reset_through_openwrt_mcp
cp "$SRC_RPCD" "$RPCD"

# ---- fault 61: a failed reset answered ok ----
plant "$RPCD" '	if ! "$MCP_BIN" mfa reset "$SEC_CLIENT" >/dev/null 2>&1; then' '	"$MCP_BIN" mfa reset "$SEC_CLIENT" >/dev/null 2>&1; if false; then' "fault 61"
repack_luci
expect_red "a failed reset answered ok" check_security_failed_tries_reset_through_openwrt_mcp
cp "$SRC_RPCD" "$RPCD"

# ---- fault 62: set_network left out of the write permission ----
plant "$ACL" '"set_approver", "set_network",' '"set_approver",' "fault 62"
repack_luci
expect_red "set_network left out of the write permission" check_security_page_calls_are_granted
cp "$SRC_ACL" "$ACL"

# ---- fault 63: reset_tries left out of the write permission ----
plant "$ACL" '"set_network", "reset_tries",' '"set_network",' "fault 63"
repack_luci
expect_red "reset_tries left out of the write permission" check_security_page_calls_are_granted
cp "$SRC_ACL" "$ACL"

# ---- fault 64: a reset from outside the owner profile ----
sed '/^method_reset_tries() {/,/^}/s/sec_gate || return 0/sec_mcp_facts/' "$SRC_RPCD" > "$RPCD"
cmp -s "$SRC_RPCD" "$RPCD" && { echo "teeth-luci: fault 64 planted nothing" >&2; exit 1; }
repack_luci
expect_red "a reset outside the owner profile" check_security_refused_outside_the_owner_profile
cp "$SRC_RPCD" "$RPCD"

# ---- fault 65: the page with no floor under openwrt-mcp ----
LUCI_DEPENDS="luci-base hermes-agent" repack_luci
expect_red "the page with no floor under openwrt-mcp" check_security_failed_tries_reset_through_openwrt_mcp

# ---- fault 66: the bot's token handed to openwrt-mcp on its command line ----
plant "$RPCD" '	if ! printf '"'"'%s\n'"'"' "$tok" | "$MCP_BIN" owner-bot set >/dev/null 2>&1; then' '	if ! "$MCP_BIN" owner-bot set "$tok" </dev/null >/dev/null 2>&1; then' "fault 66"
repack_luci
expect_red "the bot's token on a command line" check_security_owner_bot_token_written_only_to_openwrt_mcp
cp "$SRC_RPCD" "$RPCD"

# ---- fault 67: the agent restarted with no chat bound ----
plant "$RPCD" '	[ "$OB_BOUND" = 1 ] || { sec_refuse "no chat is bound to the router'"'"'s bot yet: press Start on the link first"; return 0; }' '	:' "fault 67"
repack_luci
expect_red "owner_bot_done with no chat bound" check_security_owner_bot_token_written_only_to_openwrt_mcp
cp "$SRC_RPCD" "$RPCD"

# ---- fault 68: the status carries the bot's token ----
plant "$RPCD" '	json_add_string  "owner_bot_name" "$OB_NAME"' '	json_add_string  "owner_bot_name" "$(cat /etc/openwrt-mcp/owner-bot/token 2>/dev/null)"' "fault 68"
repack_luci
expect_red "the status holds the bot's token" check_security_owner_bot_token_written_only_to_openwrt_mcp
cp "$SRC_RPCD" "$RPCD"

# ---- fault 69: set_owner_bot left out of the write permission ----
plant "$ACL" '"set_owner_bot", "bind_owner_bot",' '"bind_owner_bot",' "fault 69"
repack_luci
expect_red "set_owner_bot left out of the write permission" check_security_page_calls_are_granted
cp "$SRC_ACL" "$ACL"

# ---- fault 70: the token left in its field after it was sent ----
plant "$SECURITY" "					botToken.value = '';" "" "fault 70"
repack_luci
expect_red "the token left in its field" check_security_owner_bot_token_never_filled_and_the_code_shown_once
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 71: the agent restarted before the chat is bound ----
plant "$SECURITY" "if (!s || !s.owner_bot_bound) return void window.setTimeout(ask, 3000);" "if (!s) return void window.setTimeout(ask, 3000);" "fault 71"
repack_luci
expect_red "the page restarts the agent before the chat is bound" check_security_owner_bot_token_never_filled_and_the_code_shown_once
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 72: the router's bot offered with an openwrt-mcp that has none ----
plant "$SECURITY" "if (st.owner_bot_supported) {" "if (true) {" "fault 72"
repack_luci
expect_red "the router's bot offered with no bot in openwrt-mcp" check_security_owner_bot_offered_only_with_a_bot_in_openwrt_mcp
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 73: the bot's failure passed on as openwrt-mcp told it ----
plant "$RPCD" '		*) OB_FAILURE=other ;;' '		*) OB_FAILURE=$v ;;' "fault 73"
repack_luci
expect_red "a failure told as text passed on" check_security_owner_bot_token_written_only_to_openwrt_mcp
cp "$SRC_RPCD" "$RPCD"

# ---- fault 74: the router's text set into the page as markup ----
plant "$SECURITY" "			[_('Unlock window'), E('span', {}, [ st.window ])]," "			[_('Unlock window'), E('span', {}, st.window)]," "fault 74"
repack_luci
expect_red "the router's text set as markup" check_security_page_puts_router_text_in_as_text
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 75: the bot's failure word shown as it came ----
plant "$SECURITY" "					[ BOT_FAILURES[st.owner_bot_failure] || BOT_FAILURES.other ]) : ''," "					[ st.owner_bot_failure ]) : ''," "fault 75"
repack_luci
expect_red "the bot's failure word shown as it came" check_security_page_puts_router_text_in_as_text
cp "$SRC_SECURITY" "$SECURITY"

# ---- fault 76: the page restarts the agent on binding though openwrt-mcp tells the router ----
plant "$RPCD" '	[ "$OB_TELLS" = 1 ] || sec_restart_agent; json_init; json_add_boolean "ok" 1; json_add_boolean "bound" 1; json_dump' '	sec_restart_agent; json_init; json_add_boolean "ok" 1; json_add_boolean "bound" 1; json_dump' "fault 76"
repack_luci
expect_red "the page restarts the agent on binding as well as the router" check_security_owner_bot_token_written_only_to_openwrt_mcp
cp "$SRC_RPCD" "$RPCD"

# ---- fault 77: the page restarts the agent on removal though openwrt-mcp tells the router ----
plant "$RPCD" '	[ "$OB_TELLS" = 1 ] || sec_restart_agent; json_init; json_add_boolean "ok" 1; json_add_boolean "configured" 0; json_dump' '	sec_restart_agent; json_init; json_add_boolean "ok" 1; json_add_boolean "configured" 0; json_dump' "fault 77"
repack_luci
expect_red "the page restarts the agent on removal as well as the router" check_security_owner_bot_token_written_only_to_openwrt_mcp
cp "$SRC_RPCD" "$RPCD"

# ---- fault 78: an openwrt-mcp that does not tell the router taken for one that does ----
plant "$RPCD" "owner_bot_tells_the_router' 2>/dev/null)\" = true ] && OB_TELLS=1" "owner_bot_tells_the_router' 2>/dev/null)\" = true ] || OB_TELLS=1" "fault 78"
repack_luci
expect_red "an openwrt-mcp that does not tell the router leaves the agent unrestarted" check_security_owner_bot_token_written_only_to_openwrt_mcp
cp "$SRC_RPCD" "$RPCD"

# ---- and green again, so the reds were the faults and not the harness ----
cp "$ROOT/package/luci-app-hermes/root/usr/share/rpcd/acl.d/luci-app-hermes.json" "$ACL"
repack_luci
if [ -z "${TEETH_LIST:-}" ] && ! run_gate; then
	echo "TEETH FAIL: the restored package is not green, so a fault was not undone"
	tail -20 "$TMP/gate.out"; exit 1
fi
[ "$FAULT_K" = 78 ] || { echo "TEETH FAIL: $FAULT_K faults planted, 78 expected; update the count with the faults"; exit 1; }
[ "$RAN" -ge 1 ] || { echo "TEETH FAIL: shard $SHARD ran no fault, so it measured nothing"; exit 1; }
echo "teeth-luci: $RAN of 78 faults on 38 checks (shard $SHARD), green restored"
