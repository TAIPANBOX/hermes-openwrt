#!/bin/sh
# Build the hermes-agent package inside the OpenWrt release it targets, then package it.
#
# Two containers, each doing the one thing it is right for:
#
#   openwrt/rootfs:<arch>-<release>   assembles the tree. It has the exact CPython and
#                                     the exact musl the router has, so pip resolves the
#                                     same wheels the router would.
#   alpine:edge                       runs `apk mkpkg`. apk v3 is the only writer of the
#                                     package format, and OpenWrt's own rootfs ships
#                                     apk-tools without mkpkg, so the writer has to come
#                                     from somewhere. alpine:edge is 8 MB; the OpenWrt
#                                     SDK, the other way to get it, is 241 MB.
#
# OpenWrt publishes its OCI platform string as the package architecture, so the images
# need --platform linux/<apk-arch>. Plain linux/arm64 finds no manifest at all.
set -eu

ARCH=${1:-aarch64_generic}
RELEASE=${RELEASE:-25.12.4}
# 25.12 only (2026-09-25). The 24.10 line, its opkg packages and its feed were dropped;
# the last build that could make them is in git history before that date.
case "$RELEASE" in
	25.*) ;;
	*) echo "$0: RELEASE=$RELEASE is not built any more; this package is for OpenWrt 25.12" >&2; exit 1 ;;
esac
# The upstream version, commit and exclusions come from one file; see package/upstream/.
. "$(cd "$(dirname "$0")/../upstream" && pwd)/upstream.env"
# r2: the init script learned to read the telegram section, refuse the four ways a
# Telegram setup cannot work, and hand the token over as an environment variable.
#
# r3: and then it learned to start at all. r1 and r2 both passed `--toolsets` to
# `hermes gateway run`, which does not accept it, so the service died at argument
# parsing on every router. r2 reached the published feed, so this is a new revision
# rather than a rebuild of that one: apk and opkg decide what to upgrade by version,
# and a router already holding a broken r2 would never be offered a fixed one.
#
# r4: the two defects the first hardware run found (#1): bash is a dependency, and the
# key is read by /usr/sbin/hermes-gateway at exec time instead of sitting in procd's
# environment, where `ubus call service list` printed it. Both landed on main on
# 2026-09-13 as r3 and the feed was never republished, so the feed kept serving the
# r3 built on 2026-09-08, without either fix. Found on 2026-09-15 on a fresh install
# from the feed: the key in the service table, the wrapper absent. Same lesson as r3:
# a fix that keeps the version string is a fix nobody is offered.
#
# r5: r4 declared bash on aarch64_generic and x86_64 but NOT on aarch64_cortex-a53,
# the one label every GL.iNet MediaTek box actually installs. The relabelled copy below
# was a second mkpkg call carrying its own copy of the depends string, and the r3 fix
# edited only the first. CI installs the generic and x86_64 packages and never the
# relabelled one, so nothing could notice. Measured on a cortex-a53 router on 2026-09-15: r4
# installed, `bash` absent. Now one string feeds both calls, and the relabelled package
# is diffed against the primary before it is accepted.
#
# r7: the init learned a profile option (assistant/admin) that governs
# agent.disabled_toolsets; set-toolsets.py, hermes-agent.init and hermes-gateway all
# changed. See CLAUDE.md's profiles invariant.
#
# r8: admin became the default profile; assistant tells the agent it has no shell;
# max_turns caps the model calls with tools in one turn at 20 (UCI); upstream adds one
# call without tools to sum up when a turn reaches it.
#
# r9: further providers from UCI `provider` sections, offered by /model per chat;
# the anthropic extra for upstream's native Anthropic provider; hermes-login chatgpt.
#
# r10: hermes-login chatgpt --logout, for the settings page's sign-out.
#
# 0.21.5-r1: upstream Hermes 0.21.5 (tag v2026.9.24), built from the pinned commit's
# archive rather than PyPI, which stops at 0.19.0; dependency versions from upstream's
# uv.lock; nemo-relay and pillow-heif left out; skills and locales (and, until 1.0,
# the MCP catalogue) under /usr/share/hermes-agent. The revision restarts at 1 with the new version.
#
# 0.21.5-r2: the main model is written as a named `uci` entry in `providers`, not as
# upstream's bare `custom`, so a model picked with /model's buttons keeps the main key.
#
# 0.21.5-r3: the agent no longer runs as root unless its profile says so. A user and group
# hermes are created at install; the gateway and every tool it starts run as that user,
# dropped to by /usr/libexec/hermes-drop after the wrapper (still root) has applied the
# memory ceiling and read the key files; profile owner is the new default, and it reaches
# the router only through openwrt-mcp, which this package now depends on and wires up
# (client hermes-main, its policies, the second factor from hermes.security). root is the
# old admin, kept as an explicit, warned choice.
#
# 0.21.5-r4: the Hermes-side half of the unlock. A plugin, openwrt-unlock, ships in
# site-packages (so it is root's and the agent cannot rewrite it), is enabled in the owner
# profile by the same bridge that writes the rest of config.yaml, and takes /unlock and /lock
# in Telegram: it deletes the message, asks openwrt-mcp, answers only the outcome, and keeps
# the PIN or code from the model, the conversation and the logs. A scheduled job cannot
# change the router even while an unlock is open.
#
# 0.21.5-r5: what a QEMU OpenWrt with no /srv and a Brume 2 on Telegram showed on 2026-10-02.
# The init made a missing /srv closed to everyone but root (a boot's umask is 077), so the
# agent's user could not enter it and the start was refused as "cannot write"; parents are now
# made 0755 and the data directory 0700, an existing parent is left alone, and one the agent
# cannot enter is named. The plugin remembers the window the daemon said it opened and, through
# pre_llm_call, adds one line to the owner's next message while it is open, so an agent that
# asked for /unlock does not go on asking after it was given; the line goes again on /lock, a
# lockout or the end of the window, in the history the request replays too. The config file's
# enrolment commands are the two-step form the README gives.
#
# 0.21.5-r6: hermes-usb moves the data directory to a USB stick and back (status, move
# <partition> [--format], back), and the init will not start when the data belongs on a stick
# that is not mounted, rather than start empty on the router's own storage.
#
# 0.21.5-r7: an upgrade no longer switches the start at boot back on; only an install does.
#
# 0.21.5-r8: an endpoint on the LAN starts. The wrapper exports CUSTOM_BASE_URL equal to the UCI
# endpoint, so upstream's bare `custom` (its auxiliary clients) resolves there with the main key
# instead of falling to OpenRouter's default with none; the preflight keeps a .env off it.
#
# 0.21.5-r9: the agent can ping. BusyBox's ping opens a raw socket, which only root may, and the
# agent runs as `hermes` since r3, so every ping it ran answered "permission denied" and a
# network diagnosis failed at its first command (a clean install on a Flint 2, 2026-10-08).
# iputils-ping, from OpenWrt's own feed, installs /usr/bin/ping setuid root, which comes before
# BusyBox's /bin/ping on the service's PATH. And `hermes` run from a shell is held to
# HERMES_DISABLE_LAZY_INSTALLS like the gateway: one `hermes chat` had pip-installed boto3 on flash.
#
# 0.21.5-r10: what a person writing to the bot on a Flint 2, a Brume 2 and a Beryl AX found on
# 2026-10-08, all in the bridge (set-toolsets.py), so it holds at every start:
#   - upstream's tool search is off (tools.tool_search.enabled 'off') where the operator set
#     nothing: it deferred every MCP tool, the models never saw openwrt-mcp's and looped on `uci`
#     in the terminal; with it off the agent called mcp__openwrt__uci_apply;
#   - openwrt-mcp's exec and wg_new_client are kept from the model in every profile, beside the
#     unlock tools, and the owner note sends diagnostics (ping, traceroute, nslookup) to the
#     agent's own terminal: offered exec, three model setups pinged through it and reported
#     "blocked by policy"; an entry r3 to r9 wrote, pasted by hand, is still adopted;
#   - the owner note says a UCI section name holds only letters, digits and underscores (a
#     readable name goes in `option name`), a port forward is a firewall `redirect`, not a `rule`,
#     and a change is read back with uci_get before the owner is told what the router holds.
#
# 0.21.5-r11: the agent may read wireless and the whole of network through uci_get, so it can set
# up a guest Wi-Fi (on 2026-10-08 an agent on a Beryl AX could not, refused a read of wireless),
# but only from an openwrt-mcp that reports uci_get_redacts_credentials, which replaces every
# secret option (Wi-Fi keys, WireGuard private and preshared keys, passwords, RADIUS secrets) with
# '<redacted>' in every answer. The init asks `openwrt-mcp status` at every start and keeps the
# narrow grants, with one line in the log, when the key is missing or a daemon from before an
# upgrade is still the one serving. An open unlock window changes settings, the VPN and services
# only: ubus_call on named methods (no rpcd file object, no sysupgrade, no reboot, no uci over
# ubus), and a change policy is written at all only for an openwrt-mcp that reports
# uci_apply_refuses_code_exec (0.5.0.3), which refuses a firewall include, a dnsmasq dhcpscript
# and every other setting that runs code. The package depends on openwrt-mcp>=0.5.0.3, the first
# version with both keys, so an upgrade cannot pair this init with an older daemon.
#
# 0.21.5-r12: a scheduled job's agent is told what its profile is, as a chat's always was. Upstream
# builds a cron agent with no ephemeral system prompt, so the note in agent.system_prompt never
# reached one: on a Flint 2 running r11 a one-off job asked why the internet was slow never pinged,
# the line sending diagnostics to the terminal being absent, and the other owner rules with it. The
# bridge now also writes the note into platform_hints.cron, upstream's own addition to the system
# prompt of the agent whose platform is cron, which the gateway never reads, so a chat still gets
# the note once. The operator's own text there is kept, and root takes the note out again.
#
# 0.21.5-r13: the owner may let the agent install packages from the official OpenWrt feed, an opt-in
# (hermes.security.packages=official, off unless set; any other value refuses the start). The init
# writes a package policy, apk_add asking the same factor as the change policies, only when the
# owner opted in, a factor is set, and the openwrt-mcp serving reports apk_add_official_feed_only
# (0.5.0.4, whose apk_add installs from the official feeds in distfeeds.list only and refuses a
# link, a path, a flag or a package file); one line in the log says why when an opt-in cannot be
# honoured. The gateway is told what was written (HERMES_OPENWRT_PACKAGES), and the model is offered
# apk_add, with a sentence in the owner note on how to use it, only then; otherwise it is hidden.
#
# 0.21.5-r14: a service's state and a package's settings are reads. On a Flint 2 running r13 the
# agent installed and started three services and could not confirm any ran (rc.list and service.list
# refused) nor read what it installed (uci_get of /etc/config/transmission refused). rpcd's rc.list
# (per init script: start and stop priority, enabled, running) joins the ubus reads; procd's
# service.list, whose answer is every service's command line and environment, never does. From an
# openwrt-mcp that reports uci_get_redacts_credentials, uci_get covers every config ('*'), so a
# package's own config is read with its secrets '<redacted>'; from one that does not, the narrow
# list as before. The owner note says where each is read, and that a start is not confirmed until
# rc list says the service runs.
#
# 0.21.5-r15: the agent's own tools read no router secret. A router keeps secrets in files every
# user may read (/etc/config/wireless is 0644 from first boot and libuci keeps the mode on commit;
# hostapd's runtime file in /var/run holds the passphrase too), and the owner profile's terminal,
# file and search tools, running as hermes, opened them past openwrt-mcp's redaction (a Flint 2,
# 2026-10-22, read-only). The gateway of the owner and assistant profiles now runs inside ujail,
# OpenWrt's own sandbox, through /usr/libexec/hermes-jail: /bin, /sbin, /lib and /usr read-only, a
# few files of /etc, the data directory and a /tmp of its own; no /etc/config, /overlay, /var or
# ubus. The network is the router's, so diagnostics work as before, and the router is still read
# and changed through openwrt-mcp. A sandbox that cannot be built stops the start.
# 0.21.5-r16: a high-impact change waits for the owner's approval of that one change. openwrt-mcp
# 0.5.0.5 holds a port opened to the internet, the firewall weakened, VPN routing, DNS or the time
# servers changed, an open Wi-Fi into a trusted network, a guard service stopped or a reboot, inside
# the unlock window or out of it, until the owner approves it from Telegram with the PIN and an app
# code, against the hash of the card the bot sent; what only a person may do is refused. The init
# pairs a second client, hermes-main-owner, whose token the wrapper hands to the gateway alone and the
# unlock plugin takes out of the environment as it loads; /unlock and approvals go through it, so
# the agent's own token can no longer spend the owner's tries. The approver is
# hermes.security.approver_id, or the one Telegram id allowed when only one is.
# 0.21.5-r18: an OpenAI API key works as the main model. On api.openai.com (and its data-residency
# hosts) the bridge writes the Responses API, which upstream uses there and on which OpenAI's current
# models take tools, and the preflight expects it; until r17 it wanted chat completions and refused
# every start with that endpoint. A ChatGPT subscription signed in beside it is untouched.
# 0.21.5-r19: the security updates of eleven libraries, with Hermes still at 0.21.5. Advisories
# published after the pinned commit (OSV, 2026-10-28) touch anyio, certifi, httpcore2, httpx2, mcp,
# opentelemetry-api, pillow, pyjwt and urllib3 here and tornado in the Telegram add-on; each ships at
# the version upstream's own lock moved to by v0.22.5 (mcp-types with mcp), named in upstream.env's
# HERMES_LIBRARY_FIXES. Every later Hermes needs Python 3.14, which OpenWrt 25.12 does not ship.
# 0.21.5-r20: the main model can come from llm-gateway, the router's own gateway to the model servers
# in the house (hermes.main.llm_gateway, off unless set): the init pairs a client named hermes with it,
# keeps that client's key in a root-only file and points the agent at the gateway's loopback port, and
# leaves base_url and key_file as the owner set them. CLAUDE.md, invariant 27.
# 0.21.5-r21: the agent's own connections are limited, with no step for the owner: the internet, DNS,
# openwrt-mcp, llm-gateway and the endpoints UCI names, and not SSH, LuCI or other services of the
# router, other hosts of the house or the tailnet. A table of its own that hermes-net writes from UCI
# and loads with nft before anything of the agent starts; hermes.security.agent_network=open turns it
# off and `list lan_allow` adds a host. CLAUDE.md, invariant 28.
# 0.21.5-r22: the owner hears in the chat when tries that did not come through it reach a delay, once
# per delay, read from the listing the plugin already asks for (action_list's throttle, openwrt-mcp
# 0.5.0.8), in upstream's language setting; the shipped file says the lockout is the first of waits
# that grow; two comments no longer say router_mcp_url can be emptied. CLAUDE.md, invariant 29.
# 0.21.5-r23: built and gated beside openwrt-mcp 0.5.0.9, whose daemon is two parts: the listener the
# agent talks to runs as the account openwrt-mcp with no capability, and the root helper that decides
# and acts has no network socket (G3.14). Nothing of the agent changes; the release moves so the feed
# carries the pair as gated together. CLAUDE.md, invariant 30.
# 0.21.5-r24: once openwrt-mcp's own bot (0.5.0.10, owner_approves_past_the_listener) has a chat bound,
# the init writes approvals on, pairs no owner's client and tells the gateway the owner approves in the
# router's chat; a router with no bot bound keeps r23's path. Gated beside openwrt-mcp 0.5.0.10.
# 0.21.5-r25: with the router's own bot bound, the agent tells the owner a held change's card has come
# to the router's chat (tap Approve, then the PIN and the code) and that /unlock does not approve it;
# the init restarts the agent on openwrt-mcp's event openwrt-mcp.owner_bot, so binding the chat or
# removing the bot reaches the agent with the page closed (on a Flint 2, 2026-11-08). Gated beside
# openwrt-mcp 0.5.0.11.
# 0.21.5-r26: every thread the agent starts gets a 4 MiB stack (hermes-start, run by the launcher in
# front of upstream's main.py). On musl's default of 128 KiB every turn that needed a tool died with
# SIGSEGV, in a chat and in a scheduled job, on a Beryl AX with OpenWrt 25.12.6 (2026-11-22).
# CLAUDE.md, invariant 33.
# 0.21.5-r27: Anthropic's own API (https://api.anthropic.com/v1) works as the main provider: the bridge
# writes Anthropic's native Messages protocol for that host, as upstream picks it, and the preflight
# requires it. r25 and r26 refused every such start (2026-11-22). CLAUDE.md, invariant 34.
# 0.21.5-r28: netryx, the traffic console on the same router, may ask the agent a question that can only
# read (hermes.api, off unless set, owner profile only): one route on 127.0.0.1, a key only root reads,
# openwrt-mcp's reads alone even inside an open window, 10 an hour and 0.50 USD a day, the answer back to
# the caller and never to Telegram; a question on Anthropic's API is charged its model's price (#103,
# #104, Flint 2 2026-11-23). CLAUDE.md, invariant 37.
# 0.21.5-r29: hermes.main.api_mode names the protocol of an endpoint whose host does not say it (a gateway
# in front of Anthropic's API on the router's loopback), handed on as upstream's own transport and
# model.api_mode; upstream decides what it takes, and a mode the host overrides stops the start (Flint 2
# 2026-12-05). CLAUDE.md, invariant 38.
# r1 (1.1.1): upstream Hermes v1.1.1.
# r2: config.yaml carries upstream's schema version, so its migrations run again; a file earlier packages
# wrote without one is brought up to date once (Flint 2, 2026-12-25).
PKGREL=${PKGREL:-2}

# What the package needs from the OpenWrt feed. Declared once, used by every mkpkg call
# in this file: two copies of this list is how r4 shipped without bash on one arch.
# bash is not optional: Hermes runs its terminal tool through bash builtins
# (tools/environments/local.py), and on busybox ash every command fails with
# "builtin: not found" while the model reports the box as broken.
#
# openwrt-mcp is the router-side half of the owner profile: the agent reads and changes the
# router only through it. It is not in OpenWrt's feed. Ours is built from the companion
# branch with that repository's own mkapk.sh (scripts/build-openwrt-mcp.sh) and the feed
# carries it beside this package. Its floor, 0.5.0.3 (r11), is the first version whose uci_get
# redacts every secret option and whose uci_apply refuses every change that runs code, and says
# both in `status`; the init grants the wide reads and writes a change policy only on those
# words, and the floor keeps an upgrade from leaving an older one in place. Since r13 the floor is
# 0.5.0.4, the first whose apk_add installs from the official feeds only and says so in `status`
# (apk_add_official_feed_only), which the init asks for before it writes the package policy. Since
# r16 it is 0.5.0.5, the first that holds high-impact changes for the owner's approval and refuses
# the agent's client its own unlock (actions_held_for_approval), without which the init writes no
# change policy. Since r22 it is 0.5.0.8, whose failed tries outlive a restart, whose action_list
# gives the owner's client the throttle the plugin reads, and whose `mfa reset` the Security page
# calls (second_factor_throttle_persisted).
#
# iputils-ping is what lets the agent, running as `hermes`, ping at all (r9, above). procd-ujail is
# the sandbox the gateway runs in (r15, above); it is in OpenWrt's stock images, and named so an
# image without it gets it rather than an agent that will not start.
# firewall4 brings nft and the kernel's fib match, which the agent's network limits are made of (r21);
# it is in OpenWrt's stock images, and named for the same reason.
DEPENDS="python3 python3-pip ca-bundle bash ffmpeg ffprobe ripgrep openwrt-mcp>=0.5.0.8 iputils-ping procd-ujail firewall4"

SRC=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$SRC/../.." && pwd)
# Keyed by release line as well as architecture. Both lines build an x86_64 tree and
# they are NOT interchangeable (Python 3.11 against 3.13), so a shared directory means
# the second build silently destroys the first and the feed then ships whichever ran
# last under both names.
LINE=${RELEASE%%.*}.$(echo "$RELEASE" | cut -d. -f2)
WORK="$ROOT/build/$LINE/$ARCH"

case "$ARCH" in
	x86_64) IMAGE="openwrt/rootfs:x86-64-$RELEASE" ;;
	*)      IMAGE="openwrt/rootfs:$ARCH-$RELEASE" ;;
esac

ALPINE=${ALPINE:-alpine@sha256:020dfcbaaf4cc1078bf2d9c7ba31a8466e334061dcd2f248001d68f79e52c000}
OUT="hermes-agent-$HERMES_VERSION-r$PKGREL.apk"

rm -rf "$WORK"
mkdir -p "$WORK"

# On the host: the rootfs has no curl, and the checksum is checked before any byte of
# the archive reaches the build.
ARCHIVE=$("$ROOT/package/upstream/fetch.sh")

echo "==> assembling the tree inside $IMAGE (hermes-agent $HERMES_VERSION, $HERMES_COMMIT)"
docker run -v "$ROOT/scripts/apk-retry.sh:/apk-retry.sh:ro" ${APK_CACHE:+-v "$APK_CACHE:/apk-cache"} --rm -i --platform "linux/$ARCH" \
	-v "$SRC:/src:ro" -v "$WORK:/work" \
	-v "$ROOT/package/upstream:/upstream-src:ro" -v "$ARCHIVE:/upstream/archive.tar.gz:ro" \
	"$IMAGE" /bin/sh -s <<CONTAINER
. /apk-retry.sh  # apk retries a download the feed cut off; see the file
set -eu
# python3 is the meta package; python3-pip brings the resolver. Both are in the release
# feed, so this needs no third-party repository. A bare rootfs image has no /var/lock.
mkdir -p /var/lock /var/run /var/state
apk update -q
apk add -q python3 python3-pip
UPSTREAM_ARCHIVE=/upstream/archive.tar.gz EXTRAS="${EXTRAS:-cron,mcp,anthropic}" \\
	/src/build.sh "$ARCH" /work/tree
CONTAINER

# The tree is written by root inside the container. On Docker Desktop the host sees it
# as the invoking user and nothing more is needed; on a Linux CI runner it stays
# root-owned, and anything that later edits the tree (teeth.sh, a local experiment)
# fails with "Permission denied" only there. Hand it back before leaving the container.
docker run --rm -i --platform "linux/$ARCH" -v "$WORK:/work" "$IMAGE" \
	chown -R "$(id -u):$(id -g)" /work 2>/dev/null || true


# macOS puts a .DS_Store into any directory Finder or Spotlight touches, and it can
# appear between apk reading the file list and apk writing the contents. The package
# then installs on the router and fails with a bare "file integrity error", which reads
# like a corrupt download rather than a stray 6 kB file. Sweep them before packaging.
find "$WORK/tree" -name .DS_Store -delete 2>/dev/null || true

echo "==> packaging with apk mkpkg"
# The scripts are written here rather than shipped as files because they are three lines
# each and belong next to the metadata that references them.
# One fragment, two scripts. apk runs post-upgrade, not post-install, when it replaces an
# installed version, and runs nothing at all if there is no such script: the r2 -> r3 upgrade
# on 2026-10-01 left a router with the new files and no hermes user. The fragment is
# idempotent, which is what an upgrade needs of it.
cat > "$WORK/account.sh" <<'ACCOUNT'
mkdir -p /etc/hermes-agent
chmod 0700 /etc/hermes-agent
# The account the gateway and its tools run as (profiles owner and assistant). OpenWrt's
# own helpers, so the entries are written the way every other package's are: a group with
# the next free id, a user of the same id when that is free, a locked password field and no
# login shell. Home is the default data directory; UCI can put the data elsewhere, and
# hermes-drop then uses that as HOME. An upgrade and a reinstall find the account and leave
# it. Removal leaves it too (see pre-deinstall).
. /lib/functions.sh
gid=$(group_add_next hermes)
if ! user_exists hermes; then
	uid=$gid
	cut -d: -f3 /etc/passwd | grep -qx "$uid" && uid=""
	home=$(uci -q get hermes.main.data_dir)
	user_add hermes "$uid" "$gid" "Hermes Agent" "${home:-/srv/hermes}" /bin/false
fi
ACCOUNT
{
	printf '#!/bin/sh\n'
	cat "$WORK/account.sh"
	# The start at boot is switched on when the package is installed and never on an upgrade,
	# as OpenWrt's own default_postinst does (it enables unless PKG_UPGRADE=1): an owner who
	# switched it off keeps it off across upgrades. Until r7 the enable sat in the shared
	# fragment, so every upgrade switched it back on (a Brume 2, 2026-10-05).
	printf '/etc/init.d/hermes-agent enable\n'
	printf '# Deliberately not started: the package ships disabled with no key and no model, and a\n'
	printf '# service that cannot work should not spend the first boot logging that it cannot.\n'
	printf 'exit 0\n'
} > "$WORK/post-install"
{
	printf '#!/bin/sh\n'
	cat "$WORK/account.sh"
	# Not restarted here: a restart interrupts a chat in progress, and nothing a build can run
	# proves the restart on a router. So it is said, because until it happens the old gateway
	# keeps running as root and the new profile default has not taken effect.
	printf 'if /etc/init.d/hermes-agent running >/dev/null 2>&1; then\n'
	printf '\techo "hermes-agent: restart it for this release to take effect: service hermes-agent restart"\n'
	printf '\techo "hermes-agent: the gateway then runs as the user hermes, unless the profile in /etc/config/hermes is root."\n'
	printf 'fi\n'
	printf 'exit 0\n'
} > "$WORK/post-upgrade"
cat > "$WORK/pre-deinstall" <<'PRE'
#!/bin/sh
/etc/init.d/hermes-agent stop
/etc/init.d/hermes-agent disable
# The agent's network limits leave with it: the table, the file and the firewall's include, whose
# script is about to go. What is left on the router is the firewall as it was.
/usr/bin/python3 -I -B /usr/libexec/hermes-net remove || nft delete table inet hermes_agent 2>/dev/null
# The hermes user and group stay, like the data directory and the keys: files that user owns
# are left on disk, and a later user handed the same id would own the agent's sessions. A
# reinstall finds the account and keeps its id. Remove it by hand with the data directory.
exit 0
PRE
chmod 0755 "$WORK/post-install" "$WORK/post-upgrade" "$WORK/pre-deinstall"

docker run --rm -i -v "$WORK:/work" -v "$ROOT/scripts/mkpkg-root.sh:/mkpkg-root:ro" -e OWN="$(id -u):$(id -g)" -w /work "$ALPINE" sh /mkpkg-root \
	--info "name:hermes-agent" \
	--info "version:$HERMES_VERSION-r$PKGREL" \
	--info "arch:$ARCH" \
	--info "license:MIT" \
	--info "origin:hermes-agent" \
	--info "url:https://github.com/NousResearch/hermes-agent" \
	--info "description:Hermes Agent, the self-hosted AI agent, packaged for OpenWrt. Runs as a procd service against any OpenAI-compatible endpoint." \
	--info "depends:$DEPENDS" \
	--script "post-install:/work/post-install" \
	--script "post-upgrade:/work/post-upgrade" \
	--script "pre-deinstall:/work/pre-deinstall" \
	--files /work/tree \
	--output "/work/$OUT"

cp "$WORK/$OUT" "$ROOT/$OUT"
echo "==> $OUT  ($(du -h "$ROOT/$OUT" | cut -f1))"

# Emit the same tree under other architecture labels.
#
# A router reports one exact string in /etc/apk/arch and apk will not look at a package
# declaring anything else, so a Flint 2 on aarch64_cortex-a53 cannot see an
# aarch64_generic package however identical the bytes are. OpenWrt publishes no
# aarch64_cortex-a53 rootfs image, so there is nothing to build IN for that name, and
# there does not need to be: everything in this package is either architecture-neutral
# or a musllinux aarch64 wheel, and the two names differ only in the compiler tuning of
# code we do not ship. Relabelling is therefore honest here. It would not be for a
# package carrying C compiled with -mcpu=cortex-a53.
for extra in ${EXTRA_ARCHES:-}; do
	# Again: a .DS_Store can appear in the tree between the two mkpkg calls (a Finder window
	# open on build/ is enough), and the relabel would then differ from the primary by a
	# file the primary never had. 2026-10-01: it did, and gate-relabel said so.
	find "$WORK/tree" -name .DS_Store -delete 2>/dev/null || true
	xout="hermes-agent-$HERMES_VERSION-r$PKGREL.apk"
	xdir="$ROOT/build/$LINE/$extra"
	rm -rf "$xdir"; mkdir -p "$xdir"
	docker run --rm -i -v "$WORK:/work" -v "$xdir:/out" -v "$ROOT/scripts/mkpkg-root.sh:/mkpkg-root:ro" -e OWN="$(id -u):$(id -g)" -w /work "$ALPINE" sh /mkpkg-root \
		--info "name:hermes-agent" \
		--info "version:$HERMES_VERSION-r$PKGREL" \
		--info "arch:$extra" \
		--info "license:MIT" \
		--info "origin:hermes-agent" \
		--info "url:https://github.com/NousResearch/hermes-agent" \
		--info "description:Hermes Agent, the self-hosted AI agent, packaged for OpenWrt. Runs as a procd service against any OpenAI-compatible endpoint." \
		--info "depends:$DEPENDS" \
		--script "post-install:/work/post-install" \
		--script "post-upgrade:/work/post-upgrade" \
		--script "pre-deinstall:/work/pre-deinstall" \
		--files /work/tree \
		--output "/out/$xout"
	# The relabelled package must be the primary one with nothing changed but the label;
	# r4 shipped without bash on this label because the two calls had drifted apart.
	"$ROOT/scripts/gate-relabel.sh" "$ROOT/$OUT" "$xdir/$xout" || exit 1
	echo "==> also $extra: $xout (identical to the primary apart from the label)"
done
