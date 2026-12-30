<div align="center">

![hermes-openwrt: Hermes Agent as a native OpenWrt service, not Docker and not a chroot](docs/banner.svg)

# hermes-openwrt

[**Hermes Agent**](https://github.com/NousResearch/hermes-agent) packaged to run on the router
itself: an `apk` for OpenWrt 25.12, a signed feed, a LuCI page, and figures measured on real
routers.

[![ci](https://github.com/TAIPANBOX/hermes-openwrt/actions/workflows/ci.yml/badge.svg)](https://github.com/TAIPANBOX/hermes-openwrt/actions/workflows/ci.yml)
![OpenWrt 25.12](https://img.shields.io/badge/OpenWrt-25.12-2dd4bf)
![Hermes 1.1.1 on Python 3.13](https://img.shields.io/badge/Hermes%201.1.1-Python%203.13-4493f8)
![signed feed](https://img.shields.io/badge/feed-signed-3fb950)
![license MIT](https://img.shields.io/badge/license-MIT-9aa7b8)

</div>

![The agent runs on the router, the model runs elsewhere, and the router itself is reached through a narrow audited window](docs/hero.svg)

**Current release** ([taipanbox.github.io/hermes-openwrt](https://taipanbox.github.io/hermes-openwrt/)):
`hermes-agent` 1.1.1-r2, `openwrt-mcp` 0.5.0.14-r1, `luci-app-hermes` 0.21.5-r8,
`hermes-agent-telegram` 1.1.1-r2. 1.1.1-r2 lets the agent read over ubus with `ubus_read`, a tool that can only
look, and has upstream's settings migrations run at start instead of being skipped. 1.1.1-r1 moves the agent to Hermes 1.1.1, with the settings and data
of 1.0.8 kept as they are; a scheduled job the agent proposes by itself, or one that can change something,
now asks for your consent on a card. 1.0.8-r1
moved it to Hermes 1.0.8: a model endpoint that never
answers no longer holds a scheduled job for an hour (one request is limited by `request_timeout`, default
120 s), a model that refuses a reasoning setting is never sent one, and `hermes chat` from a shell gets
the router's own toolset selection ([Upgrading from 0.21.5](#upgrading-from-0215)). To stay under GitHub's 100 MiB feed file limit it leaves out the browser driver, upstream's optional skills and every translation but English and Ukrainian. Since 0.21.5-r28 the package lets [netryx](https://github.com/TAIPANBOX/netryx), the traffic
console on the same router, ask the agent what a stretch of traffic was, and such a question can only read
the router ([questions from netryx](#questions-from-netryx-the-console-on-the-router)). r27 made
Anthropic's own API work as the main model, with a Console key (`sk-ant-usr-`) sent as an API key, and let
a scheduled job read netryx. r26 fixed a crash: every turn that needed a tool (a ping, a diagnosis) could
end the agent, because musl gave its threads too little stack; they now get 4 MiB
([Thread stacks](docs/measured.md#thread-stacks)). The router can ask you for an approval itself, through a
Telegram bot of its own: the Security page sets it up in about two minutes, and the card and your answer
then never pass through the agent ([approval.md](docs/approval.md)). openwrt-mcp's part that the agent
talks to runs with no root and no capability, and its part that holds root does not listen. The previous
release stays installable, signed with the same key, from the tag
[`feed-1.0.8-r1`](https://github.com/TAIPANBOX/hermes-openwrt/tree/feed-1.0.8-r1). It can take its
model from [a computer in your house](#a-model-on-a-computer-in-your-house) through llm-gateway, and it
carries the security updates of eleven libraries under Hermes. A router set up before 2026-10-22 runs the
`wget` line of [step 1](#install) once more: the feed has a new signing key since then.

## What it does

- **Answers about your network, from your phone.** Ask "why is the internet slow?" in Telegram:
  it pings, checks DNS and reads the router, and answers from what it saw.
- **Watches quietly, if you set it to.** A scheduled check every hour that says nothing unless
  something is wrong.
- **Changes the router only with you.** Settings after you unlock it; the risky changes only
  after you approve each one.
- **Stays out of the rest of your house.** From 0.21.5-r21 its own connections reach the internet,
  its model and the router's tools, and not SSH, LuCI or the other devices at home, with nothing for
  you to set up, and the Security page in LuCI changes it:
  [docs/security.md](docs/security.md#what-the-agents-own-connections-reach).
- **Uses a model on your own computer, if you have one.** With
  [llm-gateway](https://github.com/TAIPANBOX/openwrt-llm-gateway) on the same router, the agent asks
  Ollama or llama-server at home instead of a cloud provider: [below](#a-model-on-a-computer-in-your-house).

The router runs the agent; the model runs at a provider you choose, free ones included, or on a
computer in your house. It has no browser, so it cannot book, buy or sign in to websites. More:
[docs/use.md](docs/use.md).

## Install

![Install: trust the feed, add the packages, give it a model, start it](docs/install-flow.svg)

You need vanilla OpenWrt 25.12 on aarch64, 1 GB of memory (512 MB fits one conversation), about
350 MB of flash ([or a USB stick](#where-it-installs)), a key for any OpenAI-compatible provider
(or [a model server in your house](#a-model-on-a-computer-in-your-house)), and a backup kept off
the router. Details: [docs/install-notes.md](docs/install-notes.md).

**1. Trust the feed and install.**

```sh
wget -O /etc/apk/keys/hermes-openwrt.pem \
  https://taipanbox.github.io/hermes-openwrt/hermes-openwrt.pem

echo "https://taipanbox.github.io/hermes-openwrt/25.12/$(cat /etc/apk/arch)/packages.adb" \
  >> /etc/apk/repositories.d/customfeeds.list

apk update && apk add hermes-agent luci-app-hermes
```

On an image without LuCI, add `luci-light`. If apk stops at `Connection aborted`, run the same
line again.

**2. Give it a model and start it.** The service ships switched off.

```sh
printf '%s' 'sk-...' > /etc/hermes-agent/provider.key && chmod 600 /etc/hermes-agent/provider.key
uci set hermes.main.base_url='https://openrouter.ai/api/v1'   # any OpenAI-compatible endpoint
uci set hermes.main.model='openai/gpt-6.1-sol'
uci set hermes.main.enabled=1
uci commit hermes && /etc/init.d/hermes-agent restart
logread -e hermes | tail -n 20
```

Type it in an SSH session on the router: `printf` is a shell builtin, so the key never appears on a
command line another process could read. Or set it in the browser, under **Services -> Hermes Agent
-> Settings**, where the key can be written and never read back. Pick a model with native tool
calling: [which models work](docs/measured.md#which-models-can-actually-drive-it).

**3. Reach it from Telegram** (optional).

```sh
apk add hermes-agent-telegram
printf '%s' '<token from @BotFather>' > /etc/hermes-agent/telegram.token && chmod 600 /etc/hermes-agent/telegram.token
uci set hermes.telegram.enabled=1
uci add_list hermes.telegram.allow_user_id=<your numeric id, from @userinfobot>
uci commit hermes && /etc/init.d/hermes-agent restart
```

The router opens no port and answers only the ids you allow. More: [docs/telegram.md](docs/telegram.md).

**4. Let it change the router** (optional): [below](#letting-it-change-the-router).

<details>
<summary>Upgrading and removing</summary>

```sh
apk update && apk upgrade hermes-agent luci-app-hermes openwrt-mcp && /etc/init.d/hermes-agent restart
```

Add `hermes-agent-telegram` to the upgrade if you installed it. Never install a fixed version with
`apk add hermes-agent=<version>`: that pins it, and later upgrades silently keep the old one.

To remove it: `/etc/init.d/hermes-agent stop`, then
`apk del luci-app-hermes hermes-agent-telegram hermes-agent openwrt-mcp` (with the data on a stick,
`hermes-usb back` first). The data, keys and configuration stay;
[how to remove everything](docs/install-notes.md#removing-it).
</details>

## Letting it change the router

![What the agent may do: read always, change settings after an unlock, high-impact changes only once approved, never run commands as root](docs/levels.svg)

The agent always reads the router. To change it, it needs you:

- **Settings** (network, Wi-Fi, firewall, DHCP, and starting or stopping a service): after you send
  `/unlock` with your PIN or app code in Telegram. The window lasts 15 minutes, and a settings
  change nobody confirms rolls itself back.
- **High-impact changes** (a port opened to the internet, the firewall weakened, VPN or policy
  routing, DNS or the time servers, a reboot): they wait for you even with the window open. The bot
  sends a card, you tap **Approve**, and you send your PIN and the code your phone shows:
  `4821 503917`.

**Why a PIN and a code.** The PIN is something you know; the code comes from your phone and changes
every 30 seconds. A stolen Telegram session has neither, a lost phone lacks the PIN, and the agent,
whatever a web page told it, can approve nothing.

**Wrong tries.** From 0.21.5-r22 five in a row cost a wait of 15 minutes, growing to an hour, and a
reboot does not clear it. When tries that did not come from your chat start a wait, the bot tells
you, once per wait. The Security page shows the count and ends a wait with **Reset**:
[docs/security.md](docs/security.md#wrong-tries-and-who-hears-of-them).

All of this is the default `owner` profile. The `root` profile, an explicit choice that warns at
every start, runs the agent as root with none of these steps.

Set it up once under **Services -> Hermes Agent -> Security**: a PIN, a phone (scan the QR code with
an authenticator app), and what `/unlock` asks for.

<details>
<summary>Show the steps, with pictures</summary>

1. **A PIN**, 4 to 8 digits, typed twice: press *Set PIN*. The router keeps only a salted hash of it.
2. **A phone**: press *Add a phone*. Scan the QR code with an authenticator app, type the six
   digits it shows into *Code from the app*, and press *Check the code and add the phone*. The QR
   code is shown once; do not photograph it or send it anywhere, since whoever has it can make your
   codes.

   ![The Phone section after Add a phone: a QR code, the same secret as text, and a field for the first code from the app](docs/approval-luci-qr.png)

3. **What unlocking asks for**: a PIN, an app code or both, for `/unlock`, and press Save. *Who
   approves* is filled in when only one Telegram user is allowed to talk to the agent.

   ![What unlocking asks for, with PIN and app code chosen, and the High-impact changes section with Who approves](docs/approval-luci-factor.png)

When the table at the top of the page shows *READY*, high-impact changes can be approved from
Telegram:

![The status table: PIN set, phone enrolled, and Who approves high-impact changes showing a Telegram id and READY](docs/approval-luci-status.png)

The pictures come from a demonstration router: the QR code, the secret and the Telegram id in them
are not in use anywhere. The same steps, with more on each: [docs/approval.md](docs/approval.md#set-it-up-once).
</details>

<details>
<summary>What approving looks like in Telegram</summary>

![The approval in Telegram: the card with Approve and Reject, the bot repeating the change, the PIN and code deleted at once, Approved and applied, and the agent confirming](docs/approve-chat.svg)

1. The agent answers that the change waits for your approval; nothing has been applied.
2. The bot sends a card: what the change opens, and every setting it adds or changes.
3. Tap **Approve**, or send `/approve` and its five-letter id. The bot repeats the change: that line
   is what will run.
4. Send your PIN, a space, and the six digits your app shows now. The code still works for a minute
   after the app has moved on to the next one.
5. *Approved and applied*. The agent checks the router and confirms the change; a change nobody
   confirms is rolled back after five minutes.

A PIN sent without tapping Approve first is answered with what waits and opens nothing. **Reject**
is one tap. More, including what each answer from the bot means: [docs/approval.md](docs/approval.md).
</details>

<details>
<summary>Over SSH instead, where the QR code is printed in the terminal</summary>

```sh
python3 -c 'import getpass; print(getpass.getpass("PIN: "))' | openwrt-mcp pin set hermes-main
openwrt-mcp mfa enrol hermes-main --pending --qr
openwrt-mcp mfa activate hermes-main <code from the app>
uci set hermes.security.factor=pin+totp    # none, pin, totp or pin+totp
uci commit hermes && /etc/init.d/hermes-agent restart
```

The first line reads the PIN without echoing it, using the python3 the package already depends
on (OpenWrt's BusyBox has no `stty`). Run it in an SSH session with a terminal (`ssh -t`).
</details>

How each part works: [docs/approval.md](docs/approval.md), [docs/security.md](docs/security.md).

## A model on a computer in your house

![Hermes on the router asks llm-gateway on its loopback, with a key of its own; llm-gateway passes the call to Ollama on a computer in the firewall zone models, which neither the internet nor the LAN reaches](docs/llm-gateway.svg)

A router cannot run a model, but a computer in the house can: Ollama, llama-server or LM Studio.
[llm-gateway](https://github.com/TAIPANBOX/openwrt-llm-gateway), a package of its own from its own
signed feed, puts those servers behind the router: one name, a key for every device, and, with one
command, a firewall zone for them that only the router reaches. Install it as
[its README](https://github.com/TAIPANBOX/openwrt-llm-gateway#install) shows, give it a backend that
serves the model in `hermes.main.model`, then:

```sh
uci set hermes.main.llm_gateway=1 && uci commit hermes && /etc/init.d/hermes-agent restart
```

Or switch on **Model from llm-gateway** under **Services -> Hermes Agent -> Settings**. Every start
pairs the agent with the gateway as its client `hermes`, keeps that key in a root-only file, and
leaves your `base_url` and key as you set them, for when the option is off again. More:
[docs/providers.md](docs/providers.md#a-model-on-a-computer-in-the-house-through-llm-gateway).

## Questions from netryx, the console on the router

[netryx](https://github.com/TAIPANBOX/netryx), the traffic console on the same router, can ask the
agent what a stretch of traffic was and show the answer in plain language. Off unless you turn it on,
in the owner profile:

```sh
uci set hermes.api.enabled=1 && uci commit hermes && /etc/init.d/hermes-agent restart
```

The agent then answers on the router's loopback alone, to a caller holding a key that only root can
read. Such a question can only read the router, even while you have changes unlocked: no change, no
terminal, no files, no memory, no messages; ten an hour and 0.50 USD a day unless you set otherwise,
and the answer goes back to netryx, never to Telegram. The contract:
[docs/netryx-ask.md](docs/netryx-ask.md); why it is safe:
[docs/security.md](docs/security.md#questions-from-netryx-the-routers-console).

## Upgrading from 0.21.5

Version 1.0.8-r1 moved the agent to Hermes 1.0.8, and 1.1.1-r1 to 1.1.1. The data directory carries over: the bridge
keeps the model entry, the turn limit and your system prompt, and Hermes's own migration takes
the rest to its new schema. Three new options in `/etc/config/hermes` apply with their defaults
on an upgraded router, which keeps its old config file:

- `request_timeout` (default `120` seconds, 5 to 600): one model request's limit. A model
  endpoint that never answers now ends the turn and a scheduled job reports it failed, instead
  of hanging for an hour. A model on your LAN that takes longer than this before its first word
  (a large prompt on a CPU) used to get up to 1800 seconds: raise it with
  `uci set hermes.main.request_timeout=600 && uci commit hermes && service hermes-agent restart`.
- `cron_timeout` (default `600` seconds, `0` lifts it): a scheduled job that does nothing that
  long is stopped.
- `reasoning` (`auto`, `off`, `low`, `medium`, `high`; default `auto`): `auto` never asks the
  gpt-4o, gpt-4.1 and gpt-3.5 families to reason, for the main model and each provider
  section's model. A model that refuses some other way, or one picked with `/model` in a chat,
  needs `off`; `off` and `auto` also take back a `supports_reasoning: false` written by hand.
- `gateway_api_port` (default `8762`): from 1.0, `hermes chat` and `hermes -z` from a shell
  reach the running gateway on this loopback port, and the agent's network limits open it.
  With the service stopped, such a command starts its own gateway for itself, which ends after
  ten idle minutes.

## Where it installs

![Where Hermes goes: internal flash by default, its data on a USB stick with hermes-usb, or every package on the stick with extroot when the flash is too small](docs/usb-choice.svg)

On the router's flash by default. To keep the repeated writes off the flash, move the data to a USB
stick with one command after the install (`hermes-usb move /dev/sda1 --format`). With under 450 MB
free, put every package on the stick with OpenWrt's extroot first. Commands and measurements:
[docs/usb.md](docs/usb.md).

## Measured on three routers

![The three test routers, Flint 2, Brume 2 and Beryl AX, each with the same nine measurements](docs/boxes.svg)

Vanilla OpenWrt 25.12.5 on a Flint 2 (a Wi-Fi router), a Brume 2 (a wired gateway) and a Beryl AX
(512 MB, Hermes on a USB stick). Measured from 2026-10-03 to 2026-10-05 on the published release:
one conversation took 25 to 35 s, the gateway held about 200 MB, six conversations at once were all
answered on the 1 GB routers, and the Beryl AX runs one at a time. Whether a model can drive it
depends on native tool calling, not size. Every figure and how it was taken:
[docs/measured.md](docs/measured.md).

## Reports from your router

A report from your own router and model is welcome: what you asked, what the agent did, and the
log. Open an [issue](https://github.com/TAIPANBOX/hermes-openwrt/issues/new/choose), and check a log
for keys before you paste it. Security problems go to [SECURITY.md](SECURITY.md).

## How it is built and checked

Hermes 1.1.1 is assembled inside the OpenWrt release it targets, from one pinned upstream commit,
and the feed is signed on a workstation, never in CI. Upstream marks much of 1.0 for Python 3.14,
and the build installs it on the Python 3.13 that OpenWrt 25.12 ships. CI installs the packages into OpenWrt's own rootfs and
checks them there, and teeth scripts plant faults to prove each check catches them:
[docs/build.md](docs/build.md), [docs/checks.md](docs/checks.md), [CONTRIBUTING.md](CONTRIBUTING.md).

## More

| | |
|---|---|
| [docs/use.md](docs/use.md) | what it is for, scheduled jobs, what it will not do |
| [docs/install-notes.md](docs/install-notes.md) | requirements in detail, a way back, removing everything |
| [docs/agent-install.md](docs/agent-install.md) | the install as an agent runs it |
| [docs/approval.md](docs/approval.md) | setting up the PIN and the phone, approving a change |
| [docs/security.md](docs/security.md) | keys, profiles, the unlock, the controls |
| [docs/netryx-ask.md](docs/netryx-ask.md) | how netryx asks the agent a question, and what comes back |
| [docs/measured.md](docs/measured.md) | every hardware figure, which models work |
| [docs/usb.md](docs/usb.md) | `hermes-usb` and extroot |
| [docs/providers.md](docs/providers.md) | several providers, a ChatGPT subscription, a model in your house, a model gateway |
| [docs/telegram.md](docs/telegram.md) | the phone, the allowlist, a test chat |
| [docs/build.md](docs/build.md) · [docs/checks.md](docs/checks.md) | how it is built, every gate |
| [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) | changing it, reporting a vulnerability |
