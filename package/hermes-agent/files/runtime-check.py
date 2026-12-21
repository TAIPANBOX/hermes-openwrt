#!/usr/bin/env python3
"""@codex 2026-09-19: refuse conflicting upstream overrides of UCI runtime settings."""
import hmac
import io
import os
import sys
from pathlib import Path


class RuntimeConflict(Exception):
    """A diagnostic containing names only, never credential values."""


def main() -> int:
    protected = ("HERMES_HOME", "OPENAI_BASE_URL", "HERMES_MODEL", "OPENAI_API_KEY",
                 # The wrapper sets it to the UCI endpoint, for bare `custom` (see hermes-gateway).
                 "CUSTOM_BASE_URL",
                 "TELEGRAM_BOT_TOKEN", "OPENWRT_MCP_TOKEN",
                 "TELEGRAM_ALLOWED_USERS", "TELEGRAM_ALLOW_ALL_USERS", "TELEGRAM_HOME_CHANNEL",
                 "HERMES_DISABLE_LAZY_INSTALLS",
                 # Names the folder start-up reads nothing from (see hermes-env).
                 "HERMES_INSTALL_STATE_DIR",
                 # Upstream's API server starts on API_SERVER_KEY alone; the console's questions are
                 # the init's to turn on (hermes.api), and the wrapper sets these only after this
                 # check, so a .env naming any of them refuses the start.
                 "API_SERVER_KEY", "API_SERVER_HOST", "API_SERVER_PORT", "API_SERVER_ENABLED",
                 "API_SERVER_CORS_ORIGINS", "API_SERVER_MODEL_NAME",
                 "HERMES_OPENWRT_API", "HERMES_OPENWRT_API_PORT", "HERMES_OPENWRT_API_HOURLY",
                 "HERMES_OPENWRT_API_BUDGET",
                 # hermes.main.api_mode: a .env naming it would choose the protocol, not UCI.
                 "HERMES_OPENWRT_API_MODE")
    # The further providers' keys, as the exec wrapper exported them from their UCI key
    # files: an upstream .env must not replace them either.
    protected += tuple(sorted(name for name in os.environ
                              if name.startswith("HERMES_PROVIDER_") and name.endswith("_KEY")))
    expected = {name: os.environ.get(name) for name in protected}
    try:
        from hermes_cli.config import _sanitize_env_lines
        from hermes_cli.env_loader import load_hermes_dotenv
        dotenv = Path(expected["HERMES_HOME"] or "/srv/hermes") / ".env"
        if dotenv.exists():
            raw = dotenv.read_bytes()
            if b"\x00" in raw:
                raise RuntimeConflict(".env requires normalization; reconcile it before startup")
            lines = io.StringIO(raw.decode("utf-8-sig"), newline=None).readlines()
            if _sanitize_env_lines(lines) != lines:
                raise RuntimeConflict(".env requires normalization; reconcile it before startup")
        load_hermes_dotenv()
        for name, value in expected.items():
            if os.environ.get(name) != value:
                raise RuntimeConflict(f"upstream environment overrides UCI-managed {name}")
        from hermes_cli.config import get_custom_provider_extra_headers, load_config
        from hermes_cli.runtime_provider import resolve_runtime_provider
        config = load_config()
        model = config.get("model", {})
        # A primary pool can rotate to another credential after startup. UCI owns
        # this primary key, so matching pools require operator reconciliation.
        from agent.credential_pool import get_custom_provider_pool_key
        from hermes_cli.auth import read_credential_pool
        pool_key = get_custom_provider_pool_key(expected["OPENAI_BASE_URL"], provider_name="custom")
        if pool_key and read_credential_pool(pool_key):
            raise RuntimeConflict("primary credential pool conflicts with the UCI key file")
        endpoint = expected["OPENAI_BASE_URL"] or ""
        key = expected["OPENAI_API_KEY"] or ""
        # The transport the bridge chose for that endpoint (set-toolsets.py _main_api_mode):
        # the Responses API on OpenAI's own hosts, the native Messages protocol on Anthropic's,
        # by upstream's own host tests, chat completions everywhere else. Any other transport
        # is one UCI never chose.
        # hermes.main.api_mode, when the owner named one, is that transport, in upstream's own
        # spelling and only one the host does not override (set-toolsets.py uci_api_mode).
        from hermes_cli.providers import host_mandated_api_mode, is_official_openai_host
        from hermes_cli.runtime_provider import _parse_api_mode
        named_mode = os.environ.get("HERMES_OPENWRT_API_MODE", "")
        if named_mode:
            mandated = ("codex_responses" if is_official_openai_host(endpoint)
                        else host_mandated_api_mode(endpoint))
            if _parse_api_mode(named_mode) != named_mode or (mandated and mandated != named_mode):
                raise RuntimeConflict("hermes.main.api_mode is not a mode upstream takes for this endpoint")
            mode = named_mode
        elif is_official_openai_host(endpoint):
            mode = "codex_responses"
        elif host_mandated_api_mode(endpoint) == "anthropic_messages":
            mode = "anthropic_messages"
        else:
            mode = "chat_completions"
        # The main model is the named `uci` entry, and upstream's auxiliary clients (the
        # session title, for one) still resolve bare `custom` with the same key, so both
        # routes must land on the UCI endpoint: an override that moves only `custom`
        # would send the main key somewhere UCI never named.
        for runtime in (resolve_runtime_provider(), resolve_runtime_provider(requested="custom")):
            if runtime.get("credential_pool") is not None:
                raise RuntimeConflict("primary credential pool conflicts with the UCI key file")
            if (not endpoint or not key or not isinstance(model, dict)
                    or model.get("default") != expected["HERMES_MODEL"]
                    or runtime.get("base_url", "").rstrip("/") != endpoint.rstrip("/")
                    or runtime.get("api_mode") != mode
                    or not hmac.compare_digest(str(runtime.get("api_key") or ""), key)):
                raise RuntimeConflict("upstream provider, endpoint, model or credential conflicts with UCI")
        headers = dict(model.get("default_headers") or {})
        headers.update(get_custom_provider_extra_headers(endpoint, config=config))
        for name, value in headers.items():
            if name.lower() == "authorization" and str(value) != "Bearer " + key:
                raise RuntimeConflict("upstream Authorization header conflicts with the UCI credential")
    except Exception as exc:  # noqa: BLE001 - never print upstream exceptions containing secrets
        message = str(exc) if isinstance(exc, RuntimeConflict) else type(exc).__name__
        if not isinstance(exc, RuntimeConflict):
            # Where it was raised and, for a missing or unreadable file, which one: a path and a
            # code location, never a value, so an operator can act on it without a secret leaking.
            tb = exc.__traceback__
            while tb is not None and tb.tb_next is not None:
                tb = tb.tb_next
            if tb is not None:
                message += f" at {tb.tb_frame.f_code.co_filename.rsplit('site-packages/', 1)[-1]}:{tb.tb_lineno}"
            # Only a file error's path (an HTTP error's "filename" is its URL, which may carry a
            # key), as repr so a newline in a name cannot forge a log line, and cut short.
            if isinstance(exc, (FileNotFoundError, PermissionError, IsADirectoryError, NotADirectoryError)) \
                    and isinstance(exc.filename, str) and exc.filename:
                message += ", " + repr(exc.filename)[:160]
        sys.stderr.write(f"hermes-runtime: startup refused ({message}); operator configuration preserved\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
