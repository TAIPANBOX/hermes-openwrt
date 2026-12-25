# Runtime controls of the packaged gateway.
#
# Provenance. No sentence below is a quote. The package is meant to be handed to someone
# else to install and try, and what they choose on the router has to be what the gateway
# actually runs with.
#
#   @decided 2026-09-24  The router's own configuration (UCI, edited in LuCI) is the
#                        authority for the primary model, its endpoint and the tool
#                        selection at every start, including the restarts procd makes on
#                        its own. A model switched from a chat lasts until the next start.
#   @measured 2026-09-21 against b39861b, with OpenWrt's own procd serializer and the
#                        pinned upstream resolvers in an openwrt/rootfs container: the
#                        Telegram and MCP tokens reached procd's service table; a
#                        memory-only tool selection still resolved terminal and file; a
#                        custom endpoint resolved to OpenRouter with the operator's key; no
#                        memory ceiling was serialized; the MCP settings registered no
#                        server; the configured model was not the gateway's model.
#   @measured 2026-09-24 against a8831f4, scripts/test-runtime.py red before the fix: a
#                        model persisted from a chat made the next start refuse while procd
#                        was told to retry forever; mem_max_mb=0 left an earlier ceiling in
#                        force; the kernel ceiling test passed on a limit that an earlier
#                        run in the same container had left behind.
#   @decided 2026-09-24  Two profiles, chosen in the router's settings, govern which tools
#                        the agent may use: assistant turns off terminal, code execution
#                        and file tools regardless of what the toolsets list selects; admin
#                        leaves every selected tool available, running as root as before.
#                        assistant is what applies wherever no profile is set, including on
#                        existing routers upgraded from before this option existed.
#   @decided 2026-09-24  Later the same day, superseding the default above: admin is what
#                        applies wherever no profile is set; assistant is chosen, and it
#                        tells the agent it has no terminal, code execution or file tools;
#                        one turn may make a limited number of model calls.
#   @measured 2026-09-24 through a Telegram bot on a test router, r7: in assistant, asked
#                        for the router's uptime, the model looped on the memory tool for
#                        90 calls before answering; in admin it ran uptime once and answered.
#   @measured 2026-09-24 on a Flint 2 and a Brume 2, r8 installed over the release each
#                        had, one turn each through upstream's AIAgent with the gateway's
#                        own prompt, tools and budget: with no profile set, admin ran uptime
#                        and answered in 2 model calls of 20; with max_turns=1 the turn
#                        ended at max_iterations_reached(1/1) and a call without tools
#                        summed up; in assistant the note was in the prompt, no terminal was
#                        offered, and it answered in 1 call.
#   @decided 2026-09-25  More than one provider on one router, working at the same time: a
#                        key for one, a different key for another, a ChatGPT subscription
#                        for a third. Every chat starts on the main model and can switch
#                        itself to another configured provider.
#   @measured 2026-09-25 on a Brume 2, three agents in one process started together, each
#                        asked for the router's uptime through the terminal: OpenRouter
#                        (gpt-4o-mini), Anthropic with an API key (claude-haiku-4-5) and
#                        a ChatGPT subscription (gpt-5.6-luna) all answered with the same
#                        figures while running together; 150 MB for the whole process.
#
#   @decided 2026-10-01  Superseding the default above: an unset profile means owner, so a
#                        router upgraded with none set stops running its agent as root. The
#                        agent runs as an unprivileged user, hermes, in the owner and
#                        assistant profiles; root is the old admin, an explicit and warned
#                        choice, and admin is accepted as another name for it. The agent
#                        reaches the router through openwrt-mcp, whose second factor the
#                        owner sets. What shows the agent running as hermes, the keys
#                        staying out of its reach and the unlock itself is
#                        features/unlock.feature; the scenarios below are the parts of that
#                        change that read and write the gateway's own configuration.
#   @measured 2026-10-05 on a Flint 2 at 0.21.5-r7, hermes.main.base_url set to a model
#                        gateway on the LAN, read with logread: every start was refused
#                        (AuthError) until procd gave up. Until then it had run on openrouter.ai,
#                        and in these tests on 127.0.0.1, which upstream trusts by name.
#   @decided 2026-10-05  An endpoint on the LAN works as UCI names it, with nothing added by
#                        hand to the agent's .env.
#   @measured 2026-10-08 on a Flint 2, a Brume 2 and a Beryl AX, 0.21.5-r9 release candidate, a
#                        person writing to the bot: with upstream's tool search on, the models
#                        never saw openwrt-mcp's tools and looped on uci in the terminal; with
#                        tools.tool_search.enabled off the agent called mcp__openwrt__uci_apply.
#                        Offered openwrt-mcp's exec, three model setups pinged through it and
#                        reported "blocked by policy"; with exec and wg_new_client hidden and one
#                        sentence sending diagnostics to the terminal, one ran the diagnosis in 3
#                        model calls. gpt-4o-mini named a section hermes-test three times, then
#                        wrote a firewall rule and called the port forwarded.
#   @decided 2026-10-08  Installing packages is allowed only from the official OpenWrt feed, and
#                        only when the owner has opted in (paraphrased; the window's scope).
#   @claude 2026-10-09   How (0.21.5-r13): the start writes a package policy only under every
#                        condition and tells the gateway what it wrote; the gateway offers apk_add
#                        only then. The three scenarios that say "package" are that.
#   @measured 2026-11-22 on a Beryl AX (OpenWrt 25.12.6, r25), reported by the session that ran it:
#                        every turn that needed a tool died with SIGSEGV (rc 139) before its answer,
#                        in a one-shot chat and in a scheduled job, which took the gateway down;
#                        the same turn finished with the thread stack raised to 8 MiB first.
#   @decided 2026-11-22  The package fixes it itself (paraphrased: fix it in the package, in a
#                        session of its own).
#   @claude 2026-11-22   How (0.21.5-r26): the launcher runs upstream's main.py through
#                        hermes-start, which gives every thread a 4 MiB stack before upstream's
#                        code runs. The two scenarios under "Thread stacks" are that.
#
# Each scenario is bound to a test in scripts/test-runtime.py, which gate-runtime.sh runs
# against the installed package; scripts/gate-scenarios-bound.sh asserts the binding both
# ways, and scripts/teeth-runtime.py breaks the product on purpose to prove the tests fail.

Feature: What is set on the router is what the gateway runs with

  Background:
    Given hermes-agent from this repository installed on OpenWrt

  # ---- Tools ----

  Scenario: the tools chosen in UCI are the tools the gateway gives Telegram and jobs
    Given UCI selects only the memory tools
    When the package writes the gateway's configuration
    Then upstream's own resolver gives Telegram and scheduled jobs the memory tools
    And gives them neither terminal, file nor code execution
    # -> check_gateway_selection

  Scenario: an empty tool list means no tools, not every tool
    Given UCI selects no tools at all
    When the package writes the gateway's configuration
    Then Telegram and scheduled jobs get none of terminal, file or memory
    # -> check_empty_selection

  Scenario: a misspelled tool name stops the start instead of loading the defaults
    Given UCI lists a tool name upstream does not know
    When the service starts
    Then it refuses
    # -> check_unknown_toolset_is_fatal

  Scenario: a configuration file the package cannot read stops the start and is kept
    Given the gateway's configuration is broken YAML, a list, or has a malformed tool map
    When the service starts
    Then it refuses
    And the file is exactly as it was
    # -> check_bad_yaml_is_fatal_and_preserved

  Scenario: plugins and MCP choices made by the operator survive a UCI tool change
    Given the operator enabled one plugin, disabled another and opted a platform out of MCP
    When UCI replaces the built-in tool families
    Then the enabled plugin stays enabled, the disabled one stays disabled
    And the MCP opt-out is kept
    # -> check_existing_plugin_and_mcp_selection_survives

  # ---- Profiles ----

  Scenario: the assistant profile turns off commands and file access regardless of the toolsets list
    Given UCI selects every built-in tool family, including file and terminal
    And the profile is assistant
    When the package writes the gateway's configuration
    Then upstream's own resolver gives Telegram and scheduled jobs none of terminal, process, code execution, file read, file write, patch or file search
    # -> check_assistant_profile_removes_command_and_file_tools

  Scenario: the admin profile restores them and leaves the operator's own entries alone
    Given the gateway's configuration already disables a tool of the operator's own choosing alongside terminal, file and code execution
    When the profile is admin
    Then only the operator's own choice stays disabled
    And upstream's resolver gives back terminal and file reading
    # -> check_admin_profile_restores_them_and_keeps_operator_entries

  Scenario: an empty restriction list is read as empty, the way upstream reads it
    Given the gateway's configuration has the agent section, or its restriction list, left with no value
    When the profile is assistant
    Then the start goes ahead
    And terminal, file and code execution are the restriction list
    # -> check_assistant_profile_reads_an_empty_restriction_as_empty

  Scenario: the admin profile removes the restriction list entirely once nothing is left in it
    Given the gateway's configuration disables only terminal, file and code execution, and nothing else
    When the profile is admin
    Then the restriction list is gone rather than left empty
    And an unrelated setting beside it is unchanged
    # -> check_admin_profile_removes_empty_disabled_toolsets_key

  Scenario: a restriction list that is not plain tool names stops the start instead of being guessed at
    Given the gateway's configuration names a restriction that is not a mapping, or a list of tool names that is not actually a list of names
    When either profile is applied
    Then it refuses
    And the file is exactly as it was
    # -> check_profile_refuses_non_list_disabled_toolsets

  Scenario: no profile chosen means owner, and an unrecognised one refuses to start
    Given the router's configuration names no profile at all
    When the service starts
    Then it runs in the owner profile, and says that it is the default
    When the profile is root, or its old name admin
    Then the start says the agent runs as root with no unlock
    When the router's configuration names a profile that is none of owner, assistant, root or admin
    Then the service refuses, naming the file and the valid values
    And the package's own bridge refuses that same value directly, leaving the configuration untouched
    # -> check_profile_defaults_to_owner_and_refuses_unknown

  Scenario: the owner profile keeps the tools and tells the agent what to do when a change is refused
    Given the operator's own system prompt and a configuration that disables terminal and file tools
    When the profile is owner and no second factor is configured
    Then terminal and file tools are back, the operator's text is kept, and the agent is told a factor has to be set up first
    When a factor is configured
    Then the agent is told to ask its owner to send /unlock in the private chat and never to ask for a PIN or a code in a message
    And a start that changes nothing changes nothing
    When another profile is applied
    Then its note replaces this one, and root's takes it out and returns the operator's text exactly
    And a value that is no factor refuses and leaves the file alone
    # -> check_owner_profile_keeps_tools_and_its_note_follows_the_factor

  Scenario: the running gateway is put back in its chosen profile at every restart, not only the first
    Given the assistant profile has been applied once
    And a chat command or a hand edit has since re-enabled one of the tools it turns off
    When the gateway execs again, the way a respawn or an in-chat restart does
    Then the tool is turned off again
    And the gateway runs as hermes, whether the profile is passed or not
    And in root, or its old name admin, it runs as root and the launcher is told not to second-guess that
    And a profile that is none of them stops the wrapper
    # -> check_wrapper_reapplies_profile_at_exec

  Scenario: the wrapper is root only until the credentials are read
    Given a wrapper started as root, as procd starts it
    When it runs its two helpers, which read and write what the agent can write
    Then they run as the user the profile names, hermes in owner and assistant, root in root
    # -> check_wrapper_runs_everything_after_the_credentials_as_the_agents_user

  Scenario: in the assistant profile the agent is told what it cannot do
    Given the operator's own system prompt
    When the profile is assistant
    Then the gateway's system prompt keeps the operator's text and adds that there is no terminal, code execution or file tool
    And a second start changes nothing
    When the profile is admin
    Then the operator's text is back exactly as it was
    # -> check_assistant_profile_tells_the_agent_what_it_cannot_do

  Scenario: the router's configuration sets how many model calls one turn may make
    Given the router's configuration says 20, as it does unless changed
    When the service starts
    Then the gateway's budget for one turn is 20 model calls
    And a value that is not a whole number from 1 to 500 stops the start and leaves the file alone
    # -> check_max_turns_comes_from_uci

  # ---- The configuration file itself ----

  Scenario: settings the package does not own survive, and the file stays private
    Given the gateway's configuration holds an operator model, another platform's tools and another MCP server
    When the package writes its own settings twice
    Then every operator setting is unchanged
    And the second write changes nothing
    And the file is readable by root only
    # -> check_config_preserves_other_settings

  Scenario: a configuration that is already current is left byte for byte
    Given the gateway's configuration already says what UCI says
    And it carries an operator comment and text in Ukrainian
    When the service starts again
    Then the file is not rewritten
    # -> check_config_untouched_when_already_current

  Scenario: when the file has to change, non-English text stays readable
    Given the gateway's configuration carries text in Ukrainian
    When a UCI change forces the package to rewrite it
    Then the text is written as it was typed, not as escape codes
    # -> check_config_rewrite_keeps_unicode_readable

  # ---- The router MCP connection ----

  Scenario: setting the MCP URL registers the connection, clearing it removes it
    When UCI sets the openwrt-mcp URL
    Then the gateway's configuration has an openwrt server with that URL
    And its Authorization header is a placeholder, never the token
    When UCI clears the URL
    Then that server is gone
    # -> check_mcp_configuration

  Scenario: upstream's own MCP loader receives the token at run time
    Given the MCP URL is set
    When upstream loads its MCP servers with the token in the process environment
    Then the Authorization header it builds carries the token
    And the token is nowhere in the configuration file
    # -> check_mcp_upstream_loader_receives_token

  Scenario: an operator's own openwrt entry is never overwritten
    Given the operator configured an openwrt MCP server of their own
    When UCI sets the MCP URL
    Then the start is refused until the operator renames theirs
    And their entry is unchanged
    # -> check_mcp_collision_preserved

  Scenario: an operator entry identical to the package's own is adopted
    Given the operator wrote exactly the entry the package would write
    When UCI sets the same URL
    Then the start goes ahead and the package takes the entry over
    And clearing the URL later removes it
    # -> check_mcp_identical_manual_entry_is_adopted

  Scenario: a hostile or credential-carrying MCP URL is refused without touching the file
    Given an MCP URL that is a file path, carries a user and password, has an impossible port, is malformed, or holds any of 64 seeded control characters
    When the package validates it
    Then it refuses
    And the configuration file is unchanged
    # -> check_mcp_url_rejection_preserves_config

  Scenario: the model is never offered the tools that unlock the router, and an older entry of the package's own is kept
    Given the package writes the router MCP connection in any profile
    Then the entry names the unlock and lock tools as excluded
    And upstream's own filter registers the router tools but neither of those two
    When the operator pasted in the entry as earlier releases wrote it, with no tools key, with the unlock tools alone, or without the package install tool
    Then it is adopted and brought up to date, not refused
    # -> check_mcp_entry_hides_the_unlock_tools_and_adopts_the_earlier_shape

  Scenario: the model is never offered the router tools its client may not use
    Given the package writes the router MCP connection in any profile
    Then the entry names exec and wg_new_client as excluded, beside the unlock tools
    And upstream's own filter registers neither of them and still registers the read tools
    # -> check_mcp_entry_hides_exec_and_wg_new_client_in_every_profile

  Scenario: the model is never offered the owner's approval tools, and the plugin may tell the agent the owner's answer
    Given the package writes the router MCP connection in any profile
    Then the entry excludes action_list, action_approve and action_reject, and upstream's own filter keeps action_status and action_withdraw
    And in the owner profile the unlock plugin is allowed to start a turn for the agent, the operator's own settings for it kept, and another profile takes that back
    # -> check_mcp_entry_hides_the_approvers_tools_and_lets_the_plugin_tell_the_agent

  Scenario: the agent is told what a held change means, or that nobody approves one
    Given the owner profile with a factor and the router MCP connection
    When someone is chosen to approve held changes
    Then the note says such a call answers HELD, not to retry it, ask for a code or find another way, and to confirm once told it was applied
    And that the owner approves it from the card or with /approve, never with /unlock
    When nobody is chosen
    Then the note says such changes are refused and that the owner chooses who approves in LuCI
    And with no factor or no connection it says neither, and a value the start never passes is refused
    # -> check_owner_note_says_what_a_held_change_means

  Scenario: with the router's own bot bound, the agent is told the owner approves in the router's chat
    Given the owner profile with a factor and the router MCP connection, and the router's own bot bound
    Then the note says to send /unlock in the router's own chat for the window, and to read a held change's outcome with action_status
    And for a held change it tells the owner a card has come to the router's chat, to tap Approve on it and send the PIN and the code from the app, and that /unlock does not approve it
    And it does not say the owner taps Approve under a card in this chat
    # -> check_owner_note_says_the_router_chat_approves

  Scenario: the agent restarts when the owner's chat changes, page or no page
    Given openwrt-mcp tells the router when the owner's chat is bound to its bot or the bot is removed
    Then the init asks procd to restart the agent on that event, so the agent leaves the approval path or takes it back even with the page closed
    # -> check_init_restarts_the_agent_when_the_owners_chat_changes

  Scenario: the owner's client is paired beside the agent's and the policies name its approval
    When the init sets up the agent's way to the router
    Then hermes-<agent>-owner is paired into a root-only token file of its own, and openwrt-mcp's approval section names it as the approver, with the PIN and a code
    And both change policies name that section, a reboot is granted only to wait for approval and only when someone can approve, and openwrt-mcp's own parser loads it all
    And what keeps the agent's network limits, the firewall's include by its name or by a selector, waits for that approval
    And a start that changes nothing writes nothing and keeps both tokens
    # -> check_owner_client_is_paired_and_the_policies_name_its_approval

  Scenario: the owner's token goes to the gateway alone
    When the wrapper starts the gateway with the owner's token file named
    Then the gateway is handed the owner's token and the agent's, and neither helper run before it is handed the owner's, nor the gateway its path
    And the gateway takes it out of its environment before upstream runs, so nothing it starts inherits it, and gives it to the plugin once
    And a gateway of another profile, which has no unlock plugin, is not handed it, though the file is there
    And a missing owner's token leaves the gateway starting, with one line, and without it
    # -> check_wrapper_hands_the_owner_token_to_the_gateway_alone

  Scenario: the plugin takes the owner's token out of the environment and speaks from the daemon's words
    When the unlock plugin registers
    Then the owner's token is no longer in the environment, and a process started afterwards does not have it
    And the plugin asks openwrt-mcp with the owner's token, never the agent's
    And /approve, /reject and an approval's PIN and code are told apart from an unlock, and what the owner and the agent are told comes from the daemon's answer, the confirm token included
    # -> check_plugin_takes_the_owner_token_and_answers_from_the_daemons_words

  Scenario: a held change's card stays one that can be approved while an approval runs
    Given a held change whose card the approver was sent
    When openwrt-mcp lists it as approving while an approval runs, and as held again when that try is refused
    Then the card can still be approved, and only the outcome edits it
    And the agent is told the outcome once, in the chat the change was proposed from
    # -> check_card_waits_through_an_approval_in_progress

  Scenario: the owner hears of someone else's tries once per delay, and of no typo of the owner's
    Given the listing of openwrt-mcp, which counts every try on the owner's client
    When a delay begins and some of the tries behind it did not come through the plugin
    Then the approver alone is told, with how many, once for that delay, and again for the next one
    And under the limit, for another client, for tries that are the owner's, or for a try the listing sees before its answer is back, nothing is sent
    And tries refused inside the owner's own delay are told, a failed send is tried again, a count the disk would not take is said, and nothing in the listing but numbers and a time reaches the chat
    # -> check_owner_told_of_tries_by_someone_else_once_per_delay

  Scenario: the notice needs no approver, and speaks the language set
    Given approvals off, with two ids allowed and no approver
    When the listing shows a delay
    Then held changes are not shown and both ids are told
    And the words follow display.language or HERMES_LANGUAGE, and a language with none reads English
    # -> check_owner_told_with_no_approver_and_in_the_language_set

  Scenario: the shipped file says the lockout is the first of waits that grow
    Given the configuration file as shipped
    Then it says each wrong try doubles the wait up to an hour, that there is no last try, and how to clear the count
    # -> check_shipped_file_says_the_lockout_is_the_first_of_waits_that_grow

  Scenario: an emptied endpoint leaves the connection to openwrt-mcp in place
    Given the owner profile
    When hermes.main.router_mcp_url is emptied, with uci or in the file
    Then the option is gone, the agent keeps openwrt-mcp's own address, and no comment says otherwise
    # -> check_an_emptied_endpoint_leaves_the_connection_to_openwrt_mcp

  Scenario: the companions are the commits the workflow pins
    Given llm-gateway and openwrt-mcp, which this repository tests against
    Then each build script names one commit and refuses another checkout, and the workflow checks out that one
    And llm-gateway under test is that commit, built static
    # -> check_companions_are_built_from_the_commits_ci_pins

  Scenario: a PIN sent while a change waits for approval does not open the unlock window
    Given a held change whose card the approver was sent
    When the approver sends a bare PIN, or a PIN and a code, without pressing Approve first
    Then the message is deleted, nothing is tried or counted, and the reply names the change and says to press Approve or send /approve with its id
    And /unlock with the PIN still opens the window, and with nothing waiting a bare PIN opens it as before
    # -> check_a_bare_pin_while_a_change_waits_is_not_an_unlock

  Scenario: the model is offered the package install tool only when the owner's opt-in is in force, and told how to use it
    Given the owner profile with a factor, the router MCP connection, and the package policy written at the start
    Then the model is offered apk_add, and the note in the chat's and a scheduled job's prompt says to install only official packages the owner asked for, to run a dry run first and tell the owner what it would install and how much space it takes, and never to suggest another feed
    When the opt-in is off or unset, no factor is set, the profile is assistant, root or admin, or there is no connection
    Then apk_add is excluded like exec, upstream's own filter does not register it, and the note says nothing of it
    And a value the start never passes is refused, leaving the file as it was
    # -> check_apk_add_offered_only_when_granted_and_the_note_says_how

  Scenario: the model sees the router tools by name instead of behind a search tool
    Given the operator has set nothing about upstream's tool search
    When the package writes the configuration in any profile
    Then tool search is off, upstream's own loader reads it as off and defers nothing
    And a start that changes nothing changes nothing
    When the operator has set tool search themselves, as a value or as the older true or false
    Then their setting is kept and the settings beside it too
    And a tools setting that is not a mapping refuses the start and leaves the file as it was
    # -> check_tool_search_is_off_unless_the_operator_set_it

  Scenario: the owner profile tells the agent how to change the router so that the change is real
    Given the owner profile, whatever the second factor
    Then the agent is told to run network diagnostics in its own terminal
    And that a UCI section name holds only letters, digits and underscores, with a readable name in its name option
    And that a port forward is a firewall redirect, not a rule
    And to read a change back with uci_get and tell the owner only what the router holds
    And the gateway loads all of it as its system prompt, while assistant and root carry none of it
    # -> check_owner_note_teaches_section_names_port_forwards_and_reading_back

  Scenario: an agent with no terminal is not told to use one
    Given the owner profile, with and without the terminal among its tools
    Then only an agent that has a terminal is told to run diagnostics in it
    And one that has none is told so
    # -> check_owner_note_speaks_of_a_terminal_only_to_an_agent_that_has_one

  Scenario: the owner profile tells the agent how to read a service's state and a package's settings
    Given the owner profile, whatever the second factor
    Then the agent is told to look at the router with ubus_read, which changes nothing and stays allowed when ubus_call is refused
    And to read a service's state with rc list, giving its name, which answers whether it is enabled and running
    And to read a package's settings with uci_get on its config
    And never to tell the owner a service started until rc list says it is running
    And the gateway loads it as its system prompt, while assistant and root carry none of it
    # -> check_owner_note_says_how_to_read_a_service_and_its_settings

  Scenario: a scheduled job is told what its profile is, and a chat is told it once
    Given the owner profile, with or without a second factor, or the assistant profile
    When a one-off scheduled job runs, such as "why is the internet slow, check on the router"
    Then the job's agent is given the profile's note, the line sending diagnostics to its own terminal included
    And a chat's agent is given the same note once, not twice
    And the operator's own system prompt, their own text for scheduled jobs and their SOUL.md are kept as they wrote them
    And the root profile leaves no note for either, the operator's text coming back exactly
    And a note left unterminated, or a setting for scheduled jobs that is not text, refuses the start and leaves the file as it was
    # -> check_profile_note_reaches_scheduled_jobs_and_a_chat_once

  # ---- The model and its endpoint ----

  Scenario: the configured endpoint receives a real agent request with the configured model and key
    Given UCI names a model and an OpenAI-compatible endpoint on this machine
    When the agent answers one prompt
    Then the endpoint received the chat request for that model with that key as the bearer
    And the gateway's own model resolver returns the same model
    # -> check_model_endpoint_produces_agent_reply

  Scenario: an endpoint on the LAN starts and answers, with nothing added by hand
    Given UCI names a model and an OpenAI-compatible endpoint at an address on the LAN
    And the agent's .env says nothing about it
    When the service starts
    Then the start goes ahead
    And both calls one turn makes, the turn itself and the session title, reach that endpoint with the model and key UCI names
    # -> check_endpoint_on_the_lan_starts_and_answers

  Scenario: a .env line cannot move that endpoint, and one that repeats it is kept
    Given UCI names an endpoint on the LAN
    When the agent's .env names another address for it
    Then the start is refused, naming the setting and never its value, and the file is left as it was
    And when the .env names the same address as UCI, written exactly as UCI has it, as a hand-made way round this did, the service starts
    # -> check_dotenv_cannot_move_the_endpoint_the_wrapper_names

  Scenario: routes that would have gone to OpenRouter's default go to the UCI endpoint, with the main key
    Given UCI names an endpoint on the LAN, and an OpenRouter key is also in the gateway's environment
    When something asks upstream for OpenRouter, a local-server alias with no endpoint of its own, or bare custom
    Then each one resolves to the UCI endpoint with the main key
    And the OpenRouter key is not sent there
    # -> check_routes_that_would_reach_openrouter_stay_on_the_lan_endpoint

  Scenario: a model switched from a chat lasts until the next start
    Given a chat switched the model globally, which upstream saves into its configuration
    When the gateway starts again, whether procd restarted it or an operator did
    Then the model, provider and endpoint are the ones UCI names
    And the gateway starts rather than refusing
    # -> check_wrapper_reapplies_uci_after_model_switch

  Scenario: settings that would silently override UCI stop the start
    Given an .env entry, a named provider, a credential pool or an Authorization header that would replace what UCI chose
    When the service starts
    Then it refuses, naming the setting and never its value
    And nothing the operator wrote is changed
    # -> check_runtime_override_conflicts_are_refused

  Scenario: a key the operator put in the configuration is kept and must be moved first
    Given the gateway's configuration holds a model key the operator wrote
    When UCI selects the model
    Then the start is refused and the key is left where it is
    And once the key is moved, UCI's model applies and the operator's other model settings stay
    # -> check_operator_model_key_is_preserved

  Scenario: credential files the upstream would rewrite are refused, spare provider keys are not
    Given an .env file in UTF-16 or with a NUL byte, or a credential pool whose spare key differs
    When the service starts
    Then it refuses and the files keep their exact bytes
    And a separate key for another provider in .env does not stop the start
    # -> check_credential_conflicts_preserve_bytes_and_secondary_keys

  # ---- Credentials ----

  Scenario: no key or token reaches procd's service table
    Given a provider key, a Telegram token and a router MCP token
    When the init hands the service to procd through OpenWrt's own serializer
    Then none of the three values is in what procd stores
    # -> check_all_secrets_absent_from_procd

  Scenario: every start reads the current keys, and switched-off integrations get nothing
    Given the provider key, the Telegram token and the MCP token are rotated between two starts
    When the gateway starts each time
    Then it receives exactly the current values
    And with Telegram and MCP switched off, stale tokens in the environment do not reach it
    # -> check_wrapper_rotation_and_disabled_credentials

  Scenario: a missing router MCP token drops the MCP connection instead of the service
    Given the MCP URL is set and its token file is missing when the gateway starts
    Then the gateway starts without the MCP connection
    And the log names the token file
    And no stale token reaches it
    # -> check_wrapper_drops_mcp_when_token_missing

  Scenario: a missing key says which file is missing
    Given the provider key file or the Telegram token file is missing
    When the gateway starts
    Then it refuses
    And the message names the credential and its path
    # -> check_wrapper_names_the_missing_credential

  # ---- The memory ceiling ----

  Scenario: the memory setting is validated and applied only in the service's own cgroup
    Given memory settings from zero to 1048576 MB, and malformed ones
    Then every valid value converts exactly and every malformed one is refused
    And outside its own procd cgroup, or without the memory controller, the start is refused
    And inside it the ceiling, the swap limit and whole-group termination are written and read back
    # -> check_memory_validation_and_identity

  Scenario: the kernel enforces the ceiling on the real gateway process tree
    Given a ceiling of 64 MB and a process that asks for 128 MB
    When it runs under the wrapper in the service's cgroup, starting from no limit at all
    Then the kernel kills it
    And the cgroup reports the ceiling, no swap, and one more out-of-memory kill than before
    # -> check_memory_kernel_and_fail_closed

  Scenario: zero lifts a ceiling an earlier start applied
    Given an earlier start left a ceiling in the service's cgroup
    When the setting becomes zero
    Then the ceiling, the swap limit and whole-group termination are lifted
    And outside the service's cgroup zero changes nothing and refuses nothing
    # -> check_memory_zero_lifts_previous_ceiling

  Scenario: zero lifts the ceiling in the real kernel too
    Given the gateway ran once under a 256 MB ceiling in its cgroup
    When it starts again with the setting at zero
    Then the kernel reports no memory ceiling and no swap limit for the service
    # -> check_memory_kernel_zero_lifts_ceiling

  # ---- Supervision ----

  Scenario: a gateway that keeps failing at start is stopped, not retried forever
    When the init hands the service to procd
    Then procd retries at most five times when the gateway fails within an hour of starting
    And the wrapper receives the UCI tool list and MCP URL it re-applies at every start
    # -> check_procd_respawn_is_bounded

  Scenario: the agent gives way to the router's own work
    When the init hands the service to procd
    Then procd runs it at a lower priority than the router's own processes
    And the gateway and every tool it starts inherit that priority
    # -> check_gateway_runs_below_the_routers_own_work

  # ---- The owner profile: no root, and the router only through openwrt-mcp ----

  Scenario: a configuration file written as root goes to the data directory's owner
    Given the data directory belongs to hermes
    When the package's bridge is run as root
    Then the configuration file it writes belongs to hermes and hermes can read it
    # -> check_config_written_by_root_takes_the_data_dir_owner

  Scenario: the tool that drops root gives it up for good, and refuses what it cannot do
    When a command is run through it as hermes
    Then its user and group ids are all hermes's, it keeps no supplementary group, and root cannot be taken back
    And its home is the data directory, or the account's home when there is none
    And a directory it could not enter is left for a directory it can
    But an unknown user, a missing command, a caller that is not root and an unusable name stop it, and the command never runs
    And a root target is a plain exec
    # -> check_hermes_drop_gives_up_root_and_refuses_what_it_cannot_do

  Scenario: the launcher run from a root shell acts as the user who owns the data directory
    Given a data directory that belongs to hermes
    When hermes is run from a root shell against it
    Then it runs as hermes, so a job it creates is one the gateway can update
    But a data directory that belongs to root, an explicit opt-out, or no data directory named leave it root
    # -> check_launcher_runs_as_the_user_who_owns_the_data_directory

  Scenario: the package's openwrt-mcp policies are ordered, owned and idempotent
    Given an operator's own policy for another client in the same file
    When the package sets up an agent with a second factor
    Then its read policies come first, one tool each and one method each, and its change policy last, asking the factor for everything
    And the operator's policy is untouched and openwrt-mcp's own parser accepts the file
    And a second start changes neither the file nor the token
    When the agent's token is gone
    Then a new one is made
    When no factor is configured
    Then there is no change policy
    And another agent gets its own sections and its own token, and the first is left alone
    And a name that cannot be part of a section is refused
    # -> check_owner_policies_are_ordered_idempotent_and_leave_other_sections_alone

  Scenario: a service's state and a package's settings are reads, and never a change
    Given the owner profile with a second factor
    When the service writes the agent's openwrt-mcp policies
    Then the ubus read policy covers rc.list and no method of procd's service object, service.list included
    And from an openwrt-mcp that reports it redacts, the uci_get read policy covers every config
    And from one that does not, it is exactly the narrow list it was before, with one line in the log
    And both reads stay policies of their own with no second factor, ahead of the change policies
    And no change policy covers rc.list, service.list or a package's config
    # -> check_service_state_and_package_settings_are_reads

  Scenario: the second factor's settings are checked at the start
    Given the owner profile
    When the factor is not none, pin, totp or pin and code, or the window or lockout is not a duration, or the limit is not a whole number
    Then the service refuses, naming the setting
    And a factor, a window, a limit and a lockout that are valid reach the gateway's environment
    And left alone, the factor is none
    And the assistant profile has no factor to check
    When package installs are set to anything but off or official
    Then the service refuses, naming the setting
    And left alone, or opted in beside an openwrt-mcp that does not say it installs official packages only, the gateway is told packages are off
    # -> check_security_options_refuse_bad_values

  Scenario: the package policy is written only when the owner opted in, a factor is set and openwrt-mcp installs official packages only
    Given an openwrt-mcp that says its apk_add installs official packages only
    When the owner opted in and a factor is set
    Then a policy grants apk_add alone, asking the same factor, window, failures and lockout as the change policies, and no other policy grants it
    And a second start writes nothing
    When the opt-in is taken back
    Then the policy is gone, and nothing is said
    When no factor is set
    Then there is no policy, and the start says why in one line
    When openwrt-mcp does not say its apk_add installs official packages only
    Then there is no policy, and the start says why in one line, naming the version that does
    # -> check_package_policy_only_when_every_condition_holds

  Scenario: the init checks the configuration as the agent's user too
    Given the init checks the gateway's configuration before it opens an instance
    When the profile is owner or assistant
    Then it runs the bridge as hermes, and as root only in the root profile
    # -> check_init_runs_the_bridge_as_the_agents_user

  Scenario: a data directory the agent cannot write in stops the start
    Given a data directory that chown cannot give to hermes, or that the filesystem keeps root's
    When the service starts in the owner profile
    Then it refuses and says why
    And a directory that can be given is handed over, and the root profile hands it to root
    # -> check_start_refuses_a_data_dir_it_cannot_give_to_the_agent

  # ---- Further providers ----

  Scenario: several providers are offered at once, each chat on the one it picks
    Given two provider sections in the router's configuration, besides the main model
    When the service starts
    Then upstream resolves each by its name, with the key read from its own file
    And /model lists both beside the main one and switches a chat to either
    And the main model still passes the check made before every start
    # -> check_extra_providers_reach_upstream

  Scenario: a provider section that cannot work refuses the start
    Given a provider named like one upstream already has, or with a bad name, address or model
    When the service starts
    Then it refuses and says why, and the agent's configuration is left as it was
    # -> check_provider_names_upstream_owns_are_refused

  Scenario: the operator's own provider entries are left alone
    Given a provider the operator added to the agent's configuration by hand
    When provider sections are added to or removed from the router's configuration
    Then only the entries the router's configuration made are added or removed
    And one with the same name as the operator's is refused rather than overwritten
    # -> check_operator_provider_entries_survive

  Scenario: each provider's key is read at every start, and a missing one drops only that provider
    Given one provider whose key file is there and one whose key file is missing
    When the gateway starts
    Then the first provider's key reaches the gateway and the second provider is left out
    And the log names the missing file, and the main model starts anyway
    # -> check_wrapper_exports_provider_keys_and_drops_missing_ones

  Scenario: provider keys stay out of procd's service table
    Given a provider section with its key in a root-only file
    When the init hands the service to procd
    Then procd holds the path to the key and never the key
    # -> check_provider_keys_absent_from_procd

  Scenario: a bad provider section anywhere stops the start
    Given a broken provider section followed by a good one
    When the service starts
    Then it refuses and names the broken section
    # -> check_bad_provider_section_refuses_the_start

  Scenario: a leftover setting cannot swap a provider's key
    Given a provider key read from its file at start
    When upstream's own .env names a different key for it
    Then the start is refused without printing either key
    # -> check_preflight_protects_provider_keys

  Scenario: /model does not offer a provider that would leak the main key
    Given the main key held where upstream also looks for an OpenAI API key
    When the service starts
    Then /model does not offer the OpenAI API as a provider
    # -> check_openai_api_is_hidden_from_the_picker

  # @measured 2026-09-25 on a Brume 2 with a Telegram bot: a model picked with /model's
  # buttons worked for that message, and the next turn failed "No LLM provider configured".
  Scenario: a model picked with /model keeps the main key
    Given the main model on OpenRouter or on a machine on the LAN
    When a chat picks another model with /model, with the buttons or typed
    Then the next turn reaches the same endpoint with the main key
    # -> check_model_switch_keeps_the_main_key

  # @measured 2026-09-25 on a Brume 2: a provider on the main model's OpenRouter address
  # refused the start, and a chat switched to it went out with the main key.
  Scenario: a second account on the main model's own service uses its own key
    Given a provider section on the same address as the main model, with a key of its own
    When the service starts and a chat switches to that provider
    Then the start goes ahead and the chat's requests carry that provider's key
    # -> check_provider_on_the_main_endpoint_uses_its_own_key

  Scenario: a chat switched to Anthropic's own endpoint works
    Given the package installed
    Then the library upstream uses for Anthropic's own endpoint is there
    # -> check_native_anthropic_provider_is_installed

  Scenario: a ChatGPT subscription is signed in where the service looks for it
    Given the router's configuration names the service's data directory
    When the owner runs the sign-in command for ChatGPT
    Then it signs in there and nowhere else, and refuses anything but chatgpt
    # -> check_login_helper_uses_the_service_home

  Scenario: signing out of ChatGPT clears the subscription from the router
    Given a ChatGPT subscription signed in in the service's data directory
    When the owner signs out, from the command line or the Providers page
    Then the stored tokens are gone and none of them is printed
    # -> check_login_helper_signs_out

  Scenario: signing in to ChatGPT leaves the main model in charge
    Given a ChatGPT subscription signed in and set as upstream's default by the sign-in
    When the service starts
    Then the main model from the router's configuration is back in place and the start goes ahead
    # -> check_chatgpt_login_does_not_trip_the_preflight

  # @decided 2026-10-23: an OpenAI API key works as the router's main model, and a ChatGPT
  # subscription keeps working beside it. @measured the same day: with r17 every start with
  # OpenAI's own address as the main endpoint was refused.
  Scenario: an OpenAI API key works as the main model
    Given the router's configuration names OpenAI's own API as the main endpoint, with an API key
    When the service starts
    Then the start goes ahead, and the agent reaches that address with that key on the API OpenAI takes tools on
    # -> check_openai_api_key_as_the_main_model_starts_on_the_responses_api

  Scenario: only OpenAI's own address is spoken to that way
    Given a main endpoint that is not OpenAI's, a look-alike name included
    When the service starts
    Then it is spoken to as before, and on OpenAI's own address a route left the old way stops the start
    # -> check_responses_api_only_for_openai_itself

  # @decided 2026-11-22 (the owner's, paraphrased): a scheduled job of the agent may read netryx, which it
  # could already do in a chat under the policy the owner wrote for it in openwrt-mcp. @measured the same
  # day on a Flint 2 with r26: every such call from a job was refused by the package itself.
  Scenario: a scheduled job may read netryx and still cannot change anything
    Given netryx's six ubus reads, and the owner's own openwrt-mcp policy that grants them to the agent
    When a scheduled job calls one of them, or any other netryx method, a change tool, or another object's change
    Then the six are let through to openwrt-mcp by name, everything else a scheduled job asked for is refused as before, and the package writes no policy that answers a netryx call
    # -> check_scheduled_job_may_read_netryx_but_still_cannot_change_anything

  # @decided 2026-11-22: an Anthropic API key works as the router's main model, as it does as a further
  # provider. @measured the same day on a Beryl AX with r26: every start with Anthropic's own address
  # as the main endpoint was refused, since upstream speaks Anthropic's own protocol to that host and
  # the bridge wrote the OpenAI-compatible one.
  Scenario: an Anthropic API key works as the main model
    Given the router's configuration names Anthropic's own API as the main endpoint, with an API key
    When the service starts
    Then the start goes ahead, and the agent reaches that address with that key in Anthropic's own protocol
    # -> check_anthropic_api_key_as_the_main_model_starts_on_the_messages_api

  # @decided 2026-11-22 (the owner's, paraphrased): the key in a key file that the package hands a provider
  # always goes to Anthropic as an API key, never as Claude Code. @measured the same day on a Flint 2: a
  # Console key beginning sk-ant-usr- was taken for an OAuth token by upstream, and Anthropic refused every
  # request in that form with "Your credit balance is too low" while the same key answered as x-api-key.
  Scenario: a Console key is sent to Anthropic as an API key and never as Claude Code
    Given Anthropic's own API as the main endpoint and a Console key of the shape the Console issues now
    When the agent upstream builds is asked how it will authenticate
    Then it sends the key as x-api-key with no Claude Code identity, and an OAuth token, which only works as a Bearer, keeps the identity it needs
    # -> check_a_console_key_is_sent_as_an_api_key_and_never_as_claude_code

  Scenario: only Anthropic's own address is spoken to that way
    Given a main endpoint that is not Anthropic's, a look-alike name included
    When the service starts
    Then it is spoken to as before, and on Anthropic's own address a route left the old way stops the start
    # -> check_messages_api_only_for_anthropic_itself

  # @decided 2026-12-05: the lab's Hermes reaches its model only through the lab gate, which speaks
  # Anthropic's Messages protocol on the router's loopback; the package hands upstream's own setting for
  # the protocol on and writes no choice of its own.
  Scenario: the owner names the protocol of an endpoint that is not Anthropic's own host
    Given an endpoint on the router's loopback that speaks Anthropic's Messages protocol, and hermes.main.api_mode set to anthropic_messages
    When the service starts
    Then both routes and the agent upstream builds speak the Messages protocol to that endpoint with the main key
    # -> check_api_mode_from_uci_puts_an_endpoint_on_the_messages_api

  Scenario: without the option the endpoint's host still decides the protocol
    Given hermes.main.api_mode unset
    When the service starts
    Then the protocol is the one the host gives, and a mode written for the option but started without it stops the start
    # -> check_api_mode_unset_leaves_the_mode_to_the_host

  Scenario: the protocol is not for an upstream .env to choose
    Given an upstream .env that names the variable carrying hermes.main.api_mode
    When the service starts, with the option set or unset
    Then the start is refused with a line naming the variable, and the main key is in no output
    # -> check_api_mode_is_not_for_a_dotenv_to_set

  Scenario: a protocol upstream does not know, or one the host would override, stops the start
    Given hermes.main.api_mode set to a mode upstream does not take, or chat completions on Anthropic's or OpenAI's own host
    When the service starts
    Then the start is refused with a line naming api_mode, and the agent's configuration is left as it was
    # -> check_api_mode_upstream_does_not_know_or_the_host_overrides_stops_the_start

  Scenario: an Anthropic main model and an Anthropic provider section keep each its own key
    Given Anthropic as the main model and again as a further provider, each with a key of its own
    When the service starts
    Then the main route uses the main key and the provider section its own
    # -> check_anthropic_main_model_keeps_its_key_from_a_provider_section

  Scenario: a ChatGPT subscription keeps working beside an OpenAI API key
    Given an OpenAI API key as the main model and a ChatGPT subscription signed in
    When the service starts
    Then the main model uses the API key and the subscription its own sign-in, each at its own address
    # -> check_chatgpt_subscription_works_beside_an_openai_api_key

  Scenario: the owner profile switches the unlock plugin on and the others take only that out again
    Given the operator's own plugin lists, one of them naming the unlock plugin as disabled
    When the owner profile is applied, and then another profile
    Then the plugin is enabled and no longer disabled, the operator's other names stay, and the other profile removes the name only if the bridge put it there
    # -> check_owner_profile_enables_the_unlock_plugin_and_the_others_take_it_out_again

  # ---- The main model from llm-gateway ----
  #
  # @decided 2026-11-01: the agent on the router can take its model from llm-gateway, the router's
  # own gateway to the model servers in the house (TAIPANBOX/openwrt-llm-gateway), so a router that
  # cannot run a model itself uses one on a computer at home, without the cloud.
  # @claude 2026-11-01: as an option, off unless the owner turns it on, and off changes nothing; the
  # service pairs its own client with the gateway, as it pairs its client with openwrt-mcp.

  Scenario: the model comes from the router's model gateway when the owner turns it on
    Given llm-gateway installed and switched on, with a model server in the house that serves the router's model
    When the owner turns the gateway option on and the service starts
    Then the service pairs a client of its own with the gateway, whose key is kept only in a root-only file
    And the agent's answer comes from the house's model server, through the gateway on the router's own loopback
    And the endpoint and the key file the owner set stay as they were
    # -> check_llm_gateway_pairs_a_client_and_the_model_comes_from_it

  Scenario: the client's key is issued again only when it is needed
    Given the service paired with the gateway once
    When it starts again, then after its key file is lost, then after the router's model changes
    Then the second start changes nothing, a new key replaces the lost one, and the client follows the new model
    And the gateway holds one client for the agent throughout, and one the owner widened by hand keeps its key
    # -> check_llm_gateway_reissues_the_key_only_when_it_is_needed

  Scenario: a gateway that cannot answer stops the start, and the option off changes nothing
    Given the gateway option on, with llm-gateway not installed, switched off, or serving no such model
    When the service starts
    Then it does not start, the log says which and how to put it right, and the gateway is not touched
    And with the option off the service starts on the endpoint the owner set, the gateway untouched
    # -> check_llm_gateway_missing_or_off_refuses_the_start

  Scenario: the agent's network limits go in with the start, and one option takes them out
    Given the service in a profile that runs as hermes, with nothing set
    When it starts
    Then the limits are in force before the gateway is, and the owner was asked nothing
    And hermes.security.agent_network=open takes them away and says so, the root profile runs outside them and says so, and any other value refuses the start
    And a start that cannot have them does not happen, and says which option would let it
    # -> check_limits_go_in_with_the_start_and_the_option_is_read

  Scenario: every respawn gets the limits before the gateway
    Given procd respawning the wrapper with the option as the init set it, or with it lost
    When the wrapper runs
    Then the gateway finds the table in force, and a respawn that cannot have it never reaches the gateway
    And with the option open, or in the root profile, nothing is put in
    # -> check_wrapper_applies_the_limits_before_every_exec

  Scenario: the agent is told what its connections reach
    Given the owner profile with the limits on
    When the bridge writes the agent's note
    Then it says what stays closed, what a refused connection looks like and that ping still answers, for a chat and for a scheduled job
    And with the limits off it says nothing of them, and a value the start never passes is refused
    # -> check_owner_note_says_the_network_is_limited

  # ---- Thread stacks ----
  # musl gives a thread 128 KiB of stack unless the program asks for more; glibc, which upstream
  # is tested on, gives 8 MiB. Upstream runs each model call and each tool in a thread.

  Scenario: a turn that needs a tool finishes, in a chat and in a scheduled job
    Given a provider on Anthropic's wire and the terminal tool selected
    When the owner asks "Run uptime and tell me the load average." in a one-shot chat, and as a scheduled job run now
    Then each runs the tool, hands its output back to the model and ends with the answer
    And neither process dies on the way
    # -> check_tool_turn_completes_in_a_chat_and_in_a_scheduled_job

  Scenario: input nested deep from outside fails one call, not the agent
    Given a thread the agent starts, whoever started the agent: root handing over to hermes, or root
    When it parses or prints data nested 200000 deep, as a page or a tool's output can be
    Then CPython refuses that one call with RecursionError and the agent carries on
    And upstream's entry point still runs as the script it is, with its path in the command line that pgrep looks for
    # -> check_agent_threads_have_room_for_deep_input

  # ---- Questions from netryx, the router's console ----
  # netryx, the console on the same router, shows a stretch of traffic and has a button that asks the
  # router's own agent what it was. The question comes over the router's loopback with a key only root
  # reads; the agent answers it in plain language and may only read the router while it does.

  Scenario: a question from the console reads the router and can do nothing else
    Given a turn the gateway bound to the console, even with a session id that looks like the owner's chat
    When the agent asks for openwrt-mcp's reads, a change of any kind, the terminal, a file, memory, a skill, a message, a job or a subagent
    Then the reads go through and every other call is refused, saying the console can only read the router
    And the owner's chat is not touched by any of it, and the console's turn is not told that changes are unlocked
    And with the questions on, a turn bound to no platform may read and not change; with them off it is the owner's shell as before
    And a check that fails refuses every tool while the questions are on
    # -> check_console_question_reads_and_never_changes_writes_or_sends

  Scenario: the console's turn is built as upstream builds an API turn, and its change meets the refusal there
    Given the gateway's own model and configuration, and an agent that asks for a change
    When the plugin runs a question's turn in a worker thread
    Then it is bound to the platform api_server, starts with no history and the console's own note, and the change is refused
    And the agent gets the console's tools alone, no memory provider, no session database and no background review that writes memories or skills
    # -> check_console_turn_is_upstreams_api_turn_and_its_change_is_refused

  Scenario: one route, with the key, within the hour's count and the day's budget
    Given the console's questions on, on a port of the router's loopback, with the key
    When the console asks, and when anything else asks for anything else
    Then only a POST to /v1/ask with the key and a question reaches the agent, and the answer comes back with its cost and what is left
    And nothing the caller sends chooses the model, the session or the history
    And past the hour's count or the day's budget the console is told so, with when to ask again, and a restart does not reset either
    And one question runs at a time, a turn too slow is cut off at the time limit and still counted, and a turn upstream cannot price is charged at rates above any model in use
    # -> check_console_route_answers_once_with_the_key_and_within_its_limits

  Scenario: a question is charged what its model costs
    Given a turn Hermes could not price, on Anthropic's own API with a model of known price, or anywhere else
    When its cost is counted against the day's budget
    Then on Anthropic's API it is the model's list price with every input token charged as a cache write, Haiku's long-prompt rate past 100K tokens
    And any other model or endpoint is charged at rates above any model in use, and a turn Hermes priced keeps its own price
    # -> check_console_turn_cost_follows_the_price_of_the_model_on_anthropics_api

  Scenario: no route without the owner profile's start and its key
    Given the questions off, or on with no key, or with a key too short
    When the gateway's plugin loads
    Then nothing listens, and the key, if any, is gone from the environment
    # -> check_console_questions_stay_off_unless_the_owner_profile_turns_them_on

  Scenario: the console's key is made once, for root alone, and never handed to procd
    Given hermes.api.enabled set in the owner profile, and nothing in the key file
    When the service starts, and starts again
    Then a random key of 64 hex digits is in a file of root's, 0600, the same after the second start, and in neither procd's data, the start's lines nor uci show
    And off by default, off in another profile with one line saying why, and a bad port, count or budget, a key file that is a link or a key too short refuse the start
    # -> check_console_key_is_made_once_root_only_and_never_in_procd

  Scenario: the key goes to the gateway alone
    Given the questions on and the key file's path in procd's environment
    When the wrapper starts the gateway
    Then the gateway is handed the key and its helpers are not, upstream's own API server variables never reach it, and another profile or a missing key leaves the questions off
    And the gateway's sitecustomize takes the key out of the environment before upstream runs, so nothing the gateway starts inherits it
    # -> check_wrapper_hands_the_console_key_to_the_gateway_alone

  Scenario: the console's turn is shown openwrt-mcp and nothing else
    Given a UCI selection with the terminal, files, memory, skills, the web, jobs, subagents, code and past sessions, and an operator's own MCP server
    When the bridge writes the configuration
    Then the console's platform gets the package's openwrt-mcp connection alone, or no MCP server without it, while the chat keeps what UCI selected
    # -> check_console_turn_is_shown_openwrt_mcp_alone

  Scenario: a .env cannot turn the console's questions on or move them
    Given a .env in the data directory naming upstream's API server variables or the package's own for the questions
    When the gateway's preflight runs
    Then the start is refused, naming no value
    # -> check_dotenv_cannot_turn_the_console_on_or_move_it

  Scenario: the agent's terminal in a chat never holds a key for an API server
    Given the gateway's environment
    When upstream builds the environment of a command the agent runs
    Then API_SERVER_KEY is not in it
    # -> check_agent_terminal_is_not_handed_the_console_key

  Scenario: a model endpoint that never answers does not hold a scheduled job for hours
    Given a model endpoint that takes the connection and never answers, and a request limit of five seconds
    When a turn runs
    Then it ends within three minutes instead of waiting for the network or climbing a recovery ladder, the endpoint is asked at most thirty times, and the job is reported as failed
    And the service hands the default limit of 120 seconds to upstream's own timeout settings
    And a request limit outside 5 to 600 seconds refuses the start and leaves the configuration as it was
    # -> check_a_turn_on_a_silent_endpoint_ends_and_says_so

  Scenario: a model that refuses a reasoning setting is never sent one
    Given gpt-4o-mini behind an endpoint that answers 400 to any request carrying a reasoning setting, and reasoning left at auto
    When a turn runs
    Then no request carries a reasoning setting, the first included, and the turn answers
    # -> check_a_model_that_refuses_reasoning_is_never_asked_for_it

  Scenario: the owner chooses whether the model reasons
    Given hermes.main.reasoning set to a level, then to off, then back to auto
    When the bridge writes the configuration each time
    Then a level is asked on every request, off marks the model as taking none, auto takes back what the others wrote, and any other value refuses the start
    # -> check_reasoning_follows_uci

  Scenario: a second provider's model that refuses reasoning is never asked for it
    Given a provider section whose model is gpt-4o-mini, and reasoning left at auto
    When the bridge writes the configuration
    Then that model is marked as taking no reasoning setting, and a level set later takes the mark back
    # -> check_a_provider_sections_model_that_refuses_reasoning_is_never_asked_for_it

  Scenario: the gateway's own API listens on the port the router's settings name
    Given hermes.main.gateway_api_port, or its default 8762
    When the bridge writes the configuration
    Then the gateway listens on that loopback port, which the agent's network limits open, and a value that is not a port from 1024 refuses the start and leaves the configuration as it was
    # -> check_the_gateway_api_listens_on_the_port_uci_names

  Scenario: a router upgraded from 0.21.5-r29 keeps what it wrote
    Given a data directory written by 0.21.5-r29, with the operator's own prompt
    When the 1.0 package starts, a turn runs, and upstream's own configuration migration runs
    Then the turn answers, and the prompt, the turn limit and the router's model entry are all still there
    # -> check_a_data_dir_from_0_21_5_r29_upgrades_and_keeps_what_the_router_wrote

  Scenario: a new router's configuration names Hermes's current schema
    Given a router with no Hermes configuration yet
    When the bridge writes it
    Then it carries upstream's current schema version, so upstream's later migrations run on it
    # -> check_a_new_configuration_carries_upstreams_schema_version

  Scenario: a configuration written without a version is brought up to date once
    Given a config.yaml that a package up to 1.1.1-r1 wrote, with the operator's own settings in it
    When the bridge runs at the next start
    Then upstream's steps for such a file have run, the version is there, the operator's settings are unchanged, and another start changes nothing
    # -> check_a_configuration_earlier_packages_never_stamped_is_migrated_once

  Scenario: a migration never repairs what the operator wrote wrong
    Given a config.yaml with no version and a section of the wrong type
    When the bridge runs
    Then the start is refused, the section is named, and the file is as the operator left it
    # -> check_a_migration_never_repairs_what_the_operator_wrote_wrong

  Scenario: a section of the wrong type is named, its value never printed
    Given a config.yaml with no version and a wrong value in a section the router's settings do not touch
    When the bridge runs
    Then the start goes on, one line names the section, and the value stays in the file and out of the output
    # -> check_a_section_of_the_wrong_type_the_bridge_does_not_write_is_named

  Scenario: the file an earlier package wrote keeps everything and gains the version
    Given the whole config.yaml the bridge writes, without its version
    When the bridge runs at the next start
    Then the file is the same but for the version and upstream's one setting for older files
    # -> check_the_file_an_earlier_package_wrote_keeps_everything_and_gains_the_version

  Scenario: a model given as a bare name is migrated
    Given a config.yaml with no version whose model is only a name
    When the bridge runs
    Then the version is there and the name is kept
    # -> check_a_model_given_as_a_bare_name_is_migrated

  Scenario: upstream's next migration steps leave what the router wrote
    Given a config.yaml at the schema this package ships
    When upstream's own migration runs inside the gateway
    Then the toolsets, servers, plugins and agent settings are those the router wrote
    # -> check_upstreams_next_steps_leave_what_the_router_wrote

  Scenario: a version the file already names is left to upstream
    Given a config.yaml that names its schema version
    When the bridge runs
    Then the version is the same
    # -> check_a_version_the_file_already_names_is_upstreams_to_change

  Scenario: a migration that fails does not stop the agent
    Given a config.yaml with no version, and an upstream migration that raises or stops at a step
    When the bridge runs
    Then the router's settings are applied, one line says so, and the file stays without a version so the next start tries again
    # -> check_a_migration_that_fails_does_not_stop_the_start
