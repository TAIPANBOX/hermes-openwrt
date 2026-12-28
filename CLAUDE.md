# Hermes OpenWrt invariants

`@claude` 2026-09-24: first written by Codex on 2026-09-19, amended on 2026-09-24. Each
invariant names what holds it. The upstream Python payload is installed unpatched; the
package adds one shim (`webbrowser.py`) and its own helpers under `/usr/libexec`, and
leaves out the two dependencies invariant 17 names. Since 0.21.5-r19 its metadata's exact pins
on the libraries invariant 17 updates follow those updates; its code is unchanged.

`@decided 2026-09-24`: the router's own configuration (UCI) is the authority for the
primary model, its endpoint and the tool selection at every start, including restarts
procd makes on its own. A model switched from a chat lasts until the next start.

`@decided 2026-09-24`: the package is for ARM routers. x86_64 is no longer built in CI,
gated or published; the build scripts still take `ARCH=x86_64` by hand.

`@decided 2026-09-25`: the package is for OpenWrt 25.12 only. The 24.10 line, its opkg
packages, its usign-signed feed, their gates and its CI job are gone; the builds refuse
any other `RELEASE`, and the next publish drops `24.10/` from the feed.

## Invariants

**The text of invariant N is `docs/invariants/N.md`.** Below are only the titles. A title is not the rule: before changing
code, open every invariant the change can touch. Find them by the function, option or file you are about to change, then
by area below:

```sh
grep -lF 'hermes-drop' docs/invariants/*.md
```

A new rule gets its own file, a line below and a gate with teeth, in the same change (how: `docs/invariants/README.md`).
Long text does not come back into this file: `scripts/gate-invariants-indexed.sh` holds its size.

### Package, build and upstream

- 1 Packages install, run, preserve configuration and remove cleanly on OpenWrt 25.12.
- 17 The package carries upstream Hermes from a pinned tag, commit and checksum, and names what it leaves out.
- 19 Every file in every package is root's, whoever ran the build.
- 23 A download the OpenWrt feed cuts off is retried, and does not fail a build or a gate.
- 33 A turn that needs a tool does not crash the gateway on musl: its threads get the stack upstream is tested with.
- 39 The package moved to the newest Hermes line, which fixes the scheduled-job hang and the reasoning refusal.
- 40 CI checks the size of every package, so one too big for the feed stops the build and not the publish.

### Service, limits and storage

- 6 A nonzero memory limit is applied and read back before every gateway exec, only in the dedicated procd cgroup.
- 7 The gateway and every tool it starts run as the unprivileged user `hermes`, and as root only in the root profile.
- 10 procd respawn is bounded: a gateway that keeps failing at start is retried at most five times within an hour.
- 13 The service runs at nice 10, so the router's own work keeps the processor.
- 14 One turn makes at most `hermes.main.max_turns` model calls with tools.
- 21 Hermes installs to the router's own storage by default, and a USB stick is an option one command sets up.

### Model, providers and keys

- 3 Provider, Telegram and MCP credentials are read as root by the exec wrapper on every launch, and procd stores paths only.
- 8 UCI selects the primary model, its endpoint and its key file, and the wrapper re-applies them before every exec.
- 16 More than one provider works on one router at the same time, each key read from its own file at every exec.
- 27 The agent's main model can come from llm-gateway, the router's own gateway to the model servers in the house.
- 34 Anthropic's own API works as the main provider, as it does as a further provider section.
- 36 The key in a key file always goes to Anthropic as an API key and never as Claude Code.
- 38 An endpoint whose host does not say its protocol may be named one by the owner in `hermes.main.api_mode`.

### Tools, profiles and what the agent may change

- 4 UCI tool selection writes the upstream Telegram and cron platform defaults, an empty selection included, and invalid input refuses startup.
- 5 The optional MCP connection preserves unrelated entries, refuses an operator entry of a different shape, and is removed when disabled.
- 12 The profile in `hermes.main.profile` governs which tools the agent may use, and an unrecognised value refuses to start.
- 18 In the owner profile the agent reads the router freely and changes it only through openwrt-mcp, which decides.
- 24 The agent's own tools never read the router's secrets.
- 26 Reads always, reversible changes in the unlock window, and high-impact changes held and approved one by one.
- 28 The agent's own connections reach the internet, its model, DNS, openwrt-mcp and llm-gateway, and not the router's other services or the house.
- 35 A scheduled job of the agent may read netryx's state through openwrt-mcp, by six methods named one by one.

### Telegram, the owner and the bot

- 2 Telegram is optional, disjoint from the base payload, and refuses unusable setup.
- 29 The owner hears of approval tries made by someone else.
- 30 The package is gated beside openwrt-mcp 0.5.0.9, whose daemon is a root helper and an unprivileged listener.
- 31 The package is gated beside openwrt-mcp 0.5.0.10, the release of the router's own bot.
- 32 The package is gated beside openwrt-mcp 0.5.0.11 and later pins, and a change of the owner's bot restarts the agent.

### LuCI and the console beside it

- 11 The LuCI read permission is an exact list of facts, and answers no PIN, secret or key.
- 37 netryx may ask the agent about selected traffic: the question only reads, the answer returns to the console, and count and cost are bounded.

### Repository, documents and CI

- 9 Runtime, LuCI and unlock scenarios bind both ways to the checks that run them, and a product mutation turns its named test red.
- 15 The repository names only the routers the package is tested on: Flint 2, Brume 2 and Beryl AX.
- 20 A newer upstream Hermes is noticed by a daily check that opens one issue per release and fails when it cannot see.
- 22 The README keeps the install steps and the measured figures, and the long explanations live under `docs/`.
- 25 A pull request's CI does the work only of the legs its files touch.
- 41 The longest CI jobs run in parts at once on one runner, and no check disappears, weakens or becomes conditional.
- 42 `CLAUDE.md` carries every invariant by number and title, and the text lives in one file per invariant.
