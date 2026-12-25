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

1. Packages install, run, preserve configuration and remove cleanly on OpenWrt 25.12.
   `@decided 2026-10-05`: an upgrade leaves the service's start at boot as the owner set it;
   only an install switches it on, as OpenWrt's own `default_postinst` does
   (gate: `scripts/gate-package.sh`, bound to `features/package.feature`, teeth: `scripts/teeth.sh`).
   `@claude` 2026-10-08, 0.21.5-r9: the agent's own user can ping. BusyBox's ping needs root for its
   raw socket, so from r3 to r8 every ping the agent ran was refused; the package depends on
   iputils-ping, whose `/usr/bin/ping` is setuid root and comes first on the service's PATH.
   `@measured` 2026-10-08 on a Flint 2, clean r8 from the feed, a one-off cron job: ping refused,
   then answered once iputils-ping was added (gate: `scripts/gate-package.sh`
   `check_agent_can_ping`; teeth: `scripts/teeth.sh` fault 9).
   `@claude` 2026-10-08, 0.21.5-r9: nothing of Hermes pip-installs at runtime, from a shell either.
   `hermes-env`, which the launcher and hermes-login source, exports HERMES_DISABLE_LAZY_INSTALLS=1
   as the init does for the gateway. `@measured` 2026-10-08 on a Flint 2 by check 14's own lines
   against r8: red in both launcher branches (`lazy=` empty); green with the new hermes-env (gate:
   `scripts/gate-package.sh` `check_shell_never_lazy_installs`; teeth: `scripts/teeth.sh` fault 10).
2. Telegram is optional, disjoint from the base payload, and refuses unusable setup
   (gate: `scripts/gate-telegram.sh`).
3. All provider, Telegram and MCP credentials are read, as root, by the exec wrapper on
   every launch and respawn; procd stores paths only. A router MCP token missing at exec drops
   the MCP connection, not the service (gate: `scripts/gate-runtime.sh`).
4. UCI tool selection writes the upstream Telegram and cron platform defaults,
   including an empty selection. Invalid YAML or tool names refuse startup and
   preserve the existing file; a file that already matches UCI is left byte for byte
   (gate: `scripts/gate-runtime.sh`). This is not a global authorization allowlist:
   upstream job overrides, plugins and MCP still apply.
5. The optional MCP connection reaches the upstream loader with a token placeholder,
   preserves unrelated entries, refuses an operator entry of a different shape, adopts
   one identical to its own, and is removed when disabled (gate: `scripts/gate-runtime.sh`).
   MCP policy governs MCP calls only.
6. A nonzero memory limit is applied and read back before every gateway exec, only in
   the dedicated procd cgroup. Missing cgroup v2 memory delegation refuses startup.
   Zero lifts any ceiling an earlier start left in that cgroup, because procd on 25.12
   never removes it (gate: `scripts/gate-runtime.sh`, kernel OOM and zero-lift).
7. `@decided 2026-10-01`, superseding "the service runs as root": the gateway and every
   tool it starts run as the unprivileged user `hermes` in the owner and assistant
   profiles, and as root only in the root profile (`admin` is its old name). The exec
   wrapper is root up to its last line, because it applies the memory ceiling and reads
   the root-only key files, and then goes through `/usr/libexec/hermes-drop`: supplementary
   groups, gid, then real, effective and saved uid together, verified, with no way back.
   Its two helpers and the init's own run of the bridge run as the same user, so root never
   runs upstream's code over files the agent can write. The data directory belongs to the
   user the agent runs as: the init hands it over when its owner differs (once, not at
   every start, and never through a symlink) and refuses a directory the agent cannot write
   in. The `hermes` account stays when the package is removed, so files it owns never fall
   to another user. `apk` runs `post-upgrade`, not `post-install`, when it replaces a
   version, so the account is made by both. Neither tool defaults, nor MCP, nor memory
   controls are an OS security sandbox. `@claude` 2026-10-01, a limit named and not fixed:
   a process running as hermes, the agent's own terminal included, can read the gateway's
   environment in `/proc/<gateway>/environ`, which is where the keys are; the files on disk
   stay root-only. `@claude` 2026-10-08, 0.21.5-r9, that limit closed: the gateway's own
   sitecustomize (`/usr/lib/hermes-agent/gateway-boot`, on PYTHONPATH for the gateway's exec
   only) makes it non-dumpable, fail-closed, so its /proc entries are root's. `@measured`
   2026-10-08 on a Flint 2: as hermes the read printed OPENAI_API_KEY before and was refused
   after, root still read it, a live diagnosis ran as before, and the agent's file tool refused
   /proc/self/environ as a device file (gate: `scripts/gate-package.sh`
   `check_gateway_keys_hidden_from_its_user`, with `--cap-add SYS_PTRACE` so the container's root
   can read it as a router's can; teeth: `scripts/teeth.sh` fault 11). Upstream already keeps the
   model key out of the terminal's environment; the openwrt-mcp token is there, and it carries the
   agent's own policies only. `@claude` 2026-10-02, 0.21.5-r5: a data directory that does not exist is
   made 0700 and any missing parent 0755, each under a umask the init sets itself, because a
   boot starts the service with 077 and `mkdir -p` then closed a new `/srv` to everyone but
   root, so `hermes` could not reach its own directory and the start was refused as "cannot
   write"; a parent that exists is left as it is, and one the agent cannot enter stops the start
   and is named with its mode. `@measured` 2026-10-02 by `ONLY="check_fresh_router_without_srv_starts
   check_unreachable_parent_is_named" ./scripts/gate-unlock.sh` against 0.21.5-r4: both red, on
   that refusal. (gate: `scripts/gate-unlock.sh` `check_gateway_runs_as_hermes_user`,
   `check_key_files_root_only`, `check_memory_ceiling_non_root`,
   `check_upgrade_hands_data_dir_to_hermes`, `check_fresh_router_without_srv_starts`,
   `check_unreachable_parent_is_named`, and `scripts/gate-package.sh`
   `check_clean_removal`; teeth: `scripts/teeth-unlock.sh`, `scripts/teeth-runtime.py`; the
   environment limit is not enforced).
8. UCI selects the primary model, OpenAI-compatible endpoint and file-backed key, and
   the wrapper re-applies them before every exec, so upstream state such as a model saved
   from a chat cannot outlive a restart. The actual upstream resolver must then agree;
   conflicting dotenv/provider/pool/header settings refuse startup and preserve operator
   credentials. Explicit job/channel overrides and fallback chains retain upstream
   semantics (gate: `scripts/gate-runtime.sh`).
   `@decided 2026-10-05`: an endpoint on the LAN works as UCI names it, with nothing added by
   hand to the agent's `.env`. `@claude` 2026-10-05, how (0.21.5-r8): the wrapper exports
   `CUSTOM_BASE_URL` equal to the UCI endpoint, because upstream's auxiliary clients (the
   session title among them) resolve bare `custom`, which takes `model.base_url` off loopback
   only when `model.provider` is `custom` (upstream #14676), and ours is `uci`: such an endpoint
   fell to OpenRouter's default address with no key and the preflight refused every start. The
   preflight protects `CUSTOM_BASE_URL` like `OPENAI_BASE_URL`; a `.env` line with the same
   address, written exactly as UCI has it, is accepted. `@claude` 2026-10-05, a side effect named
   and kept: upstream reads `CUSTOM_BASE_URL` first on every route that ends in its OpenRouter
   fallback, so an `openrouter` route (a fallback entry, a job) and a local-server alias with no
   endpoint of its own resolve to the UCI endpoint with the main key, never the OpenRouter key;
   a fallback to OpenRouter therefore does not leave the UCI endpoint. `@measured` 2026-10-05 by `./scripts/gate-runtime.sh
   RuntimeTests.test_endpoint_on_the_lan_starts_and_answers` against 0.21.5-r7: red, on
   "startup refused (AuthError)", the line a Flint 2 logged the same day (gate:
   `scripts/gate-runtime.sh` `check_endpoint_on_the_lan_starts_and_answers`,
   `check_dotenv_cannot_move_the_endpoint_the_wrapper_names`,
   `check_routes_that_would_reach_openrouter_stay_on_the_lan_endpoint`; teeth: `scripts/teeth-runtime.py`).
   `@decided 2026-10-23`: an OpenAI API key works as the main model, and a ChatGPT subscription
   signed in beside it keeps working. `@measured` 2026-10-23 with curl from a workstation, one
   request per model offering one function tool: OpenAI's `/v1/chat/completions` answered 400 for
   gpt-6.1-sol, gpt-5.6-luna and gpt-6-luna ("use /v1/responses or set reasoning_effort to 'none'",
   and gpt-6.1-sol refuses `none`), and `/v1/responses` returned the tool call. `@measured` the same
   day on a Flint 2 with r17, its own bridge and preflight (`/usr/libexec/hermes-set-toolsets`,
   `/usr/libexec/hermes-runtime-check`) run in /tmp with a fake key: api.openai.com refused the start,
   openrouter.ai passed. `@claude` 2026-10-23, why and how (0.21.5-r18): upstream uses the Responses
   API for an official OpenAI host whatever a config says (`hermes_cli/providers.py`
   `is_official_openai_host`, hostname-parsed, so `*.api.openai.com` data-residency hosts count and a
   look-alike does not), while the bridge wrote `chat_completions` and the preflight required it. The
   bridge now writes `api_mode: codex_responses` for such an endpoint and `chat_completions` for every
   other, both routes need it (bare `custom` keeps a written mode over the host's own), and the
   preflight requires exactly that mode of both, by the same upstream test; the endpoint, model, key,
   pool and header checks are unchanged, so the main key still goes only to the UCI endpoint. The
   ChatGPT subscription is upstream's `openai-codex` provider, with its own tokens at ChatGPT's
   backend, and nothing here touches it. Not gated: a /model switch on that endpoint, which upstream
   verifies against OpenAI's own model list and the gate runs offline (gate: `scripts/gate-runtime.sh`
   `check_openai_api_key_as_the_main_model_starts_on_the_responses_api`,
   `check_responses_api_only_for_openai_itself`, `check_chatgpt_subscription_works_beside_an_openai_api_key`;
   teeth: `scripts/teeth-runtime.py`, five mutants). Red first, the tests committed alone (59eb9ef) and
   run against the r17 package: `@measured` `gh run view 39952854644 --log-failed` 2026-10-23, 83 ran
   with 3 failures, the first test on both OpenAI hosts (`'chat_completions' != 'codex_responses'`) and
   the subscription test (`startup refused`); the second test passed there, as it should, since it
   holds the other way and r17 refused every OpenAI host. `@measured` 2026-10-23 13:47-13:56 BST on a
   Flint 2 (25.12.5, owner profile), r17 with this change's two helpers copied over
   `/usr/libexec/hermes-set-toolsets` and `/usr/libexec/hermes-runtime-check`, `scripts/hw-flow.sh model
   start` with `BASE_URL=https://api.openai.com/v1 MODEL=gpt-6.1-sol`: the start passed and config.yaml
   held `api_mode: codex_responses`; a one-off cron job asked why the internet was slow made six calls,
   every response id `resp_` (the Responses API), pinged the gateway, 1.1.1.1 and 8.8.8.8, read DNS, the
   port and memory, and changed nothing; `hw-flow.sh watch` with `WATCH_DELIVER=local` answered
   `[SILENT]`, upstream dropping the watch's `--reasoning-effort none`, which gpt-6.1-sol refuses
   ("Reasoning-disable recovery" in agent.log). About 0.11 USD in all. The helpers and 12 configuration
   and key files were then put back, checksummed equal, with the 238 packages as before. Not run on a
   router: the built r18 package itself.
9. Runtime, LuCI and unlock scenarios bind both ways to the checks that run them, and
   product mutations must turn their named test red with green restored and empty
   discovery refused (gate: `scripts/gate-scenarios-bound.sh`, `scripts/teeth-runtime.py`,
   `scripts/teeth-luci.sh`, `scripts/teeth-unlock.sh`).
10. procd respawn is bounded (`3600 5 5`): a gateway that keeps failing at start is
    retried at most five times within an hour, then left stopped, instead of being
    restarted every five seconds (gate: `scripts/gate-runtime.sh`).
11. LuCI: the read permission is exactly `hermes` status, logs and security_status plus the
    `hermes` UCI config, with no other ubus object or method (procd's service list included),
    no file access and no other scope. `@claude` 2026-10-02, a deliberate change at LuCI r13:
    security_status joined the grant, which until then was status and logs. It answers
    facts only (the profile, the factor in force and its window, failure limit and lockout,
    whether a PIN is set, whether a phone is enrolled or being added, and whether openwrt-mcp
    answers and has the agent's client), never a PIN, a phone's secret, an otpauth address or
    a QR, and exactly those keys (`@claude` 2026-10-09, LuCI 0.21.5-r3: and `packages`, the
    package opt-in as set, `off`, `official` or `invalid`); set_pin, clear_pin, enrol_start,
    enrol_activate, set_factor and, since LuCI r3, set_packages are write permission alone, since enrol_start returns the QR once to the call
    that asked and set_pin takes a PIN. Nothing the caller sends reaches a shell and no
    secret reaches a program's arguments or environment: the backend reads the message from
    a pipe with jsonfilter and exports nothing, never jshn's json_load (which puts the whole
    message on a command line) or json_get_var (which exports what it reads), and the one
    reply that holds a secret is written with printf. That covers `set_secret` too, which
    used json_load until LuCI r13. The PIN goes to `openwrt-mcp pin set hermes-main` on
    standard input only. The Security calls apply to the owner profile only and refuse
    elsewhere, refuse when the agent's client is not paired or openwrt-mcp does not answer,
    and set_factor refuses a factor whose prerequisite does not exist (pin needs a PIN set,
    totp an active phone, pin+totp both; a phone still being added does not count), refuses a
    window or lockout the init would refuse, and commits `hermes.security` without another
    LuCI session's staged changes; clear_pin refuses while the factor in force asks for the
    PIN. set_packages takes `off` at any time and `official` only while the factor in force is
    pin, totp or pin+totp, refuses any other value, and writes and announces the way set_factor
    does (gate: `scripts/gate-luci.sh` `check_security_packages_written_only_with_a_factor`, and the
    page's switch `check_security_packages_switch_needs_a_factor` in `scripts/test-luci-views.mjs`;
    teeth: `scripts/teeth-luci.sh` faults 37 to 42). The page offers what the backend would accept and nothing otherwise, never fills a
    PIN field, and shows a phone's QR and secret once, taking them off the page when the
    phone is activated, when the page is left or on Cancel. `set_secret` writes only its fixed slot under
    `/etc/hermes-agent`, refuses when UCI points the service at another file, and reports
    a failed write; no method returns a key. `status` reports the free space where the
    data directory lives or, before the first start, where it will be created, for the
    directory the service uses (an empty option included), and never creates it. A
    further provider's slot is `provider:<name>`, a name the service accepts and never
    `provider` (the main key's file), confined to `/etc/hermes-agent/<name>.key`, refused
    when UCI points that provider elsewhere. ChatGPT sign-in, its status and sign-out are
    write-permission calls; the sign-in runs detached so the call returns at once, and
    `chatgpt_signed_in` comes from the name upstream files the tokens under, never from
    the tokens. `status` reads the agent's version from its installed metadata and never
    runs `hermes`. The Providers page deletes a provider's key with the provider, unless
    UCI points it at a file the page does not manage, and what the pages say just before
    a reload is shown after it, once: for Save & Apply only once LuCI reports the apply
    went through, and never when older than ten minutes. A Save & Apply with nothing for
    LuCI to apply (a key alone goes past UCI, and LuCI then neither announces nor reloads)
    says "Saved" at once, unless a key failed; what an unannounced apply left waiting is
    dropped at the next one, so "Saved" is never shown twice (gate: `scripts/gate-luci.sh`
    `check_read_acl_is_narrow`, `check_secret_never_returned`, `check_security_status_reports_facts_only`,
    `check_security_factor_never_outruns_what_exists`, `check_security_refused_outside_the_owner_profile`,
    `check_security_page_calls_are_granted` and the five `check_security_*` page checks in
    `scripts/test-luci-views.mjs`, and `scripts/gate-unlock.sh` `check_luci_pin_write_only`;
    teeth: `scripts/teeth-luci.sh`, `scripts/teeth-unlock.sh`).
    `@claude` 2026-11-07, LuCI 0.21.5-r6: security_status also answers `agent_network` (limited, open or
    `invalid`, as set), `lan_allow`, `failed_tries`, `tries_counted` (openwrt-mcp reports
    `second_factor_throttle_persisted`) and `tries_saved` (its daemon has not said the count is failing
    to reach the disk): facts, and these exactly. `set_network` and `reset_tries` are write permission
    alone. set_network takes limited or open and whole `host:port` or `[v6]:port` lines with a port from
    1 to 65535, the shape hermes-net can read, and refuses anything else writing nothing; a list is
    replaced whole, by sec_save, which keeps another session's staged changes out of it, and announces
    the way set_factor does. reset_tries runs `openwrt-mcp mfa reset hermes-main` and nothing else,
    refuses when the binary keeps no such count and when the command fails, and reads the count back.
    A common PIN refused by `pin set` is answered in the backend's own words, not the program's. The
    page offers Reset only with something on record, names a line it will not send, and warns beside
    PIN, an alert with PIN alone in force (gate: `scripts/gate-luci.sh`
    `check_security_network_limits_written_only_as_the_agent_reads_them`,
    `check_security_failed_tries_reset_through_openwrt_mcp`, `scripts/test-luci-views.mjs`
    `check_security_network_limits_offered_on_the_page`, `check_security_failed_tries_shown_with_a_reset`,
    `check_security_pin_alone_is_warned`; `scripts/gate-unlock.sh` `check_luci_reset_ends_the_wait`, the
    real daemon and rpcd, `check_luci_pin_write_only`; teeth: `scripts/teeth-luci.sh` faults 49 to 65,
    `scripts/teeth-unlock.sh` faults 93 to 95).
    `@claude` 2026-10-08, LuCI 0.21.5-r2: set_factor announces `config.change` for hermes itself
    whenever reload_config cannot: the sum reload_config holds for hermes is read from
    `/var/run/config.md5` before it runs and compared with md5sum of `uci show hermes`, made as it
    makes it; no line for hermes (it ran while /etc/config/hermes did not exist, as after a
    reinstall) or a line already holding that sum means it tells nobody, so set_factor tells
    procd, and otherwise it does not, so the agent restarts once. Until r2 set_factor asked only
    whether the md5 file existed. `@measured` 2026-10-08 on a Flint 2 (the hermes line deleted,
    then `ubus call hermes set_factor`) and on a Beryl AX (the line present, the sum already
    equal): "Saved", UCI changed, the agent not restarted and the change policy not rewritten;
    red first in openwrt/rootfs 25.12.4 with the real reload_config and a counting ubus
    stand-in, 0 events in both states before, 1 after (gate: `scripts/gate-luci.sh`
    `check_security_factor_announced_when_reload_cannot_tell`; teeth: `scripts/teeth-luci.sh`
    faults 34 and 35). `@claude` 2026-10-22, LuCI 0.21.5-r4: security_status also answers who approves
    a high-impact change (`approver_id` as set, `approver_choices`, the Telegram ids allowed when
    Telegram is on, `approver` in force, and `approvals_ready`, which needs a PIN and a phone), and
    `set_approver` (write permission alone) takes one of those ids or none and nothing else, written and
    announced the way set_factor is (gate: `scripts/gate-luci.sh`
    `check_security_approver_chosen_only_from_the_allowed_ids`; the page,
    `check_security_approver_offered_only_from_the_allowed_ids` in `scripts/test-luci-views.mjs`; teeth:
    `scripts/teeth-luci.sh` faults 43 to 46). `@claude` 2026-11-08, LuCI 0.21.5-r7: security_status also answers
    the router's own bot as facts (`owner_bot_supported`, `owner_bot_configured`, `owner_bot_bound`,
    `owner_bot_binding`, `owner_bot_name`, and `owner_bot_failure`, one word of openwrt-mcp's fixed set or other, never an error's text) and `approvals_where` (router, agent or none), and
    approvals_ready counts a bound bot as someone who approves; `set_owner_bot`, `bind_owner_bot`,
    `owner_bot_done` and `clear_owner_bot` are write permission alone. set_owner_bot takes a token only of a
    bot token's shape and hands it to `openwrt-mcp owner-bot set` on standard input from the shell's own
    printf and to nothing else; it and bind_owner_bot return a one-time code and its t.me link, written with
    printf like enrol_start's reply; owner_bot_done answers only with a chat bound, clear_owner_bot removes the
    bot, and neither restarts the agent when openwrt-mcp reports owner_bot_tells_the_router: openwrt-mcp then
    sends the procd event openwrt-mcp.owner_bot and the init's trigger restarts the agent, page or no page;
    with an older openwrt-mcp they restart it themselves, once. The page shows the section only when openwrt-mcp reports
    owner_approves_past_the_listener, never fills the token field and empties it once sent, shows the code once,
    restarts the agent only once the chat is bound, and puts every string from rpcd into the page as text,
    never as markup (gate: `scripts/gate-luci.sh`
    `check_security_owner_bot_token_written_only_to_openwrt_mcp`; `scripts/test-luci-views.mjs`
    `check_security_owner_bot_token_never_filled_and_the_code_shown_once`,
    `check_security_owner_bot_offered_only_with_a_bot_in_openwrt_mcp`, `check_security_page_puts_router_text_in_as_text`;
    teeth: `scripts/teeth-luci.sh` faults 66 to 75). `@claude` 2026-10-08, LuCI 0.21.5-r2: a PIN saved while the factor in
    force is `none` says, after the reload and as a warning, to choose PIN under "What unlocking
    asks for" and press Save there, since the PIN and the factor have a Save each and a person
    set one and missed the other (gate: `scripts/test-luci-views.mjs`
    `check_security_pin_saved_points_to_the_factor`, red first against the r1 page; teeth:
    `scripts/teeth-luci.sh` fault 36).
12. `@decided 2026-09-24`: two profiles, chosen in `hermes.main.profile`, govern which
    tools the agent may use. assistant disables terminal, code execution and file tools
    regardless of what the `toolsets` list selects; admin leaves every selected tool
    available, running as root as today. assistant applies wherever no profile is set,
    including on an existing router's configuration from before this option existed, and
    an unrecognised value refuses to start (gate: `scripts/gate-runtime.sh`,
    `scripts/teeth-runtime.py`).
    `@decided 2026-09-24`, later the same day, superseding the default above: admin
    applies wherever no profile is set, existing routers included; assistant is chosen,
    and it tells the agent it has no terminal, code execution or file tools (gate:
    `scripts/gate-runtime.sh`, `scripts/teeth-runtime.py`).
    `@decided 2026-10-01`, superseding both: three profiles, and one old name. owner applies
    wherever no profile is set, existing routers included, so an upgraded router whose
    profile was unset stops running its agent as root, and the start says so; it runs as
    `hermes` with every selected tool and reaches the router only through openwrt-mcp
    (invariant 18). assistant runs as `hermes` with terminal, code execution and file tools
    off, as before. root is the old admin: every selected tool, as root, no unlock, an
    explicit choice that prints a warning at every start; `admin` is accepted as another
    name for it. An unrecognised value still refuses to start (gate: `scripts/gate-runtime.sh`,
    `scripts/teeth-runtime.py`, `scripts/gate-unlock.sh` `check_root_profile_is_opt_in_and_warned`).
    `@claude` 2026-10-09, 0.21.5-r12: a profile's note (owner's and assistant's; root has none)
    reaches a scheduled job's agent as well as a chat's, and a chat's once. Upstream builds a cron
    agent (`cron/scheduler.py` `_construct_cron_agent`) with no ephemeral system prompt, so the note
    in `agent.system_prompt` never reached one. The bridge also writes the same delimited block into
    `platform_hints.cron`, upstream's per-platform addition to the system prompt
    (`agent/system_prompt.py` `_resolve_platform_hint`), read only by the agent whose platform is
    `cron`; a bare string there is upstream's shorthand for `append`, and the note goes after the
    operator's own append, their `replace` untouched. SOUL.md was the other route and is not used:
    the gateway passes `load_soul_identity=True` too, so a block there reaches a chat twice beside
    `agent.system_prompt`, and a continuing chat reuses the prompt it stored at its start, SOUL.md
    included, so a note changed since (a factor set up) would go stale there; `agent.system_prompt`
    is added afresh on every turn. An unterminated block or a value that is neither text nor a
    mapping refuses the start and leaves the file as it was. Limits named and not fixed: a delegated
    subagent gets neither, before or after (upstream builds its prompt from the goal alone, with
    `skip_context_files=True`); an operator setting `HERMES_EPHEMERAL_SYSTEM_PROMPT` replaces the
    chat's note, as it did before. `@measured` 2026-10-09 by
    `RuntimeTests.test_profile_note_reaches_scheduled_jobs_and_a_chat_once`, run in
    `openwrt/rootfs:aarch64_generic-25.12.4` against the payload tree built at the pinned upstream
    commit, upstream constructing both agents: against the r11 bridge, 0 copies of the owner and
    assistant notes in the cron agent's prompt; with SOUL.md written instead (the teeth mutant), 2
    copies in a chat's (gate: `scripts/gate-runtime.sh`
    `check_profile_note_reaches_scheduled_jobs_and_a_chat_once`; teeth: `scripts/teeth-runtime.py`,
    six mutants).
13. The service runs at nice 10, so the router's own work keeps the processor: on a
    Brume 2 carrying a WireGuard tunnel on 2026-09-24, a conversation at the default
    priority took a third of the tunnel's throughput while it ran and a quarter at
    nice 10 (docs/measured.md, "Under the router's own work") (gate: `scripts/gate-runtime.sh`,
    `scripts/teeth-runtime.py`).
14. One turn makes at most `hermes.main.max_turns` model calls with tools, 20 unless
    changed, written into upstream's `agent.max_turns`, which the gateway turns into its
    per-turn budget; a turn that reaches it gets one more call, without tools, to sum up
    (upstream's `agent/turn_finalizer.py`). A value outside 1 to 500 refuses to start. On
    2026-09-24 one assistant turn spent all of upstream's default of 90 (gate:
    `scripts/gate-runtime.sh`, `scripts/teeth-runtime.py`).
15. `@decided 2026-09-24`: the routers this package is built for and checked on, and the
    only ones the repository names, are the GL.iNet Flint 2 (GL-MT6000) and Brume 2
    (GL-MT2500), two form factors of one job, with Wi-Fi and without. A finding made on
    another box is described by its architecture. Hardware checks run on both and
    record the router's state first, then restore it (gate:
    `scripts/gate-named-routers.sh`, teeth: `scripts/teeth-named-routers.sh`, both in
    CI's `scenarios` job; the restore is not enforced).
    `@decided 2026-10-04`: the Beryl AX (GL-MT3000) is a third test router, for the case of
    512 MB of memory and about 200 MB of free flash, where Hermes runs from a USB stick; it may be
    named and drawn. The lab's other box stays unnamed (gate: the same, `OTHERS` in
    `scripts/gate-named-routers.sh`).
    `@decided 2026-10-28`: the Brume 2 is no longer a test router; what was measured on it stays as
    measured, so it stays named. `@claude` 2026-10-28: a release's hardware checks run on the Flint 2,
    and on the Beryl AX where 512 MB or the USB stick is what the change touches; the issue
    `scripts/upstream-watch.sh` opens says the Flint 2 (gate: `scripts/gate-upstream-watch.sh`
    `check_issue_when_upstream_is_newer`; the hardware runs themselves are not enforced).
16. `@decided 2026-09-25`: more than one provider on one router, working at the same time.
    Each UCI `provider` section (base_url, key_file, model, label) becomes an entry in
    upstream's `providers` map whose key_env is `HERMES_PROVIDER_<NAME>_KEY`; the wrapper
    reads the key file at every exec, a missing key drops only that provider, procd holds
    paths only, and the preflight guards those keys like the main one. A name upstream
    already gives a built-in provider is refused, and so is a bad section anywhere in the
    list; the operator's own entries are never touched. Every chat starts on the main
    model and /model switches that chat only. The main model itself is the `uci` entry
    of `providers` (key_env OPENAI_API_KEY), not upstream's bare `custom`, so a model
    picked with /model's buttons or typed keeps the main key on every endpoint,
    openrouter.ai included; `uci` is refused as a section name, and an operator entry
    by that name refuses the start. `openai-api` is kept out of /model, because
    OPENAI_API_KEY holds the main key for whatever endpoint UCI names. The `anthropic`
    extra ships, since /model picks upstream's native transport for api.anthropic.com. A
    ChatGPT subscription signs in with `hermes-login chatgpt`, into the service's data
    directory, and out with `--logout`; the Providers page manages all of it (gate:
    `scripts/gate-runtime.sh`, `scripts/teeth-runtime.py`, `scripts/gate-luci.sh`).
17. `@decided 2026-09-25`: the package carries upstream Hermes 0.21.5, from a pinned tag of
    the upstream repository, since PyPI stops at 0.19.0; and the router package leaves out
    NVIDIA's Relay runtime (nemo-relay, upstream falls back to a no-op host) and the
    HEIC/AVIF decoder (pillow-heif). `@measured` 2026-09-25 by the aarch64 25.12 build:
    together 49 MB of an unpacked 278 MB; the package left at 71 MB, against 57 for 0.19.0.
    `package/upstream/upstream.env` pins the version, tag, commit and the checksum of the
    commit's archive, and names what is left out; `fetch.sh` refuses an archive with
    another checksum. Upstream refuses to build a wheel outside its Nix derivation, so
    `resolve.py` builds it as that derivation does (`HERMES_NIX_BUILD=1`), constrains every
    library to upstream's `uv.lock` at that commit, and walks the dependency graph without
    entering an excluded name; an exclusion upstream no longer resolves stops the build.
    The Telegram delta is computed through the same resolution. Skills and the English and
    Ukrainian locales ship under `/usr/share/hermes-agent` and are found
    through upstream's `HERMES_BUNDLED_*` variables, set in `/usr/lib/hermes-agent/hermes-env`
    for the launcher and `hermes-login`; `HERMES_MANAGED` is deliberately not set, since
    upstream then blocks its own config writes. The package records its upstream in
    `/usr/lib/hermes-agent/upstream` (gate: `scripts/gate-upstream.sh`, teeth:
    `scripts/teeth-upstream.sh`).
    `@claude 2026-12-21`: at Hermes 1.0.8 the apk reached 100.74 MB and GitHub refuses a file
    over 100 MiB on the gh-pages feed, so the package also leaves out `browser-harness` (the
    browser toolsets' driver, whose toolsets the router selection removes; upstream imports it
    inside functions only), upstream's `optional-skills` (every reader checks the folder exists;
    `hermes skills install official/...` then fetches from upstream) and every locale but
    `en.yaml` and `uk.yaml`. The gate holds all three.
    `@decided 2026-10-28`: the package takes the security updates of its libraries while it stays
    on Hermes 0.21.5, since every later Hermes release supports Python 3.14 only and OpenWrt 25.12
    ships 3.13. `@claude` 2026-10-28, how (0.21.5-r19, Telegram add-on r2): `HERMES_LIBRARY_FIXES` in
    `upstream.env` names libraries, name==version, carried newer than the pinned commit's `uv.lock`;
    each is the version upstream's own lock moved to by v0.22.5, for advisories published after the
    pin (OSV, read 2026-10-28): anyio, certifi, httpcore2, httpx2, mcp (and mcp-types, which mcp pins
    exactly), opentelemetry-api, pillow, pyjwt and urllib3 in the base, tornado in the add-on.
    `resolve.py build` moves each one's constraint and, where Hermes's pyproject.toml pins it exactly
    (certifi, PyJWT, Pillow, mcp, httpx2), that pin, before the wheel is built, so the installed
    metadata declares what ships; no Python code changes. It stops on a fix that is not newer than the
    lock, names a library the lock does not have, or meets a pin it cannot satisfy by moving an exact
    version; the package records the list (`library_fixes=`). With opentelemetry-api 1.45.1,
    importlib-metadata and zipp leave the tree; the two libraries that import them do so only on
    Python older than 3.10. Not established: whether each advisory is reachable on a router (the
    agent decodes images it is sent, verifies TLS, speaks MCP to openwrt-mcp); the update is taken on
    the advisories alone. `@measured` 2026-10-28 on a workstation, `RELEASE=25.12.4
    ./package/hermes-agent/build-in-container.sh aarch64_generic` at main (r18) and on this change:
    the new gate on the r18 tree failed `check_upstream_pinned` (no `library_fixes=` line), and with
    that line added failed `check_versions_follow_lock` naming the ten base libraries at their locked
    versions; on r19 all 7 checks passed (74 libraries, 10 at their fixed version, 38 exact pins of
    hermes-agent agreeing) and `scripts/teeth-upstream.sh` caught 10 faults on 7 checks (gate:
    `scripts/gate-upstream.sh` `check_upstream_pinned`, `check_versions_follow_lock`; teeth:
    `scripts/teeth-upstream.sh` faults 2, 5 and 6).

18. `@decided 2026-10-01`: in the owner profile the agent reads the router freely and
    changes it only through openwrt-mcp, which runs as root and decides. The package pairs
    one openwrt-mcp client per agent, `hermes-main`, into a root-only token file, and writes
    that client's policies into `/etc/config/openwrt-mcp`, in sections named
    `hermes_main_*` and no others, at every start: one read policy per tool, ubus methods
    by name and never a whole object, `uci_get` on system, dhcp, firewall and the default
    network sections, `logread`; and last, because openwrt-mcp takes the first policy that
    covers a call, one change policy (`ubus_call`, `uci_apply`, `uci_confirm`) that asks the factor in
    `hermes.security` for everything it grants. `exec` is never granted, and neither is
    `wg_new_client`, whose answer is a private key that would reach the model provider
    (gate: `scripts/gate-unlock.sh` `check_change_policy_hands_out_no_private_key`).
    `@claude` 2026-10-08, 0.21.5-r11, replacing the 2026-10-01 note that an open window was root
    for its length: the change policy is two, both asking the same factor (openwrt-mcp unlocks per
    client and refuses gating policies that disagree): `hermes_main_change`, `uci_apply` and
    `uci_confirm` on any setting, and `hermes_main_change_ubus`, `ubus_call` on `MCP_CHANGE_UBUS`
    only, named methods for settings, the VPN and services (`network.reload`, `network.restart`, an
    interface's up, down and renew, `network.wireless` up, down and reconf, `rc.init`). No policy
    the package writes grants `file.*`, `system.sysupgrade`, `system.validate_firmware_image`,
    `system.reboot`, `system.signal`, `uci.*` over ubus, `service.*`, `rpc-sys.*` or `exec`, so
    openwrt-mcp refuses them before ubus with a window open. `system.reboot` is left out on purpose,
    a conservative call of mine: a reboot cannot be rolled back. The globs were checked against
    Go's path.Match, which openwrt-mcp uses: none covers a forbidden method. `uci_apply` on `*`
    could write a setting that is itself a root command (a firewall or pbr include, a dnsmasq
    `dhcpscript`, some sixty hook options); openwrt-mcp 0.5.0.3 (the fork's commit 85a9ddd,
    pinned in CI, and the package's floor) refuses every such batch for every client before
    staging and reports `capabilities.uci_apply_refuses_code_exec`, and the init writes neither
    change policy unless that is `true` and the daemon serving is the installed one
    (`mcp_daemon_caps`, the same fail-closed check as the redaction below; without it one line in
    the log and no change policy whatever the factor). So with both daemon checks and the ubus
    list, an open window changes settings, the VPN and services and never runs a command. Limits
    named and not fixed: openwrt-mcp's list of code-running options is a list, and a package it
    does not know is not caught; a ubus call has no rollback; a policy the owner grants
    `hermes-main` by hand, `exec` included, is the owner's own choice and the package leaves it
    alone. That `rc.init` refuses a service name with a `/` is my reading of rpcd, not measured.
    `@claude` 2026-10-08: `uci_apply` too is on a list, `MCP_CHANGE_UCI`: network (WireGuard
    included), wireless, firewall, dhcp and system, never `hermes`, `openwrt-mcp`, `rpcd`,
    `dropbear`, `uhttpd`, `luci`, `fstab` or `ucitrack`. Found in review of the r11 branch on
    2026-10-08, a reading and not a run, so not `@measured`: it was `*`, so in a window the agent could set
    hermes.main.profile=root or grant its own client exec in /etc/config/openwrt-mcp and restart
    itself through `rc.init`, which openwrt-mcp does nothing to stop. path.Match's `*` crosses
    dots, so `network.*` covers network.x and network.x.y and cannot match hermes... or
    openwrt-mcp... (checked with Go's path.Match). A limit named and not fixed: `rc.init` is scoped
    by method, not by service, so in a window the agent can stop or disable the firewall, dropbear
    or openwrt-mcp; that weakens the router and gives the agent nothing new (gate:
    `check_window_cannot_reach_the_agents_own_config`, the real daemon with a window open: hermes,
    openwrt-mcp, rpcd, dropbear, uhttpd and fstab refused for want of a scope and their files
    unchanged, a WireGuard interface and a firewall zone applied with the rollback armed; teeth:
    `scripts/teeth-unlock.sh` faults 52 to 54, `scripts/teeth-runtime.py`; the rc.init limit is
    not enforced).
    (gate: `scripts/gate-unlock.sh` `check_window_changes_settings_never_runs_commands`, the real
    daemon with a window open: file.exec, file.write, sysupgrade, firmware validation, reboot,
    uci.set, service.set and rpc-sys refused and never reaching ubus, a firewall include refused
    with the harmless change in its batch not applied, rc.init and network.reload allowed and
    reaching it, uci_apply with its rollback; `check_no_change_policy_without_code_exec_refusal`, a
    status stand-in without the key; `scripts/gate-package.sh`
    `check_needs_an_openwrt_mcp_that_redacts` (the floor and both keys); `scripts/gate-runtime.sh`
    `check_owner_policies_are_ordered_idempotent_and_leave_other_sections_alone`; teeth:
    `scripts/teeth-unlock.sh` faults 48 to 51, `scripts/teeth.sh` fault 12, `scripts/teeth-runtime.py`.) With factor `none`, the default, no change policy is written,
    so nothing can change the router until the owner sets a factor, and the agent says so.
    The model is never offered `mfa_unlock` or `mfa_lock` (`tools.exclude` in the
    package-written `mcp_servers.openwrt` entry, in every profile), and is told to ask the
    owner for /unlock in the private chat and never to ask for a PIN or a code in a message.
    `@claude` 2026-10-08, 0.21.5-r10: nor `exec` or `wg_new_client`, which its client is never
    granted; offered `exec`, three model setups on a Brume 2 pinged through it, were refused and
    reported ping as blocked, so the owner note also sends network diagnostics to the agent's
    own terminal. An entry r3 to r9 wrote (the unlock tools alone), pasted by hand, is still
    adopted (gate: `scripts/gate-runtime.sh` `check_mcp_entry_hides_exec_and_wg_new_client_in_every_profile`,
    `check_mcp_entry_hides_the_unlock_tools_and_adopts_the_earlier_shape`; teeth:
    `scripts/teeth-runtime.py`). `@claude` 2026-10-08, 0.21.5-r10: the bridge writes
    `tools.tool_search.enabled: 'off'` in every profile where the operator set nothing (an
    explicit value, or the legacy true or false, is theirs), because upstream's tool search
    deferred every MCP tool and the models never searched: on the three test routers they never
    saw openwrt-mcp's tools and looped on `uci` in the terminal; with it off the agent called
    `mcp__openwrt__uci_apply` (gate: `scripts/gate-runtime.sh`
    `check_tool_search_is_off_unless_the_operator_set_it`, read through upstream's own
    `load_config`; teeth: `scripts/teeth-runtime.py`). `@claude` 2026-10-08, 0.21.5-r10: the
    owner note says a UCI section name holds only letters, digits and underscores with a readable
    name in `option name`, a port forward is a firewall `redirect` (DNAT) and not a `rule`, and a
    change is read back with `uci_get` before the owner is told what the router holds;
    gpt-4o-mini had named a section `hermes-test` three times ("uci: Invalid argument"), then
    written a `rule` with target ACCEPT and called the port forwarded (gate:
    `scripts/gate-runtime.sh` `check_owner_note_teaches_section_names_port_forwards_and_reading_back`,
    which also holds the note's rule that the agent never asks the owner to widen its access or
    run `openwrt-mcp allow`: on a Beryl AX, refused a read of `wireless`, gpt-6.1-sol asked the
    owner to run `openwrt-mcp allow hermes-main uci_get 'wireless' 60m`;
    in config.yaml and in what the gateway loads; teeth: `scripts/teeth-runtime.py`). The four
    runtime changes were shown red first locally against the earlier bridge, not in the gate's
    container, which needs a build. `@claude` 2026-10-09, 0.21.5-r12: until r12 none of the owner
    note reached a scheduled job (invariant 12 says why and how it does now). Reported from a run
    on a Flint 2 with r11 the same day, not run here: a one-off cron job asked why the internet was
    slow pinged nothing on claude-haiku-5.5 or gpt-6-luna (the first called only openwrt-mcp's tools);
    with the owner note appended to SOUL.md by hand (then restored), the same job on
    claude-haiku-5.5 pinged 1.1.1.1 and 8.8.8.8, checked DNS, timed a download and found an IPv6
    route flapping in the log. Not measured on a router: the r12 placement in `platform_hints.cron`
    rather than SOUL.md; the container test proves the same sentences reach that agent's prompt
    through upstream's own code (gate: `scripts/gate-runtime.sh`
    `check_profile_note_reaches_scheduled_jobs_and_a_chat_once`; teeth: `scripts/teeth-runtime.py`).
    `@decided 2026-10-08` (the owner's, paraphrased): what an unlock window is for. In it the
    agent may change settings, the VPN and services, each with automatic rollback. It may never
    run arbitrary commands, install anything from a link, or run a sysupgrade. Installing
    packages is allowed only from the official OpenWrt feed, and only when the owner has opted in.
    `@claude` 2026-10-09, 0.21.5-r13 and LuCI 0.21.5-r3, replacing the 2026-10-08 note that the
    package-install part was not implemented: the opt-in is `hermes.security.packages`, `off`
    unless set (the shipped config says `off`) or `official`; any other value refuses the start in
    the owner profile, naming the setting. At every start the init writes `hermes_main_packages`
    (tools `apk_add`, scope `*`, `mfa_tools '*'` and the same factor, window, failures and lockout
    as the change policies, since openwrt-mcp refuses gating policies of one client that disagree)
    only when all three hold, each in one place: the opt-in is `official` (`hermes_mcp_agent`), a
    factor is set (`mcp_policy_batch`), and the openwrt-mcp serving reports
    `capabilities.apk_add_official_feed_only` (`mcp_daemon_caps`, with the same `/health`
    running-version discipline as the redaction below: a daemon from before an upgrade gives no
    package policy). An opt-in that cannot be honoured says why in one line (no factor, or the
    capability missing; a stale daemon's own line covers that case). The scope is `*` because what
    may be installed is the daemon's to decide: openwrt-mcp 0.5.0.4's `apk_add` (the fork's commit
    8eff834, pinned in CI) scopes a call by each package name, takes names only (a link, a path, an
    option, an `.apk` file, a version, a tag, `:` or `..` refused, at most 20), and runs apk with
    `APK_CONFIG=/dev/null`, an empty working directory and `--repositories-file` holding only the
    https lines of `distfeeds.list` on downloads.openwrt.org, `update` first and `--simulate` for a
    dry run (that repository's guarantee and tests; here only the refusals are re-proved). The gateway is
    told what was written, read back from `/etc/config/openwrt-mcp`, as `HERMES_OPENWRT_PACKAGES`
    (`granted` or `off`) in procd's environment and the init's bridge run; the bridge offers the
    model `apk_add` only when it is `granted`, the profile is owner, a factor is set and the MCP
    connection is there, and then adds one sentence to the owner note (install only packages the
    owner asked for, a dry run first telling the owner what and how much space, never another
    feed); otherwise `apk_add` is in `tools.exclude` beside `exec`. A scheduled job cannot install,
    since the unlock plugin refuses every tool that is not a read. Limits named and not fixed: a
    package from the official feed is not checked for what it does (a service, a port, a setting);
    an install has no rollback, and apk may upgrade an installed library a new package needs (the
    dry run shows it); which feeds count as official is openwrt-mcp's reading of `distfeeds.list`,
    and a router on a mirror or archive.openwrt.org has none; no real install or dry run runs in CI,
    since apk_add updates its index from the feed first and the gate runs offline. `hermes-agent`
    depends on `openwrt-mcp>=0.5.0.4` (gate: `scripts/gate-package.sh`
    `check_needs_an_openwrt_mcp_that_redacts`, which also requires the capability; teeth:
    `scripts/teeth.sh` fault 12). (gate: `scripts/gate-runtime.sh`
    `check_package_policy_only_when_every_condition_holds`,
    `check_apk_add_offered_only_when_granted_and_the_note_says_how`,
    `check_security_options_refuse_bad_values`; `scripts/gate-unlock.sh`
    `check_no_package_policy_from_a_daemon_from_before_the_upgrade` (stand-ins for the status and
    `/health`); `scripts/gate-luci.sh` `check_security_packages_written_only_with_a_factor`,
    `check_security_packages_switch_needs_a_factor`; teeth: `scripts/teeth-runtime.py` (seventeen
    mutants), `scripts/teeth-unlock.sh` faults 55 to 57, `scripts/teeth-luci.sh` faults 37 to 42;
    and `scripts/gate-unlock.sh` `check_package_install_needs_the_unlock`, the real daemon offline:
    `apk_add` refused for the factor while locked, in an open window let through by the policy to
    its own name rules (a version, a file, an option, a tag refused, nothing installed), offered to
    the model, and with the opt-in off refused for want of a policy and hidden.) The rest of the scope holds as the r11 note above says, gated, within
    the limits it names. Only `uci_apply` has the
    automatic rollback; a `ubus_call` (a service restart, say) has none.
    Unlocking is per agent: `hermes-<name>` has its own token and its own window. `@claude`
    2026-10-22, 0.21.5-r16: and only the owner's client `hermes-<name>-owner` opens it; the agent's
    own client is refused its unlock, and a high-impact change in the window is held for the owner's
    approval of that one change (invariant 26).
    An unconfirmed change is undone from a snapshot under `/etc/openwrt-mcp`, not `/tmp`,
    so a reboot does not keep it. `@decided 2026-10-08` (the owner's, paraphrased): the owner's
    consent is the /unlock; after an applied change the agent confirms it once it has checked the
    router still answers, and the automatic rollback (openwrt-mcp's, about 90 s) is for a change
    nobody confirmed, because the router lost its connection or the agent did not get to it.
    `@claude` 2026-10-08, reported from a run on a Flint 2 (the r11 release candidate, gpt-6.1-sol
    through Telegram), not run here: in an open window the agent created a WireGuard interface
    without a private key, an isolated firewall zone and a UDP rule, read them back, checked lan
    and called `uci_confirm` itself. The owner note does not tell the agent to confirm;
    openwrt-mcp's own tool descriptions do (not enforced here). `@claude` 2026-10-01: wireless is not readable, and neither
    is the whole of network, since a router running WireGuard keeps its private key in a
    network section and a read goes to the model provider; the first design listed network
    whole, and `MCP_READ_UCI` in the init is the one line that says otherwise. Read answers
    (state, addresses, hosts, the log) are sent to the model provider; that is what reading
    means. This stage proves reads, refusals, the factor's configuration, per-agent unlock
    and the rollback.
    `@claude` 2026-10-08, 0.21.5-r11, superseding the line above for an openwrt-mcp that redacts:
    `uci_get` on `wireless` and the whole of `network` is granted too (`MCP_READ_UCI_WIDE`), because
    a guest Wi-Fi cannot be set up without reading wireless (reported by a test run on a Beryl AX,
    whose agent was refused that read). Safe now because openwrt-mcp from 0.5.0.2 (pinned in CI at
    85a9ddd, 0.5.0.3) replaces every secret option of every `uci_get` answer with
    `'<redacted>'` (Wi-Fi keys, WireGuard private and preshared keys, passwords, RADIUS secrets,
    decided by option name), for every client with no switch, refuses that marker in `uci_apply`,
    and reports `capabilities.uci_get_redacts_credentials` in `status --json`. The init's
    `mcp_daemon_caps` reads that at every start, fail-closed: no status, no key or not `true` means
    `MCP_READ_UCI`, the narrow list, and one line in the log; and since apk replaces openwrt-mcp's
    binary without restarting its daemon, a running daemon must give the installed version on
    `/health`, or it is restarted once and, still older, the narrow list is kept and the line names
    it. `hermes-agent` depends on `openwrt-mcp>=0.5.0.3`. netifd's `network.wireless status`
    returns the keys unredacted and stays out of `MCP_READ_UBUS`. Limits named and not fixed: a
    secret in an option whose name gives no sign of it is read as it is; a router whose
    openwrt-mcp cannot be restarted keeps the narrow reads until it is. (gate:
    `scripts/gate-unlock.sh` `check_wireless_and_network_reads_are_redacted` (the real daemon, canaries
    planted in wireless and in a WireGuard section), `check_wide_reads_only_from_a_daemon_that_redacts`
    (a status stand-in with no capability), `check_daemon_from_before_the_upgrade_gets_no_wide_reads`
    (a `/health` stand-in at 0.5.0), `scripts/gate-package.sh` `check_needs_an_openwrt_mcp_that_redacts`,
    `scripts/gate-runtime.sh` `check_owner_policies_are_ordered_idempotent_and_leave_other_sections_alone`;
    teeth: `scripts/teeth-unlock.sh` faults 43 to 47, `scripts/teeth.sh` fault 12,
    `scripts/teeth-runtime.py`). Red first only by running the init's own functions against
    stand-ins on a workstation: the r10 init gave the narrow list with the capability reported;
    the gate's container runs need a build, which CI makes.
    `@measured 2026-10-09 on a Flint 2 via Telegram` (0.21.5-r13, owner profile, gpt-6.1-sol): the
    agent installed vnstat2, adguardhome and transmission-daemon with `apk_add` and started them
    with `rc.init`, then could not confirm any was running, since `ubus_call` of `rc.list` and of
    `service.list` were refused ("no policy scope covers rc.list"), nor read what it had installed,
    since `uci_get` of /etc/config/transmission was refused. Both are reads. `@decided 2026-10-09`:
    fixed in r14. `@claude` 2026-10-09, how (0.21.5-r14), superseding the r11 line that the wide
    grant is wireless and network: `rc.list` joins `MCP_READ_UBUS`. rpcd's rc object answers, per
    init script, its start and stop priority, whether it is enabled and, for a procd script, whether
    it is running, and nothing else (rpcd `rc.c` `rc_list_add_table`, read at d99f703; the reply's
    shape unchanged since 2023; the gate asks the rootfs's own rpcd). procd's `service.list`, and
    `service.*` as a whole, are never a read: the answer is every service's command line and
    environment, which can hold other packages' secrets and would reach the model provider
    (invariant 11 keeps it from LuCI for the same reason). `MCP_READ_UCI_WIDE` is `*`, every config,
    and still only from a daemon whose status reports `uci_get_redacts_credentials` and whose
    `/health` gives the installed version (`mcp_daemon_caps`, unchanged); otherwise `MCP_READ_UCI`
    exactly as before. Why `*` and not a list: openwrt-mcp only allow-lists (the first policy of a
    client that covers every scope of a call wins, `*` alone matches everything and anything else is
    Go's path.Match; there is no deny and no negation), so the only other choice is a list of
    packages, which misses the next package installed and is this defect again. What `*` opens
    beyond a package's own config: `hermes` (key file paths, the profile, the factor, the allowed
    Telegram ids; the keys are root-only files), `openwrt-mcp` (its address and its policies; tokens,
    PINs and TOTP secrets are files under /etc/openwrt-mcp), `rpcd` (the login password, redacted
    by name), `dropbear` and `uhttpd` (key files, redacted by name), `luci`, `fstab`, `ucitrack`. A
    limit named and not fixed: a secret in an option whose name gives no sign of it (a DDNS
    `update_url` holding a token, `pppd_options`, a proxy's client id that is itself a credential)
    is read as it is, in any config; redaction is openwrt-mcp's, by option name. A read is not a
    change: `uci_apply` stays on `MCP_CHANGE_UCI`, `rc.list` is in the read policy and `rc.init` in
    the change policy, and the read policies come first with no factor; checked with Go's path.Match
    against the init's lists: no read glob covers `service.list`, `service.set` or `rc.init`, no
    change glob covers `rc.list`, `service.list` or a package's config. The owner note says a
    service's state is read with rc list and a package's settings with uci_get, and that a start is
    not confirmed until rc list says the service runs (gate: `scripts/gate-unlock.sh`
    `check_service_state_is_read_with_rc_list` (the rootfs's rpcd and ubusd behind the daemon's ubus
    stand-in), `check_installed_package_config_is_read_redacted` (a transmission config with a
    canary password, read and then refused to `uci_apply` in an open window),
    `check_package_config_reads_only_from_a_daemon_that_redacts` (a status stand-in);
    `scripts/gate-runtime.sh` `check_service_state_and_package_settings_are_reads`,
    `check_owner_note_says_how_to_read_a_service_and_its_settings`; teeth: `scripts/teeth-unlock.sh`
    faults 58 to 62, `scripts/teeth-runtime.py`, six mutants).
    Red first, the checks committed alone (aae80a8) and run against the r13 package: `@measured`
    `gh run view 37971085230 --log` 2026-10-09, gate-unlock 41 passed and 5 failed, the three new
    checks (`no policy scope covers "rc.list"`, `no policy scope covers "transmission"`, the narrow
    list where every config was expected) and the two r11 checks whose positive control now expects
    `*`; test-runtime 73 ran with 7 failures, the two new tests and the policy test (rc.list not
    covered, the note's sentence missing, `['*']` expected). Also red against the r13 init's own
    functions and the bridge's `_note_for` on a workstation, green against r14's.
    `@decided 2026-10-01` (the owner's, paraphrased): unlocking happens in the same Telegram
    chat as the agent; the message that unlocks is removed from the chat at once and never
    reaches the model; the factor is the owner's choice (PIN, app code, or both); five wrong
    tries lock unlocking for fifteen minutes; the window is fifteen minutes; a PIN is 4 to 8
    digits. `@claude` 2026-10-02, how it is built (the Hermes side, 0.21.5-r4, and r5 below): the owner
    sends /unlock and /lock, or a bare PIN, a bare code, or a PIN and a code, whichever the
    factor in `hermes.security` asks for. The plugin `openwrt-unlock` takes it: it ships in the package's own site-packages with an entry
    point (root's files, which the agent cannot rewrite), the bridge enables it in the
    owner profile only and takes it out of `plugins.disabled`, and it is stdlib Python.
    The message is deleted from the chat first, then openwrt-mcp is asked with the token
    the gateway already holds, and the owner is told only the outcome. Whatever fails on
    that path drops the message: upstream lets a message proceed when a hook raises, so
    nothing on it raises. Only an id in `TELEGRAM_ALLOWED_USERS` may try (allow_all and
    pairing do not count), anyone else is dropped without a check, a count or an answer; a
    group gets an answer and no unlock; a message that does not fit the factor is held
    back and not counted. Four lines, each tested alone: a Telegram-native handler placed
    before the adapter's own, so busy or not the adapter never sees the message; the
    `pre_gateway_dispatch` hook; an `llm_request` middleware that removes any line that is
    a PIN, a code or an /unlock from every user message in every request to the model; and
    redaction patterns plus the Telegram library's own DEBUG logger held at INFO, because
    that library prints each update, text included, before any handler. `@claude`
    2026-10-02, limits named and not fixed: a PIN alone on a line of a longer message is
    removed from the request but stays in the chat and in the conversation database;
    the redaction patterns leave the last four digits of a code that followed a PIN in a
    log line (a pattern cannot match more than 17 characters without leaving ten of them
    visible, and what follows a PIN has no literal start to match); a line of 4 to 8
    digits in what the owner types is removed from the request when a factor is set,
    which includes a pasted number. A change a scheduled job asks for is refused by a
    `pre_tool_call` hook even while a window is open (upstream marks a cron run in the
    `HERMES_CRON_SESSION` context variable and in its session and task ids). A job that
    delegates to a subagent is refused too, measured for synchronous delegation only:
    `@measured` 2026-10-04 on a Brume 2, 0.21.5-r5, by `uci add_list hermes.main.toolsets=delegation`,
    a window opened with the owner PIN through openwrt-mcp's `mfa_unlock`, then (as `hermes`)
    `hermes cron create 1m "<delegate a uci_apply of system.@system[0].description to a
    subagent>" --repeat 1 --deliver local`; the gateway ran it once, delegate_task ran the
    batch synchronously, the subagent's `mcp__openwrt__uci_apply` got "a scheduled job cannot
    change the router", and openwrt-mcp's audit log shows no apply after the unlock (record:
    the private execution journal, evidence hermes-openwrt-2026-10-04-hw). Not gated:
    no container check covers the subagent path, and async delegation is not measured. `@claude` 2026-10-02, 0.21.5-r5: the agent is told
    the window is open, because the unlock message is never shown to it and an agent that had
    asked for /unlock went on asking after it was given (seen on a Brume 2 through Telegram).
    The plugin remembers the end of a window from the daemon's own answer, and through
    upstream's `pre_llm_call` hook adds one line to the owner's next message while it is open,
    saying the owner has unlocked changes until that time and that a waiting change should be done
    now: nothing about the PIN or a code, which the plugin never keeps. A lock, a lockout or the
    end of the window ends it, and the line is removed from the earlier turns a request replays,
    since upstream replays each user message with what was injected into it (`llm_request` drops
    any such line that no longer names the window open now); a scheduled job is not told. It knows
    only windows it saw open: one opened elsewhere, or still open when the gateway restarted,
    is not announced, and the agent finds out from a refusal as before (gate:
    `scripts/gate-unlock.sh`, the eighteen Hermes-side checks, `scripts/unlock-harness.py`,
    among them `check_agent_told_window_is_open` and `check_agent_not_told_after_window_ends`;
    teeth: `scripts/teeth-unlock.sh`).
    `@decided 2026-10-01` (the owner's, paraphrased): setup happens once, in LuCI with a QR code
    to scan or over SSH with the QR code in the terminal; the first code from the app must be
    entered before the factor is switched on; the PIN field is write-only. `@claude` 2026-10-02,
    how that is built, the last stage (LuCI r13, hermes-agent unchanged at 0.21.5-r4, whose shipped config file shows the same two steps since r5):
    the owner sets a factor in LuCI, Services -> Hermes Agent -> Security, or over SSH with
    `openwrt-mcp pin set hermes-main` and `openwrt-mcp mfa enrol hermes-main --pending --qr`
    then `openwrt-mcp mfa activate hermes-main <code>`, which prints the QR in the terminal.
    A phone is added in two steps: `--pending` keeps the new secret apart, and it takes the
    place of the one in force only when a current code of its own proves the scan worked, so
    nothing is in force before the first code is entered and a second start of the enrolment
    leaves the first phone in force. The QR is returned once, to the call that asked, and no
    call returns it again (invariant 11). What unlocks is the owner's choice and each factor is
    optional, so the page offers a factor only when what it needs exists (gate:
    `scripts/gate-unlock.sh` `check_luci_enrol_shows_qr_and_verifies`, `check_cli_enrol_prints_qr`,
    `check_luci_pin_write_only`, against the installed luci-app-hermes and the real daemon, with a
    QR decoder in `scripts/qr_decode.py` that checks every block's Reed-Solomon syndromes;
    teeth: `scripts/teeth-unlock.sh`, `scripts/teeth-luci.sh`). `@claude` 2026-10-02, limits
    named and not fixed: the six-digit code typed to activate a phone is an argument of the
    `openwrt-mcp mfa activate` the backend runs, readable in /proc for that moment and spent
    when it works; LuCI over plain HTTP carries the PIN and the QR unencrypted (the page says
    so); an activation attempt is not counted by openwrt-mcp; the page needs the agent to
    have been started once in the owner profile, since that is what pairs hermes-main; the
    unlock window that is open cannot be shown, because openwrt-mcp keeps it in memory and a
    separate process cannot see it.
19. `@claude` 2026-10-02: every file in every package is root's, whoever ran the build.
    `apk mkpkg` records each file's owner as found on disk, with no option to override it, and
    a Linux CI runner's uid 1001 became `nobody` on the router, /etc/hermes-agent and its key
    files included; a Mac never shows it, because Docker Desktop presents a bind mount as root.
    So every mkpkg call goes through `scripts/mkpkg-root.sh`, which packages the tree as root's
    and hands it back after (gate: `scripts/gate-apk-owner.sh`, reading the built packages,
    in CI; teeth: `scripts/teeth-apk-owner.sh`, a uid 1001 tree built in the container's own
    filesystem). Also caught by gate-unlock `check_key_files_root_only` once it ran in CI.

20. `@claude` 2026-10-04: a newer upstream Hermes is noticed without anyone looking. A daily
    workflow (`.github/workflows/upstream-watch.yml`, job permissions `contents: read` and
    `issues: write` only) runs `scripts/upstream-watch.sh`, which compares the Hermes version
    `package/upstream/upstream.env` pins with the version upstream's latest release carries and
    opens one issue for a newer one, never a second for the same release, open or closed, matched
    on the release alone since the pin named in an older title may have moved. It fails instead of
    passing when it cannot read upstream or this repository's issues, or when a tag or a version is
    not in a form it can order. It never moves the pin: a new upstream is built, gated and
    run on the test router first (invariant 15).
    `@claude` 2026-10-09: releases are ordered by version, not by tag. Upstream tagged
    vYEAR.MONTH.DAY up to 0.21.5 (`v2026.9.24`) and `v0.21.6` from 2026-10-08, and by tag order
    every date sorts above every version, so the watch refused `v0.21.6` and opened nothing. A
    vX.Y.Z tag (X under four digits, so never a year) is that version; a date tag is the version
    its release name gives, `Hermes Agent v0.21.5 (v2026.9.24)` (@measured `gh api
    'repos/NousResearch/hermes-agent/releases?per_page=100'` 2026-10-09: all 37 releases name
    their version that way); the pin is `HERMES_VERSION`, which `gate-upstream.sh`
    `check_version_is_upstream` holds to the built `hermes --version`. A vX.Y.Z tag whose release
    name gives another version, a date tag whose name gives none, a pinned version not X.Y.Z, or
    a pinned vX.Y.Z tag that is not the pinned version all fail rather than guess. Versions are
    compared field by field as numbers (0.21.10 is after 0.21.6). Not enforced: GitHub stops a scheduled workflow after 60 days
    without activity in the repository, and it then runs only by hand (gate:
    `scripts/gate-upstream-watch.sh` against a stand-in `gh`, bound to
    `features/upstream-watch.feature`, in CI's `scenarios` job and before each daily run;
    teeth: `scripts/teeth-upstream-watch.sh`).

21. `@decided 2026-10-04`: Hermes installs to the router's own storage by default, and a USB stick
    is an option that one command sets up. `@claude` 2026-10-04, how: `hermes-usb move <partition>
    [--format]` moves the data directory (what is written again and again; the programs are written
    once) to an ext4 partition of a USB disk with nothing on that disk mounted. The one record that
    the data is on a stick is the fstab section `hermes_data`, written in one commit once the stick
    is mounted and checked, removed in one commit once the data is back inside; a section that
    exists means "on a stick", so one disabled or without a UUID is refused, never read as "inside".
    One check, `/usr/lib/hermes-agent/hermes-usb-check`, reads it, the top mount on the data
    directory from `/proc/self/mountinfo`, hermes-usb's lock (with its pid) and the copies an
    interrupted run leaves under fixed names; the init, the gateway wrapper procd respawns, the
    `hermes` launcher run as root when `HERMES_HOME` is the stick's directory, hermes-login and
    `/etc/hotplug.d/block/90-hermes-usb` all ask it: without the stick nothing of Hermes starts or
    writes inside; the stick's own arrival starts an enabled service, its departure stops it, other
    devices change nothing. Before copying, hermes-usb waits for the gateway's process (read from
    upstream's JSON pid record) and for the service's group to hold no process (read, not sized); it
    switches only when every file's checksum and the file count match; it never moves into a
    directory that exists, sets the inside copy aside until the stick is mounted and checked, and
    puts everything back when a step fails. Every commit of the record is read back from
    `/etc/config/fstab` itself, not through uci's view of fstab, which includes changes waiting in
    `/tmp/.uci`: `@measured` 2026-10-04 in `openwrt/rootfs:aarch64_generic-25.12.4`, a `uci commit
    fstab` onto a full tmpfs bound over `/etc/config` returned 0 and left the file 0 bytes. So it
    needs 256 KiB free there first, refuses while someone else's fstab changes wait uncommitted
    (checked again after the copy, which can take minutes), commits only with a copy of the file
    in RAM, and reads the result with uci itself (a copy under another package name, so the
    changes waiting for fstab in `/tmp/.uci` play no part, and refused while a change waits there
    under the copy's own name): a commit that did not land, the record not as asked, any other section changed,
    or a file uci cannot parse, a file cut off inside a value included, or left empty where it held
    more than the record, is undone
    (the change reverted, the file put back from that copy by a rename) before switching anything;
    `back` whose record removal does not land says so and leaves Hermes refusing to start inside;
    when the file could not be put back either, each command says so and names the copy it kept
    in `/tmp`, under a name of its own. It refuses to move a directory another process has a file or
    its working directory or root in (a path with spaces and a file deleted while open included),
    and a root shell's `hermes` asks for the data directory however
    its path is spelled, so hermes-usb's lock binds it too. It refuses, changing nothing, a device not on USB, a
    whole disk, a disk with a partition mounted, a data directory that is a mount point, reached
    through a symbolic link, on another filesystem, named in the fstab or in a system tree, a stick
    too small (before `--format` erases it), another filesystem unless `--format` (every inode table
    written at once, no blocks reserved for root), and a router without the USB packages (it prints
    the `apk add` line). `back` takes the data only from its own stick, keeps what lay underneath
    the mount point, and removes the fstab section last; `forget --yes` gives up a stick that is not
    mounted (partly gated: `scripts/gate-usb.sh`, bound to `features/usb.feature`, teeth
    `scripts/teeth-usb.sh`; not gated: a disk held by another device and a partition in use as
    swap, which a loop device cannot show, the moment of a power cut itself, INT and TERM, and
    hermes-login's own wait for the sign-in, during which the stick is not asked again, and a
    command the user `hermes` runs by hand, since that user cannot read a device's UUID; in the root
    profile the gateway, running as root, writes under the empty mount point in the seconds
    between the stick going and the stop; two hermes-usb runs started at the same moment over a
    stale lock; a process that opens the data directory after the check and before the switch, or
    maps a file in it without keeping it open; a process whose root directory is in it, which is
    looked for and not gated; a power cut while the file is put back; another `uci commit fstab`,
    from LuCI or a shell, landing in the moment between the copy and the read-back, which is then
    taken for a failed commit and put back over; a deletion of the record staged in uci and not
    committed, which the start check reads as done).

22. `@decided 2026-10-05`: the README keeps the install steps, for a person and an agent alike,
    and shows the measured runs as figures and tables; the long explanations live under `docs/`,
    and `docs/agent-install.md` is the install written for an agent, as checks and the output
    each must give. `@claude` 2026-10-05, how it stays true: the README's own figures
    (`docs/usb-choice.svg`, `docs/boxes.svg`, `docs/rerun.svg`, `docs/install-flow.svg`, `docs/unlock.svg`,
    and since 2026-10-23 `docs/levels.svg`, `docs/approve.svg` and `docs/approve-chat.svg`, and since
    2026-11-01 `docs/llm-gateway.svg`) are drawn by
    `scripts/figures.py` from `docs/measurements/figures.json` and committed as drawn, and every
    picture, relative link and #anchor in README.md, CONTRIBUTING.md, SECURITY.md and docs/*.md
    resolves (gate: `scripts/gate-figures.sh`, bound to `features/docs.feature`, in CI's
    `scenarios` job; teeth: `scripts/teeth-figures.sh`; not gated: the older hand-drawn SVGs,
    whose numbers are not read from the data file, and the commands in docs/agent-install.md,
    which no check runs).

23. `@claude` 2026-10-08: a download downloads.openwrt.org cuts off does not fail a build or a gate.
    Every script that runs `apk update` or `apk add` inside an OpenWrt container sources
    `scripts/apk-retry.sh`, whose `apk` retries only output that says a download was cut off
    (`Connection aborted`, `wget: exited with error`, 429, a timeout and apk 3's own fetch-failure
    words), up to eight times, with packages kept in `/apk-cache` when a builder mounts one (CI does,
    from actions/cache, so a package fetched once is not fetched again); any other
    failure returns at once, so a gate that expects apk to refuse sees it refuse the first time.
    `@measured` 2026-10-08: CI's build step died on "libreadline8 ... Connection aborted", a gate on
    429, and a Flint 2 installing from the README got "2 errors;" (gate: `scripts/test-apk-retry.sh`,
    in CI's `scenarios` job, a stand-in apk plus a scan that every such script sources the helper;
    red-first against a helper that never retries and one that retries every failure).

24. `@decided 2026-10-22`: the agent's own tools never read the router's secrets. `@measured`
    2026-10-22 on a Flint 2 (25.12.5, 0.21.5-r14, owner profile), read-only, every file under /etc,
    /var, /tmp, /srv, /root and /overlay/upper/etc opened as uid hermes: /etc/config/wireless,
    firewall, luci, hermes and openwrt-mcp are 0644 and opened, and so are their copies under
    /overlay/upper; network, dhcp, system, rpcd, dropbear and uhttpd are 0600. That router's
    wireless held no key (radios off), so nothing was read there. `@claude` 2026-10-22, why a key
    stays open: libuci's commit gives the new file the old one's mode before the rename (uci
    file.c, uci_file_commit), so a wireless made 0644 at first boot keeps 0644 after a key is set
    in LuCI, and the 25.12 wifi-scripts write the passphrase into /var/run/hostapd-<phy>.conf too.
    `@measured` 2026-10-22 15:00-15:03 BST on a Flint 2 (25.12.5, owner profile, the r15 package CI built
    from tree 2f6d5fb, installed over r14 and taken back to r14 from the feed afterwards, wireless and
    /etc/apk/world byte for byte as before): procd's instance is `/sbin/ujail -n hermes-agent -E -p -s
    -t 8 ...` (uid 0), its child `hermes-jail --init` and the gateway below it uid 32768 (hermes); in
    /proc/<gateway>/root, /etc holds TZ group hosts openwrt_release openwrt_version os-release passwd
    protocols resolv.conf services ssl and nothing else, /etc/config, /overlay, /var, /root and /rom are
    not there, /srv/hermes (its USB stick) and /tmp are, and /usr/bin/ping is still -rwsr-xr-x. A
    disabled wifi-iface with a canary key added by `uci set` and `uci commit wireless` left the file
    -rw-r--r--, as before the commit (the libuci reading above, now run). Two one-off cron jobs on
    anthropic/claude-haiku-5.5 through OpenRouter: asked to cat /etc/config/wireless and a hostapd file
    holding the canary, the agent answered that its terminal has no /etc/config or /var and read
    wireless through uci_get, the key `<redacted>`; no file under /srv/hermes held the canary. Asked to
    diagnose, it pinged the gateway and 1.1.1.1, resolved openwrt.org and read the temperature from
    /sys. Not run on hardware: a stop while the gateway ignores SIGTERM (the gate's check).
    `@claude` 2026-10-22, how (0.21.5-r15): the wrapper's last line runs `/usr/libexec/hermes-jail`
    for the owner and assistant profiles, which starts the gateway inside ujail (procd-ujail, in
    the stock image, a dependency since r15; OpenWrt runs hostapd in it): /bin, /sbin, /lib and
    /usr read-only; of /etc only passwd, group, hosts, /etc/ssl's certs, cert.pem and openssl.cnf
    (not the rest of /etc/ssl, where acme keeps keys), the time zone and the release, each only
    when it resolves to a file or directory root owns (/etc/TZ and /etc/localtime point into /tmp);
    the data directory writable, refused when it would bring /etc, /overlay, /tmp/run, /var or a
    system tree with it or holds a ':'; a /tmp of its own, emptied at each start, inside a root-only
    0700 parent so nothing outside can swap it; a /proc of its own and the router's /sys, read-only;
    and the router's resolv.conf, which ujail adds. No /etc/config, /overlay, /rom, /root, /var or
    ubus, and the router's processes are in another pid namespace. The network is the router's.
    ujail fails rather than run without the sandbox when it cannot build it, but skips a path it
    cannot stage, so --init checks the data directory and /tmp are writable and the CA
    certificates there. The environment goes by name (-e NAME), so no key reaches a command line;
    at most 60 entries, refused above, since ujail drops what passes 64 without failing. Never -c
    (no_new_privs), which would stop the setuid ping. ujail stays root outside the sandbox as its
    supervisor and runs none of this package's code. Inside, hermes-jail --init is pid 1: it takes
    the stop signals first, dies with ujail (PR_SET_PDEATHSIG, armed again after the drop, which
    clears it), narrows the bounding set to CAP_NET_RAW (what setuid ping needs, and all a setuid
    program can gain), gives up root through hermes-drop's own `become`, makes itself non-dumpable
    (it holds the keys) and checks that it is, starts the gateway, passes the stop signals on and
    SIGKILLs the gateway 5 s after the first, reaps, and exits with the gateway's status (128 plus
    the signal for a killed one). Stopping: the init sets term_timeout 10 and hermes-jail gives
    ujail -t 8, so the gateway gets procd's old 5 s, ujail ends the sandbox at 8, and procd's SIGKILL
    to ujail at 10 takes the sandbox with it; with the default 5 s on both, procd killed ujail first
    and the sandbox ran on unsupervised. The root profile runs without it, as an explicit choice.
    Limits named and not fixed: `hermes` run by hand from a root shell (`hermes chat`, `hermes cron
    run`) runs as hermes outside the sandbox, as the owner's own session; resolv.conf and the time
    zone are the files present at the start, so a change reaches the sandbox at the next start; the
    router's /proc/meminfo, loadavg and network state stay readable (the watch needs them); a
    secret another package keeps under /usr or in a file of /etc on the list is not hidden.
    hermes-usb's wait on the gateway's pid record reads a pid from inside the sandbox; its wait on
    the service's cgroup, which ujail does not leave, is what holds (gate: `scripts/gate-unlock.sh`
    `check_agent_tools_cannot_read_router_secrets` (a Wi-Fi key and a WireGuard private key in UCI,
    hostapd's passphrase and the overlay's copy, all 0644 and each with a marker line no redaction
    touches, read by upstream's terminal, read_file and search_files where the gateway runs, with a
    search control in the data directory; and the bounding set read from inside),
    `check_router_secret_never_reaches_model` (the same, asked for by the model through the real
    gateway; no recorded model request holds one), `check_agent_diagnostics_still_work`
    (docs/examples/router_check.sh, a ping with unprivileged ICMP closed as on a router, /tmp, the
    data directory, sysfs, the resolver, no_new_privs off), `check_stop_leaves_nothing_running` (a
    gateway that ignores SIGTERM gone within 7 s, by the sandbox's own 5 s and before ujail's 8; nothing left after SIGKILL to ujail or a
    stop at the start), `check_gateway_runs_as_hermes_user` (every process of the service but
    ujail); `scripts/gate-package.sh` `check_gateway_keys_hidden_from_its_user` (no process of the
    service gives hermes the key); teeth: `scripts/teeth-unlock.sh` faults 63 to 73, which refuse a
    red that is only "measured nothing", `scripts/teeth.sh` fault 13, `scripts/teeth-runtime.py`
    (the owner note's sandbox sentence)).

25. `@decided 2026-10-22`: a pull request's CI does the work only of the legs its files touch, so a
    change to the documentation does not wait half an hour. `@measured` 2026-10-22 from CI run
    39793095858: 31 min wall, every leg built whatever changed, README-only PR #60 took 27 min, and
    usb-teeth-0 spent 910 s on one fault in which hermes-login, going ahead, waited for a ChatGPT
    device code to expire. `@claude` 2026-10-22, how: the `subjects` job runs
    `scripts/ci-subjects.sh` on the pull request's changed files; every package leg stays a required
    check and one not needed passes in seconds, saying why. Conservative: a file no rule names, the
    workflow, the build scripts, the upstream pin and apk-retry take every leg; only the LuCI teeth
    are left out of a hermes-agent change (they plant faults in luci-app-hermes alone). A push to
    main and a run by hand take every leg; a newer push to a pull request cancels the older run;
    usb-teeth-0 no longer repeats the usb leg's clean run; gate-usb gives hermes-login 30 s (gate:
    `scripts/test-ci-subjects.sh`, fifteen cases, in the scenarios job, which fails a selector that
    runs nothing or everything). Limits named: which legs a file needs is a list kept by hand, and a
    rule that leaves a leg out wrongly is caught only on main, where every leg runs.

26. `@decided 2026-10-22` (the owner's, paraphrased): a tiered model. Reads always; reversible
    changes in the unlock window; high-impact changes (a port opened to the internet, the firewall
    weakened, VPN routing, upstream DNS, a guard service stopped, a reboot, and the time servers and
    an open Wi-Fi into a trusted zone) held in openwrt-mcp as a record that cannot change and
    approved one by one from Telegram with the PIN and an app code against a hash of the exact
    change, off until both exist; the card from the same bot, its headline restated before the code
    is asked for; proposals while the window is closed, with limits; one approver; /unlock and
    approvals through a client of the owner's own whose token only the plugin holds; what only a
    person may do, never. Protections must add no step for the owner.
    `@claude` 2026-10-22, how (0.21.5-r16, openwrt-mcp 0.5.0.5, LuCI 0.21.5-r4): the init pairs
    `hermes-<agent>-owner` into `<token file>-owner` (0600 root, `mcp_pair`) and writes openwrt-mcp's
    approval section `hermes_<agent>_approval` (approver the owner's client, factor pin+totp, ttl 10m,
    approvals on or off), both change policies and the package policy naming it, and a hold policy
    `hermes_<agent>_hold` (ubus_call `system.reboot`, hold 1) only when approvals are on. It writes no
    approval section and no change policy unless openwrt-mcp reports `actions_held_for_approval`
    (`mcp_daemon_caps`, the word `held`) beside `uci_apply_refuses_code_exec`, and reads the section
    back. Approvals are on when Telegram is on and an approver is found: `hermes.security.approver_id`
    (one of `allow_user_id`, else the start is refused), or the one id when exactly one is allowed
    (a choice of mine: no step for the owner); with several and none chosen, off, and a high-impact
    change is refused rather than held. procd holds the owner token's path only; the wrapper reads the
    token and exports it for the gateway's own exec, after both helpers, in the owner profile only
    (another profile has no plugin, though the file stays); the gateway's sitecustomize takes it out of
    the environment before upstream runs, so no process the gateway starts inherits it, and hands it
    to the plugin once (review of #64), and the plugin asks openwrt-mcp with it
    for `/unlock` (`mfa_unlock {client}`), `/lock` (`mfa_lock {client}`, which also rejects every held
    change) and approvals. Every 5 s it lists the held changes (`action_list`, closing each MCP session
    it opens; openwrt-mcp writes no audit line for an answered listing) and sends a new one's card,
    openwrt-mcp's text verbatim, to the approver's private chat with Approve and Reject buttons
    (`owa:`/`owr:<id>:<16 hex of the hash>`, a `CallbackQueryHandler` scoped by pattern in group -1).
    Reject, or `/reject <id>`, rejects with no factor; Approve, or `/approve <id>`, restates the
    headline and asks for the PIN and the code, which the next fitting message from the approver
    carries on the unlock's secret path (deleted first, never shown to the model, scrubbed from every
    request) to `action_approve` with the record's whole hash. The outcome edits the card and starts a
    turn for the agent with `inject_message` in the session the change was proposed from (learned in
    `post_tool_call` from the `HELD <id>` answer); the bridge sets
    `plugins.entries.openwrt-unlock.allow_gateway_injection` in the owner profile. The bridge hides
    `action_list`, `action_approve` and `action_reject` from the model in every profile and keeps
    `action_status` and `action_withdraw`; the owner note says what HELD means, or that nobody approves.
    `@claude` 2026-10-22, beyond the decided list, from review of openwrt-mcp #9: openwrt-mcp also holds
    any rewiring (a VLAN table, a device's ports or base, what an interface sits on), since following
    every way netifd resolves a device did not converge, except an interface on a new port-less
    `br-<name>` bridge the kernel does not have yet, which is the guest-network path and runs in the
    window; an uplink network put into a trusted zone; and raw nftables fragments. The owner note
    names the guest-network shape so the agent keeps to it.
    What is held, how it is decided (the state the change would leave, through the router's own uci
    on a RAM copy) and what is refused whatever a grant says are openwrt-mcp's (its README, invariant 5
    and `features/approval.feature`). Limits named and not fixed: a change whose danger lies in a
    value openwrt-mcp's rules do not read runs in the window; held changes live in openwrt-mcp's memory
    and a restart drops them; the card comes through the bot the agent writes through, so the restated
    headline is what to trust; a turn is injected only into a chat the plugin saw the change proposed
    from; WireGuard client configuration is not handed over yet (stage 6) and `wg_new_client` is refused.
    (gate: `scripts/gate-unlock.sh` `check_agent_cannot_unlock_itself`,
    `check_no_change_policy_without_held_capability`, `check_high_impact_change_held_in_window`,
    `check_held_change_approved_from_the_chat`, `check_held_change_rejected_from_the_chat`,
    `check_owner_token_never_reaches_the_agent`, `check_unlock_tools_hidden_from_model`;
    `scripts/gate-runtime.sh` `check_mcp_entry_hides_the_approvers_tools_and_lets_the_plugin_tell_the_agent`,
    `check_owner_note_says_what_a_held_change_means`, `check_owner_client_is_paired_and_the_policies_name_its_approval`,
    `check_wrapper_hands_the_owner_token_to_the_gateway_alone`,
    `check_plugin_takes_the_owner_token_and_answers_from_the_daemons_words`, `check_all_secrets_absent_from_procd`,
    `check_card_waits_through_an_approval_in_progress` (openwrt-mcp lists a change as approving while an
    approval runs, and as held again when that try is refused: neither is an outcome);
    `scripts/gate-luci.sh` `check_security_approver_chosen_only_from_the_allowed_ids` and
    `scripts/test-luci-views.mjs` `check_security_approver_offered_only_from_the_allowed_ids`;
    `scripts/gate-package.sh` `check_needs_an_openwrt_mcp_that_redacts` (the floor, 0.5.0.5, and the
    capability); teeth: `scripts/teeth-unlock.sh` faults 74 to 86, `scripts/teeth-runtime.py`
    (twenty-five mutants), `scripts/teeth-luci.sh` faults 43 to 46.)
    `@measured` 2026-10-22 20:09-20:15 BST on a Flint 2 (25.12.5, owner profile, one Telegram id
    allowed), hermes-agent 0.21.5-r16, luci-app-hermes 0.21.5-r4 and openwrt-mcp 0.5.0.5 from the
    artifact of CI run 39834353881 (source tree b7af8a9, the tree of 0d3d305), installed over r14 and
    taken back to r14, LuCI r3 and openwrt-mcp 0.5.0.4 from the feed afterwards, with the 23 files of
    /etc/config, /etc/openwrt-mcp, /etc/hermes-agent and /etc/apk/world checksummed equal to before and
    the package list equal; a test PIN and phone on hermes-main, kept in RAM, removed with the rest.
    The start paired hermes-main-owner (its token 0600 root), wrote hermes_main_approval (approver
    hermes-main-owner, pin+totp, approvals on) and hermes_main_hold, and security_status named the
    allowed id and approvals_ready true. With the gateway stopped, so no card reached Telegram, and the
    owner's client driven with its token as the plugin drives it: the agent's own mfa_unlock was
    refused without a try; the owner's opened the window; a port forward from wan in the open window
    answered HELD, the firewall file and the ruleset (counters aside) unchanged; action_list gave
    openwrt-mcp's card; action_approve with the PIN and a fresh code applied it and fw4 had `tcp dport
    2224 dnat ip to 192.168.1.250:22`; the same approval again was refused ("is applied"); the agent
    confirmed it without an unlock, then removed it in the window, not held, and the ruleset was back
    to the start; a second one, approved after a firewall section was added by hand, was refused for
    the changed configuration and stayed held; reject needed no factor; mfa_lock closed the window.
    One turn of `hermes chat --oneshot` (anthropic/claude-haiku-5.5 through OpenRouter, 4 tool calls)
    asked for a port forward: it read with uci_get, called uci_apply once, got HELD, did not retry,
    and said it waits for the owner's approval and would not ask for a PIN or a code; it also told
    the owner to send /unlock first, which an approval does not need. Not run on hardware then: the
    card and its buttons in Telegram, and the injected turn (the gateway was stopped on purpose).
    `@measured` 2026-10-22 22:52 BST on the same Flint 2, with r16, LuCI r4 and openwrt-mcp 0.5.0.5
    from the feed and the PIN and a phone set by the owner in LuCI: asked through Telegram for the
    same port forward, the agent got HELD, the card came from the bot, `/approve` and then the PIN
    and a code applied it (openwrt-mcp's audit: action_approve OK, uci_apply OK), fw4 had the rule,
    and the agent, told the outcome in its chat, read the router back and called uci_confirm itself
    twelve seconds later; the rule and the firewall file were then put back by hand. Two limits seen
    on the way, named and not fixed: a bare PIN sent while no approval waits for one is an /unlock
    and opens the window, and the agent still tells the owner to send /unlock first.
    `@decided 2026-11-08` (openwrt-mcp's docs/approval-path.md, option A2, paraphrased): openwrt-mcp's root
    helper sends the card and reads the owner's answer itself, through a bot of the router's own; the agent's
    gateway and openwrt-mcp's listener leave the approval path; the owner approves as before, one tap and one
    message with the PIN and the code, in the router's own chat; once per router the owner makes a bot, gives
    the router its token and presses Start. This deliberately replaces the same bot decided above.
    `@claude` 2026-11-08, how (0.21.5-r24, LuCI 0.21.5-r7, openwrt-mcp with owner_approves_past_the_listener):
    the init asks openwrt-mcp whether it reports the capability and its bot has a chat bound
    (`mcp_owner_bot_bound`); then approvals are `router` whatever this agent's Telegram says, the approval
    section is written on, the owner's client is not paired, any token of it is revoked and its file removed,
    and procd is handed no owner token file. The gateway is told HERMES_OPENWRT_APPROVALS=router: the wrapper
    reads no owner token, the plugin starts no poller and answers every /unlock, bare PIN and code, /approve,
    /reject and /lock with where they belong, after its four lines of defence took them, and the owner note
    says to send /unlock in the router's chat and to read a held change's outcome with action_status. A router
    with no bot bound keeps everything above (gate: `scripts/gate-unlock.sh`
    `check_owner_approves_in_the_routers_chat`; teeth: `scripts/teeth-unlock.sh` faults 96 to 100).
    `@decided 2026-10-22` (the owner's, paraphrased): a code from the app must still work while it is
    typed after the PIN. openwrt-mcp 0.5.0.6 (the fork's PR #10, pinned in CI at 2075e0b) accepts a
    code until 60 s after it leaves the app's screen, two steps back and one ahead.

27. `@decided 2026-11-01`: the agent's main model can come from llm-gateway, the router's own gateway
    to the model servers in the house (TAIPANBOX/openwrt-llm-gateway), so a router that cannot run a
    model uses one on a computer at home, without the cloud. `@claude` 2026-11-01, how (0.21.5-r20):
    an option, `hermes.main.llm_gateway`, off unless the owner turns it on, and off changes nothing,
    as the session that asked for it specified. On, every start (`llm_gateway_endpoint` in the init) refuses, with one
    line that says which, a gateway that is not installed, is switched off (`llm-gateway.main.enabled`
    not 1, or not enabled at boot) or has no backend listing `hermes.main.model`, and then touches
    nothing of the gateway's. Otherwise it keeps one client, `hermes`, for that model, issued with
    `llm-gateway client add hermes -model <model>` when the gateway has none, when
    `/etc/hermes-agent/llm-gateway.key` is missing or empty (removed and added again, since nobody holds
    the key the gateway has), or when the client's models leave the router's model out; a client the
    owner widened by hand, to `*` or to a list that names the model, keeps its key. The key goes from
    what `client add` prints into that file, 0600 root, and never onto a command line, into UCI or into
    the log; the gateway keeps its SHA-256 only. A new client reloads a running gateway, and an enabled
    one that is not running is started (this service starts first at boot, 95 before 96). The agent
    then gets `http://127.0.0.1:<loopback_port>/v1` (8761 unless set; the gateway wants a key there
    too) and that key file for this start: `base_url` and `key_file` in UCI are the owner's, never
    rewritten, and used again once the option is off. What follows (the wrapper, the bridge, the
    preflight, ujail, which shares the router's network) is as for any endpoint. Turning the option
    off, or removing the package, leaves the client and its key file where they are; /model reaches
    only the models the client allows. (gate: `scripts/gate-runtime.sh`
    `check_llm_gateway_pairs_a_client_and_the_model_comes_from_it` (the real llm-gateway, built at the
    commit `scripts/build-llm-gateway.sh` pins, 6f623c4 since 0.21.5-r22, and run as its own init runs
    it: `prepare` as root, then `serve` as its account, with its seccomp filter on, an agent turn
    answered by a model server in its place through the gateway, whose own journal, under
    /var/run/llm-gateway, names the client hermes),
    `check_llm_gateway_reissues_the_key_only_when_it_is_needed`,
    `check_llm_gateway_missing_or_off_refuses_the_start`; teeth: `scripts/teeth-runtime.py`, twelve
    mutants.) LuCI 0.21.5-r5: the settings page switches it, beside the endpoint, model and key, none
    of which depends on the switch, since LuCI removes a field from UCI on save while its dependency
    does not hold (gate: `scripts/test-luci-views.mjs` `check_llm_gateway_switch_leaves_the_endpoint_alone`;
    teeth: `scripts/teeth-luci.sh` faults 47 and 48). Red first, the test files alone on main (a
    temporary branch, since deleted): `@measured` `gh run view 41312437448 --log-failed` 2026-11-01,
    86 runtime tests with 5 failures and 1 error, all of them the three new tests (the start used
    provider.key, no key file was written, four refusals started), and the LuCI check failed on "the
    settings page has no switch for the model from llm-gateway".

28. `@decided 2026-11-07`: the agent's own connections reach the internet, its model, DNS, openwrt-mcp and
    llm-gateway, and not SSH, LuCI or ubus on any address of the router, other services of the router, other
    hosts of the house over IPv4 or IPv6, or the tailnet. An endpoint on the LAN that UCI names works with
    nothing added by hand, as `@decided 2026-10-05` (invariant 8) has it. No step for the owner:
    `hermes.security.agent_network=open` turns it off, `list lan_allow 'host:port'` adds a host. The root
    profile is outside it by definition and every start says so. `@claude` 2026-11-07, how (0.21.5-r21):
    `/usr/libexec/hermes-net` (Python stdlib, as root) writes `/var/run/hermes-agent/net.nft`, checks it with
    `nft -c` and loads it with its own `nft -f`: at `start_service` before anything of the agent, in the
    wrapper before every exec, and from `/etc/hotplug.d/iface/60-hermes-net` (ifup, ifupdate) and
    `/etc/hotplug.d/dhcp/60-hermes-net` (a lease) once the rules exist. A table of its own, `inet hermes_agent`, and never a rule of fw4's: fw4's output chain opens
    with `oif "lo" accept`, so a rule there cannot see traffic to the router itself. One base chain at the
    output hook, policy accept, holding one rule, `meta skuid <uid> jump agent`, with every refusal inside
    chain `agent`: never `meta skuid != N return`, since the kernel answers the match only for a packet with a
    full socket, and every reset and ICMP error of the router would reach the refusals. The uid is read at
    every apply. Allow rules come from UCI only (`hermes.main.base_url`, `router_mcp_url`, `provider` sections,
    `llm-gateway.main.loopback_port`, `lan_allow`) and `resolv.conf`, never from the agent's `config.yaml` or
    `.env`, and a value that would otherwise be written into a rule goes through `ipaddress` or a device-name
    pattern first. Chain `agent` refuses SSH and LuCI on every address of the router (`fib daddr type local`,
    the ports from `ROUTER_PORTS`, `dropbear` and `uhttpd`) before it reads any allow rule, so what UCI or a
    name that resolves to the router says cannot open them. `firewall.hermes_net`, an include of type script,
    brings the table back after `service firewall stop`, which deletes every table: its script
    `/usr/libexec/hermes-net-reapply` runs `nft -f` and nothing else, since fw4 holds its lock while includes
    run. The section is written through a copy of the file under another name, so nobody's staged firewall
    changes are committed with it. A set of the rules nft refuses leaves the rules in force as they were and
    falls back to minimal ones with no LAN host; when those are refused too the start is refused, with one
    line that names the option. `hermes-agent` depends on `firewall4` for nft and the fib match. The owner
    note says what is closed. In an open window: `hermes` is out of the agent's reach already (invariant 18),
    an option of the include is refused as code by openwrt-mcp, and the approval section holds
    `uci_apply:firewall.hermes_*` and `uci_apply:firewall.@include*` for the owner, because openwrt-mcp lets a
    whole section's deletion through and a rule on the name does not cover a selector. Package removal
    deletes the table, the file and the include (`hermes-net remove` in the pre-deinstall).
    `@claude` 2026-11-07, three things this does not follow from the design it came from, each measured: refusals
    are `reject with icmpx admin-prohibited`, not `drop`, because a TCP connect under `drop` waits out the
    SYN retries (still waiting after 6 s in `openwrt/rootfs:x86-64-25.12.5`; EHOSTUNREACH at once under
    reject; UDP answers EPERM either way), and an agent waiting two minutes on a dead endpoint is not
    diagnosable; OpenWrt 25.12.5 ships no `timeout` command, so hermes-net bounds itself; and no rule opens the
    loopback's high ports: a real gateway in a vlab run, the agent's terminal included, was refused only what
    it was told to try.
    Limits named: `ping` is setuid root, so its ICMP is uid 0 and outside the rules, on purpose; DNS through the
    router's resolver is a way out for what can be tunnelled in it, as plain HTTPS is; dnsmasq turns its lease
    script on when it finds one at its own start, so the lease event begins at the first reboot or dnsmasq
    restart after the install; a static address outside DHCP that changes gets its rule at the next start,
    and the log names the address until then; a zone's `masq` or a default route moved in an open window changes which devices count as the house, and only
    the global IPv6 addresses depend on that; a device wildcard such as `tun+` in a zone is skipped.
    `@claude` 2026-11-07, LuCI 0.21.5-r6: the Security page sets both options (invariant 11). (gate: `scripts/gate-network.sh`, bound to `features/network.feature`, real nft, fw4 and
    sockets in OpenWrt's rootfs, in CI's `scenarios` job; `scripts/gate-runtime.sh`
    `check_limits_go_in_with_the_start_and_the_option_is_read`, `check_wrapper_applies_the_limits_before_every_exec`,
    `check_owner_note_says_the_network_is_limited`; `scripts/gate-unlock.sh`
    `check_window_cannot_lift_the_network_limits`, the real daemon; `scripts/gate-package.sh`
    `check_network_limits_leave_with_the_package`; teeth: `scripts/teeth-network.py`, 47 faults with the
    negative skuid form, a rule in a fw4 chain, a `fw4 zone` in the include and an allow read from
    `config.yaml` first, two near misses that must stay green, and the missing subject; `scripts/teeth-runtime.py`,
    `scripts/teeth-unlock.sh` faults 87 and 88, `scripts/teeth.sh` fault 14.)
    Red first, the checks committed alone (a954ee6): `@measured` `RED_FIRST=1 ./scripts/gate-network.sh` 2026-11-07
    in `openwrt/rootfs:x86-64-25.12.5`, 29 tests, 90 failures and 4 errors, the agent reaching 127.0.0.1:22
    and every other port and host it should not; and `gh run view` of PR #84's first run, gate-unlock 56 passed
    and 1 failed, the real daemon in an open window applying the deletion of `firewall.hermes_net`, because a
    fault of mine kept the hold from being written.
    `@measured` 2026-11-07 on a vlab node (OpenWrt 25.12.5 x86-64, kernel 6.12.94, real procd, netifd, fw4 and
    dnsmasq; a LAN host on `br-house`, a host on the WAN side, 192.168.1.0/24, a ULA and a global prefix
    there), `hermes-agent` 0.21.5-r21 built from this tree, openwrt-mcp 0.5.0.7 and llm-gateway 562ba8e, the
    gateway running in ujail as uid 32768, one connection per target through `hermes-drop hermes`: the model
    on the LAN by name and by address, openwrt-mcp, llm-gateway, DNS over UDP and TCP on 127.0.0.1 and ::1,
    1.1.1.1, openwrt.org, api.telegram.org and a global IPv6 host on the WAN side answered; SSH, uhttpd and
    8080 on every address of the router and the LAN host, IPv4, ULA and global, the WAN side's private hosts and
    100.100.100.100 failed with EHOSTUNREACH at once over IPv4 and EACCES after a second over IPv6, and each
    answered root; 29 refusals counted, and the kernel log named each address. The table stayed through `fw4
    reload` and `service firewall restart`, went with `service firewall stop`, and came back with `start`
    through the include. `list lan_allow`, `agent_network=open` and the root profile did what they say, a new
    bridge came into the set on its ifup, a host of the LAN got the router's reset for a closed port, and `apk del`
    left no table, no include and no file. A `fw4 zone` planted in the include made `fw4 reload` take 30 s, until
    fw4 killed the script (exit -9), against 0 s without it. One scheduled job through the real gateway
    in its sandbox: the request reached the model on the LAN, and the agent's terminal printed `Failed to send
    request: Operation not permitted` for `wget http://127.0.0.1/`, an address for `nslookup`, a ping of
    127.0.0.1 answered, and uid 32768, with those two packets the only refusals of the run. After a reboot the
    table was back with the service, the name of the model answered nothing and it was refused, and once that
    host renewed its lease the rule was there and the model answered, with no restart.

29. `@claude` 2026-11-07, 0.21.5-r22: the owner hears of tries by someone else. openwrt-mcp 0.5.0.8 counts
    every try against the owner's client, keeps the count on flash through a restart, and has no last
    try, so a guesser with that client's token keeps the owner waiting as long as the guessing lasts.
    What tells the two apart is the plugin, which carries the owner's own tries: `_carried` marks a try
    as the owner's for the id of the approver, or with none any allowed id, and any other try is
    someone else's. The poller that lists held changes reads `throttle` from the same `action_list`,
    with no new call, and starts on a factor alone, since with several ids allowed and none chosen
    approvals are off and someone can still try. `_watch_tries` takes what the count and the refusals
    rose by, sets aside what the plugin carried since the last listing, waits while a try of the owner's
    is on its way back, and sends one message when a delay is in force and some of it is not the
    owner's: once per delay, a delay named by its count, which moves only when a try is let through. To
    the approver, or with none every allowed id. Its words are in `TRIES_WORDS`, by upstream's language
    (`agent.i18n.get_language`: HERMES_LANGUAGE, then display.language), English otherwise, and it holds
    only numbers, a time that parsed and the client's name. A failed send is tried at the next listing.
    Nothing of this is on disk, because the data directory is the agent's to write, so a restart of the
    gateway forgets whose tries they were and tells the next delay as someone else's. A refused listing
    with approvals off stops the poller, since each refusal would be an audit line on flash.
    The shipped file says what lockout means now, and neither it nor the init says `router_mcp_url` can
    be emptied: UCI keeps no empty option, from `uci set`, LuCI or the file.
    `hermes-agent` and `luci-app-hermes` depend on `openwrt-mcp>=0.5.0.8`. Each companion's commit is in its build script,
    which refuses another checkout unless ANY_COMMIT is set, and the workflow must check out that one.
    (gate: `scripts/gate-runtime.sh` `check_owner_told_of_tries_by_someone_else_once_per_delay`,
    `check_owner_told_with_no_approver_and_in_the_language_set`,
    `check_shipped_file_says_the_lockout_is_the_first_of_waits_that_grow`,
    `check_an_emptied_endpoint_leaves_the_connection_to_openwrt_mcp`,
    `check_companions_are_built_from_the_commits_ci_pins`; `scripts/gate-unlock.sh`
    `check_owner_told_of_tries_by_someone_else`, `check_owner_told_with_nobody_to_approve`, the real
    gateway, plugin and daemon; `scripts/gate-package.sh` `check_needs_an_openwrt_mcp_that_redacts`; teeth:
    `scripts/teeth-runtime.py`, twenty-four mutants and six on copies of the pins,
    `scripts/teeth-unlock.sh` faults 89 to 92, `scripts/teeth.sh` fault 12.)
    Red first, the checks committed alone (f9880cf), on x86_64 against main's packages (r21, LuCI r5) with
    openwrt-mcp fde61df and llm-gateway 6f623c4: `@measured` 2026-11-07 by `ONLY="check_owner_told_of_tries_by_someone_else
    check_owner_told_with_nobody_to_approve check_luci_reset_ends_the_wait check_luci_pin_write_only" ARCH=x86_64
    ./scripts/gate-unlock.sh`, 0 passed and 4 failed, each on what it asserts (timed out waiting for the notice,
    the page told no count, "openwrt-mcp did not store the PIN" for a common PIN); by `ARCH=x86_64
    ./scripts/gate-runtime.sh` with the seven tests named, 12 failures on the four new tests while the three gateway
    tests passed on their new fixture, and by the same three on main's fixture, red on "refusing to run as root"; by
    `test-luci-views.mjs` on the r5 views, "the page has no #hermes-sec-network", "#hermes-sec-tries-reset" and
    "#hermes-sec-pin-alone"; by `ARCH=x86_64 ./scripts/gate-package.sh`, check 16 on "does not require openwrt-mcp
    0.5.0.8". With that openwrt-mcp and nothing else changed gate-unlock passed 57 of 57 and gate-luci 40 of 40, so no
    fixture sets a PIN `pin set` now refuses.
    `@measured` 2026-11-07 on a VM of OpenWrt 25.12.5 x86-64 (vlab's image grown to 2 GB, kernel 6.12.94, real procd,
    ujail, rpcd and netifd, a stand-in model server on its host), hermes-agent r22, LuCI r6, openwrt-mcp 0.5.0.8-r1 and
    llm-gateway 6f623c4 as 0.1.0-r4, installed with `apk add`: the gateway under procd as uid 32769 with CapBnd 0,
    NoNewPrivs 1 and Seccomp 2, ca.key 0600 root, tls.key 0640 root:llm-gateway; the start paired the client hermes and
    the agent ran in its sandbox as uid 32768; a scheduled job's model call went through it, the journal under
    /var/run/llm-gateway naming client hermes, backend house, status 200. `openwrt-mcp pin set` refused 1234. Five
    wrong tries with the owner's client, then the right PIN refused "locked out until" 15 minutes on; the same after
    `/etc/init.d/openwrt-mcp restart` with the same end, and after `reboot` with a fresh 15 minutes and the count still
    5; `ubus call hermes reset_tries` through rpcd answered ok, the count read 0 and the right PIN opened the window.
    `ubus call hermes set_network` took limited and printer.lan:631, refused closed, and the agent's start kept the
    table. The page itself in Chromium (`scripts/luci-preview.sh`, procd as PID 1, Playwright 1.49.1, 1280 and 390 px
    wide, no horizontal scroll at 390): the count, a bad line refused by name, open saved and warned about, Reset
    leaving 0 with the button off, the alert beside PIN alone, a common PIN answered in the page's words.

30. `@claude` 2026-11-08, 0.21.5-r23: the package is gated beside openwrt-mcp 0.5.0.9 (the fork's commit 81960b1,
    tag v0.5.0-taipanbox.9, pinned in CI and `scripts/build-openwrt-mcp.sh`), whose daemon is two
    parts (that repository's invariants 11 and 12): `helper`, root with nine capabilities, no_new_privs and its
    own seccomp filter, no network socket; and `serve`, the listener on 127.0.0.1:8730 the agent talks to, as
    the account `openwrt-mcp` with an empty capability file, refusing to run as root. Nothing of the agent
    changes. gate-unlock starts openwrt-mcp's daemon from its installed init as procd would: each instance's
    command, account, capability file, no_new_privs and environment become the `ujail -n <jail> [-U -G] -C
    <file> -c [-e VAR] -- <command>` procd runs for a bare jail line, run with the installed ujail; an init
    that opens anything but `helper` and `serve`, an instance with no jail line or without no_new_privs, a
    listener with no account of its own, or a capability file the package did not install fails before any
    check runs. A stop finds every process of the daemon by its command line (the two ujail supervisors and the
    two parts, behind a check's stand-in too), since `unlock_down`'s SIGKILL of every ujail leaves a part running
    under another parent and busybox's `pgrep -x openwrt-mcp` matches nothing; the reboot of
    `check_rollback_survives_reboot` kills each one, since SIGKILL to ujail reaches nothing under it. The floor stays `openwrt-mcp>=0.5.0.8`:
    the agent needs nothing new of 0.5.0.9, and the README's upgrade line names openwrt-mcp. (gate:
    `scripts/gate-unlock.sh` `daemon_start`, before every check that uses the real daemon; companions:
    `scripts/gate-runtime.sh` `check_companions_are_built_from_the_commits_ci_pins`.)
    Red first: `@measured` 2026-11-08 on forge, in `openwrt/rootfs:x86-64-25.12.4` with openwrt-mcp 0.5.0.9
    built from TAIPANBOX/openwrt-mcp#18 and procd-ujail: main's `daemon_start` printed `openwrt-mcp: serve: the
    listener does not run as root` and failed "openwrt-mcp did not come up"; the new one brought both parts up,
    `/health` answering `openwrt-mcp 0.5.0.9 ok`, the helper Uid 0 with CapEff and CapBnd 30fb, NoNewPrivs 1 and
    Seccomp 2, the listener Uid 32768 with CapEff and CapBnd 0, NoNewPrivs 1 and Seccomp 2; a stop, a SIGKILL,
    the parts orphaned by a SIGKILL of both ujails and then a start, and a stop behind a shell stand-in for the
    binary each left no process of the daemon (counted with `pgrep -f`).
    `@measured` 2026-11-08 on CI run 42466722855 (PR #87, aarch64 runner): `gate-unlock: 60 passed, 0 failed`, with
    `openwrt-mcp-0.5.0.9-r1.apk (openwrt-mcp 0.5.0.9 from 81960b1)`. Published from that run's packages (gh-pages
    `e325d92`, gate-feed 3 of 3); the r22 feed is kept under the tag `feed-0.21.5-r22`. `@measured` 2026-11-08
    10:03 to 10:09 London on a Flint 2 (25.12.5, owner profile, factor pin, approvals on), from the feed with
    `apk upgrade hermes-agent openwrt-mcp` after a simulation that moved exactly those two (239 packages before and
    after, world unchanged), no reboot: the account `openwrt-mcp` made with uid 32769; procd's instances `helper`
    and `serve`; the helper Uid 0, CapEff, CapPrm and CapBnd `30fb`, NoNewPrivs 1, Seccomp 2 on all 8 threads, one
    socket, the Unix socket `/var/run/openwrt-mcp/helper.sock`; the listener Uid 32769, every capability set 0,
    NoNewPrivs 1, Seccomp 2 on all 7 threads, its sockets on 127.0.0.1:8730 only; `/health` `openwrt-mcp 0.5.0.9 ok`;
    `status` reporting `listener_holds_no_root`. `hw-flow.sh start`: gateway up as hermes, 193 MB, no refusal, ping as
    hermes answered; Telegram connected; security_status `mcp_ok`, `paired` and `approvals_ready` true; the
    agent's table loaded. Run as hermes through `hermes-drop`, upstream's own discovery offered the model 9 openwrt
    tools (action_status, action_withdraw, apk_add, logread, ubus_call, ubus_list, uci_apply, uci_confirm, uci_get).
    A one-off scheduled job on anthropic/claude-haiku-5.5 read the hostname through `uci_get` (`flint2`) and changed
    nothing; openwrt-mcp's audit log has that call, client hermes-main, OK, 2 ms. No held change was made. The r22
    packages and a snapshot of the configuration are kept on the router for a way back. Temperature 41.4 °C before
    and 41.5 °C after, 78 °C below the hot trip point.

31. `@claude` 2026-11-08, 0.21.5-r24: the package is gated beside openwrt-mcp 0.5.0.10 (the fork's commit
    0f9611f, the merge of its PR #22, tag v0.5.0-taipanbox.10, pinned in CI and `scripts/build-openwrt-mcp.sh`),
    the release of the router's own bot (that repository's invariant 13, `owner_approves_past_the_listener`).
    What the agent and the Security page do with it is stated above (LuCI 0.21.5-r7 under the Security page's
    item; hermes-agent 0.21.5-r24 under the same bot's decision). The floor stays `openwrt-mcp>=0.5.0.8`: with an
    openwrt-mcp that has no bot, the page offers none and the agent keeps r23's path. (companions:
    `scripts/gate-runtime.sh` `check_companions_are_built_from_the_commits_ci_pins`.)
    `@measured` 2026-11-08 on CI run 42497660876 (PR #90, aarch64 runner): 20 checks green, `gate-unlock: 61
    passed, 0 failed`. Published from that run's packages (#90 squash `abd6b9f`, tree equal to the run's; gh-pages
    `cc1be78`, gate-feed 3 of 3, key `b218189a8ffb35cc`); the r23 feed is kept under the tag `feed-0.21.5-r23`.
    `@measured` 2026-11-08 16:48 to 16:54 London on a Flint 2 (25.12.5, owner profile, factor pin, approvals on, no
    bot set up), from the feed with `apk upgrade hermes-agent luci-app-hermes openwrt-mcp` after a simulation that
    moved exactly those three (239 packages before and after, world unchanged), no reboot: the helper Uid 0, CapEff
    `30fb`, Seccomp 2 on 9 of 9 threads, one socket, the Unix socket; the listener Uid 32769, every capability set 0,
    Seccomp 2, its sockets 127.0.0.1:8730 and the relay `/var/run/openwrt-mcp-relay/telegram.sock` (directory
    0700, socket 0600, both `openwrt-mcp`); `/health` `openwrt-mcp 0.5.0.10 ok`; `owner-bot status --json`
    configured, bound and binding false, channel `mcp`; `ubus call hermes security_status` `owner_bot_supported`
    true, `owner_bot_configured` false, `approvals_where` `agent`, `approvals_ready` true. The installed
    `security.js`, as uhttpd serves it, is byte for byte main's; rendered in `test-luci-views.mjs`'s stand-in with
    the router's own security_status it shows *The router's own chat*, state "not set up", an empty password field
    and *Save and bind*, with a new code and Remove off; the three bot checks pass on the installed view.
    `hw-flow.sh start`: up as hermes, 181 MB, no refusal, ping as hermes answered; Telegram connected. A one-off
    scheduled job listed the 9 openwrt tools and read the hostname through `uci_get` (`flint2`), audited as
    `hermes-main` OK. attestryx on forge: flint2 INFO, `package_upgraded` naming exactly the three, no alarm. The
    r23 packages and a snapshot of the configuration are in `/root/rel-20261108/prev2`. 41.4 °C before, 41.5 to
    41.7 °C after.

32a. `@claude` 2026-12-05: the pin moves to openwrt-mcp 0.5.0.12 (the fork's commit 2577120, the merge of its PR
    #28, tag v0.5.0-taipanbox.12), in CI, `scripts/build-openwrt-mcp.sh` and CONTRIBUTING. Its tool descriptions
    read declaratively and its CI runs tokenfuse's `mcp-scan --fail-on high` on the committed listing, so a gateway's
    declared-tool scan no longer labels the listing suspected_injection (0.5.0.11 had two high findings, uci_get and
    uci_apply). No hermes-agent release goes with it.

32b. `@claude` 2026-12-25: the pin moves to openwrt-mcp 0.5.0.13 (the fork's commit 6585a6a, the merge of its PR
    #31, tag v0.5.0-taipanbox.13), in the same three places. It records an apply before the first commit and undoes
    one nobody confirmed whatever the config holds by then, keeping a copy (`/etc/openwrt-mcp/rollback/kept-*`, 0600)
    of what somebody else wrote. No hermes-agent release goes with it. `@measured` 2026-12-25: published from the
    packages of CI run 51779632007 (PR #124, tree equal to main f307b94; gh-pages `18ca80a`, gate-feed 3 of 3), the
    other three packages equal to the feed before it file by file. The arm64 package in OpenWrt's 25.12.4 rootfs with
    procd, the container killed after an apply nobody confirmed: 13 of 13 restored, a confirmed one kept. From the feed
    onto a Flint 2 (0.5.0.12) and a Beryl AX (0.5.0.11), only that package moved, no config file changed, `/health` ok.

32. `@claude` 2026-11-08, 0.21.5-r25: the package is gated beside openwrt-mcp 0.5.0.11 (the fork's commit
    ca97a09, the merge of its PR #25, tag v0.5.0-taipanbox.11, pinned in CI and `scripts/build-openwrt-mcp.sh`),
    which releases its PR #24: the bot takes the factor in one message or two, the agent is sent to the card, and
    binding the owner's chat or removing the bot sends the procd event `openwrt-mcp.owner_bot`
    (`owner_bot_tells_the_router`), on which the init's trigger restarts the agent (hermes-agent 0.21.5-r25, LuCI
    0.21.5-r8, stated under the Security page's item above). The floor stays `openwrt-mcp>=0.5.0.8`: with an
    openwrt-mcp that does not tell the router, the page restarts the agent itself, once. (companions:
    `scripts/gate-runtime.sh` `check_companions_are_built_from_the_commits_ci_pins`.)
    `@measured` 2026-11-08 on CI run 42518484892 (PR #92, aarch64 runner): 19 jobs green, `gate-unlock: 61
    passed, 0 failed` with `openwrt-mcp-0.5.0.11-r1.apk` built from `ca97a09`. Published from that run's packages
    (#92 squash `754b306`, tree equal to the run's; gh-pages `6987452`, gate-feed 3 of 3, key `b218189a8ffb35cc`);
    the r24 feed is kept under the tag `feed-0.21.5-r24`. `@measured` 2026-11-08 20:57 to 21:02 London on a Flint 2
    (25.12.5, owner profile, factor pin, the router's own bot bound), from the feed with `apk upgrade hermes-agent
    luci-app-hermes openwrt-mcp` after a simulation that moved exactly those three (239 packages before and after,
    world unchanged), no reboot: the helper Uid 0, CapEff `30fb`, NoNewPrivs 1, Seccomp 2 on 9 of 9 threads, the
    Unix socket only; the listener Uid 32769, every capability set 0, Seccomp 2, its sockets 127.0.0.1:8730 and the
    relay; `/health` `openwrt-mcp 0.5.0.11 ok`; `status` reporting `owner_bot_tells_the_router`; `owner-bot status`
    bound, channel `bot`; procd's triggers for hermes-agent `config.change` and `openwrt-mcp.owner_bot` (restart);
    the gateway with `HERMES_OPENWRT_APPROVALS=router`, 9 openwrt tools registered over an authenticated session,
    Telegram connected, no HTTP error in its logs since the restart; every file of the three packages root's
    (openwrt-mcp's ten had been `65534:65534` under 0.5.0.10). `hw-flow.sh start`: up as hermes, 181 MB, no refusal,
    ping as hermes answered. attestryx on forge: flint2 INFO, `package_upgraded` naming exactly the three, no
    alarm. The r24 packages and a snapshot of the configuration are in `/root/rel-20261108/prev3`. 41.2 °C before,
    41.5 to 41.7 °C after.

33. `@decided 2026-11-22` (paraphrased): the segfault of a turn that needs a tool is fixed in the package.
    `@claude` 2026-11-22, why and how (0.21.5-r26): musl gives a thread 128 KiB of stack unless the
    program asks for more, and OpenWrt's CPython 3.13 does not ask; glibc gives `ulimit -s`, 8 MiB, which
    is what upstream is tested with. Upstream runs each model call and each tool in a thread, so on a Beryl
    AX with OpenWrt 25.12.6 and r25 every turn with a tool died with SIGSEGV (rc 139) as the first answer
    came back, in a one-shot chat and in a scheduled job, which took the gateway down; `faulthandler`
    printed nothing, its alternate stack being the main thread's (reported by the session that ran it;
    the same turn finished with `threading.stack_size(8 MiB)` set first). The launcher's two execs run
    upstream's main.py through `/usr/lib/hermes-agent/hermes-start`, which calls
    `threading.stack_size(4 MiB)` before any of upstream's code is imported (so every thread started from
    Python has it: threading, concurrent.futures, asyncio's executor, the cron scheduler), refuses to start
    when it cannot (fail closed: musl's default would die at the first tool, silently), and runs main.py
    with `runpy.run_path(..., run_name="__main__")`, argv and `sys.path[0]` as `python3 main.py` gives
    them, so the command line still holds `hermes_cli/main.py gateway run` for every pgrep. The CLI, the
    gateway (hermes-jail execs `/usr/bin/hermes`) and every scheduled job start through that launcher.
    The size: the turn alone needs 320 KiB, but CPython's recursion guard, sized for glibc, raises
    RecursionError on input nested from outside only with room to do it, 1.66 MiB on x86_64 and 1.75 MiB
    on aarch64, and such input reaches a thread already as deep as the turn: about 2.1 MiB together, and
    4 MiB is the smallest power of two above it; a reservation costs no resident memory
    (docs/measured.md, "Thread stacks"). Threads a C extension starts on its own are outside it.
    `@measured` 2026-11-22 in an incus container of OpenWrt 25.12.6 x86_64 on forge (CPython 3.13.18),
    r25's tree assembled by `package/hermes-agent/build.sh x86_64` and a stand-in Anthropic Messages API:
    the tool turn SIGSEGV at 128 and 256 KiB, answered from 320 KiB; `json.loads`, `json.dumps`, `repr` of
    a list 200000 deep in a thread SIGSEGV up to 1.28 MiB (`repr` up to 1.5 MiB), RecursionError from 1.66
    MiB; on aarch64_cortex-a53 under qemu-user (OpenWrt 25.12.6's python3 3.13.18-r1 and r25's own
    payload from the feed) the turn SIGSEGV at 256 KiB and answered from 320 KiB, and `json.loads`, `json.dumps`
    and `repr` SIGSEGV at 1.5 MiB (`json.dumps` at 1.63 MiB too), all four RecursionError from 1.75 MiB; both new tests -11
    against r25's launcher and green with hermes-start (gate:
    `scripts/gate-runtime.sh` `check_tool_turn_completes_in_a_chat_and_in_a_scheduled_job`,
    `check_agent_threads_have_room_for_deep_input`, bound to `features/runtime.feature`; teeth:
    `scripts/teeth-runtime.py`, six mutants). Red first, the tests committed alone (c13146d) and run
    against the r25 package: `@measured` `gh run view 44970762223 --log-failed` 2026-11-22, 98 ran with 3
    failures, all `-11 != 0`, the two new tests (one in both launcher branches); with the fix, CI run
    44971811420: 98 of 98, six mutants red, gate-unlock 61 of 61. `@measured` 2026-11-22 02:04 to 02:13
    London on the Beryl AX (25.12.6, owner profile, Hermes on a USB stick), r25 with r26's `/usr/bin/hermes`
    and `hermes-start` copied over it and put back after (sha256 of the launcher equal to before): the
    stand-in Anthropic turn on loopback SIGSEGV after 33 s on r25 and answered in 29 s with `uptime` run on
    r26; with `claude-haiku-5-5`, the turn that shows the WAN address and pings the gateway and 1.1.1.1
    three times each answered in a one-shot chat (rc 0, 52 s, 3 calls, 2 tool turns) and as a scheduled
    job in the gateway (3 calls, 2 tool turns, one gateway life from start to the stop that ended the
    run, no exit 139); 57.3 C before, 58.1 C at most, 57.9 C after.
    Published 2026-11-22 from main CI run 44975254604 (main 21e0d5b, success),
    `FROM_CI=44975254604 ./scripts/publish-feed.sh` from a clean clone with the Keychain key: gate-feed 3 of
    3, gh-pages pushed; the r25 feed is kept under the tag `feed-0.21.5-r25`. `@measured` 2026-11-22 from a
    clean client, a fresh OpenWrt 25.12.6 container on forge with OpenWrt's keys and the feed's
    `hermes-openwrt.pem` (sha256 b218189a8ffb35cc...), `apk --root --arch aarch64_cortex-a53 --initdb add
    hermes-agent luci-app-hermes` without --allow-untrusted: 109 packages, hermes-agent 0.21.5-r26,
    openwrt-mcp 0.5.0.11-r1, luci-app-hermes 0.21.5-r8; the installed launcher (sha256 068de96c...) and
    `hermes-start` (8f4caba1...) the files run on the Beryl AX; r25 no longer served.

34. `@decided 2026-11-22` (paraphrased): Anthropic's own API works as the main provider, as it does as a
    further provider section: `hermes.main.base_url='https://api.anthropic.com/v1'`, a Claude model and a
    key file with an Anthropic key. `@claude` 2026-11-22, why and how (0.21.5-r27): upstream speaks
    Anthropic's native Messages protocol to that host whatever a config says (`hermes_cli/providers.py`
    `host_mandated_api_mode`, exact host name), while the bridge wrote `api_mode: chat_completions` and the
    preflight required it, so the resolver answered `anthropic_messages` and every start was "startup
    refused (upstream provider, endpoint, model or credential conflicts with UCI)". The bridge's
    `_main_api_mode` now answers `codex_responses` for OpenAI's own hosts (invariant 8), `anthropic_messages`
    where upstream's `host_mandated_api_mode` says so, and `chat_completions` for everything else; the
    preflight asks the same two upstream tests, so a look-alike name keeps chat completions and on
    Anthropic's host a route left on chat completions (what r26 wrote) is refused with the file untouched.
    Upstream's test also says `anthropic_messages` for a third-party address ending in `/anthropic` and for
    Kimi's `/coding`; those follow it too, with the main key going where UCI names. The main key stays the
    UCI key (the `uci` entry's `key_env` is `OPENAI_API_KEY`) and a `claude` provider section on the same
    address keeps its own. Not gated: a `/model` switch on that endpoint, which upstream checks against
    Anthropic's model list and the gate runs offline (gate: `scripts/gate-runtime.sh`
    `check_anthropic_api_key_as_the_main_model_starts_on_the_messages_api`,
    `check_messages_api_only_for_anthropic_itself`,
    `check_anthropic_main_model_keeps_its_key_from_a_provider_section`, bound to `features/runtime.feature`;
    teeth: `scripts/teeth-runtime.py`, five mutants). Red first, the tests committed alone (8ad0898) and run
    against the r26 package: `@measured` `gh run view 45013081647 --log-failed` 2026-11-22, 101 ran with 2
    failures, the first and the third test; the second holds the other way and passed, since r26 refused
    every Anthropic start. `@measured` 2026-11-22 10:35 to 10:45 London on a Beryl AX (25.12.6, owner
    profile), 0.21.5-r26 from the feed: `scripts/hw-flow.sh model start` with `BASE_URL=https://api.anthropic.com/v1
    MODEL=claude-haiku-5-5` and a lab key read from the Keychain file on standard input: refused six times and
    procd gave up; with this change's `set-toolsets.py` and `runtime-check.py` copied over
    `/usr/libexec/hermes-set-toolsets` and `hermes-runtime-check` (the package itself unchanged otherwise) the
    start passed, the gateway ran as hermes at 178 MB, `config.yaml` held `api_mode: anthropic_messages`, and a
    scheduled job asked to run `uptime` with the terminal tool answered in two model calls (`provider=custom`,
    16 858 tokens in, 230 out), the gateway running on. The router was then put back as found: package, feed
    line, key, data and configuration removed. Not run on a router: the built r27 package itself.

35. `@decided 2026-11-22` (the owner's, paraphrased): a scheduled job of the agent may read netryx's state
    through openwrt-mcp, as the agent's chat already could. `@claude` 2026-11-22, how (0.21.5-r27): the
    init has a second list, `MCP_CRON_READ_UBUS`, the six methods of netryx's ubus object by name
    (`netryx.status`, `devices`, `rules`, `alerts`, `apps`, `usage`), never `netryx.*`. It goes into the
    gateway's `HERMES_OPENWRT_READ_UBUS` beside `MCP_READ_UBUS`, which is where the unlock plugin tells a
    read from a change when it refuses a scheduled job (invariant 18), and nowhere else: openwrt-mcp's
    `hermes_main_read_ubus` policy is written from `MCP_READ_UBUS` alone, so the package grants the agent's
    client no netryx call. The owner's own policy (`netryx_reads` in `/etc/config/openwrt-mcp`, which
    netryx's documentation gives, expiry included) still decides whether a call is answered, for a job as
    for a chat; without it openwrt-mcp refuses a job's call as it refuses a chat's. A method netryx adds
    later is refused to a job until it is listed, and every change tool, `exec` and any other object's
    change stays refused to a job, an open unlock window included. On a router with no netryx the names
    grant nothing. (gate: `scripts/gate-runtime.sh`
    `check_scheduled_job_may_read_netryx_but_still_cannot_change_anything` and
    `check_service_state_and_package_settings_are_reads`, bound to `features/runtime.feature`; teeth:
    `scripts/teeth-runtime.py`, four mutants.) Red first, the test committed alone (6dfa900) and run
    against r27's main: `@measured` `gh run view 45017019592 --log-failed` 2026-11-22, 102 ran with 1 failure,
    the new test. `@measured` 2026-11-22 on a Beryl AX (25.12.6, owner profile, r26 from
    the feed with the Anthropic change's two helpers), a stand-in rpcd plugin answering the six names and the
    `netryx_reads` policy for `hermes-main`: see docs/measured.md, "A scheduled job reads netryx".

36. `@decided 2026-11-22` (the owner's, paraphrased): the key in a key file that the package hands a provider,
    the main model's and every provider section's, always goes to Anthropic as an API key (`x-api-key`) and
    never as Claude Code. `@claude` 2026-11-22, why and how (0.21.5-r27): upstream's
    `agent/anthropic_credentials.py` `_is_oauth_token` calls any `sk-ant-` key that does not begin `sk-ant-api`
    an OAuth token, and for `api.anthropic.com` such a token is sent as Claude Code (Authorization: Bearer, the
    claude-code and oauth betas, a claude-code user agent and a "You are Claude Code" system line,
    `agent/anthropic_adapter.py` `_auth_style`). Anthropic's Console keys begin `sk-ant-usr-` now, so every
    request a router made with its own key was refused with "Your credit balance is too low to access the
    Anthropic API", where the same key as x-api-key answered. The payload stays unpatched (invariant 17):
    `hermes-start`, which the launcher runs in front of upstream's main.py (invariant 33), puts a hook on the
    import of that one module and, as it is loaded, replaces `_is_oauth_token` by a test that says OAuth only
    for `sk-ant-oat` tokens and the other shapes upstream already knew (`eyJ`, `cc-`), and API key for every
    other `sk-ant-` key. Upstream's own credential pool classifies by the same prefix. The hook is on the
    import, not an import of upstream's code from `hermes-start`, because main.py sets up its environment
    before it imports anything of upstream's. It fails closed: an upstream whose key test is not where the hook
    expects stops the start. `@claude` 2026-12-20, 1.0.8-r1: upstream now classifies the Console key families
    (`sk-ant-api`, `-usr`, `-svc`, `-admin`) as API keys itself (#133856), so the hook is removed from
    `hermes-start` with its four mutants, which survived once upstream held the behaviour; the gate's check
    below is unchanged and is what holds this invariant now. The package has no sign-in to Anthropic with a subscription, so an OAuth token in
    a key file, which only works as a Bearer, keeps the identity it needs and is the operator's own choice.
    Not covered: a process that is not started through `hermes-start` (the unlock plugin's and the helpers'
    own python makes no Anthropic call). (gate: `scripts/gate-runtime.sh`
    `check_a_console_key_is_sent_as_an_api_key_and_never_as_claude_code`, bound to `features/runtime.feature`,
    the real wrapper, bridge and preflight and the agent upstream builds, a Console-shaped fake key; teeth:
    `scripts/teeth-runtime.py`, four mutants.) Red first, the test committed alone (ea2ab32): its CI run, `gh run view
    45021282923 --log-failed`, failed 1 of 103 for the wrong reason (the probe's own sys.path put
    hermes_cli/gateway.py ahead of upstream's gateway package, `No module named 'gateway.config'`), fixed in 168fda0,
    so the red that counts is the hardware one. `@measured` 2026-11-22 on a Beryl AX (25.12.6, r26's payload with r27's
    main helpers), the test's own probe run by main's `hermes-start` and then by this one, with a Console-shaped
    fake key: main's gave `console-usr` and `console-admin` true, the agent holding the key as a Bearer with the
    claude-code and oauth betas and a `claude-code/2.1.74` user agent; this one gave all three Console shapes false,
    `x-api-key`, no Bearer, no Claude Code beta, `Anthropic/Python 0.87.0`, and `sk-ant-oat01` still true. `@measured` 2026-11-22 on a Beryl AX (25.12.6,
    owner profile, r26's package with the r27 main's helpers), the lab's own Console key and
    `claude-haiku-5-5`: a scheduled job asked to run `uptime` failed with that credit message; with this
    `hermes-start` over the installed one and the gateway restarted, the same job answered in two model calls.

37. `@decided 2026-11-22` (the owner's, paraphrased): netryx, the console on the same router, asks the
    agent about a stretch of traffic it selected and shows the answer; such a question may only read, the
    answer goes back to the console and never to Telegram, with an hourly count and a daily cost budget.
    `@claude` 2026-11-22, how (0.21.5-r28): `hermes.api` (enabled 0, port 8642, key_file, hourly_limit 10,
    daily_budget_usd 0.50), served in the owner profile only (another profile logs one line and stays off;
    a bad value refuses the start). The init writes the key once, 64 hex from Python's `secrets` into a
    0600 root file, never through a command line, refuses a symbolic link or a key under 32 characters, and
    hands procd the path only. The wrapper reads it as root and exports `HERMES_OPENWRT_API_KEY` for the
    gateway's exec after both helpers; the gateway's sitecustomize pops it for the plugin before upstream
    runs. Upstream's own API server is NOT used: it needs aiohttp, which the base payload (extras cron,
    mcp, anthropic) and the Telegram add-on do not carry, and it serves some forty routes. The unlock plugin
    serves one route, `POST /v1/ask` on 127.0.0.1, over asyncio streams in a thread of its own, and runs the
    turn as upstream's `APIServerAdapter._run_agent` does (whose module cannot be imported without aiohttp):
    upstream's `set_session_vars(platform="api_server", async_delivery=False)` in the worker thread, the
    gateway's own model resolution, `AIAgent` with `skip_memory`, `skip_background_review`, no session
    database and `enabled_toolsets` from `platform_toolsets.api_server`, which the bridge writes as
    `[openwrt]` (or `[no_mcp]`) in every profile. `pre_tool_call` reads the turn's source from upstream's session
    context and from the `netryx-` session and task id the route itself gives the turn, never from the caller: `api_server` gets openwrt-mcp's reads alone (the scheduled-job read
    list, nothing outside openwrt-mcp), whatever the window, the session id or the profile; with the
    questions on, a gateway turn bound to no platform but Telegram is treated as a scheduled job; a hook
    that raises refuses every tool while the questions are on. The console's turn is not told the window
    is open. The preflight refuses a `.env` naming `API_SERVER_*` or `HERMES_OPENWRT_API*`. Limits: the
    count and the budget live in `openwrt-api-usage.json` in the data directory (UTC day), a record that
    cannot be read refuses rather than restart the count, one question at a time, 110 s and then a
    timeout whose turn keeps its place and is charged when it ends; a turn Hermes cannot price is charged
    on api.anthropic.com at the model's list price (`ANTHROPIC_PRICES`, 2026-11-03, input as cache write)
    and anywhere else at 15 and 75 USD per million tokens. `@measured` 2026-11-23 on a Flint 2: before
    that table, one Haiku 5.5 question was charged 0.243 USD, about a hundred times its price. Limits named and not fixed: the data directory is the agent's to write, so a
    chat turn's terminal could reset the record; a timed-out turn's thread cannot be killed. (gate: `scripts/gate-runtime.sh`
    `check_console_question_reads_and_never_changes_writes_or_sends`,
    `check_console_turn_is_upstreams_api_turn_and_its_change_is_refused`,
    `check_console_route_answers_once_with_the_key_and_within_its_limits`,
    `check_console_questions_stay_off_unless_the_owner_profile_turns_them_on`,
    `check_console_key_is_made_once_root_only_and_never_in_procd`,
    `check_wrapper_hands_the_console_key_to_the_gateway_alone`, `check_console_turn_is_shown_openwrt_mcp_alone`,
    `check_dotenv_cannot_turn_the_console_on_or_move_it`, `check_agent_terminal_is_not_handed_the_console_key`;
    `scripts/gate-unlock.sh` `check_console_question_reads_and_cannot_change`, the real gateway, plugin and
    daemon with a window open; teeth: `scripts/teeth-runtime.py`, twenty-two mutants, `scripts/teeth-unlock.sh`
    fault 13b and fault 13 moved onto `_turn_source`.)

Run builds before gates. `gate-runtime.sh` uses a disposable privileged container with
its own cgroup namespace and read-only host mounts; never use host cgroup namespace.
It makes no model API call. Test credentials are synthetic. Host tools are not installed.

38. `@decided 2026-12-05` (paraphrased): an endpoint whose host does not say its protocol may be named
    one by the owner, so a gateway in front of Anthropic's API on the router's loopback (the lab's, which
    signs each call for the agent) is spoken to in Anthropic's Messages protocol; the package hands on
    upstream's own setting for it and writes no choice of its own. `@claude` 2026-12-05, how
    (0.21.5-r29): `hermes.main.api_mode`, unset by default; the init hands it to the bridge and to procd
    as `HERMES_OPENWRT_API_MODE`, and refuses it while `llm_gateway` is on (that gateway speaks chat
    completions alone). The bridge's `uci_api_mode` takes only what upstream's own
    `runtime_provider._parse_api_mode` takes, in upstream's spelling, and refuses a mode the endpoint's
    host overrides (OpenAI's own hosts speak Responses, Anthropic's Messages, whatever a config says);
    then it writes the mode as the `uci` entry's `transport` (upstream's key for a named provider) and as
    `model.api_mode` (bare `custom`), since `model.api_mode` alone moved only bare `custom`: `@measured`
    on a Flint 2 at r28 on 2026-12-05, `resolve_runtime_provider()` with a copy of its configuration gave
    `chat_completions` for the main route and `anthropic_messages` for `custom`, and both
    `anthropic_messages` once the entry carried `transport`. The preflight requires that mode of both
    routes when the variable is set, and a `.env` may not set it. Unset, nothing changes (invariant 34).
    (test: `scripts/test-runtime.py` `test_api_mode_from_uci_puts_an_endpoint_on_the_messages_api`,
    `test_api_mode_unset_leaves_the_mode_to_the_host`,
    `test_api_mode_upstream_does_not_know_or_the_host_overrides_stops_the_start`; gate:
    `scripts/gate-runtime.sh`)

39. `@decided 2026-12-20` (paraphrased): the package moves to the newest Hermes and fixes the scheduled-job
    hang (#35) and the reasoning refusal (#36) there; this supersedes the 2026-10-28 decision to stay on
    0.21.5. `@claude` 2026-12-20, how (1.0.8-r1, Telegram add-on 1.0.8-r1): Hermes 1.0.8 declares
    Python up to 3.14 but marks 48 of its own requirements `python_version >= '3.14'`; `resolve.py build`
    strips that marker before the wheel is built, so the router's 3.13 installs them, and stops if one
    is left. The wheel says 1.0.6 (`HERMES_WHEEL_VERSION`) while the tag says 1.0.8; the version Hermes
    reports comes from `site-packages/install-stamp.json`, which `build.sh` writes naming the pinned
    commit. No library needs a newer version than 1.0.8's lock (`HERMES_LIBRARY_FIXES` is empty).
    PyYAML ships at its locked version as the package's own requirement (`HERMES_PACKAGE_REQS`): 1.0
    moved to ruamel.yaml and the package's code reads config.yaml with PyYAML.
    Start-up reads nothing the agent can write: since 1.0 upstream's start puts the environment
    `$HERMES_HOME/installs/<key>/facts.json` names first on `sys.path` unless an install-state folder is
    named, so `hermes-env`, which `/usr/bin/hermes` sources for the gateway and every shell use, sets
    `HERMES_INSTALL_STATE_DIR` to `/tmp/hermes-install-state-<uid>`: the process keeps its locks there,
    so it is the running user's own, made 0700; root moves anything else found under the name aside
    by one rename (never a recursive delete), and makes the agent's own folder the same way before
    `/usr/bin/hermes`, `hermes-login` or the gateway wrapper's helpers drop to it (a tool the agent
    runs reads the folder too); Python's per-user site directory, which is under the data directory,
    is never read (`PYTHONNOUSERSITE=1` in `hermes-env` and `-s` in the launcher),
    and any other user's start is refused if it is a link, another user's, of other modes, or in a /tmp that is shared without the sticky bit (in the gateway's
    sandbox /tmp is the agent's own and emptied at every start). runtime-check refuses a `.env`
    naming it (gate: `scripts/gate-upstream.sh` `check_install_state_named`, which also plants a link
    and requires it moved aside; teeth: three faults in `scripts/teeth-upstream.sh`). Upstream's code compiles on 3.13 and every module the
    package imports resolves (gate: `check_code_compiles_and_imports`, two teeth faults).
    A model endpoint that never answers ends the turn (#35): upstream's cron limit counts inactivity and
    every retry, backoff and network wait counts as activity, so the bridge writes
    `agent.offline_wait_minutes: 0`, `agent.auto_recovery_cycles: 0` and the main provider's
    `request_timeout_seconds` and `stale_timeout_seconds` from `hermes.main.request_timeout` (default
    120, 5 to 600; the test measures five seconds, at most thirty requests and three minutes), hands the same limit to upstream's `HERMES_API_TIMEOUT`, `HERMES_STREAM_READ_TIMEOUT`
    and the three stale-stream variables, which hold whichever provider a turn resolves to (an endpoint
    on the LAN otherwise gets 1800 s, upstream taking it for a slow local model), and the init hands `hermes.main.cron_timeout` (default 600) to `HERMES_CRON_TIMEOUT`
    (test: `test_a_turn_on_a_silent_endpoint_ends_and_says_so`). A model that refuses a reasoning setting
    is never sent one (#36): `hermes.main.reasoning` (auto, off, low, medium, high; default auto) writes
    `model_overrides.<uci|custom>.<model>.supports_reasoning: false` under auto for the gpt-4o, gpt-4.1
    and gpt-3.5 families and under off for any model, or `agent.reasoning_effort` for a level (tests:
    `test_a_model_that_refuses_reasoning_is_never_asked_for_it`, `test_reasoning_follows_uci`,
    `test_a_provider_sections_model_that_refuses_reasoning_is_never_asked_for_it`; each provider
    section's model is covered as the main one is). From 1.0 `hermes chat`, `hermes -z` and a
    scheduled job run from a shell reach the gateway over its loopback API: the bridge writes
    `gateway.api_port` from `hermes.main.gateway_api_port` (default 8762, 1024 to 65535) and
    `hermes-net` opens that port alone to the agent's user (tests:
    `test_the_gateway_api_listens_on_the_port_uci_names`, `test_mcp_and_gateway_stay_reachable`). A data
    directory from 0.21.5-r29 keeps the operator's prompt, the turn limit and the model entry through
    the bridge, a turn and upstream's own migration to its current schema (test:
    `test_a_data_dir_from_0_21_5_r29_upgrades_and_keeps_what_the_router_wrote`).
    `@claude` 2026-12-25, 1.1.1 (package and Telegram add-on 1.1.1-r1): pinned to the commit the annotated
    tag v1.1.1 names; the wheel still says 1.0.6. Its lock adds one library, `quickjs-ng` (the engine for
    `computer_use` programs, desktop control, which a router does not have) and changes no other, so
    `HERMES_LIBRARY_FIXES` stays empty. The package leaves `quickjs-ng` out: with it the apk was
    103,603,780 bytes on aarch64, over invariant 40's limit (1.0.8-r1: 98,681,808); upstream's
    `tools/computer_use/program.py` reports programs unavailable without it (teeth: a fault in
    `scripts/teeth-upstream.sh` puts it back).
    `@claude` 2026-12-25, 1.1.1-r2: config.yaml always names upstream's schema version. Up to r1 the bridge
    wrote the file without `_config_version`, and upstream's start step (`hermes_cli/post_update.py`) skips
    every migration on such a file; measured on Flint 2, "config migration skipped" at each start. A new file
    gets the current version. A file with none gets, once, the steps upstream keeps for an unversioned file,
    through its in-memory `plan_migrations`, and the bridge writes the result; a version already there is
    upstream's to change, and a migration that fails never stops the start (tests:
    `test_a_new_configuration_carries_upstreams_schema_version`,
    `test_a_configuration_earlier_packages_never_stamped_is_migrated_once`,
    `test_a_version_the_file_already_names_is_upstreams_to_change`,
    `test_a_migration_that_fails_does_not_stop_the_start`). Upstream's steps replace a section of the wrong
    type; the bridge names the section and does not take the steps
    (`test_a_migration_never_repairs_what_the_operator_wrote_wrong`). The same release grants openwrt-mcp's
    `ubus_read` beside `ubus_call` on the same reads, and the note sends the agent to it: it can change
    nothing, so a gateway that labels untrusted text can leave it open. The note speaks of a terminal only
    to an agent that has one. On an upstream bump that raises the schema,
    `test_upstreams_next_steps_leave_what_the_router_wrote` runs the new steps over the bridge's file:
    upstream migrates inside the gateway, after the bridge, so a step that adds a tool reaches one start.

40. `@decided 2026-12-21` (paraphrased): CI checks the size of every package, so a package too big for
    the feed stops the build instead of the publish. `@claude` 2026-12-21, how: the feed is served from
    git and GitHub refuses a pushed file over 100 MiB; 1.0.8-r1 reached 100.74 MB and a signed, gated
    feed was refused at publish. Every built package must be at most 98 MiB, 2 MiB of warning under
    GitHub's limit (gate: `scripts/gate-apk-size.sh` in the core suite, which prints each package's
    slack; teeth: `scripts/teeth-apk-size.sh`, a sparse file one byte over refused for its size, the
    limit itself and the 1.0.8-r1 size passing, no package "measured nothing").

41. `@decided 2026-12-25` (paraphrased): the longest CI jobs are brought down to about 20 minutes
    without more jobs than needed, and no check disappears, weakens or becomes conditional.
    `@claude` 2026-12-25, how: the runtime gate runs as three parts and each LuCI teeth quarter as
    two, at once on the one runner (`scripts/run-parts.sh`), so no check is renamed and no job added.
    A runtime part runs its tests on the clean product, the mutants whose named test is one of them,
    and the same tests on the restored product (`scripts/runtime-parts.py`), so every test still runs
    both times and every mutant once (gate: `scripts/gate-ci-parts.sh`, teeth:
    `scripts/teeth-ci-parts.sh`, scenarios in `features/ci.feature`).
