# How it is built

## The fact everything here rests on

One thing had to be measured rather than assumed, because it decides between a native
package and a 950 MB container image:

> **pip on OpenWrt resolves musllinux wheels, and every wheel Hermes needs exists.**

On `openwrt/rootfs:aarch64_generic-25.12.4`, `pip debug --verbose` reports
`cp313-cp313-musllinux_1_2_aarch64` as its top tag. A `pydantic-core` wheel, which is
compiled Rust, installs and imports and validates. For Hermes 0.21.5 the router profile
installed as 77 packages in under 30 seconds, with nothing compiled and no toolchain present;
since 0.21.5-r19 it is 74.

So Hermes does not need to be built for OpenWrt. It needs to be assembled for it, and
that is what this repository does.

### Which Hermes, and from where

The package carries **Hermes 1.1.1** (upstream tag `v1.1.1`; the wheel inside says 1.0.6, and the
version Hermes reports comes from the install stamp the build writes). Hermes 1.0 marks 48 of its
own requirements for Python 3.14 only; the build removes that marker before the wheel is built, so
they install on the router's 3.13, and a gate compiles all of upstream's code on 3.13. PyPI stops at 0.19.0,
and upstream's own `setup.py` now refuses to build a wheel anywhere but inside its Nix
build, so the package is built the way that Nix build does it:

- from the archive of one pinned upstream commit, whose checksum is checked before a byte
  is unpacked (`package/upstream/upstream.env`);
- every library at the version upstream's `uv.lock` names at that commit, not whatever
  PyPI serves that day, except the few with security advisories published after it: those
  ship at the version upstream's own lock moved to later, still on the router's Python 3.13
  (`HERMES_LIBRARY_FIXES` in the same file; none at 1.1.1, whose lock already carries them);
- skills and the English and Ukrainian translations beside the wheel, under
  `/usr/share/hermes-agent`, found through the same `HERMES_BUNDLED_*` variables upstream's
  Nix wrapper sets.

Two upstream dependencies are left out, about 49 MB of an unpacked 278 MB: NVIDIA's Relay
runtime (`nemo-relay`), for which upstream falls back to a no-op host, and the HEIC/AVIF
image decoder (`pillow-heif`), which upstream imports only if it is there. Everything else
upstream depends on ships, apart from the browser toolsets' driver (`browser-harness`),
since the router selection removes every browser toolset, and the JavaScript engine of `computer_use`
programs (`quickjs-ng`), desktop control that a router does not have. Upstream's optional skills and its
other translations stay out as well, because GitHub refuses a feed file over 100 MiB and the
1.0.8 package reached 100.74 MB with them. The router records what it carries in
`/usr/lib/hermes-agent/upstream`, and `gate-upstream.sh` checks all of it.

## The signed feed

The index (`packages.adb`) and every package in it are signed with an EC prime256v1 key
through `apk adbsign`; the router trusts it through `/etc/apk/keys/hermes-openwrt.pem`.
An untrusted feed is refused in silence: apk drops the repository, so the package merely
appears not to exist.

**Signing happens on a workstation, not in CI.** A key held as a repository secret is
readable by anyone who can push a workflow to the default branch, and this one cannot be
revoked: a router that has trusted the public half keeps trusting anything signed with the
private half until a person logs in and deletes the file. So CI builds and gates, and
`scripts/publish-feed.sh` signs and publishes from the machine where the key lives.

## How a package is built

![Upstream, built inside the target release, one shim, packaged, signed locally](build.svg)

```sh
# 25.12, Python 3.13. EXTRA_ARCHES relabels the same tree for the Flint 2, Brume 2 and Beryl AX.
EXTRA_ARCHES=aarch64_cortex-a53 ./package/hermes-agent/build-in-container.sh aarch64_generic
```

Docker is required; the OpenWrt SDK is not. The build runs **inside** the OpenWrt release
it targets, so the libc resolving the wheels is the one the router has. Cross-downloading
with `pip --platform` looks simpler and does not work: `pydantic-core` ships stable-ABI
wheels tagged `cp39-abi3`, and pinning `--implementation cp --python-version 3.13` narrows
the tag set until pip reports no matching distribution for a wheel that plainly exists.
`build.sh` refuses to run on a glibc interpreter rather than produce a package that would
only fail on the device.

### The one shim

OpenWrt splits the standard library into packages and ships no `webbrowser` at all, the
same way it ships no `tkinter`. Without it the gateway does not start and the ChatGPT sign-in
cannot load (until 0.21.5 the CLI could not even print its own version; it now imports the
module lazily, so `hermes --version` alone no longer shows the gap). The shim
implements the real contract rather than a stub: `open()` returns `False`, which is the
honest answer on a machine with no screen and the one upstream's own headless path
expects, and the URL is logged so a pairing step is still completable by hand.

Everything else Hermes needs is already packaged by OpenWrt: sqlite3, ssl, ctypes,
asyncio, multiprocessing, email, http, xml, decimal, curses, readline.

## Status

- [x] Native package for OpenWrt 25.12 (apk), the one release line the feed serves since 2026-09-25
- [x] Hermes 0.21.5 from a pinned upstream commit, libraries at upstream's locked versions
- [x] `aarch64_cortex-a53` for the Flint 2, Brume 2 and Beryl AX, plus `aarch64_generic`
- [x] LuCI interface with write-only key handling
- [x] Signed feed, signed on a workstation
- [x] Every gate that tests the product runs on OpenWrt's own rootfs images in CI
- [x] **Run on real hardware.** Three GL.iNet routers, the Flint 2, Brume 2 and Beryl AX, on vanilla OpenWrt 25.12.5; see [measured.md](measured.md)
- [x] **Service controls on real procd**: bounded respawn, the memory ceiling and its removal, UCI back in place after a crash (Flint 2 and Brume 2, 25.12.5)
- [x] **A full agent turn on a router**, model calling a tool and answering from what it read
- [x] **Measured under load** on 0.21.5: concurrent conversations, thermals, throughput through the router
- [x] **The feed installs on hardware** with its signature verified and no `--allow-untrusted`
- [x] Telegram, as a two-distribution add-on package
- [x] Three profiles, owner by default, assistant and root by choice; `admin` accepted as root
- [x] The agent runs as an unprivileged user, `hermes`, unless the profile says root
- [x] The owner profile reads the router through openwrt-mcp and changes it only through it, refused until a second factor is set and unlocked: the policies, the factor's settings, the refusals, per-agent unlock and the rollback
- [x] The unlock from Telegram: `/unlock` and `/lock`, the message deleted and kept from the model, the logs and the conversation, a scheduled job refused (0.21.5-r4)
- [x] The LuCI Security page that sets a PIN and adds a phone by QR code, and the SSH enrolment that prints the QR code in the terminal (LuCI r13)
- [x] A router with no `/srv` starts the agent, and the agent is told when the owner has unlocked changes (0.21.5-r5, from what a QEMU OpenWrt and a Brume 2 showed on 2026-10-02)
- [x] A per-turn limit on model calls, set on the router
- [x] Several providers at once, each chat on the one it picks, a ChatGPT subscription included
- [x] Upstream's native Anthropic provider
- [x] A Providers page: further providers with write-only keys, ChatGPT sign-in and sign-out
- [x] Hermes's data on a USB stick with one command, `hermes-usb` (0.21.5-r6), and no start without the stick; extroot measured on a Beryl AX and a Brume 2
- [x] A daily check opens an issue when upstream tags a release newer than the pinned one (`scripts/upstream-watch.sh`); moving to it stays a reviewed change, built, gated and run on the Flint 2 first
- [x] An upgrade leaves the service's start at boot as the owner set it; only an install switches it on (0.21.5-r7)
- [x] An endpoint on the LAN starts: the wrapper exports `CUSTOM_BASE_URL` equal to the endpoint in UCI (0.21.5-r8)
- [x] The agent can ping as its own user: the package depends on iputils-ping, BusyBox's ping needing root (0.21.5-r9)
- [x] `hermes` run from a shell never pip-installs, as the gateway never did (0.21.5-r9)
- [x] The agent cannot read its keys out of the running gateway: the gateway is non-dumpable (0.21.5-r9)
- [x] The model sees openwrt-mcp's tools by name: upstream's tool search is off unless the owner sets it (0.21.5-r10)
- [x] The model is not offered openwrt-mcp's `exec` and `wg_new_client`, and is told to run diagnostics in its own terminal (0.21.5-r10)
- [x] The owner note says how UCI names sections, that a port forward is a `redirect`, and to read a change back before reporting it (0.21.5-r10)
- [x] A factor saved on the Security page reaches the agent even when `reload_config` has nothing to tell procd (LuCI 0.21.5-r2)
- [x] A PIN saved while the factor is `none` says to choose PIN and press the factor's Save (LuCI 0.21.5-r2)
- [x] An open window changes settings, the VPN and services only: no command over ubus, no file, no firmware, no reboot, and a change policy only from an openwrt-mcp that refuses a setting that runs code (0.21.5-r11)
- [x] The agent reads the Wi-Fi and the whole network config, every key in them `<redacted>`, only from an openwrt-mcp that reports it redacts; the package needs openwrt-mcp 0.5.0.3 or later (0.21.5-r11)
- [x] A scheduled job is told what its profile is, as a chat is, and a chat is told it once (0.21.5-r12)
- [x] The owner may let the agent install packages from the official OpenWrt feed, an opt-in on the Security page, with a factor in force and an openwrt-mcp whose `apk_add` installs official packages only (0.21.5-r13, LuCI 0.21.5-r3, openwrt-mcp 0.5.0.4)
- [x] The agent reads whether a service runs (rpcd's `rc.list`, never procd's `service.list`) and, from an openwrt-mcp that redacts, the config of a package it installed, its secrets `<redacted>` (0.21.5-r14)
- [x] The agent's terminal, file and search tools run in ujail, OpenWrt's own sandbox, with no `/etc/config`, `/overlay`, `/var` or ubus, so no tool reads a router secret from a file; diagnostics work as before (0.21.5-r15)
- [x] A high-impact change waits for the owner's approval of that one change, given from Telegram with the PIN and an app code; `/unlock` and approvals go through a client of the owner's own (0.21.5-r16, LuCI 0.21.5-r4, openwrt-mcp 0.5.0.5)
- [x] A PIN sent while a change waits opens no window, and the agent never sends the owner to `/unlock` for an approval (0.21.5-r17)
- [x] An OpenAI API key works as the main model, on the Responses API, with a ChatGPT subscription beside it untouched (0.21.5-r18)
- [x] The security updates of eleven libraries, with Hermes still at 0.21.5 (0.21.5-r19)
- [x] The main model can come from llm-gateway, the router's own gateway to the model servers in the house: one option, a client paired at every start, its key in a root-only file, the owner's `base_url` and key left alone (0.21.5-r20, LuCI 0.21.5-r5)
- [x] The agent's own connections reach the internet, its model and the router's tools, and not the router's other ports or the house (0.21.5-r21); the Security page sets limited or open and the hosts it may add (LuCI 0.21.5-r6)
- [x] Wrong tries cost a wait that grows to an hour and survives a restart (openwrt-mcp 0.5.0.8); the owner hears in the chat of tries that did not come from it, once per wait, and the Security page shows the count with a Reset and warns beside PIN alone (0.21.5-r22, LuCI 0.21.5-r6)
- [x] openwrt-mcp's part that meets the network holds no root: the listener runs as its own account with no capability, the root helper has no network socket, each under its own seccomp filter (openwrt-mcp 0.5.0.9, gated beside 0.21.5-r23)
- [x] The owner approves in the router's own chat: openwrt-mcp's root helper sends the card and reads the tap and the factor through a bot of the router's own, and the agent's gateway and openwrt-mcp's listener leave the approval path; the Security page sets the bot up (openwrt-mcp 0.5.0.10, 0.21.5-r24, LuCI 0.21.5-r7)
- [x] Binding the owner's chat or removing the router's bot restarts the agent with the page closed, the bot takes the PIN and the code as the owner types them, and the agent sends the owner to the card (openwrt-mcp 0.5.0.11, 0.21.5-r25, LuCI 0.21.5-r8)
- [x] A turn that needs a tool finishes on musl, in a chat and in a scheduled job: every thread the agent starts gets a 4 MiB stack, where musl gave 128 KiB and every such turn died with SIGSEGV (0.21.5-r26)
- [x] Anthropic's own API starts as the main provider and answers a turn that needs a tool: the bridge and the preflight agree on its native Messages protocol, where r25 and r26 refused the start (0.21.5-r27)
- [x] A Console key (`sk-ant-usr-`) goes to Anthropic as an API key, never as Claude Code, which Anthropic refuses with a credit message (0.21.5-r27)
- [x] netryx, the console on the same router, asks the agent a question that can only read: one route on the router's loopback with a key only root reads, openwrt-mcp's reads alone even in an open window, ten an hour and 0.50 USD a day, the answer back to the console and never to Telegram (0.21.5-r28)
- [x] A question on Anthropic's own API is charged its model's list price, not the fallback rates, so the day's budget counts what the model costs (0.21.5-r28)
- [x] An endpoint whose host does not say its protocol, a gateway in front of Anthropic's API on the router's loopback, is spoken to in the protocol `hermes.main.api_mode` names, as upstream's own setting; a mode upstream does not take or the host overrides stops the start (0.21.5-r29)

## Prior art, and what is not ours

[`Dedrimer/hermes-openwrt`](https://github.com/Dedrimer/hermes-openwrt) is an independent
native port that arrived at the same `webbrowser` shim from the same wall. It carries no
licence file, so no code from it is used here; the overlap is two people meeting the same
constraint.

[`GlassOnTin/openwrt-mcp`](https://github.com/GlassOnTin/openwrt-mcp) is the router-side
MCP server this pairs with, and its apk packaging for OpenWrt 25.12 came from
[a pull request out of this work](https://github.com/GlassOnTin/openwrt-mcp/pull/1).

Hermes Agent is Nous Research's and is MIT licensed. This repository is not affiliated
with them; the packaging is what is new here, and it is MIT too.
