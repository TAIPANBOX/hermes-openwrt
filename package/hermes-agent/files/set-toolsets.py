#!/usr/bin/env python3
"""Merge UCI gateway defaults and the package-owned MCP connection into Hermes.

@codex 2026-09-19: platform_toolsets is the shipped gateway's actual contract.
This selects defaults, not an OS sandbox; explicit cron-job overrides and
operator-configured plugins/MCP servers retain their upstream semantics.

@decided 2026-09-24: two profiles; assistant turns off terminal, code execution and
file tools and applies wherever no profile is set, existing routers included; admin
keeps every selected tool, as root.

How, and why these three: an optional profile argument governs agent.disabled_toolsets,
which model_tools._compute_tool_definitions always subtracts after enabled_toolsets
is resolved (upstream #17309), which hermes_cli.tools_config._get_platform_tools
also subtracts last from the per-platform list above, and which cron/scheduler.py
layers over per-job overrides (#25752); delegated sub-agents inherit it. file goes
with the other two because the file tool's own sensitive-path guard does not cover
/usr/lib/hermes-agent and could otherwise rewrite the agent's own code to lift the
restriction. Entries outside those three are the operator's and are left alone
either way. Omitting the argument leaves agent.disabled_toolsets untouched.

@decided 2026-09-24, later the same day, superseding the default above: admin is the
default everywhere, existing routers included; assistant is opt-in; in assistant the
agent is told it has no terminal, code execution or file tools; the number of model
steps in one turn is capped.

How: the note is a delimited block in agent.system_prompt, which the gateway loads as
its ephemeral system prompt; the operator's own text around it is kept, and admin
removes only the block. Since 0.21.5-r12 the same block also goes in platform_hints.cron,
which is how it reaches a scheduled job's agent (see CRON_HINT). The cap comes from UCI through HERMES_OPENWRT_MAX_TURNS into
agent.max_turns, which the gateway turns into its per-turn iteration budget.

@decided 2026-10-01, superseding the default above: four profile names. owner is the
default, wherever none is set, existing routers included: the agent runs as the
unprivileged user hermes with terminal, code and file tools on, and changes the router
only through openwrt-mcp, which refuses a change until the owner unlocks it. assistant is
as before. root is the old admin: every selected tool, as root, an explicit and warned
choice. admin is accepted as another name for root. owner, root and admin leave
agent.disabled_toolsets the way admin did; assistant fills it. owner's note in
agent.system_prompt says what the unlock needs and depends on HERMES_OPENWRT_FACTOR (the
init passes hermes.security.factor): with none the agent is told a factor has to be set
up first. The package-written mcp_servers.openwrt entry carries tools.exclude, so the
model is never offered openwrt-mcp's unlock or lock tools in any profile (upstream's
tools/mcp/handlers.py reads that key).

@claude 2026-10-08, 0.21.5-r10: exec and wg_new_client are excluded the same way, since the
agent's client is never granted them and models that saw them reached for them; every profile
writes tools.tool_search.enabled 'off' where the operator has set nothing, so upstream does not
defer the MCP tools behind its search tool; and the owner note says how UCI names sections, what
a port forward is, and to read a change back before reporting it.

@decided 2026-10-08 (the window's scope, paraphrased): installing packages is allowed only from the
official OpenWrt feed, and only when the owner has opted in. How (0.21.5-r13): the init writes the
package policy (apk_add, asking the factor) only when hermes.security.packages is official, a factor
is set and the openwrt-mcp serving reports apk_add_official_feed_only, and passes what it wrote as
HERMES_OPENWRT_PACKAGES (granted or off). Granted, in the owner profile with a factor and the MCP
connection there, the entry offers the model apk_add and the owner note says how to use it (a dry
run first, then only official packages the owner asked for, never another feed). Otherwise apk_add
is excluded like exec, so the model does not reach for a tool it would only be refused.

@decided 2026-10-01 (the unlock plugin): in the owner profile the bridge also enables the
plugin openwrt-unlock, which ships in the package's own site-packages and takes /unlock and
/lock in Telegram (its own header says how). It adds the name to plugins.enabled, keeping
every name the operator listed, and takes it out of plugins.disabled, which would otherwise
win over the list and leave the owner's PIN to the model: in this profile that is not the
operator's to turn off, because the unlock is the control. The other profiles remove the name
again, but only when this bridge was what added it (the _openwrt_unlock_managed marker).

@decided 2026-10-22 (per-action approval, paraphrased): a high-impact change waits in openwrt-mcp
for the owner's approval of that one change, given in the chat with the PIN and a code. How
(0.21.5-r16): openwrt-mcp's action_list, action_approve and action_reject are the owner's client's
alone and are excluded from the model like the unlock tools; action_status and action_withdraw,
the agent's own, stay. The owner note says what HELD means (HERMES_OPENWRT_APPROVALS on) or that
such a change is refused until someone is chosen to approve it (off). In the owner profile
plugins.entries.openwrt-unlock.allow_gateway_injection is set, so the plugin can start the turn
that tells the agent the owner's answer; the other profiles take it out again, when this bridge
was what set it (the same marker as the plugin's).

@decided 2026-11-08 (openwrt-mcp's docs/approval-path.md, option A2, paraphrased): once the owner's
chat is bound to the router's own bot, openwrt-mcp sends the card and reads the owner's answer
itself, and the gateway leaves the approval path. The init then passes HERMES_OPENWRT_APPROVALS
router, and the owner note says the owner unlocks and approves in the router's own chat, and that
the agent learns the outcome from action_status, since no turn tells it.

@decided 2026-11-07: the agent's own connections are limited (see /usr/libexec/hermes-net). The owner
note says so while they are on (HERMES_OPENWRT_NETWORK limited), or the agent reports a refused
connection as a dead network.

@decided 2026-09-25: more than one provider on one router. Every chat starts on the
UCI main model; the others are offered by /model and switch that chat only.

How: HERMES_OPENWRT_PROVIDERS carries the UCI `provider` sections, paths and names only,
as name|label|base_url|key_file|model separated by ';'. Each becomes an entry in upstream's
`providers` map whose key_env names HERMES_PROVIDER_<NAME>_KEY, the variable the exec
wrapper fills from key_file; that key_env shape is what marks an entry as this package's.
Names upstream already gives a built-in provider are refused, because upstream resolves
the built-in first and the chat would silently land somewhere else. The variable unset
leaves `providers` untouched; set and empty removes the entries this package wrote.
"""
from __future__ import annotations

import copy
import logging
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

# The three toolsets a non-root "assistant" profile must never receive. Fixed
# order: this is the order missing names are appended in, so the file is
# deterministic to read and to test.
GOVERNED = ("code_execution", "file", "terminal")

# What a profile tells the agent about itself. Without it a live Telegram bot asked for
# the router's uptime looped on the memory tool for 90 model calls before it gave up
# (2026-09-24). Each note is a delimited block, so a profile can take out exactly its own
# and nothing of the operator's own prompt.
def _markers(kind: str):
    return f"[hermes-openwrt: {kind} profile]", f"[/hermes-openwrt: {kind} profile]"


NOTE_KINDS = ("assistant", "owner")

ASSISTANT_NOTE = ("You run on an OpenWrt router in its assistant profile. You have no terminal, "
                  "code execution or file tools, so you cannot read or change this router yourself. "
                  "When you are asked about the router, say so at once instead of trying other tools, "
                  "and say that the owner can allow it by setting hermes.main.profile to owner or by "
                  "connecting an MCP server such as openwrt-mcp.")

OWNER_NOTE = ("You run on an OpenWrt router as an unprivileged user. You can read the router's "
              "state, interfaces and log through the openwrt tools without asking anyone. Change "
              "the router only through those tools, never by editing its files or running "
              "commands that reconfigure it. ")
OWNER_NOTE_TERMINAL = ("For network diagnostics (ping, traceroute, nslookup, "
              "ip, ifconfig) use your own terminal: they work there as your user. "
              "Your terminal runs in a sandbox with no /etc/config, /var or ubus, so never look for "
              "the router's settings, log or services there: read them with the openwrt tools. ")
OWNER_NOTE_NO_TERMINAL = ("You have no terminal, so you cannot ping or trace a route yourself: say so, and say what "
              "the router's state and log show. ")
OWNER_NOTE_ROUTER = ("Look at the router's state with ubus_read where you have it: it can change nothing, and it "
              "stays allowed when ubus_call is refused. "
              "Read a service's state with that tool or ubus_call on rc list, giving its name (it answers "
              "whether the service is enabled and running), and a package's settings with uci_get "
              "on its config; never tell the owner a service started until rc list says it is "
              "running. "
              "A UCI section name holds only letters, digits and underscores; put a readable "
              "name in the section's `name` option. A port forward is a firewall section of "
              "type redirect (DNAT), not a rule. After a change, read it back with uci_get and "
              "tell the owner only what the router actually holds. What you may read and change "
              "is the owner's decision, made on purpose: never ask the owner to widen it, to run "
              "openwrt-mcp allow, or to grant you access any other way. When something is out "
              "of your reach, say so and what the owner could do by hand instead. ")
OWNER_NOTE_LOCKED = ("A change is refused until the owner has unlocked it. When a tool answers that "
                     "a second factor is required, tell the owner to send /unlock in the private "
                     "chat with you, and try again once they say it is done. Never ask the owner "
                     "for a PIN or a code in a message, and never repeat one you were given. "
                     "The owner's PIN or code never reaches you: if one of their messages is "
                     "replaced by a notice that it was removed, the unlock is not something you "
                     "can see or finish. Answer what you were doing, then ask them to send "
                     "/unlock again in the private chat.")
# Only when the package policy is granted (HERMES_OPENWRT_PACKAGES=granted, see the docstring).
OWNER_NOTE_PACKAGES = (" You may install packages with apk_add, from the official OpenWrt feed "
                       "only: install only packages the owner asked for, run apk_add with dry_run "
                       "first and tell the owner what it would install and how much space that "
                       "takes, and never suggest enabling another feed or installing from anywhere "
                       "else.")
# Since 0.21.5-r16: what a high-impact change answers, and what to do with it.
OWNER_NOTE_HELD = (" Some changes wait for the owner's approval of that one change, however the unlock "
                   "stands: opening a port to the internet, weakening the firewall, rewiring the router's "
                   "ports, VLANs or what an interface sits on, changing VPN routing, DNS or the time servers, "
                   "opening a Wi-Fi without a password into a trusted network, stopping a service that guards "
                   "the router, a reboot. A guest network still runs in the unlock window when it is a new "
                   "bridge named br-<name> with no ports, an interface on it, a Wi-Fi with a password on that "
                   "network and its own zone. Such a call answers HELD with an "
                   "id: nothing was applied, the owner was sent the change to approve in this chat, and you "
                   "are told their answer. The owner approves it with the Approve button under the card the "
                   "bot sent, or with /approve and its id, and then their PIN and a code; "
                   "/unlock does not approve it, so never tell the owner to send /unlock for it. "
                   "Say that it waits for their approval; do not retry it, do not "
                   "ask for a PIN or a code, and do not try another way to make the change. When you are "
                   "told it was applied, check the router, then confirm it with uci_confirm.")
# Since 0.21.5-r24, when the owner approves in the router's own chat (HERMES_OPENWRT_APPROVALS router).
OWNER_NOTE_HELD_ROUTER = (" Some changes wait for the owner's approval of that one change, however the "
                          "unlock stands: opening a port to the internet, weakening the firewall, rewiring the "
                          "router's ports, VLANs or what an interface sits on, changing VPN routing, DNS or the "
                          "time servers, opening a Wi-Fi without a password into a trusted network, stopping a "
                          "service that guards the router, a reboot. A guest network still runs in the unlock "
                          "window when it is a new bridge named br-<name> with no ports, an interface on it, a "
                          "Wi-Fi with a password on that network and its own zone. Such a call answers HELD with "
                          "an id: nothing was applied, and the router itself sent the owner a card for it in the "
                          "router's own chat, not in this one. Tell the owner, in their language: \"A card for "
                          "this change has come to the router's chat: tap Approve on it and send your PIN and the "
                          "code from your authenticator app.\" Do not send them to /unlock for it: /unlock does not "
                          "approve a held change, it only opens the window for the others. You are not told their "
                          "answer: read it with action_status before you go on; do not retry it, do not ask for a "
                          "PIN or a code, and do not try another way to make the change. When action_status says "
                          "it was applied, check the router, then confirm it with uci_confirm.")
OWNER_NOTE_HELD_OFF = (" Some changes need the owner's approval of that one change: opening a port to the "
                       "internet, weakening the firewall, rewiring the router's ports, VLANs or what an "
                       "interface sits on, changing VPN routing, DNS or the time servers, "
                       "opening a Wi-Fi without a password into a trusted network, stopping a service that "
                       "guards the router, a reboot. Nobody is chosen to approve them on this router, so "
                       "they are refused: say so, and that the owner chooses who approves in LuCI "
                       "(Services -> Hermes Agent -> Security), or makes the change by hand.")
OWNER_NOTE_LOCKED_ROUTER = ("A change is refused until the owner has unlocked it. When a tool answers that "
                            "a second factor is required, tell the owner to send /unlock in the router's own "
                            "chat, with the router's bot, not in this one, and try again once they say it is "
                            "done. Never ask the owner for a PIN or a code in a message, and never repeat one "
                            "you were given. The owner's PIN or code never reaches you: if one of their "
                            "messages is replaced by a notice that it was removed, it was sent to the wrong "
                            "chat. Answer what you were doing, then ask them to unlock in the router's chat.")
# Only while the limits are on (HERMES_OPENWRT_NETWORK, see the docstring): since 0.21.5-r21 a refused
# connection fails with one of these, and without this the agent reports a dead network.
OWNER_NOTE_NETWORK = (" Your own connections reach the internet, DNS, openwrt-mcp and the model "
                      "endpoints the router's settings name. This router's own ports (SSH, LuCI and "
                      "the rest) and the other devices of the house, IPv4 and IPv6, are closed to "
                      "them on purpose: connecting there fails within a second with 'No route to host', "
                      "'Permission denied' or 'Operation not permitted', while ping still answers. That "
                      "is not a fault: say that it is closed, and read the router through the openwrt "
                      "tools instead.")
OWNER_NOTE_NO_FACTOR = ("No second factor is set up on this router, so every change is refused. "
                        "When a change is refused, tell the owner that a factor has to be set up "
                        "in LuCI (Services -> Hermes Agent -> Security) first, and do not look for "
                        "another way to make the change. Never ask the owner for a PIN or a code "
                        "in a message.")

FACTORS = ("none", "pin", "totp", "pin+totp")
# What the init passes as HERMES_OPENWRT_PACKAGES: whether it wrote the package policy.
PACKAGE_GRANTS = ("off", "granted")
# What the init passes as HERMES_OPENWRT_NETWORK: hermes.security.agent_network.
NETWORKS = ("limited", "open")


def _has_terminal(toolsets) -> bool:
    """Whether the toolsets UCI names give a terminal, as upstream resolves them: `debugging` and
    `coding` do, `hermes-webhook` does not. None named is written as an empty list, which gives none."""
    from tools.toolsets import resolve_toolset
    return any("terminal" in resolve_toolset(name) for name in toolsets if name != "no_mcp")


def _note_for(profile, factor: str, packages: bool = False, approvals=None, network=None,
              terminal: bool = True):
    """The note a profile puts in agent.system_prompt, or None when it puts none. approvals is
    "on" or "off" in the owner profile with a factor, and None where held changes do not arise.
    network is what the init passes as HERMES_OPENWRT_NETWORK, and None says nothing either way. terminal is
    whether the agent has one."""
    if profile == "assistant":
        text = ASSISTANT_NOTE
    elif profile == "owner":
        locked = OWNER_NOTE_LOCKED_ROUTER if approvals == "router" else OWNER_NOTE_LOCKED
        text = OWNER_NOTE + (OWNER_NOTE_TERMINAL if terminal else OWNER_NOTE_NO_TERMINAL) + OWNER_NOTE_ROUTER
        text += (OWNER_NOTE_NO_FACTOR if factor == "none" else locked)
        if packages:
            text += OWNER_NOTE_PACKAGES
        if factor != "none" and approvals == "on":
            text += OWNER_NOTE_HELD
        elif factor != "none" and approvals == "router":
            text += OWNER_NOTE_HELD_ROUTER
        elif factor != "none" and approvals == "off":
            text += OWNER_NOTE_HELD_OFF
        if network == "limited":
            text += OWNER_NOTE_NETWORK
    else:
        return None
    opening, closing = _markers(profile)
    return opening + "\n" + text + "\n" + closing


# Put between the operator's text and the note, and taken out with it, so the
# operator's text comes back exactly, whitespace around it included.
NOTE_SEP = "\n\n"


def _has_note(text: str) -> bool:
    return any(_markers(kind)[0] in text for kind in NOTE_KINDS)


def _without_note(text: str, where: str = "agent.system_prompt") -> str:
    """The operator's own text, exactly: everything but the notes and the separator
    put before each. Only called when a note is there."""
    for kind in NOTE_KINDS:
        opening, closing = _markers(kind)
        start = text.find(opening)
        if start == -1:
            continue
        end = text.find(closing, start)
        if end == -1:
            raise ValueError(f"{where} holds an unterminated profile note")
        before, after = text[:start], text[end + len(closing):]
        if before.endswith(NOTE_SEP):
            before = before[:-len(NOTE_SEP)]
        text = before + after
    return text


def _noted(current, note, where: str):
    """current with this profile's note in place of any earlier one, the operator's own text
    around it kept exactly; None when nothing is left. current unchanged when there is no note
    to put and none to take out."""
    if current is not None and not isinstance(current, str):
        raise ValueError(f"{where} must be text")
    noted = bool(current) and _has_note(current)
    own = _without_note(current, where) if noted else (current or "")
    if note:
        return (own + NOTE_SEP + note) if own else note
    if noted:
        return own or None
    return current


# @claude 2026-10-09, 0.21.5-r12: where the note reaches a scheduled job. Upstream builds a cron
# agent (cron/scheduler.py _construct_cron_agent) with no ephemeral system prompt, so
# agent.system_prompt never reached one: on a Flint 2 running r11 a one-off job asked why the
# internet was slow never pinged, since the line sending diagnostics to the terminal was not there.
# platform_hints.<platform> is upstream's own per-platform addition to the system prompt
# (agent/system_prompt.py _resolve_platform_hint), read only by the agent whose platform it names,
# and a cron agent's platform is "cron"; every fire is a new session, so it is built fresh each
# time. SOUL.md, which cron also loads, was not used: the gateway loads it too, so the note would
# reach a chat twice, and a continuing chat reuses the prompt it stored at its start, SOUL.md
# included, so a note changed since (a factor set up in LuCI) would stay stale there, while
# agent.system_prompt is added afresh on every turn.
CRON_HINT = "cron"


def _validate_endpoint(value: str, label: str) -> None:
    parsed = urlsplit(value)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ValueError(f"{label} must be HTTP(S), without embedded credentials")
    # Also validate the port rather than persisting an unusable endpoint.
    _ = parsed.port


PROFILES = ("owner", "assistant", "root", "admin")

# The unlock plugin's name in plugins.enabled (its entry point's name, see build.sh).
UNLOCK_PLUGIN = "openwrt-unlock"
VERSION_KEY = "_config_version"
UNLOCK_MARKER = "_openwrt_unlock_managed"
# Upstream's per-plugin consent to start a gateway turn (hermes_cli/plugins.py inject_message).
INJECTION_KEY = "allow_gateway_injection"
# What the init passes as HERMES_OPENWRT_APPROVALS: whether a held change can be approved.
APPROVALS = ("off", "on", "router")

# The tools of openwrt-mcp the model is never offered, in any profile. mfa_unlock and mfa_lock are
# how the OWNER proves who they are, and a model that could call them would be asking for a PIN.
# exec and wg_new_client are never granted to the agent's client (invariant 18), and a model that
# sees them reaches for them: on a Brume 2 on 2026-10-08 two models in a row pinged through exec,
# were refused, and reported ping as "blocked by policy" without trying their own terminal.
# action_list, action_approve and action_reject (0.21.5-r16) are the owner's client's: openwrt-mcp
# refuses them to the agent's, and a model that saw them would reach for them.
MCP_HIDDEN = ("mfa_unlock", "mfa_lock", "exec", "wg_new_client", "action_list", "action_approve", "action_reject")
# What r10 to r15 hid, so an entry those releases wrote is still ours.
MCP_HIDDEN_R15 = ("mfa_unlock", "mfa_lock", "exec", "wg_new_client")
# What 0.21.5-r3 to r9 hid, so an entry those releases wrote, pasted back by hand, is still ours.
MCP_HIDDEN_R9 = ("mfa_unlock", "mfa_lock")
# openwrt-mcp's package install, hidden as well unless the package policy is granted (0.21.5-r13).
# Granted, it is the one tool beyond the read and change tools the model is offered for it.
PACKAGE_TOOLS = ("apk_add",)

# Upstream's tools/tool_search.py defers every MCP tool behind a search tool by default
# (tools.tool_search.enabled "auto"), and on routers on 2026-10-08 the models never searched:
# they never saw openwrt-mcp's tools and looped on `uci` in the terminal, which as hermes fails
# with an I/O error. With "off" the same agent called mcp__openwrt__uci_apply. Written only where
# the operator has set nothing: an explicit enabled value, or the legacy bool, is theirs.
TOOL_SEARCH_OFF = "off"

# What marks a `providers` entry as written by this package rather than the operator.
KEY_ENV = re.compile(r"^HERMES_PROVIDER_[A-Z0-9_]+_KEY$")
PROVIDER_NAME = re.compile(r"^[a-z][a-z0-9-]{0,30}$")


# Model families that take no reasoning setting: OpenAI answers 400 to reasoning_effort for
# them. hermes.main.reasoning=auto writes supports_reasoning: false for these alone (#36).
NO_REASONING = re.compile(r"^(gpt-4o|gpt-4\.1|gpt-3\.5)", re.IGNORECASE)


# The main model's own entry in `providers`, written from the UCI endpoint. Its key_env
# is OPENAI_API_KEY, which is what marks it as this package's.
MAIN_PROVIDER = "uci"


def _main_entry(entry) -> bool:
    return isinstance(entry, dict) and entry.get("key_env") == "OPENAI_API_KEY"


def _main_api_mode(endpoint: str) -> str:
    """The wire protocol the main model's endpoint takes. OpenAI's own API, api.openai.com and
    its data-residency hosts, refuses function tools on /v1/chat/completions for its current
    models and takes them on the Responses API (0.21.5-r18); Anthropic's own API,
    api.anthropic.com, is spoken to in its native Messages protocol (0.21.5-r27), which is what
    upstream picks for that host whatever a config says and what Anthropic bills a key against;
    every other endpoint is OpenAI-compatible chat completions. Upstream's own host tests decide,
    by hostname and never by substring, so a lookalike host stays on chat completions and the
    preflight (runtime-check.py) agrees with this."""
    from hermes_cli.providers import host_mandated_api_mode, is_official_openai_host
    if is_official_openai_host(endpoint):
        return "codex_responses"
    if host_mandated_api_mode(endpoint) == "anthropic_messages":
        return "anthropic_messages"
    return "chat_completions"


# hermes.main.api_mode, as the init and the wrapper hand it on (0.21.5-r29).
API_MODE_ENV = "HERMES_OPENWRT_API_MODE"


def uci_api_mode(endpoint: str):
    """hermes.main.api_mode for the main endpoint, or None when it is unset. It hands upstream's own
    setting on (a named provider's `transport`, `model.api_mode`) and chooses nothing: upstream's
    parser decides what it takes, in upstream's own spelling, and a mode the endpoint's host would
    override is refused, since upstream speaks that host's mode whatever a config says and the
    start would be refused later with less said. runtime-check.py holds the same test, so keep the two alike."""
    raw = os.environ.get(API_MODE_ENV, "")
    if not raw:
        return None
    from hermes_cli.runtime_provider import _parse_api_mode
    mode = _parse_api_mode(raw)
    if mode is None or mode != raw:
        raise ValueError(f"hermes.main.api_mode {raw!r} is not a mode upstream takes")
    from hermes_cli.providers import host_mandated_api_mode, is_official_openai_host
    mandated = "codex_responses" if is_official_openai_host(endpoint) else host_mandated_api_mode(endpoint)
    if mandated and mandated != mode:
        raise ValueError(f"hermes.main.api_mode {mode!r} is one the endpoint's host overrides with {mandated!r}")
    return mode


def _key_env(name: str) -> str:
    return "HERMES_PROVIDER_" + name.upper().replace("-", "_") + "_KEY"


def _builtin_provider(name: str) -> bool:
    """Whether upstream has a provider of its own by exactly this name: it resolves that
    before any entry in `providers`, so a UCI section called that would never be reached.
    An alias (claude for anthropic, say) is not one: measured on a Brume 2 on 2026-09-25,
    an entry called claude resolved to itself, one called anthropic to the built-in."""
    from hermes_cli.auth import PROVIDER_REGISTRY
    from hermes_cli.models import _PROVIDER_MODELS
    return (name in ("custom", "auto", "openai", "openai-api", "openrouter")
            or name in PROVIDER_REGISTRY or name in _PROVIDER_MODELS)


def _uci_providers(raw: str) -> dict:
    wanted = {}
    for item in (part for part in raw.split(";") if part):
        fields = item.split("|")
        if len(fields) != 5:
            raise ValueError("a provider entry must read name|label|base_url|key_file|model")
        name, label, url, _key_file, model = fields
        if not PROVIDER_NAME.match(name):
            raise ValueError(f"provider name {name!r}: lower-case letters, digits and '-', starting with a letter")
        if name in wanted:
            raise ValueError(f"provider {name} is configured twice")
        if _builtin_provider(name):
            raise ValueError(f"provider name {name!r} is one upstream already uses; choose another")
        if name == "provider":
            raise ValueError("provider name 'provider' would share the main key's file; choose another")
        if name == MAIN_PROVIDER:
            raise ValueError(f"provider name {MAIN_PROVIDER!r} is the main model's own entry; choose another")
        _validate_endpoint(url, f"provider {name} base_url")
        for value, what in ((model, "model"), (label, "label")):
            if not value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value):
                raise ValueError(f"provider {name} {what} is empty or contains control characters")
        wanted[name] = {"name": label, "api": url, "key_env": _key_env(name),
                        "default_model": model, "models": [model]}
    return wanted


def _retyped(before, after) -> bool:
    """Whether a step turned a value the operator wrote into a mapping or a list it was not."""
    if isinstance(before, dict) and isinstance(after, dict):
        return any(_retyped(before[key], after[key]) for key in before if key in after)
    return before is not None and isinstance(after, (dict, list)) and not isinstance(before, type(after))


def _to_current_schema(config: dict, fresh: bool) -> None:
    """Give a config.yaml that names no version upstream's current one, once.

    Up to 1.1.1-r1 this bridge wrote the file with no `_config_version`. Upstream reads that as older
    than its version 12 and skips every migration, at every start (Flint 2, 2026-12-25). A new file is
    current by definition. An older one first gets the steps upstream keeps for a file without a
    version, planned in memory: this bridge is the file's one writer, and .env is not touched. A
    version already there is upstream's to change. Upstream repairs a section of the wrong type by
    replacing it; here that is a failure that names the section, and the checks below refuse the file where
    the section is one this bridge writes. The one exception is a model given as a bare name, which both
    accept. A failure leaves the file without a version, so the next start tries again, and never stops
    this one. Upstream logs a step's own error, and with no log set up that goes to stderr with whatever
    value is in it, so its log is off while the steps run.
    """
    if VERSION_KEY in config:
        return
    try:
        from hermes_cli.config_defaults import DEFAULT_CONFIG
        latest = DEFAULT_CONFIG[VERSION_KEY]
        if not fresh:
            from hermes_cli.config_migrations import plan_migrations
            logging.disable(logging.CRITICAL)
            try:
                plan = plan_migrations(config, 0, target_ver=latest, unversioned=True, config_only=True)
            finally:
                logging.disable(logging.NOTSET)
            if plan.failed_step is not None or plan.refused_reason is not None:
                raise RuntimeError
            migrated = dict(plan.document)
            wrong = [key for key in config if _retyped(config[key], migrated.get(key))
                     and not (key == "model" and isinstance(config[key], str))]
            if wrong:
                sys.stderr.write(f"hermes-config: config.yaml: {wrong[0]!r} holds a value of the wrong type\n")
                raise TypeError
            config.clear()
            config.update(migrated)
        config[VERSION_KEY] = latest
    except Exception as exc:  # noqa: BLE001 - upstream's own code; its text may hold operator values
        sys.stderr.write(f"hermes-config: config.yaml stays without a schema version ({type(exc).__name__}); "
                         "the next start tries again\n")


def main() -> int:
    if len(sys.argv) not in (3, 4, 6, 7):
        sys.stderr.write(
            "usage: set-toolsets.py <home> <comma,separated,tools> [mcp-url [base-url model [profile]]]\n")
        return 2
    home, raw = Path(sys.argv[1]), sys.argv[2]
    # profile only ever follows the full mcp-url/base-url/model form: both real
    # callers (the init and the exec wrapper) always pass all five before it, so
    # there is no shorter form in which a 4th or 5th argument could be mistaken
    # for a profile. Omitted entirely, agent.disabled_toolsets is left untouched,
    # which keeps every existing caller (and test) that predates profiles unchanged.
    profile = sys.argv[6] if len(sys.argv) == 7 else None
    if profile is not None and profile not in PROFILES:
        sys.stderr.write("hermes-config: profile must be 'owner', 'assistant' or 'root' "
                         f"('admin' is accepted for 'root'), not {profile!r}\n")
        return 2
    try:
        import yaml
        from tools.toolsets import TOOLSETS, validate_toolset

        # apk_add for the model only when the init wrote the package policy, in the owner profile,
        # with a factor and the MCP connection there; anything else keeps it hidden. A value the
        # init never passes refuses, like a factor that is none of them.
        packages = os.environ.get("HERMES_OPENWRT_PACKAGES", "off")
        if packages not in PACKAGE_GRANTS:
            raise ValueError("HERMES_OPENWRT_PACKAGES must be off or granted")
        packages_on = (packages == "granted" and profile == "owner"
                       and os.environ.get("HERMES_OPENWRT_FACTOR", "none") != "none"
                       and len(sys.argv) >= 4 and bool(sys.argv[3]))

        wanted = list(dict.fromkeys(t.strip() for t in raw.split(",") if t.strip()))
        if any(not validate_toolset(t) and t != "no_mcp" for t in wanted):
            raise ValueError("unknown toolset; check the configured tool names")
        path = home / "config.yaml"
        config = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
        if config is None:
            config = {}
        if not isinstance(config, dict):
            raise TypeError("config.yaml must be a mapping")
        # Compared against at the end, by data rather than by rendered text, so a
        # human-added comment or a hand-typed quoting style is never destroyed by a
        # run that would not otherwise have changed anything.
        original = copy.deepcopy(config)
        _to_current_schema(config, fresh=not config)
        platforms = config.setdefault("platform_toolsets", {})
        if not isinstance(platforms, dict):
            raise TypeError("platform_toolsets must be a mapping")
        known = config.get("known_plugin_toolsets") or {}
        if not isinstance(known, dict):
            raise TypeError("known_plugin_toolsets must be a mapping")
        # cli: `hermes -z` and `hermes chat` from a shell. From 1.0 they run in the gateway's runtime
        # under this platform, and left unset it takes upstream's whole default set, the browser
        # included, which the router's selection never offered.
        for platform in ("telegram", "cron", "cli"):
            previous = platforms.get(platform, [])
            plugins = known.get(platform, []) or []
            if not isinstance(previous, list) or not isinstance(plugins, list):
                raise TypeError("platform selections must be lists")
            # Preserve explicit plugin/custom/MCP selections, including no_mcp.
            # Known-but-absent plugins stay disabled in upstream's resolver.
            extras = [name for name in previous if isinstance(name, str)
                      and (name not in TOOLSETS or name in plugins)]
            platforms[platform] = list(dict.fromkeys(wanted + extras))
        # The console's questions (hermes.api) run on upstream's API server, which builds its agent from
        # platform_toolsets.api_server: the package's openwrt-mcp connection, by its name, which also keeps
        # every other MCP server out, and none of the UCI selection; without that connection no MCP server
        # at all. The unlock plugin then refuses such a turn anything but openwrt-mcp's reads; this is what
        # the model is shown. Written in every profile, so nothing an operator left there outlives it.
        mcp_here = profile == "owner" and len(sys.argv) >= 4 and bool(sys.argv[3])
        platforms["api_server"] = ["openwrt"] if mcp_here else ["no_mcp"]

        if len(sys.argv) >= 4:
            url = sys.argv[3]
            owned = config.get("_openwrt_mcp_managed") is True
            if url:
                _validate_endpoint(url, "MCP URL")
                servers = config.setdefault("mcp_servers", {})
                if not isinstance(servers, dict):
                    raise TypeError("mcp_servers must be a mapping")
                headers = {"Authorization": "Bearer ${OPENWRT_MCP_TOKEN}"}
                hidden = MCP_HIDDEN if packages_on else MCP_HIDDEN + PACKAGE_TOOLS
                expected = {"url": url, "headers": headers, "tools": {"exclude": list(hidden)}}
                # The entry as releases before the unlock wrote it, without the tools key.
                earlier = {"url": url, "headers": headers}
                # The entry as r10 to r15 wrote it, and as r16 does, with apk_add granted or not:
                # which of those is right changes with the owner's setting, and all are ours.
                current = [{"url": url, "headers": headers, "tools": {"exclude": list(h)}}
                           for h in (MCP_HIDDEN, MCP_HIDDEN + PACKAGE_TOOLS, MCP_HIDDEN_R15, MCP_HIDDEN_R15 + PACKAGE_TOOLS)]
                # The entry as 0.21.5-r3 to r9 wrote it, hiding the unlock tools only.
                earlier_r9 = {"url": url, "headers": headers, "tools": {"exclude": list(MCP_HIDDEN_R9)}}
                # An operator may already have pasted in exactly this entry by hand,
                # e.g. from an earlier manual setup. Adopt it rather than refuse: only
                # a DIFFERENT entry is a real collision. The earlier shapes are ours too.
                if ("openwrt" in servers and not owned and servers["openwrt"] not in (expected, earlier)
                        and servers["openwrt"] not in current
                        and servers["openwrt"] != earlier_r9):
                    raise ValueError("mcp_servers.openwrt is operator-owned; rename it before enabling UCI MCP")
                servers["openwrt"] = expected
                config["_openwrt_mcp_managed"] = True
            elif owned:
                # Read-only here: an absent mcp_servers must not be created just to
                # immediately find there is nothing in it to remove.
                servers = config.get("mcp_servers")
                if isinstance(servers, dict):
                    servers.pop("openwrt", None)
                config.pop("_openwrt_mcp_managed", None)

        if len(sys.argv) in (6, 7):
            endpoint, model = sys.argv[4:6]
            _validate_endpoint(endpoint, "model endpoint")
            if not model.strip() or any(ord(c) < 32 for c in model):
                raise ValueError("model name is empty or contains control characters")
            model_config = config.get("model") or {}
            if isinstance(model_config, str):
                model_config = {"default": model_config}
            if not isinstance(model_config, dict):
                raise TypeError("model must be a mapping or model name")
            if model_config.get("api_key") not in (None, "", "${OPENAI_API_KEY}"):
                raise ValueError("model.api_key is operator-owned; move it before enabling the UCI model")
            # The main endpoint is a named entry, not upstream's bare `custom`: /model's
            # button for `custom` takes its key from the chat's earlier switch, which the
            # first switch has none of, and the next turn then built its agent keyless
            # (on openrouter.ai that fails outright). A named entry carries key_env, and
            # every path through /model reads the key from there.
            providers = config.get("providers")
            if providers is None:
                providers = {}
            if not isinstance(providers, dict):
                raise TypeError("providers must be a mapping")
            named_mode = uci_api_mode(endpoint)
            main_entry = {"name": f"Main ({urlsplit(endpoint).hostname})", "api": endpoint,
                          "key_env": "OPENAI_API_KEY", "default_model": model}
            if named_mode:
                # Upstream's key for a named provider's protocol (its v12 configs write it).
                main_entry["transport"] = named_mode
            previous = providers.get(MAIN_PROVIDER)
            if previous is not None and not _main_entry(previous):
                raise ValueError(f"providers.{MAIN_PROVIDER} is operator-owned; rename it before enabling the UCI model")
            config["providers"] = dict(providers, **{MAIN_PROVIDER: main_entry})
            # Both routes read this: the main entry, and bare `custom`, which upstream's
            # auxiliary clients resolve and which keeps a written mode over the host's own.
            model_config.update(default=model, provider=MAIN_PROVIDER, base_url=endpoint,
                                api_mode=named_mode or _main_api_mode(endpoint), api_key="${OPENAI_API_KEY}")
            config["model"] = model_config
            # OPENAI_API_KEY holds the main key for whatever endpoint UCI names, and
            # upstream takes its mere presence to mean the OpenAI API itself is signed
            # in: /model would offer "openai-api" and send this key to api.openai.com.
            catalog = config.get("model_catalog")
            if catalog is None:
                catalog = config["model_catalog"] = {}
            if not isinstance(catalog, dict):
                raise TypeError("model_catalog must be a mapping")
            excluded = catalog.get("excluded_providers")
            if excluded is None:
                excluded = []
            if not isinstance(excluded, list):
                raise TypeError("model_catalog.excluded_providers must be a list")
            if "openai-api" not in excluded:
                catalog["excluded_providers"] = list(excluded) + ["openai-api"]

        # Further providers, from the UCI `provider` sections: each chat starts on the
        # main model above and /model offers these beside it.
        raw_providers = os.environ.get("HERMES_OPENWRT_PROVIDERS")
        if raw_providers is not None:
            uci_providers = _uci_providers(raw_providers)
            providers = config.get("providers")
            if providers is None:
                providers = {}
            if not isinstance(providers, dict):
                raise TypeError("providers must be a mapping")
            providers = dict(providers)

            def ours(entry):
                return isinstance(entry, dict) and bool(KEY_ENV.match(str(entry.get("key_env") or "")))

            for name in list(providers):
                if ours(providers[name]) and name not in uci_providers:
                    del providers[name]
            for name, entry in uci_providers.items():
                if name in providers and not ours(providers[name]) and providers[name] != entry:
                    raise ValueError(f"providers.{name} is operator-owned; rename it or the UCI provider section")
                providers[name] = entry
            if providers:
                config["providers"] = providers
            else:
                config.pop("providers", None)

        # Profiles govern agent.disabled_toolsets, never platform_toolsets above:
        # see the module docstring for why (upstream subtracts it as a final,
        # always-applied step, so it holds regardless of what toolsets says).
        if profile == "assistant":
            # A key left with no value is null in YAML, and upstream reads null as
            # empty for both (`... or {}`, `... or []`), so this does too.
            if config.get("agent") is None:
                config["agent"] = {}
            agent_cfg = config["agent"]
            if not isinstance(agent_cfg, dict):
                raise ValueError("agent must be a mapping")
            disabled = agent_cfg.get("disabled_toolsets")
            if disabled is None:
                disabled = []
            if not isinstance(disabled, list) or not all(isinstance(t, str) for t in disabled):
                raise ValueError("agent.disabled_toolsets must be a list of strings")
            disabled = list(disabled)
            for name in GOVERNED:
                if name not in disabled:
                    disabled.append(name)
            agent_cfg["disabled_toolsets"] = disabled
        elif profile in ("owner", "root", "admin"):
            agent_cfg = config.get("agent")
            if agent_cfg is not None:
                if not isinstance(agent_cfg, dict):
                    raise ValueError("agent must be a mapping")
                disabled = agent_cfg.get("disabled_toolsets")
                if disabled is not None:
                    if not isinstance(disabled, list) or not all(isinstance(t, str) for t in disabled):
                        raise ValueError("agent.disabled_toolsets must be a list of strings")
                    kept = [name for name in disabled if name not in GOVERNED]
                    if kept:
                        agent_cfg["disabled_toolsets"] = kept
                    else:
                        # Consistent with the rest of this file: never leave a key
                        # behind that now holds nothing (see _openwrt_mcp_managed).
                        agent_cfg.pop("disabled_toolsets", None)

        # The unlock plugin, in the owner profile. Left alone when no profile was passed (the
        # callers that predate profiles), and taken out again by the others only when this
        # bridge put it there.
        if profile == "owner":
            plugins = config.get("plugins")
            if plugins is None:
                plugins = config["plugins"] = {}
            if not isinstance(plugins, dict):
                raise ValueError("plugins must be a mapping")
            listed = plugins.get("enabled")
            if listed is None:
                listed = []
            if not isinstance(listed, list) or not all(isinstance(n, str) for n in listed):
                raise ValueError("plugins.enabled must be a list of names")
            if UNLOCK_PLUGIN not in listed:
                plugins["enabled"] = list(listed) + [UNLOCK_PLUGIN]
            denied = plugins.get("disabled")
            if isinstance(denied, list) and UNLOCK_PLUGIN in denied:
                kept = [n for n in denied if n != UNLOCK_PLUGIN]
                if kept:
                    plugins["disabled"] = kept
                else:
                    plugins.pop("disabled", None)
            # The plugin starts the turn that tells the agent the owner's answer to a held change.
            entries = plugins.get("entries")
            if entries is None:
                entries = plugins["entries"] = {}
            if not isinstance(entries, dict):
                raise ValueError("plugins.entries must be a mapping")
            entry = entries.get(UNLOCK_PLUGIN)
            if entry is None:
                entry = entries[UNLOCK_PLUGIN] = {}
            if not isinstance(entry, dict):
                raise ValueError("plugins.entries.openwrt-unlock must be a mapping")
            entry[INJECTION_KEY] = True
            config[UNLOCK_MARKER] = True
        elif profile is not None and config.get(UNLOCK_MARKER) is True:
            plugins = config.get("plugins")
            if isinstance(plugins, dict) and isinstance(plugins.get("enabled"), list):
                remaining = [n for n in plugins["enabled"] if n != UNLOCK_PLUGIN]
                if remaining:
                    plugins["enabled"] = remaining
                else:
                    plugins.pop("enabled", None)
            if isinstance(plugins, dict) and isinstance(plugins.get("entries"), dict):
                entry = plugins["entries"].get(UNLOCK_PLUGIN)
                if isinstance(entry, dict):
                    entry.pop(INJECTION_KEY, None)
                    if not entry:
                        plugins["entries"].pop(UNLOCK_PLUGIN, None)
                if not plugins["entries"]:
                    plugins.pop("entries", None)
            if isinstance(plugins, dict) and not plugins:
                config.pop("plugins", None)
            config.pop(UNLOCK_MARKER, None)

        # The profile's note, once for each kind of agent: in agent.system_prompt, which the
        # gateway (and a shell's `hermes chat`) adds to every turn, and in platform_hints.cron,
        # which only a scheduled job's agent reads (see CRON_HINT). assistant's and owner's
        # added, root's (it has none) taking out whichever is there, the operator's own text
        # kept either way.
        if profile is not None:
            factor = os.environ.get("HERMES_OPENWRT_FACTOR", "none")
            if factor not in FACTORS:
                raise ValueError("HERMES_OPENWRT_FACTOR must be none, pin, totp or pin+totp")
            # Unset, as from a caller that is not this package's init: nothing is said either way.
            approvals = os.environ.get("HERMES_OPENWRT_APPROVALS")
            if approvals is not None and approvals not in APPROVALS:
                raise ValueError("HERMES_OPENWRT_APPROVALS must be off, on or router")
            network = os.environ.get("HERMES_OPENWRT_NETWORK")
            if network is not None and network not in NETWORKS:
                raise ValueError("HERMES_OPENWRT_NETWORK must be limited or open")
            mcp_on = len(sys.argv) >= 4 and bool(sys.argv[3])
            note = _note_for(profile, factor, packages_on, approvals if mcp_on else None, network,
                             terminal=_has_terminal(wanted))
            agent_cfg = config.get("agent")
            if agent_cfg is None and note:
                agent_cfg = config["agent"] = {}
            if agent_cfg is not None:
                if not isinstance(agent_cfg, dict):
                    raise ValueError("agent must be a mapping")
                prompt = _noted(agent_cfg.get("system_prompt"), note, "agent.system_prompt")
                if prompt is None:
                    agent_cfg.pop("system_prompt", None)
                else:
                    agent_cfg["system_prompt"] = prompt
            # Upstream takes platform_hints.<platform> as {append, replace} or a bare string,
            # which is shorthand for append; the note goes in append, after the operator's own,
            # and a replace of theirs stays as it is.
            hints = config.get("platform_hints")
            if hints is None and note:
                hints = config["platform_hints"] = {}
            if hints is not None:
                if not isinstance(hints, dict):
                    raise ValueError("platform_hints must be a mapping")
                had_hints = bool(hints)
                current = hints.get(CRON_HINT)
                if isinstance(current, dict):
                    spec = dict(current)
                    appended = _noted(spec.get("append"), note, "platform_hints.cron.append")
                    if appended is None:
                        spec.pop("append", None)
                    else:
                        spec["append"] = appended
                    if not spec and current:
                        spec = None
                elif current is None or isinstance(current, str):
                    spec = _noted(current, note, "platform_hints.cron")
                    if spec is not None and current is None:
                        spec = {"append": spec}
                else:
                    raise ValueError("platform_hints.cron must be text or a mapping")
                if spec is None:
                    hints.pop(CRON_HINT, None)
                else:
                    hints[CRON_HINT] = spec
                if not hints and had_hints:
                    config.pop("platform_hints", None)

        # Upstream's tool search, off where the operator has set nothing (see TOOL_SEARCH_OFF),
        # in every profile, so the model sees openwrt-mcp's tools by name. Left alone when no
        # profile was passed, like the note and the plugin above.
        if profile is not None:
            tools_cfg = config.get("tools")
            if tools_cfg is None:
                tools_cfg = {}
            if not isinstance(tools_cfg, dict):
                raise ValueError("tools must be a mapping")
            search = tools_cfg.get("tool_search")
            if search is None:
                search = {}
            if isinstance(search, dict) and search.get("enabled") is None:
                tools_cfg["tool_search"] = dict(search, enabled=TOOL_SEARCH_OFF)
                config["tools"] = tools_cfg

        # The per-turn step budget, from UCI. Unset leaves whatever is there.
        turns = os.environ.get("HERMES_OPENWRT_MAX_TURNS")
        if turns is not None:
            if not turns.isdigit() or not 1 <= int(turns) <= 500:
                raise ValueError("max_turns must be a whole number from 1 to 500")
            if config.get("agent") is None:
                config["agent"] = {}
            if not isinstance(config["agent"], dict):
                raise ValueError("agent must be a mapping")
            config["agent"]["max_turns"] = int(turns)

        # A turn on a model endpoint that takes the connection and never answers (#35). Upstream's
        # cron limit counts inactivity, and every retry, backoff second and network-wait poll counts
        # as activity, so it never fires: measured on 0.21.5 a turn held 11.5 minutes, and at 1.0
        # the network wait alone may hold one for six hours. A router fails the job and says so:
        # no waiting for the network, no recovery ladder, and one request at most this long.
        timeout = os.environ.get("HERMES_OPENWRT_REQUEST_TIMEOUT")
        if timeout is not None:
            if not re.fullmatch(r"[0-9]+", timeout) or not 5 <= int(timeout) <= 600:
                raise ValueError("request_timeout must be a whole number of seconds from 5 to 600")
            agent_cfg = config.get("agent")
            if agent_cfg is None:
                agent_cfg = config["agent"] = {}
            if not isinstance(agent_cfg, dict):
                raise ValueError("agent must be a mapping")
            agent_cfg["offline_wait_minutes"] = 0
            agent_cfg["auto_recovery_cycles"] = 0
            providers = config.get("providers")
            if isinstance(providers, dict) and _main_entry(providers.get(MAIN_PROVIDER)):
                providers[MAIN_PROVIDER] = dict(providers[MAIN_PROVIDER],
                                                request_timeout_seconds=int(timeout),
                                                stale_timeout_seconds=int(timeout))

        # The gateway's own API on the loopback port UCI names (hermes.main.gateway_api_port): from
        # 1.0 `hermes chat`, `hermes -z` and a scheduled job run from a shell reach the gateway there,
        # and the agent's network limits open that port alone to it (hermes-net). Upstream otherwise
        # takes any free port, which no rule can name.
        api_port = os.environ.get("HERMES_OPENWRT_GATEWAY_PORT")
        if api_port is not None:
            if not re.fullmatch(r"[0-9]+", api_port) or not 1024 <= int(api_port) <= 65535:
                raise ValueError("gateway_api_port must be a port number from 1024 to 65535")
            gateway_cfg = config.get("gateway")
            if gateway_cfg is None:
                gateway_cfg = config["gateway"] = {}
            if not isinstance(gateway_cfg, dict):
                raise ValueError("gateway must be a mapping")
            gateway_cfg["api_port"] = int(api_port)

        # Reasoning (#36). Upstream's OpenAI-compatible profile asks every model for medium
        # reasoning unless its capabilities say the model has none, and a model the local catalog
        # does not know gets asked: gpt-4o-mini answered 400 to the first request of every turn,
        # and every scheduled job (a new agent each time) pays that again at 1.0.
        reasoning = os.environ.get("HERMES_OPENWRT_REASONING")
        if reasoning is not None:
            if reasoning not in ("auto", "off", "low", "medium", "high"):
                raise ValueError("reasoning must be auto, off, low, medium or high")
            model_cfg = config.get("model")
            model_name = model_cfg.get("default") if isinstance(model_cfg, dict) else None
            agent_cfg = config.get("agent")
            if agent_cfg is None:
                agent_cfg = config["agent"] = {}
            if not isinstance(agent_cfg, dict):
                raise ValueError("agent must be a mapping")
            overrides = config.get("model_overrides")
            if overrides is None:
                overrides = {}
            if not isinstance(overrides, dict):
                raise ValueError("model_overrides must be a mapping")
            def refuses(model):
                return reasoning == "off" or (
                    reasoning == "auto" and NO_REASONING.match(model.rsplit("/", 1)[-1]) is not None)

            if reasoning in ("low", "medium", "high"):
                agent_cfg["reasoning_effort"] = reasoning
            elif agent_cfg.get("reasoning_effort") in ("low", "medium", "high"):
                agent_cfg.pop("reasoning_effort")
            # The main model under both names upstream may resolve it by, and each provider section's
            # own model (a gpt-4o behind a second provider refuses the same way).
            targets = []
            if isinstance(model_name, str) and model_name:
                targets += [(MAIN_PROVIDER, model_name), ("custom", model_name)]
            providers = config.get("providers")
            if isinstance(providers, dict):
                for pid, pentry in sorted(providers.items()):
                    if pid != MAIN_PROVIDER and isinstance(pentry, dict) \
                            and isinstance(pentry.get("default_model"), str) and pentry["default_model"]:
                        targets.append((pid, pentry["default_model"]))
            for provider in sorted({pid for pid, _ in targets} | {MAIN_PROVIDER, "custom"}):
                entry = overrides.get(provider)
                if entry is not None and not isinstance(entry, dict):
                    raise ValueError(f"model_overrides.{provider} must be a mapping")
                entry = dict(entry or {})
                for pid, model in targets:
                    if pid != provider:
                        continue
                    current = entry.get(model)
                    if refuses(model):
                        entry[model] = dict(current or {}, supports_reasoning=False)
                    elif isinstance(current, dict) and current.get("supports_reasoning") is False:
                        rest = {k: v for k, v in current.items() if k != "supports_reasoning"}
                        if rest:
                            entry[model] = rest
                        else:
                            entry.pop(model)
                if entry:
                    overrides[provider] = entry
                else:
                    overrides.pop(provider, None)
            if overrides:
                config["model_overrides"] = overrides
            else:
                config.pop("model_overrides", None)

        if path.exists() and config == original:
            return 0
        home.mkdir(parents=True, exist_ok=True)
        rendered = yaml.safe_dump(config, default_flow_style=False, sort_keys=False, allow_unicode=True)
        # A unique 0600 temporary file avoids following an old .yaml.tmp symlink.
        temp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=home, prefix=".config-", delete=False,
                                             encoding="utf-8") as stream:
                temp = Path(stream.name)
                stream.write(rendered)
                stream.flush()
                # Run as root over a directory that belongs to the agent (a person at a
                # shell may; the wrapper and the init do not, they run this as the agent),
                # the file goes to the directory's owner, not to root: a root-owned
                # config.yaml is one the gateway cannot update.
                if os.geteuid() == 0:
                    owner = home.stat()
                    os.fchown(stream.fileno(), owner.st_uid, owner.st_gid)
                os.fsync(stream.fileno())
            temp.replace(path)
        finally:
            if temp is not None and temp.exists():
                temp.unlink()
    except Exception as exc:  # noqa: BLE001 - fail closed without leaking YAML snippets
        # Do not log YAML exception snippets, which may contain operator secrets.
        message = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        sys.stderr.write(f"hermes-config: configuration refused ({message}); existing file preserved\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
