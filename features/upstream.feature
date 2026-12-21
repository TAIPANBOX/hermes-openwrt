# Which Hermes the package carries, and where it comes from.
#
# Provenance. No sentence below is a quote.
#
#   @decided 2026-09-25  The package moves from Hermes 0.19.0 to 0.21.5, built from a
#                        pinned tag of the upstream GitHub repository, because PyPI
#                        stopped at 0.19.0.
#   @decided 2026-09-25  The router package leaves out two heavy upstream dependencies:
#                        NVIDIA's Relay runtime (nemo-relay), which upstream replaces
#                        with a no-op where it is absent, and the HEIC/AVIF image decoder
#                        (pillow-heif). The rest of upstream's dependency set ships as
#                        upstream locks it.
#
#   @decided 2026-10-28  The package takes the security updates of its libraries while it
#                        stays on Hermes 0.21.5: every later Hermes release supports Python
#                        3.14 only, and OpenWrt 25.12 ships 3.13.
#
#   @claude 2026-10-28   How: a library with advisories published after the pinned commit
#                        ships at the version upstream's own uv.lock moved to by v0.22.5,
#                        named in upstream.env (HERMES_LIBRARY_FIXES); Hermes's exact pin on
#                        it moves with it, and its Python code does not change.
#
#   @claude 2026-09-25   Upstream now refuses to build a wheel outside its Nix build
#                        (setup.py raises unless HERMES_NIX_BUILD=1) and ships skills,
#                        locales beside the wheel, found through
#                        HERMES_BUNDLED_* variables. The package reproduces that layout.
#
# Bound to scripts/gate-upstream.sh by scripts/gate-scenarios-bound.sh, both ways;
# scripts/teeth-upstream.sh proves the gate can fail.

Feature: The package carries a pinned upstream Hermes, without two heavy parts

  Scenario: the source is the pinned upstream commit, byte for byte
    Given the upstream version, commit and archive checksum the repository pins
    When the package is built
    Then it was built from that commit's archive and no other
    And the package records which commit it carries
    # -> check_upstream_pinned

  Scenario: the router runs the version the repository pins
    Given the package installed on OpenWrt
    When the agent reports its version
    Then it is the pinned upstream version
    # -> check_version_is_upstream

  Scenario: every library is the version upstream locked, or its security update
    Given the libraries the package ships
    And the security updates the repository names, each newer than upstream's lock
    When each is compared with upstream's lock file at that commit
    Then a library with a security update has exactly the updated version
    And every other one has the locked version
    And Hermes's own exact pins name the versions that ship
    # -> check_versions_follow_lock

  Scenario: the two left-out parts are really left out
    Given the libraries the package ships
    When they are searched for NVIDIA's Relay runtime and the HEIC decoder
    Then neither is there, nor anything that only they needed
    # -> check_excluded_absent

  Scenario: without the Relay runtime the agent still works
    Given the package installed on OpenWrt, without the Relay runtime
    When the agent sets up its Relay host
    Then it falls back to upstream's no-op host instead of failing
    # -> check_relay_falls_back

  Scenario: skills and translations are found
    Given the package installed on OpenWrt
    When the agent looks for its bundled skills and translations
    Then each is found where the package put it, and is not empty
    And only the English and Ukrainian translations ship, and no optional skills
    And a translated message reads as text, not as its key
    # -> check_assets_resolve

  Scenario: the platform plugins ship, Telegram among them
    Given the package installed on OpenWrt
    When the agent discovers its bundled plugins
    Then the Telegram platform is among them
    # -> check_platform_plugins_ship

  Scenario: start-up reads nothing the agent can write
    Given the package installed on OpenWrt, and an agent that may write anywhere in its data directory
    When the launcher starts Hermes, for the gateway or from a shell
    Then it names an install-state folder outside the data directory that is the running user's own, mode 0700, and a link planted in its place is replaced by such a folder (for root) or refuses the start (for anyone else)
    And upstream's start reads no environment from the data directory, and Python's per-user site there is never read, so the agent cannot put its own code ahead of the router's, the owner's PIN check included
    # -> check_install_state_named

  Scenario: upstream's code runs on the router's Python, and every module the package uses is there
    Given the package installed on OpenWrt, whose Python is 3.13 while upstream allows up to 3.14
    When every module of upstream's code is compiled, and every module the package's helpers, plugin and gates import is imported
    Then none fails, so no turn meets a module the router cannot load and no helper names a module upstream moved
    # -> check_code_compiles_and_imports
