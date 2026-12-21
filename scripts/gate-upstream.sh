#!/bin/sh
# gate-upstream.sh -- the package carries the pinned upstream Hermes, as upstream locks it,
# without the parts the router package leaves out, and with everything upstream ships
# beside the wheel found where the package put it.
#
# Invariant (CLAUDE.md 17):
#
#   "hermes-agent is built from the upstream commit and archive checksum that
#   package/upstream/upstream.env pins, reports that version, ships every library at the
#   version upstream's uv.lock names at that commit, except those HERMES_LIBRARY_FIXES
#   carries newer, each at exactly its version, ships neither nemo-relay nor
#   pillow-heif, falls back to upstream's no-op Relay host without them, finds its bundled
#   skills and its English and Ukrainian locales under /usr/share/hermes-agent, carries no
#   optional skills and no browser driver, and
#   ships the platform plugins, Telegram among them."
#
# Why this reads the assembled TREE and not the .apk
#
# gate-package.sh already installs the .apk and proves it installs, runs and removes. What
# this gate asserts is about the contents, and scripts/teeth-upstream.sh has to be able to
# plant a fault in them; a tree copy is one `cp`, a faulted .apk is a second packaging
# run. The tree is laid over / of a real OpenWrt rootfs, so /usr/bin/hermes, its env
# fragment and the paths it names are exactly the ones a router has.
set -eu

CHECKS='check_upstream_pinned check_version_is_upstream check_versions_follow_lock check_excluded_absent check_relay_falls_back check_assets_resolve check_platform_plugins_ship check_install_state_named check_code_compiles_and_imports'

if [ "${1:-}" = "--selftest" ]; then
	n=0
	for c in $CHECKS; do echo "$c"; n=$((n + 1)); done
	[ "$n" -gt 0 ] || { echo "measured nothing" >&2; exit 1; }
	exit 0
fi

ROOT=$(cd "$(dirname "$0")/.." && pwd)
ARCH=${ARCH:-aarch64_generic}
RELEASE=${RELEASE:-25.12.4}
case "$ARCH" in
	x86_64) IMAGE=${ROOTFS_IMAGE:-openwrt/rootfs:x86-64-$RELEASE} ;;
	*)      IMAGE=${ROOTFS_IMAGE:-openwrt/rootfs:$ARCH-$RELEASE} ;;
esac
PLATFORM=${PLATFORM:-linux/$ARCH}
LINE=${LINE:-${RELEASE%%.*}.$(echo "$RELEASE" | cut -d. -f2)}
TREE=${TREE:-$ROOT/build/$LINE/$ARCH/tree}
UPSTREAM_ENV=${UPSTREAM_ENV:-$ROOT/package/upstream/upstream.env}

# A gate whose subject is gone must say so, not pass: a missing tree would otherwise lay
# nothing over the rootfs and every "not present" check would hold trivially.
if [ ! -f "$TREE/usr/bin/hermes" ] || [ ! -d "$TREE/usr/lib/hermes-agent/site-packages" ]; then
	echo "FAIL: measured nothing: no assembled tree at $TREE"
	echo "      build it: RELEASE=$RELEASE ./package/hermes-agent/build-in-container.sh $ARCH"
	exit 1
fi
. "$UPSTREAM_ENV"

# The archive the pin names, for the lock file. fetch.sh verifies its checksum, so the
# lock read below is upstream's at that commit and not whatever a cache holds.
ARCHIVE=$("$ROOT/package/upstream/fetch.sh")

echo "-- gate-upstream: $TREE on $IMAGE ($PLATFORM), pin $HERMES_VERSION $HERMES_COMMIT --"

# ---- 1. built from the pinned commit ----
# Host side: the recorded provenance must equal the pin, field by field.
REC="$TREE/usr/lib/hermes-agent/upstream"
[ -f "$REC" ] || { echo "FAIL [1/9] check_upstream_pinned: the package records no upstream at $REC"; exit 1; }
for kv in "version=$HERMES_VERSION" "wheel_version=$HERMES_WHEEL_VERSION" "tag=$HERMES_TAG" "commit=$HERMES_COMMIT" \
          "archive_sha256=$HERMES_TARBALL_SHA256" "excluded=$HERMES_EXCLUDE" \
          "library_fixes=$HERMES_LIBRARY_FIXES"; do
	grep -qxF "$kv" "$REC" || {
		echo "FAIL [1/9] check_upstream_pinned: $REC lacks '$kv'"; sed 's/^/      /' "$REC"; exit 1; }
done
echo "PASS [1/9] check_upstream_pinned"

# -i is load-bearing: without it `sh -s` reads an empty stdin, nothing runs, and the
# container exits 0 having checked nothing.
docker run -v "$ROOT/scripts/apk-retry.sh:/apk-retry.sh:ro" ${APK_CACHE:+-v "$APK_CACHE:/apk-cache"} --rm -i --platform "$PLATFORM" \
	-v "$TREE:/tree:ro" -v "$ARCHIVE:/archive.tar.gz:ro" \
	-e HERMES_VERSION="$HERMES_VERSION" -e HERMES_WHEEL_VERSION="$HERMES_WHEEL_VERSION" \
	-e HERMES_COMMIT="$HERMES_COMMIT" -e HERMES_EXCLUDE="$HERMES_EXCLUDE" \
	-e HERMES_LIBRARY_FIXES="$HERMES_LIBRARY_FIXES" \
	"$IMAGE" /bin/sh -s <<'CONTAINER'
. /apk-retry.sh  # apk retries a download the feed cut off; see the file
set -eu
fail() { echo "FAIL $1: $2"; exit 1; }
mkdir -p /var/lock /var/run /var/state
# A booted router's /tmp is a world-writable tmpfs with the sticky bit; this image's is a
# plain directory only root can write in. hermes-env keeps each user's folder there.
chmod 1777 /tmp
apk update -q >/dev/null 2>&1
apk add -q python3 bash >/dev/null 2>&1
cp -a /tree/. /
SITE=/usr/lib/hermes-agent/site-packages
export HERMES_HOME=/tmp/hermes-home
mkdir -p "$HERMES_HOME"
# Everything below runs through the launcher's own environment, so a variable the
# launcher forgets is a variable this gate misses too.
hpy() { ( . /usr/lib/hermes-agent/hermes-env; PYTHONPATH=$SITE PYTHONDONTWRITEBYTECODE=1 HERMES_DISABLE_LAZY_INSTALLS=1 python3 -c "$1" ); }

# ---- 2. the version is the pinned one ----
out=$(/usr/bin/hermes --version 2>&1) || { echo "$out"; fail "[2/9] check_version_is_upstream" "hermes --version exited non-zero"; }
echo "$out" | grep -q "v$HERMES_VERSION" || { echo "$out"; fail "[2/9] check_version_is_upstream" "hermes --version does not report v$HERMES_VERSION"; }
ls -d "$SITE/hermes_agent-$HERMES_WHEEL_VERSION.dist-info" >/dev/null 2>&1 || fail "[2/9] check_version_is_upstream" "no hermes_agent-$HERMES_WHEEL_VERSION.dist-info"
# Since 1.0 the version comes from the install stamp, and the stamp must name the pinned commit.
grep -q "\"commit\": \"$HERMES_COMMIT\"" "$SITE/install-stamp.json" 2>/dev/null || fail "[2/9] check_version_is_upstream" "install-stamp.json does not name $HERMES_COMMIT"
[ "$(ls -d "$SITE"/hermes_agent-*.dist-info | wc -l)" -eq 1 ] || fail "[2/9] check_version_is_upstream" "more than one hermes_agent dist-info"
echo "PASS [2/9] check_version_is_upstream"

# ---- 3. every library at uv.lock's version, or at the fix upstream.env carries ----
mkdir -p /tmp/src && tar xzf /archive.tar.gz -C /tmp/src
LOCK=$(ls /tmp/src/*/uv.lock)
python3 - "$SITE" "$LOCK" <<'PY' || fail "[3/9] check_versions_follow_lock" "see above"
import os, re, sys, tomllib
from pathlib import Path
site, lock = Path(sys.argv[1]), sys.argv[2]
canon = lambda n: re.sub(r"[-_.]+", "-", n).lower()
locked = {}
for p in tomllib.load(open(lock, "rb"))["package"]:
    locked.setdefault(canon(p["name"]), set()).add(p["version"])
fixes = {}
for item in os.environ.get("HERMES_LIBRARY_FIXES", "").split():
    name, sep, ver = item.partition("==")
    if not sep or not ver:
        print(f"      HERMES_LIBRARY_FIXES: {item!r} is not name==version"); sys.exit(1)
    fixes[canon(name)] = ver
bad = []
for name, ver in sorted(fixes.items()):
    # A fix at a version the lock already has fixes nothing and would hide that it is stale.
    if name not in locked or ver in locked[name]:
        bad.append(f"HERMES_LIBRARY_FIXES {name}=={ver} (lock: {', '.join(sorted(locked.get(name, []))) or 'absent'})")
shipped, at_fix, have = 0, 0, {}
for di in site.glob("*.dist-info"):
    meta = (di / "METADATA").read_text(errors="replace")
    name = canon(re.search(r"^Name: (.+)$", meta, re.M).group(1).strip())
    ver = re.search(r"^Version: (.+)$", meta, re.M).group(1).strip()
    # Not a library: hermes-agent itself, and openwrt-unlock, the package's own plugin (its
    # dist-info is the entry point upstream finds it by; build.sh writes it, uv.lock has no such name).
    if name in ("hermes-agent", "openwrt-unlock"):
        continue
    shipped += 1
    have[name] = ver
    if name in fixes:
        at_fix += 1
        if ver != fixes[name]:
            bad.append(f"{name} {ver}, where HERMES_LIBRARY_FIXES carries {fixes[name]}")
    elif ver not in locked.get(name, set()):
        bad.append(f"{name} {ver} (lock: {', '.join(sorted(locked.get(name, []))) or 'absent'})")
if shipped == 0:
    print("measured nothing: no dist-info in the tree"); sys.exit(1)
# Hermes's own exact pins must name what ships: a fix that moved a library but not the pin
# leaves metadata that contradicts the tree.
hermes = next(site.glob("hermes_agent-*.dist-info"))
pins = 0
for line in (hermes / "METADATA").read_text().splitlines():
    m = re.match(r"Requires-Dist:\s*([A-Za-z0-9_.-]+)(\[[^\]]*\])?\s*==\s*([^\s;,]+)\s*(;|$)", line)
    if not m or canon(m.group(1)) not in have:
        continue
    pins += 1
    if have[canon(m.group(1))] != m.group(3):
        bad.append(f"hermes-agent declares {m.group(1)}=={m.group(3)}, the package ships {have[canon(m.group(1))]}")
if pins == 0:
    print("measured nothing: hermes-agent declares no exact pin the package ships"); sys.exit(1)
for b in bad:
    print(f"      not the locked or fixed version: {b}")
if bad:
    sys.exit(1)
print(f"      {shipped} libraries: {shipped - at_fix} at their uv.lock version, {at_fix} at HERMES_LIBRARY_FIXES'; "
      f"{pins} exact pins of hermes-agent agree")
PY
echo "PASS [3/9] check_versions_follow_lock"

# ---- 4. nemo-relay and pillow-heif are not there ----
for name in $HERMES_EXCLUDE; do
	mod=$(echo "$name" | tr '-' '_')
	ls -d "$SITE/$mod" "$SITE/$mod"-*.dist-info "$SITE/$mod.libs" 2>/dev/null | grep -q . \
		&& fail "[4/9] check_excluded_absent" "$name is in the package"
done
# And nothing still declares a dependency the package does not satisfy, apart from the
# packages left out: an exclusion that dragged a third package's requirement down with it
# would show here, not at import time on a router.
python3 - "$SITE" "$HERMES_EXCLUDE" <<'PY' || fail "[4/9] check_excluded_absent" "see above"
import re, sys
from pathlib import Path
site, excluded = Path(sys.argv[1]), set(sys.argv[2].split())
canon = lambda n: re.sub(r"[-_.]+", "-", n).lower()
have = set()
for di in site.glob("*.dist-info"):
    m = re.search(r"^Name: (.+)$", (di / "METADATA").read_text(errors="replace"), re.M)
    have.add(canon(m.group(1).strip()))
if not have:
    print("measured nothing"); sys.exit(1)
hermes = next(site.glob("hermes_agent-*.dist-info"))
declared = set()
for line in (hermes / "METADATA").read_text().splitlines():
    if line.startswith("Requires-Dist:") and "extra ==" not in line:
        spec = line.split(":", 1)[1].strip()
        marker = spec.split(";", 1)[1] if ";" in spec else ""
        # A requirement for Windows or macOS alone (1.0's winrt bindings) is not one a router has.
        if re.search(r"""(sys_platform|platform_system)\s*==\s*['"](win32|Windows|darwin|Darwin)['"]""", marker) \
                and "linux" not in marker.lower():
            continue
        declared.add(canon(re.split(r"[\s\[<>=!~;(]", spec)[0]))
gone = {canon(e) for e in excluded}
missing_core = sorted(d for d in declared - have - gone
                      if d not in {"tzdata", "pywinpty", "pywin32", "concurrent-log-handler"})
if missing_core:
    print("      core dependencies missing beyond those left out:", " ".join(missing_core)); sys.exit(1)
if not gone <= declared:
    print("      the left-out names are not upstream core dependencies any more:", " ".join(sorted(gone - declared))); sys.exit(1)
PY
echo "PASS [4/9] check_excluded_absent"

# ---- 5. the Relay host falls back to upstream's no-op ----
out=$(hpy 'from agent.relay_runtime import HOST_REGISTRY, NoopRelayRuntime
h = HOST_REGISTRY.for_profile()
print(type(h).__name__)
assert isinstance(h, NoopRelayRuntime), type(h)' 2>&1) || { echo "$out" | tail -5; fail "[5/9] check_relay_falls_back" "the Relay host did not fall back"; }
echo "$out" | tail -1 | grep -qx NoopRelayRuntime || { echo "$out"; fail "[5/9] check_relay_falls_back" "unexpected host"; }
echo "PASS [5/9] check_relay_falls_back"

# ---- 6. skills and locales, and no optional skills ----
out=$(hpy 'from pathlib import Path
from hermes_constants import get_bundled_skills_dir, get_optional_skills_dir
from agent import i18n
share = Path("/usr/share/hermes-agent")
opt = Path(get_optional_skills_dir())
assert opt == share / "optional-skills", f"optional-skills resolves to {opt}"
assert not opt.exists(), f"optional-skills ships at {opt}; the package leaves it out for size"
langs = sorted(p.name for p in (share / "locales").iterdir())
assert langs == ["en.yaml", "uk.yaml"], f"locales ship {langs}, not exactly en.yaml and uk.yaml"
for name, path in (("skills", get_bundled_skills_dir()), ("locales", i18n._locales_dir())):
    assert Path(path) == share / name, f"{name} resolves to {path}, not {share / name}"
    assert any(Path(path).iterdir()), f"{name} at {path} is empty"
    print(name, path)
import yaml
en = yaml.safe_load(open(share / "locales" / "en.yaml"))
def first_leaf(d, pre=""):
    for k, v in d.items():
        if isinstance(v, dict):
            r = first_leaf(v, pre + k + ".")
            if r: return r
        elif isinstance(v, str) and "{" not in v:
            return pre + k, v
key, text = first_leaf(en)
got = i18n.t(key, lang="en")
assert got == text and got != key, f"t({key!r}) gave {got!r}, the catalogue says {text!r}"
print("t", key, "->", got)' 2>&1) || { echo "$out" | tail -5; fail "[6/9] check_assets_resolve" "see above"; }
echo "$out" | sed 's/^/      /'
echo "PASS [6/9] check_assets_resolve"

# ---- 7. the platform plugins ship, Telegram among them ----
out=$(hpy 'from hermes_cli.plugins import get_bundled_plugins_dir
from pathlib import Path
d = Path(get_bundled_plugins_dir())
manifests = sorted(d.glob("platforms/*/plugin.y*ml"))
names = [m.parent.name for m in manifests]
print(len(manifests), "platform plugins in", d)
assert "telegram" in names, names' 2>&1) || { echo "$out" | tail -5; fail "[7/9] check_platform_plugins_ship" "see above"; }
echo "      $out"
echo "PASS [7/9] check_platform_plugins_ship"

# ---- 8. start-up reads no install state the agent can write ----
# Since 1.0 upstream's start puts the environment named in $HERMES_HOME/installs/<key>/facts.json
# first on sys.path unless the launcher names an install-state folder; $HERMES_HOME is the agent's
# own, so without the name the agent could shadow root's code at the next start. The launcher's
# environment (hermes-env, which /usr/bin/hermes sources for the gateway too) must name one that
# is the running user's own, outside HERMES_HOME, in a /tmp that is root's and sticky (or the
# user's own, as in the gateway's sandbox).
out=$(hpy 'import os, stat
from pathlib import Path
import pm
from pm.environments import named_install_state_dir, install_state_dir
root = Path(pm.__file__).resolve().parent.parent
named = named_install_state_dir()
assert named is not None, "the launcher names no install-state folder"
state = install_state_dir(root)
home = Path(os.environ.get("HERMES_HOME", "/srv/hermes")).resolve()
assert state.resolve() != home and home not in state.resolve().parents, f"install state {state} is inside HERMES_HOME"
st = state.lstat()
assert stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o700, f"{state} is not a 0700 folder of this user"
pt = state.parent.lstat()
assert stat.S_ISDIR(pt.st_mode) and (pt.st_uid == os.getuid() or (pt.st_uid == 0 and pt.st_mode & stat.S_ISVTX)), f"{state.parent} is shared and not sticky"
print(state)' 2>&1) || { echo "$out" | tail -5; fail "[8/9] check_install_state_named" "see above"; }
grep -q '^\. /usr/lib/hermes-agent/hermes-env' /usr/bin/hermes || fail "[8/9] check_install_state_named" "the launcher does not source hermes-env"
# A link planted where root's folder belongs is replaced by a folder of root's own, and what it
# pointed at is left alone.
rm -rf /tmp/hermes-install-state-0 && mkdir -p /tmp/gate-planted && ln -s /tmp/gate-planted /tmp/hermes-install-state-0
( . /usr/lib/hermes-agent/hermes-env ) >/dev/null 2>&1 || fail "[8/9] check_install_state_named" "a planted link refused root's start instead of being replaced"
[ ! -L /tmp/hermes-install-state-0 ] && [ -d /tmp/hermes-install-state-0 ] && [ -d /tmp/gate-planted ] \
	|| fail "[8/9] check_install_state_named" "a link planted as root's install-state folder was not replaced by a folder"
rm -rf /tmp/gate-planted; rm -rf /tmp/hermes-set-aside.*
# Any other user cannot move an entry aside, so a link where its folder belongs refuses its start;
# root, making the agent's folder before a drop, moves the link aside and makes a real one.
# The agent's user where the package made it, else nobody (the core suite's image has no hermes).
agent=hermes; id -u "$agent" >/dev/null 2>&1 || agent=nobody
huid=$(id -u "$agent")
rm -rf "/tmp/hermes-install-state-$huid" && mkdir -p /tmp/gate-planted && ln -s /tmp/gate-planted "/tmp/hermes-install-state-$huid"
if /usr/bin/python3 -I -B /usr/libexec/hermes-drop "$agent" /bin/sh -c '. /usr/lib/hermes-agent/hermes-env' >/dev/null 2>&1; then
	fail "[8/9] check_install_state_named" "a link planted as the agent's folder did not refuse the agent's own start"
fi
made=$(sh -c '. /usr/lib/hermes-agent/hermes-env; hermes_install_state_for "$1"' sh "$agent" 2>/dev/null) \
	&& [ "$made" = "/tmp/hermes-install-state-$huid" ] && [ ! -L "$made" ] \
	&& [ -n "$(find "$made" -maxdepth 0 -type d -user "$agent" -perm 0700)" ] && [ -d /tmp/gate-planted ] \
	|| fail "[8/9] check_install_state_named" "root did not replace a link planted as the agent's folder with the agent's own"
rm -rf /tmp/gate-planted; rm -rf /tmp/hermes-set-aside.*
# Python's per-user site (HOME is the agent's data directory) is never read: a usercustomize.py
# left there would run before upstream's code and the unlock plugin at the next start.
uh=$(mktemp -d)
pyv=$(python3 -c 'import sys; print("python%d.%d" % sys.version_info[:2])')
mkdir -p "$uh/.local/lib/$pyv/site-packages"
echo 'open("/tmp/gate-usersite-ran", "w").close()' > "$uh/.local/lib/$pyv/site-packages/usercustomize.py"
rm -f /tmp/gate-usersite-ran
HOME="$uh" /usr/bin/hermes --version >/dev/null 2>&1 || true
[ ! -e /tmp/gate-usersite-ran ] || { rm -rf "$uh" /tmp/gate-usersite-ran; fail "[8/9] check_install_state_named" "a usercustomize.py in the user's site directory ran at start"; }
rm -rf "$uh"
echo "      $out"
echo "PASS [8/9] check_install_state_named"

# ---- 9. upstream's code compiles on this Python, and every module our files use imports ----
# Upstream allows Python up to 3.14 and the router runs 3.13: a module written for 3.14 alone
# would fail at the first turn that reaches it, not at start. And the modules our helpers,
# the unlock plugin and the gates import move between releases (1.0 moved most of tools/).
bad=$(python3 - "$SITE" <<'PY'
import py_compile, sys
from pathlib import Path
site = Path(sys.argv[1]); bad = []
for top in ("agent", "cron", "gateway", "hermes_cli", "pm", "plugins", "providers", "terminal_backends", "tools"):
    for f in sorted((site / top).rglob("*.py")):
        try:
            compile(f.read_bytes(), str(f), "exec", dont_inherit=True)
        except SyntaxError as exc:
            bad.append(f"{f.relative_to(site)}:{exc.lineno}: {exc.msg}")
print("\n".join(bad))
PY
) || fail "[9/9] check_code_compiles_and_imports" "the compile sweep did not run"
[ -z "$bad" ] || { echo "$bad" | head -20; fail "[9/9] check_code_compiles_and_imports" "$(echo "$bad" | wc -l) upstream files do not compile on $(python3 -V)"; }
out=$(hpy 'import importlib
for m in ("tools.toolsets", "tools.deferral", "tools.mcp.manager", "tools.mcp.transport",
          "tools.mcp.handlers", "tools.builtin.files.tool", "terminal_backends.local",
          "hermes_cli.model_switch", "hermes_cli.model_switch_providers", "hermes_cli.config",
          "hermes_cli.providers", "hermes_cli.auth", "hermes_cli.plugins", "pm.environments",
          "agent.models_dev", "agent.relay_runtime", "gateway.run", "cron.scheduler", "yaml"):
    importlib.import_module(m)
print("modules import")' 2>&1) || { echo "$out" | tail -5; fail "[9/9] check_code_compiles_and_imports" "see above"; }
echo "      $out"
echo "PASS [9/9] check_code_compiles_and_imports"
echo "gate-upstream: all 9 checks passed"
CONTAINER
