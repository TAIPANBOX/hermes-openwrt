#!/usr/bin/env python3
"""Runtime regressions against the Python payload actually shipped on OpenWrt.

@codex 2026-09-19: runs in the package test container, with no model/API calls.
"""
import hashlib
import importlib.util
import json
import signal
import socket
import os
import pwd
import random
import re
import shlex
import shutil
import subprocess
import tempfile
import textwrap
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

import yaml
from hermes_cli.tools_config import _get_platform_tools

ROOT = Path(__file__).resolve().parents[1]
FILES = Path(os.environ.get("PRODUCT_FILES", str(ROOT / "package/hermes-agent/files")))


DROP = ["python3", "-I", "-B", "/usr/libexec/hermes-drop"]


def gateway_json(stdout):
    """What a stand-in gateway the wrapper started printed, as JSON. Since r15 the wrapper starts it
    inside ujail, which prints lines of its own, "jail: ...", to the same output (procd logs them on a
    router); they are dropped here and nothing else is."""
    return json.loads("\n".join(line for line in stdout.splitlines() if not line.startswith("jail: ")))


def stop_runtimes_of(home):
    """Ends every process whose HERMES_HOME is `home` (the runtime 1.0 starts) and waits for it."""
    pids = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit() or int(proc.name) == os.getpid():
            continue
        try:
            env = (proc / "environ").read_bytes().split(b"\0")
        except OSError:
            continue
        if ("HERMES_HOME=%s" % home).encode() in env:
            pids.append(int(proc.name))
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    deadline = time.monotonic() + 10
    while pids and time.monotonic() < deadline:
        pids = [pid for pid in pids if Path("/proc/%d" % pid).exists()
                and "Z" not in (Path("/proc/%d/stat" % pid).read_text(errors="replace").split(") ")[-1][:1])]
        time.sleep(0.1)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        # From 1.0 every chat and one-shot runs in a gateway runtime: with none running for the data
        # directory, `hermes -z` starts one that outlives it by ten idle minutes. Registered after the
        # directory's own cleanup, so it runs first.
        self.addCleanup(stop_runtimes_of, self.home)
        # The data directory belongs to the user the agent runs as (owner is the default
        # profile), as the init leaves it: the wrapper runs its helpers and the gateway
        # as that user, so a directory root made would be one it cannot write in.
        shutil.chown(self.home, "hermes", "hermes")
        # The agent's network limits are for the tests that name them (and scripts/gate-network.sh):
        # the stand-ins here run on a loopback port no UCI names, and a table an earlier start left
        # would refuse the agent's user there.
        self.env = dict(os.environ, HERMES_HOME=str(self.home), HERMES_OPENWRT_NETWORK="open",
                        HERMES_DISABLE_LAZY_INSTALLS="1", PYTHONDONTWRITEBYTECODE="1")
        subprocess.run(["nft", "delete", "table", "inet", "hermes_agent"], capture_output=True, check=False)

    def configure(self, tools="memory", mcp=None, endpoint=None, model="runtime-model", profile=None):
        if profile is not None and endpoint is None:
            # profile is only ever the argument after model (argv[6]); force the
            # full mcp/endpoint/model form so it lands there unambiguously, the
            # same shape both the init and the wrapper always call it with.
            endpoint = "http://127.0.0.1:9/v1"
        args = ["python3", str(FILES / "set-toolsets.py"), str(self.home), tools]
        if mcp is not None or endpoint is not None:
            args.append(mcp or "")
        if endpoint is not None:
            args += [endpoint, model]
        if profile is not None:
            args.append(profile)
        return subprocess.run(args, env=self.env, text=True, check=False, capture_output=True)

    def config(self):
        return yaml.safe_load((self.home / "config.yaml").read_text())

    def upstream_logs(self):
        # The tail of what upstream logged in the data directory, for a failure's message.
        out = []
        for log in sorted((self.home / "logs").glob("*.log")) if (self.home / "logs").is_dir() else []:
            out.append(f"\n--- {log.name}\n" + "\n".join(log.read_text(errors="replace").splitlines()[-25:]))
        return "".join(out)

    def test_gateway_selection(self):
        self.assertEqual(self.configure().returncode, 0)
        for platform in ("telegram", "cron", "cli"):
            actual = _get_platform_tools(self.config(), platform)
            self.assertIn("memory", actual)
            self.assertFalse({"terminal", "file", "code_execution"} & actual, (platform, actual))
            self.assertFalse([t for t in actual if t.startswith("browser")], (platform, actual))

    def test_empty_selection(self):
        self.assertEqual(self.configure("").returncode, 0)
        for platform in ("telegram", "cron", "cli"):
            self.assertFalse({"terminal", "file", "memory"} &
                             _get_platform_tools(self.config(), platform))

    def test_bad_yaml_is_fatal_and_preserved(self):
        for content in ("[broken", "- a-list", "platform_toolsets: 7\n"):
            with self.subTest(content=content):
                (self.home / "config.yaml").write_text(content)
                self.assertNotEqual(self.configure().returncode, 0)
                self.assertEqual((self.home / "config.yaml").read_text(), content)

    def test_unknown_toolset_is_fatal(self):
        self.assertNotEqual(self.configure("memory,not-a-real-toolset").returncode, 0)

    def test_mcp_configuration(self):
        self.assertEqual(self.configure(mcp="http://127.0.0.1:8730/mcp").returncode, 0)
        servers = self.config()["mcp_servers"]
        ours = servers["openwrt"]
        self.assertEqual(ours["url"], "http://127.0.0.1:8730/mcp")
        self.assertEqual(ours["headers"]["Authorization"], "Bearer ${OPENWRT_MCP_TOKEN}")
        self.assertEqual(self.configure(mcp="").returncode, 0)
        self.assertNotIn("openwrt", self.config().get("mcp_servers", {}))

    def test_mcp_collision_preserved(self):
        original = {"mcp_servers": {"openwrt": {"command": "operator-owned"}}}
        (self.home / "config.yaml").write_text(yaml.safe_dump(original))
        self.assertNotEqual(self.configure(mcp="http://127.0.0.1:8730/mcp").returncode, 0)
        self.assertEqual(self.config(), original)

    def test_mcp_identical_manual_entry_is_adopted(self):
        url = "http://127.0.0.1:8730/mcp"
        # The entry as the package writes it since r16 with no package policy granted: the unlock
        # tools, exec, wg_new_client, the approver's tools and apk_add hidden from the model; the
        # earlier shapes are adopted too (see test_mcp_entry_hides_the_unlock_tools_and_adopts_the_earlier_shape).
        manual = {"mcp_servers": {"openwrt": {"url": url,
                  "headers": {"Authorization": "Bearer ${OPENWRT_MCP_TOKEN}"},
                  "tools": {"exclude": ["mfa_unlock", "mfa_lock", "exec", "wg_new_client", "action_list",
                                        "action_approve", "action_reject", "apk_add"]}}}}
        (self.home / "config.yaml").write_text(yaml.safe_dump(manual))
        result = self.configure(mcp=url)
        self.assertEqual(result.returncode, 0, result.stderr)
        config = self.config()
        self.assertEqual(config["mcp_servers"]["openwrt"], manual["mcp_servers"]["openwrt"])
        self.assertTrue(config.get("_openwrt_mcp_managed"))
        self.assertEqual(self.configure(mcp="").returncode, 0)
        self.assertNotIn("openwrt", self.config().get("mcp_servers", {}))

    def test_config_preserves_other_settings(self):
        original = {"model": "operator-model", "platform_toolsets": {"discord": ["web"]},
                    "mcp_servers": {"other": {"command": "operator-command"}}}
        (self.home / "config.yaml").write_text(yaml.safe_dump(original))
        self.assertEqual(self.configure("memory,memory", "https://localhost/mcp").returncode, 0)
        config = self.config()
        self.assertEqual(config["model"], original["model"])
        self.assertEqual(config["platform_toolsets"]["discord"], ["web"])
        self.assertEqual(config["platform_toolsets"]["telegram"], ["memory"])
        self.assertEqual(config["mcp_servers"]["other"], original["mcp_servers"]["other"])
        inode = (self.home / "config.yaml").stat().st_ino
        self.assertEqual(self.configure("memory,memory", "https://localhost/mcp").returncode, 0)
        self.assertEqual(inode, (self.home / "config.yaml").stat().st_ino)
        self.assertEqual((self.home / "config.yaml").stat().st_mode & 0o777, 0o600)

    def test_config_untouched_when_already_current(self):
        self.assertEqual(self.configure().returncode, 0)
        path = self.home / "config.yaml"
        with path.open("a", encoding="utf-8") as stream:
            stream.write('# operator note\noperator_note: "Привіт"\n')
        before = path.read_bytes()
        self.assertEqual(self.configure().returncode, 0)
        self.assertEqual(path.read_bytes(), before)

    def test_config_rewrite_keeps_unicode_readable(self):
        (self.home / "config.yaml").write_text('operator_note: "Привіт"\n', encoding="utf-8")
        self.assertEqual(self.configure("memory,web").returncode, 0)
        text = (self.home / "config.yaml").read_text(encoding="utf-8")
        self.assertIn("Привіт", text)
        self.assertNotIn("\\u", text)
        self.assertEqual(yaml.safe_load(text)["operator_note"], "Привіт")

    def test_existing_plugin_and_mcp_selection_survives(self):
        config = {
            "platform_toolsets": {p: ["terminal", "operator_plugin", "no_mcp"] for p in ("telegram", "cron")},
            "known_plugin_toolsets": {p: ["operator_plugin", "disabled_plugin"] for p in ("telegram", "cron")},
        }
        (self.home / "config.yaml").write_text(yaml.safe_dump(config))
        self.assertEqual(self.configure().returncode, 0)
        for platform in ("telegram", "cron"):
            selected = self.config()["platform_toolsets"][platform]
            self.assertIn("operator_plugin", selected)
            self.assertIn("no_mcp", selected)
            self.assertNotIn("terminal", selected)
            with patch("hermes_cli.tools_config._get_plugin_toolset_keys",
                       return_value={"operator_plugin", "disabled_plugin"}):
                actual = _get_platform_tools(self.config(), platform)
            self.assertIn("operator_plugin", actual)
            self.assertNotIn("disabled_plugin", actual)

    def test_mcp_url_rejection_preserves_config(self):
        rng = random.Random(20260919)
        urls = ["file:///etc/passwd", "https://user:secret@localhost/mcp",
                "http://localhost:65536/mcp", "http://localhost:bad/mcp", "http://[bad"]
        urls += ["http://localhost/" + chr(rng.randrange(1, 33)) for _ in range(64)]
        for url in urls:
            (self.home / "config.yaml").write_text("model: unchanged\n")
            with self.subTest(url=repr(url)):
                self.assertNotEqual(self.configure(mcp=url).returncode, 0)
                self.assertEqual((self.home / "config.yaml").read_text(), "model: unchanged\n")

    def test_mcp_upstream_loader_receives_token(self):
        self.assertEqual(self.configure(mcp="http://127.0.0.1:8730/mcp").returncode, 0)
        command = "from tools.mcp.transport import _load_mcp_config; " + \
                  "c=_load_mcp_config(); assert c['openwrt']['headers']['Authorization']=='Bearer runtime-token'"
        result = subprocess.run(["python3", "-c", command], check=False, capture_output=True, text=True,
                                env=dict(self.env, OPENWRT_MCP_TOKEN="runtime-token"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("runtime-token", (self.home / "config.yaml").read_text())

    def test_wrapper_rotation_and_disabled_credentials(self):
        # Replace only the final CLI in this disposable container; execute the real wrapper.
        cli = Path("/usr/bin/hermes")
        original = cli.read_bytes()
        self.addCleanup(cli.write_bytes, original)
        cli.write_text("#!/bin/sh\nexec python3 -c 'import json,os; print(json.dumps(dict(os.environ)))'\n")
        files = {"provider": self.home / "provider", "telegram": self.home / "telegram", "mcp": self.home / "mcp"}
        self.assertEqual(self.configure(endpoint="http://127.0.0.1:9/v1").returncode, 0)
        env = dict(self.env, OPENAI_BASE_URL="http://127.0.0.1:9/v1", HERMES_MODEL="runtime-model",
                   HERMES_MEM_MAX_MB="0", HERMES_TELEGRAM_TOKEN_FILE=str(files["telegram"]),
                   HERMES_MCP_TOKEN_FILE=str(files["mcp"]), HERMES_OPENWRT_TOOLSETS="memory",
                   HERMES_OPENWRT_MCP_URL="http://127.0.0.1:8730/mcp")
        for rotation in range(2):
            values = {"provider": f"provider-{rotation}", "telegram": f"123456:{'A' * 30}{rotation}",
                      "mcp": f"mcp-{rotation}"}
            for name, path in files.items():
                path.write_text(values[name])
            result = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(files["provider"])],
                                    env=env, check=False, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            child = gateway_json(result.stdout)
            for name, key in (("provider", "OPENAI_API_KEY"), ("telegram", "TELEGRAM_BOT_TOKEN"),
                              ("mcp", "OPENWRT_MCP_TOKEN")):
                self.assertEqual(child[key], values[name])
        env.pop("HERMES_TELEGRAM_TOKEN_FILE")
        env.pop("HERMES_MCP_TOKEN_FILE")
        env.update(TELEGRAM_BOT_TOKEN="stale", OPENWRT_MCP_TOKEN="stale")
        result = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(files["provider"])],
                                env=env, check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        child = gateway_json(result.stdout)
        self.assertNotIn("TELEGRAM_BOT_TOKEN", child)
        self.assertNotIn("OPENWRT_MCP_TOKEN", child)

    def test_wrapper_reapplies_uci_after_model_switch(self):
        # Upstream's own /model switch drops base_url/api_mode/api_key for a named
        # provider and persists only default/provider. UCI must win back at the very
        # next exec, not merely at the init's first start.
        endpoint = "http://127.0.0.1:9/v1"
        self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
        switched = {"model": {"default": "chat-choice", "provider": "openrouter"}}
        (self.home / "config.yaml").write_text(yaml.safe_dump(switched))
        cli = Path("/usr/bin/hermes")
        original = cli.read_bytes()
        self.addCleanup(cli.write_bytes, original)
        cli.write_text("#!/bin/sh\nexec python3 -c 'import json,os; print(json.dumps(dict(os.environ)))'\n")
        key = self.home / "key"
        key.write_text("provider-runtime-canary")
        env = dict(self.env, HERMES_OPENWRT_TOOLSETS="memory", HERMES_OPENWRT_MCP_URL="",
                   HERMES_MEM_MAX_MB="0", OPENAI_BASE_URL=endpoint, HERMES_MODEL="runtime-model")
        result = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key)],
                                env=env, check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        model = self.config()["model"]
        self.assertEqual(model["default"], "runtime-model")
        self.assertEqual(model["provider"], "uci")
        self.assertEqual(model["base_url"], endpoint)
        self.assertEqual(self.config()["providers"]["uci"]["key_env"], "OPENAI_API_KEY")

    def test_wrapper_drops_mcp_when_token_missing(self):
        cli = Path("/usr/bin/hermes")
        original = cli.read_bytes()
        self.addCleanup(cli.write_bytes, original)
        cli.write_text("#!/bin/sh\nexec python3 -c 'import json,os; print(json.dumps(dict(os.environ)))'\n")
        endpoint = "http://127.0.0.1:9/v1"
        self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
        key = self.home / "key"
        key.write_text("provider-runtime-canary")
        mcp_token_file = self.home / "mcp-missing"
        env = dict(self.env, HERMES_OPENWRT_TOOLSETS="memory",
                   HERMES_OPENWRT_MCP_URL="http://127.0.0.1:8730/mcp",
                   HERMES_MCP_TOKEN_FILE=str(mcp_token_file),
                   HERMES_MEM_MAX_MB="0", OPENAI_BASE_URL=endpoint, HERMES_MODEL="runtime-model")
        result = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key)],
                                env=env, check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        child = gateway_json(result.stdout)
        self.assertNotIn("OPENWRT_MCP_TOKEN", child)
        self.assertNotIn("openwrt", self.config().get("mcp_servers", {}))
        self.assertIn(str(mcp_token_file), result.stderr)

    def test_wrapper_names_the_missing_credential(self):
        endpoint = "http://127.0.0.1:9/v1"
        self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
        env = dict(self.env, HERMES_OPENWRT_TOOLSETS="memory", HERMES_OPENWRT_MCP_URL="",
                   HERMES_MEM_MAX_MB="0", OPENAI_BASE_URL=endpoint, HERMES_MODEL="runtime-model")
        missing_key = self.home / "missing-key"
        result = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(missing_key)],
                                env=env, check=False, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("provider key", result.stderr)
        self.assertIn(str(missing_key), result.stderr)

        key = self.home / "key"
        key.write_text("provider-runtime-canary")
        missing_tg = self.home / "missing-telegram"
        env2 = dict(env, HERMES_TELEGRAM_TOKEN_FILE=str(missing_tg))
        result2 = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key)],
                                 env=env2, check=False, capture_output=True, text=True)
        self.assertNotEqual(result2.returncode, 0)
        self.assertIn("Telegram token", result2.stderr)

    def test_memory_validation_and_identity(self):
        spec = importlib.util.spec_from_file_location("memory_limit", FILES / "memory-limit.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        rng = random.Random(20260919)
        for value in [0, 1, 512, 1048576] + [rng.randrange(1048577) for _ in range(128)]:
            self.assertEqual(module.limit_bytes(str(value)), value * 1048576)
        for bad in ("", "-1", "+2", "1.5", "1e3", "1048577", "9" * 1000, " 1", "1\n"):
            with self.assertRaises(ValueError):
                module.limit_bytes(bad)
        module.apply("0")
        membership = self.home / "membership"
        module.MEMBERSHIP = membership
        module.CGROUP_ROOT = self.home / "cgroups"
        for identity in ("/", "/services/other/instance1", "/services/hermes-agent/instance2"):
            membership.write_text("0::" + identity)
            with self.assertRaises(RuntimeError):
                module.apply("64")
        membership.write_text("0::/services/hermes-agent/instance1")
        for parent in ("", "services", "services/hermes-agent"):
            path = module.CGROUP_ROOT / parent
            path.mkdir(parents=True, exist_ok=True)
            (path / "cgroup.controllers").write_text("memory")
            (path / "cgroup.subtree_control").write_text("memory")
        leaf = module.CGROUP_ROOT / module.INSTANCE.lstrip("/")
        leaf.mkdir()
        module.apply("64")
        self.assertEqual((leaf / "memory.max").read_text(), "67108864")
        self.assertEqual((leaf / "memory.swap.max").read_text(), "0")
        self.assertEqual((leaf / "memory.oom.group").read_text(), "1")
        (module.CGROUP_ROOT / "cgroup.controllers").write_text("cpu")
        with self.assertRaises(RuntimeError):
            module.apply("64")

    def test_memory_kernel_and_fail_closed(self):
        cli = Path("/usr/bin/hermes")
        original = cli.read_bytes()
        self.addCleanup(cli.write_bytes, original)
        cli.write_text("#!/bin/sh\nexec python3 -c 'x=bytearray(128*1024*1024); print(len(x))'\n")
        key = self.home / "key"
        key.write_text("synthetic")
        self.assertEqual(self.configure(endpoint="http://127.0.0.1:9/v1").returncode, 0)
        env = dict(self.env, HERMES_MEM_MAX_MB="64", OPENAI_BASE_URL="http://127.0.0.1:9/v1",
                   HERMES_MODEL="runtime-model", HERMES_OPENWRT_TOOLSETS="memory",
                   HERMES_OPENWRT_MCP_URL="")
        wrapper = ["sh", str(FILES / "hermes-gateway"), str(key)]
        wrong = subprocess.run(wrapper, env=env, check=False, capture_output=True, text=True)
        self.assertNotEqual(wrong.returncode, 0, "wrapper ran without its cgroup")
        self.assertIn("refusing unbounded start", wrong.stderr)
        group = Path("/sys/fs/cgroup/services/hermes-agent/instance1")
        group.mkdir(parents=True, exist_ok=True)
        # An earlier test, or an earlier run of this one in the same long-lived
        # container, can leave this real cgroup with its own ceiling already in place
        # and its own oom_kill count already above zero. Neither may be allowed to make
        # this run pass without this run itself proving anything: the ceiling is reset
        # before the wrapper is asked to apply its own, and only the DELTA in oom_kill
        # is asserted, never the absolute count.
        for name in ("memory.max", "memory.swap.max"):
            target = group / name
            if target.exists():
                target.write_text("max")
        events_path = group / "memory.events"
        if events_path.exists():
            before = dict(line.split() for line in events_path.read_text().splitlines())
            oom_before = int(before.get("oom_kill", 0))
        else:
            oom_before = 0
        command = 'echo $$ > ' + str(group / "cgroup.procs") + '; exec ' + shlex.join(wrapper)
        child = subprocess.run(["sh", "-c", command], env=env, check=False, capture_output=True, text=True, timeout=30)
        # Killed by SIGKILL: the wrapper's own process, or, since r15, inside the sandbox, whose first
        # process reports a gateway killed by a signal as 128 plus the signal, which ujail passes on.
        self.assertIn(child.returncode, (-9, 128 + 9), child.stdout + child.stderr)
        self.assertEqual((group / "memory.max").read_text().strip(), "67108864")
        self.assertEqual((group / "memory.swap.max").read_text().strip(), "0")
        events = dict(line.split() for line in (group / "memory.events").read_text().splitlines())
        oom_after = int(events["oom_kill"])
        self.assertGreater(oom_after - oom_before, 0)
        print("kernel proof: memory.max=67108864, swap.max=0, child SIGKILL, oom_kill delta=" +
              str(oom_after - oom_before))

    def test_memory_zero_lifts_previous_ceiling(self):
        spec = importlib.util.spec_from_file_location("memory_limit_zero", FILES / "memory-limit.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        membership = self.home / "membership"
        module.MEMBERSHIP = membership
        module.CGROUP_ROOT = self.home / "cgroups"
        for parent in ("", "services", "services/hermes-agent"):
            path = module.CGROUP_ROOT / parent
            path.mkdir(parents=True, exist_ok=True)
            (path / "cgroup.controllers").write_text("memory")
            (path / "cgroup.subtree_control").write_text("memory")
        leaf = module.CGROUP_ROOT / module.INSTANCE.lstrip("/")
        leaf.mkdir()
        membership.write_text("0::" + module.INSTANCE)
        module.apply("64")
        self.assertEqual((leaf / "memory.max").read_text(), "67108864")
        module.apply("0")
        self.assertEqual((leaf / "memory.max").read_text(), "max")
        self.assertEqual((leaf / "memory.swap.max").read_text(), "max")
        self.assertEqual((leaf / "memory.oom.group").read_text(), "0")

        # Outside its own cgroup, zero must leave a limited group alone: a wrapper run
        # by hand with mem_max_mb=0 must not lift the ceiling of the service that is
        # running in that group.
        module.apply("64")
        membership.write_text("0::/services/other/instance1")
        module.apply("0")
        self.assertEqual((leaf / "memory.max").read_text(), "67108864")
        self.assertEqual((leaf / "memory.swap.max").read_text(), "0")
        self.assertEqual((leaf / "memory.oom.group").read_text(), "1")

    def test_memory_kernel_zero_lifts_ceiling(self):
        cli = Path("/usr/bin/hermes")
        original = cli.read_bytes()
        self.addCleanup(cli.write_bytes, original)
        cli.write_text("#!/bin/sh\necho started\n")
        key = self.home / "key"
        key.write_text("synthetic")
        self.assertEqual(self.configure(endpoint="http://127.0.0.1:9/v1").returncode, 0)
        group = Path("/sys/fs/cgroup/services/hermes-agent/instance1")
        group.mkdir(parents=True, exist_ok=True)
        wrapper = ["sh", str(FILES / "hermes-gateway"), str(key)]
        base_env = dict(self.env, OPENAI_BASE_URL="http://127.0.0.1:9/v1", HERMES_MODEL="runtime-model",
                        HERMES_OPENWRT_TOOLSETS="memory", HERMES_OPENWRT_MCP_URL="")

        def run_in_group(mem):
            env = dict(base_env, HERMES_MEM_MAX_MB=mem)
            command = 'echo $$ > ' + str(group / "cgroup.procs") + '; exec ' + shlex.join(wrapper)
            return subprocess.run(["sh", "-c", command], env=env, check=False,
                                  capture_output=True, text=True, timeout=30)

        # 256, not 64: this run must leave enough headroom for the wrapper's own Python
        # helpers (memory-limit.py, set-toolsets.py, runtime-check.py) to run to
        # completion; it is proving the LIFT, not another OOM kill.
        result = run_in_group("256")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((group / "memory.max").read_text().strip(), "268435456")

        result = run_in_group("0")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((group / "memory.max").read_text().strip(), "max")
        self.assertEqual((group / "memory.swap.max").read_text().strip(), "max")

    def test_runtime_override_conflicts_are_refused(self):
        endpoint = "http://127.0.0.1:9/v1"
        self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
        baseline = self.config()
        env = dict(self.env, OPENAI_BASE_URL=endpoint, HERMES_MODEL="runtime-model",
                   OPENAI_API_KEY="provider-runtime-canary", OPENROUTER_API_KEY="provider-runtime-canary")
        def preflight(extra=None):
            return subprocess.run(["python3", str(FILES / "runtime-check.py")],
                                  env=dict(env, **(extra or {})), check=False, capture_output=True, text=True)
        clean = preflight()
        self.assertEqual(clean.returncode, 0, clean.stderr)
        for name in ("OPENAI_API_KEY", "TELEGRAM_BOT_TOKEN", "OPENWRT_MCP_TOKEN", "HERMES_MODEL"):
            with self.subTest(env=name):
                dotenv = self.home / ".env"
                dotenv.write_text(name + "=conflict-canary\n")
                result = preflight()
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("conflict-canary", result.stdout + result.stderr)
                self.assertEqual(dotenv.read_text(), name + "=conflict-canary\n")
                dotenv.unlink()
        self.assertNotEqual(preflight({"CUSTOM_BASE_URL": "http://127.0.0.1:8/v1"}).returncode, 0)
        for kind in ("header", "provider", "provider_header"):
            config = json.loads(json.dumps(baseline))
            if kind == "header":
                config["model"]["default_headers"] = {"aUtHoRiZaTiOn": "Bearer conflict-canary"}
            elif kind == "provider":
                config["providers"] = {"custom": {"base_url": "http://127.0.0.1:8/v1",
                                                  "api_key": "conflict-canary"}}
            else:
                config["providers"] = {"side": {"base_url": endpoint,
                                                "extra_headers": {"Authorization": "Bearer conflict-canary"}}}
            (self.home / "config.yaml").write_text(yaml.safe_dump(config))
            result = preflight()
            self.assertNotEqual(result.returncode, 0, kind)
            self.assertNotIn("conflict-canary", result.stdout + result.stderr)
            self.assertEqual(self.config(), config)
        config = json.loads(json.dumps(baseline))
        config["model"]["default_headers"] = {"User-Agent": "operator-client"}
        config["model"]["api"] = "legacy-unused-key"
        (self.home / "config.yaml").write_text(yaml.safe_dump(config))
        self.assertEqual(preflight().returncode, 0)
        config["custom_providers"] = [{"name": "stored", "base_url": endpoint}]
        (self.home / "config.yaml").write_text(yaml.safe_dump(config))
        auth = {"credential_pool": {"custom:stored": [{"id": "test", "auth_type": "api_key",
                "source": "manual", "access_token": "conflict-canary", "base_url": endpoint}]}}
        (self.home / "auth.json").write_text(json.dumps(auth))
        result = preflight()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("conflict-canary", result.stdout + result.stderr)
        stored = json.loads((self.home / "auth.json").read_text())
        self.assertEqual(stored["credential_pool"]["custom:stored"][0]["access_token"], "conflict-canary")

    def test_credential_conflicts_preserve_bytes_and_secondary_keys(self):
        endpoint = "http://127.0.0.1:9/v1"
        self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
        env = dict(self.env, OPENAI_BASE_URL=endpoint, HERMES_MODEL="runtime-model",
                   OPENAI_API_KEY="provider-runtime-canary")
        command = ["python3", str(FILES / "runtime-check.py")]
        dotenv = self.home / ".env"
        for raw in ("OPENAI_API_KEY=conflict-canary\n".encode("utf-16"),
                    b"OPENAI_API_KEY=conflict-\x00canary\n"):
            dotenv.write_bytes(raw)
            result = subprocess.run(command, env=env, check=False, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(dotenv.read_bytes(), raw)
        dotenv.write_text("OPENROUTER_API_KEY=secondary-canary\n")
        result = subprocess.run(command, env=env, check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(dotenv.read_text(), "OPENROUTER_API_KEY=secondary-canary\n")
        dotenv.unlink()
        config = self.config()
        config["custom_providers"] = [{"name": "stored", "base_url": endpoint}]
        (self.home / "config.yaml").write_text(yaml.safe_dump(config))
        auth = {"credential_pool": {"custom:stored": [
            {"id": "primary", "auth_type": "api_key", "source": "manual", "priority": 0,
             "access_token": "provider-runtime-canary", "base_url": endpoint},
            {"id": "spare", "auth_type": "api_key", "source": "manual", "priority": 1,
             "access_token": "conflict-canary", "base_url": endpoint}]}}
        path = self.home / "auth.json"
        path.write_text(json.dumps(auth))
        result = subprocess.run(command, env=env, check=False, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0, "matching first key masked a conflicting spare")
        self.assertEqual(json.loads(path.read_text())["credential_pool"], auth["credential_pool"])

    def test_operator_model_key_is_preserved(self):
        original = {"model": {"api_key": "operator-owned-key", "max_tokens": 1234}}
        (self.home / "config.yaml").write_text(yaml.safe_dump(original))
        self.assertNotEqual(self.configure(endpoint="http://127.0.0.1:9/v1").returncode, 0)
        self.assertEqual(self.config(), original)
        original["model"].pop("api_key")
        (self.home / "config.yaml").write_text(yaml.safe_dump(original))
        self.assertEqual(self.configure(endpoint="http://127.0.0.1:9/v1").returncode, 0)
        self.assertEqual(self.config()["model"]["max_tokens"], 1234)

    def fake_endpoint(self, host="127.0.0.1"):
        # An OpenAI-compatible endpoint that answers every chat call with HERMES_RUNTIME_OK and
        # records (path, model, Authorization, whether tools were offered) for each one.
        received = []
        class Endpoint(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path != "/v1/chat/completions":
                    self.send_error(404)
                    return
                received.append((self.path, request.get("model"), self.headers.get("Authorization"),
                                 bool(request.get("tools"))))
                data = json.dumps({"id": "runtime-proof", "object": "chat.completion", "created": 1,
                                   "model": "runtime-model", "choices": [{"index": 0,
                                   "message": {"role": "assistant", "content": "HERMES_RUNTIME_OK"},
                                   "finish_reason": "stop"}],
                                   "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
                self.send_response(200)
                content_type = "application/json"
                if request.get("stream"):
                    content_type = "text/event-stream"
                    chunks = [
                        {"id": "runtime-proof", "object": "chat.completion.chunk", "created": 1,
                         "model": "runtime-model", "choices": [{"index": 0, "delta": {
                         "role": "assistant", "content": "HERMES_RUNTIME_OK"}, "finish_reason": None}]},
                        {"id": "runtime-proof", "object": "chat.completion.chunk", "created": 1,
                         "model": "runtime-model", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                    ]
                    data = ("".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks)
                            + "data: [DONE]\n\n").encode()
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        server = HTTPServer((host, 0), Endpoint)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://{host}:{server.server_port}/v1", received

    def test_model_endpoint_produces_agent_reply(self):
        url, received = self.fake_endpoint()
        (self.home / "config.yaml").write_text("model: old-model\n")
        configured = self.configure(endpoint=url)
        self.assertEqual(configured.returncode, 0, configured.stderr)
        self.assertEqual(self.config()["model"]["base_url"], url)
        self.assertEqual(self.config()["model"]["default"], "runtime-model")
        env = dict(self.env, OPENAI_API_KEY="provider-runtime-canary", OPENAI_BASE_URL=url,
                   HERMES_MODEL="runtime-model", NO_PROXY="127.0.0.1,localhost")
        result = subprocess.run(["hermes", "-z", "Reply briefly", "-t", "memory"], env=env,
                                check=False, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr + self.upstream_logs())
        self.assertIn("HERMES_RUNTIME_OK", result.stdout)
        # Every call reaches the endpoint UCI names, with its model and key. Exactly one is
        # the agent's turn, with tools; from 0.21 upstream also names the session with one
        # more call to the same model, without tools, which is allowed and nothing else is.
        self.assertTrue(received)
        for call in received:
            self.assertEqual(call[:3], ("/v1/chat/completions", "runtime-model", "Bearer provider-runtime-canary"))
        self.assertEqual(sum(1 for call in received if call[3]), 1, received)
        self.assertLessEqual(len(received), 2, received)
        command = "from gateway.run import _resolve_gateway_model; assert _resolve_gateway_model()=='runtime-model'"
        gateway = subprocess.run(["python3", "-c", command], env=env, check=False, capture_output=True, text=True)
        self.assertEqual(gateway.returncode, 0, gateway.stderr)

    def wrapper_env(self, endpoint, key="provider-runtime-canary", **extra):
        # The real wrapper, as procd runs it, down to the exec of the gateway, which is replaced
        # by a print of the environment the gateway would have started with. extra: more of
        # procd's environment, as the init would set it.
        cli = Path("/usr/bin/hermes")
        original = cli.read_bytes()
        try:
            cli.write_text("#!/bin/sh\nexec python3 -c 'import json,os; print(json.dumps(dict(os.environ)))'\n")
            key_file = self.home / "key"
            key_file.write_text(key)
            env = dict(self.env, HERMES_OPENWRT_TOOLSETS="memory", HERMES_OPENWRT_MCP_URL="",
                       HERMES_MEM_MAX_MB="0", OPENAI_BASE_URL=endpoint, HERMES_MODEL="runtime-model", **extra)
            return subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key_file)],
                                  env=env, check=False, capture_output=True, text=True)
        finally:
            cli.write_bytes(original)

    def test_endpoint_on_the_lan_starts_and_answers(self):
        # On a Flint 2 at 0.21.5-r7 (2026-10-05), UCI named a model gateway on the LAN and every
        # start was refused (AuthError) until procd gave up. Upstream's auxiliary clients (the
        # session title, for one) resolve bare `custom`, which takes model.base_url only when
        # model.provider is `custom` or the host is loopback by name (upstream #14676); ours is
        # `uci`, so bare custom fell through to OpenRouter's default address with no key. Every
        # other endpoint in these tests is 127.0.0.1, which upstream trusts by name, so none of
        # them could show it. This one is a documentation address (TEST-NET-2), put on this
        # container's loopback device so the agent can reach it.
        host = "198.51.100.10"
        subprocess.run(["ip", "addr", "replace", host + "/32", "dev", "lo"], check=True, capture_output=True)
        self.addCleanup(subprocess.run, ["ip", "addr", "del", host + "/32", "dev", "lo"], capture_output=True)
        url, received = self.fake_endpoint(host)
        self.assertEqual(self.configure(endpoint=url).returncode, 0)
        started = self.wrapper_env(url)
        self.assertEqual(started.returncode, 0, started.stderr)
        gateway = gateway_json(started.stdout)
        # Both routes the gateway resolves, the main model and bare custom, land on that
        # endpoint with the main key ...
        code = ("from hermes_cli.runtime_provider import resolve_runtime_provider as r\n"
                "for x in (r(), r(requested='custom')):\n"
                f"    assert (x['base_url'].rstrip('/'), x['api_key']) == ({url!r}, 'provider-runtime-canary'), x\n")
        resolved = subprocess.run(["python3", "-c", code], env=gateway, check=False, capture_output=True, text=True)
        self.assertEqual(resolved.returncode, 0, resolved.stderr)
        # ... and an agent run in the gateway's own environment gets its answer from there,
        # every call with the model and key UCI names.
        result = subprocess.run(["hermes", "-z", "Reply briefly", "-t", "memory"],
                                env=dict(gateway, NO_PROXY=host + ",127.0.0.1,localhost"),
                                check=False, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("HERMES_RUNTIME_OK", result.stdout)
        self.assertTrue(received)
        for call in received:
            self.assertEqual(call[:3], ("/v1/chat/completions", "runtime-model", "Bearer provider-runtime-canary"))
        # The agent's turn, with tools, and up to 1.0 the session title, without, which is the bare
        # `custom` route that fell to OpenRouter before r8; 1.0's one-shot names no session. Every
        # call that is made lands here (above).
        self.assertEqual(sum(1 for call in received if call[3]), 1, received)
        self.assertLessEqual(len(received), 2, received)

    def test_dotenv_cannot_move_the_endpoint_the_wrapper_names(self):
        # The wrapper hands upstream CUSTOM_BASE_URL equal to the UCI endpoint (above). An upstream
        # .env that set it again would take bare `custom`, and the main key with it, somewhere UCI
        # never named. A router that worked round the refusal with that one line in .env, the same
        # address as UCI's, keeps starting after the upgrade.
        url = "http://198.51.100.10:4110/v1"
        self.assertEqual(self.configure(endpoint=url).returncode, 0)
        dotenv = self.home / ".env"
        moved = "CUSTOM_BASE_URL=http://conflict-canary.invalid/v1\n"
        dotenv.write_text(moved)
        refused = self.wrapper_env(url)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("overrides UCI-managed CUSTOM_BASE_URL", refused.stderr)
        self.assertNotIn("conflict-canary", refused.stdout + refused.stderr)
        self.assertEqual(dotenv.read_text(), moved)
        dotenv.write_text(f"CUSTOM_BASE_URL={url}\n")
        started = self.wrapper_env(url)
        self.assertEqual(started.returncode, 0, started.stderr)

    def test_routes_that_would_reach_openrouter_stay_on_the_lan_endpoint(self):
        # CUSTOM_BASE_URL is upstream's first rung for every route that ends in its OpenRouter
        # fallback, not only bare `custom`: an `openrouter` route (a fallback entry, a job) and a
        # local-server alias with no endpoint of its own now resolve to the UCI endpoint too.
        # That is the price of the export, and what holds is that no key leaves for a host UCI
        # did not name: the main key goes to the UCI endpoint, the OpenRouter key goes nowhere.
        url = "http://198.51.100.10:4110/v1"
        self.assertEqual(self.configure(endpoint=url).returncode, 0)
        started = self.wrapper_env(url, key="main-key-canary")
        self.assertEqual(started.returncode, 0, started.stderr)
        gateway = dict(gateway_json(started.stdout), OPENROUTER_API_KEY="openrouter-key-canary")
        code = ("from hermes_cli.runtime_provider import resolve_runtime_provider as r\n"
                "for name in ('openrouter', 'ollama', 'custom'):\n"
                "    x = r(requested=name)\n"
                f"    assert (x['base_url'].rstrip('/'), x['api_key']) == ({url!r}, 'main-key-canary'), (name, x)\n")
        resolved = subprocess.run(["python3", "-c", code], env=gateway, check=False, capture_output=True, text=True)
        self.assertEqual(resolved.returncode, 0, resolved.stdout + resolved.stderr)

    def _service_instance_json(self, provider=False):
        extra = ("printf '%s' 'claude-canary-runtime' > /etc/hermes-agent/claude.key; "
                 "uci set hermes.claude=provider; uci set hermes.claude.base_url=https://api.anthropic.com/v1; "
                 "uci set hermes.claude.model=claude-haiku-4-5") if provider else ""
        # Real OpenWrt config and procd serializers, only the ubus submission is replaced.
        # Shared by every test that needs to know exactly what procd would be handed,
        # rather than each building its own copy of the same script.
        script = f'''
mkdir -p /etc/hermes-agent /srv/hermes /var/lock /var/run /var/state
printf '%s' 'provider-canary-runtime' > /etc/hermes-agent/provider.key
printf '%s' '123456:telegramCanary012345678901234567890' > /etc/hermes-agent/telegram.token
printf '%s' 'mcp-canary-runtime' > /etc/hermes-agent/router-mcp.token
printf '%s' 'owner-canary-runtime' > /etc/hermes-agent/router-mcp-owner.token
uci set hermes.main.enabled=1
uci set hermes.main.mem_max_mb=0
uci set hermes.main.data_dir={shlex.quote(str(self.home))}
uci set hermes.main.router_mcp_url=http://127.0.0.1:8730/mcp
uci set hermes.telegram.enabled=1
uci -q delete hermes.telegram.allow_user_id
uci add_list hermes.telegram.allow_user_id=123456789
{extra}
uci commit hermes
. /lib/functions.sh
. /lib/functions/procd.sh
initscript=/etc/init.d/hermes-agent
. {shlex.quote(str(FILES / "hermes-agent.init"))}
_procd_ubus_call() {{ json_dump; }}
procd_open_service hermes-agent /etc/init.d/hermes-agent
start_service || exit 1
procd_close_service
'''
        if provider:
            self.addCleanup(subprocess.run, ["sh", "-c", "uci -q delete hermes.claude; uci commit hermes"])
        result = subprocess.run(["sh", "-c", script], text=True, check=False, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout), result.stdout

    def _service_instance_json_raw(self):
        """The same start as _service_instance_json, for a test that expects some starts to be refused:
        (started, procd's JSON or None, what procd was handed, the start's own lines)."""
        script = f'''
mkdir -p /etc/hermes-agent /srv/hermes /var/lock /var/run /var/state
printf '%s' 'provider-canary-runtime' > /etc/hermes-agent/provider.key
printf '%s' 'mcp-canary-runtime' > /etc/hermes-agent/router-mcp.token
uci set hermes.main.enabled=1
uci set hermes.main.mem_max_mb=0
uci set hermes.main.data_dir={shlex.quote(str(self.home))}
uci set hermes.main.router_mcp_url=http://127.0.0.1:8730/mcp
uci set hermes.telegram.enabled=0
uci commit hermes
. /lib/functions.sh
. /lib/functions/procd.sh
initscript=/etc/init.d/hermes-agent
. {shlex.quote(str(FILES / "hermes-agent.init"))}
_procd_ubus_call() {{ json_dump; }}
procd_open_service hermes-agent /etc/init.d/hermes-agent
start_service || exit 1
procd_close_service
'''
        result = subprocess.run(["sh", "-c", script], text=True, check=False, capture_output=True)
        if result.returncode != 0:
            return False, None, result.stdout, result.stderr
        return True, json.loads(result.stdout), result.stdout, result.stderr

    def test_all_secrets_absent_from_procd(self):
        _parsed, raw = self._service_instance_json()
        for secret in ("provider-canary-runtime", "telegramCanary", "mcp-canary-runtime", "owner-canary-runtime"):
            self.assertNotIn(secret, raw)

    def test_procd_respawn_is_bounded(self):
        parsed, _raw = self._service_instance_json()
        instance = parsed["instances"]["instance1"]
        self.assertEqual(instance["respawn"], ["3600", "5", "5"])
        self.assertIn("HERMES_OPENWRT_TOOLSETS", instance["env"])
        self.assertIn("HERMES_OPENWRT_MCP_URL", instance["env"])

    def test_gateway_runs_below_the_routers_own_work(self):
        # 2026-09-24, a Brume 2 carrying a WireGuard tunnel at 580 Mbit/s: while a
        # conversation ran at the default priority the tunnel lost a third of its
        # throughput, at nice 10 a quarter. procd applies it to the wrapper; the
        # gateway it execs and every tool process the gateway starts inherit it.
        parsed, _raw = self._service_instance_json()
        self.assertEqual(parsed["instances"]["instance1"].get("nice"), 10)

    # ---- Profiles: assistant governs terminal, code execution and file; admin does not ----

    def test_assistant_profile_removes_command_and_file_tools(self):
        # The default UCI toolset list (hermes-agent.config's own `list toolsets`
        # block) includes file and terminal; the assistant profile must remove
        # them from what upstream actually hands out regardless.
        default_toolsets = "file,terminal,web,memory,skills,cronjob,clarify"
        configured = self.configure(tools=default_toolsets, endpoint="http://127.0.0.1:9/v1", profile="assistant")
        self.assertEqual(configured.returncode, 0, configured.stderr)
        config = self.config()
        self.assertEqual(config["agent"]["disabled_toolsets"], ["code_execution", "file", "terminal"])
        # profile is argv[6], appended after mcp-url/base-url/model: guard against
        # the two blocks' argv-length checks drifting apart again (they did during
        # development -- appending profile silently made len(sys.argv) skip the
        # model block's `== 6` check, so a profile-bearing call wrote no model at
        # all until the check became `in (6, 7)`).
        self.assertEqual(config["model"]["default"], "runtime-model")
        self.assertEqual(config["model"]["base_url"], "http://127.0.0.1:9/v1")
        # Heavier upstream modules (registry discovery, cron) run in a subprocess,
        # matching test_mcp_upstream_loader_receives_token and
        # test_model_endpoint_produces_agent_reply rather than importing them
        # into this process directly.
        command = (
            "import yaml; from hermes_cli.config import get_config_path; "
            "from hermes_cli.tools_config import _get_platform_tools; "
            "import model_tools; from cron.scheduler import _resolve_cron_disabled_toolsets; "
            "config = yaml.safe_load(get_config_path().read_text()); "
            "enabled = sorted(_get_platform_tools(config, 'telegram')); "
            "disabled = config['agent']['disabled_toolsets']; "
            "defs = model_tools.get_tool_definitions(enabled_toolsets=enabled, "
            "disabled_toolsets=disabled, quiet_mode=True); "
            "names = {d['function']['name'] for d in defs}; "
            "governed_tools = {'terminal', 'process', 'execute_code', 'read_file', "
            "'write_file', 'patch', 'search_files'}; "
            "assert not (names & governed_tools), names & governed_tools; "
            "cron_disabled = set(_resolve_cron_disabled_toolsets(config)); "
            "assert {'code_execution', 'file', 'terminal'} <= cron_disabled, cron_disabled"
        )
        check = subprocess.run(["python3", "-c", command], env=self.env, check=False,
                               capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_admin_profile_restores_them_and_keeps_operator_entries(self):
        (self.home / "config.yaml").write_text(yaml.safe_dump(
            {"agent": {"disabled_toolsets": ["browser", "file", "terminal", "code_execution"]}}))
        configured = self.configure(tools="file,terminal,web,memory", endpoint="http://127.0.0.1:9/v1",
                                    profile="admin")
        self.assertEqual(configured.returncode, 0, configured.stderr)
        config = self.config()
        self.assertEqual(config["agent"]["disabled_toolsets"], ["browser"])
        command = (
            "import yaml; from hermes_cli.config import get_config_path; "
            "from hermes_cli.tools_config import _get_platform_tools; "
            "import model_tools; "
            "config = yaml.safe_load(get_config_path().read_text()); "
            "enabled = sorted(_get_platform_tools(config, 'telegram')); "
            "disabled = config['agent']['disabled_toolsets']; "
            "defs = model_tools.get_tool_definitions(enabled_toolsets=enabled, "
            "disabled_toolsets=disabled, quiet_mode=True); "
            "names = {d['function']['name'] for d in defs}; "
            "assert 'terminal' in names, names; "
            "assert 'read_file' in names, names"
        )
        check = subprocess.run(["python3", "-c", command], env=self.env, check=False,
                               capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_assistant_profile_reads_an_empty_restriction_as_empty(self):
        # YAML leaves `agent:` or `disabled_toolsets:` with no value as null, and
        # upstream reads both as empty (`... or []`, `... or {}`). The bridge must
        # agree rather than refuse a start over a configuration upstream accepts.
        for content in ("agent:\n  disabled_toolsets:\n  max_turns: 5\n", "agent:\n"):
            with self.subTest(content=content):
                (self.home / "config.yaml").write_text(content)
                configured = self.configure(profile="assistant")
                self.assertEqual(configured.returncode, 0, configured.stderr)
                self.assertEqual(self.config()["agent"]["disabled_toolsets"],
                                 ["code_execution", "file", "terminal"])

    def test_admin_profile_removes_empty_disabled_toolsets_key(self):
        # admin's choice, stated in the bridge's own comment: when removing the
        # governed names empties the list, drop the key rather than leave `[]`
        # behind. Proven here rather than merely asserted, since the bridge could
        # just as consistently have kept an empty list.
        (self.home / "config.yaml").write_text(yaml.safe_dump(
            {"agent": {"disabled_toolsets": ["file", "terminal", "code_execution"], "max_turns": 5}}))
        configured = self.configure(profile="admin")
        self.assertEqual(configured.returncode, 0, configured.stderr)
        config = self.config()
        self.assertNotIn("disabled_toolsets", config["agent"])
        self.assertEqual(config["agent"]["max_turns"], 5)

    def test_profile_refuses_non_list_disabled_toolsets(self):
        cases = (
            (yaml.safe_dump({"agent": {"disabled_toolsets": "not-a-list"}}), "assistant"),
            (yaml.safe_dump({"agent": "not-a-mapping"}), "admin"),
            (yaml.safe_dump({"agent": {"disabled_toolsets": ["file", 7, "terminal"]}}), "assistant"),
        )
        for content, profile in cases:
            with self.subTest(profile=profile):
                (self.home / "config.yaml").write_text(content)
                result = self.configure(profile=profile)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("agent", result.stderr)
                self.assertEqual((self.home / "config.yaml").read_text(), content)

    def test_profile_defaults_to_owner_and_refuses_unknown(self):
        # Every start leaves UCI as the next test expects it.
        self.addCleanup(subprocess.run, ["sh", "-c", "uci -q delete hermes.main.profile; uci commit hermes"])

        def start(profile):
            setup = "uci -q delete hermes.main.profile" if profile is None else f"uci set hermes.main.profile={profile}"
            script = f'''
mkdir -p /etc/hermes-agent /srv/hermes /var/lock /var/run /var/state
printf '%s' 'provider-canary-runtime' > /etc/hermes-agent/provider.key
uci set hermes.main.enabled=1
uci set hermes.main.mem_max_mb=0
uci set hermes.main.data_dir={shlex.quote(str(self.home))}
{setup}
uci commit hermes
. /lib/functions.sh
. /lib/functions/procd.sh
initscript=/etc/init.d/hermes-agent
. {shlex.quote(str(FILES / "hermes-agent.init"))}
_procd_ubus_call() {{ json_dump; }}
procd_open_service hermes-agent /etc/init.d/hermes-agent
start_service || exit 1
procd_close_service
'''
            return subprocess.run(["sh", "-c", script], text=True, check=False, capture_output=True)

        # No `profile` option at all (a router whose file never had one) is the owner
        # profile: the agent runs as hermes, and the start says it is the default. It was
        # admin, running as root, until 0.21.5-r3, and assistant for a few hours on
        # 2026-09-24 before that.
        unset = start(None)
        self.assertEqual(unset.returncode, 0, unset.stderr)
        self.assertEqual(json.loads(unset.stdout)["instances"]["instance1"]["env"]["HERMES_OPENWRT_PROFILE"], "owner")
        self.assertIn("profile 'owner'", unset.stderr)
        self.assertIn("none is set", unset.stderr)
        for chosen, canonical in (("owner", "owner"), ("assistant", "assistant"), ("root", "root"), ("admin", "root")):
            with self.subTest(profile=chosen):
                result = start(chosen)
                self.assertEqual(result.returncode, 0, result.stderr)
                env = json.loads(result.stdout)["instances"]["instance1"]["env"]
                self.assertEqual(env["HERMES_OPENWRT_PROFILE"], canonical)
                if canonical == "root":
                    # What running as root allows, said at every start.
                    self.assertIn("runs as root", result.stderr)
                    self.assertIn("no unlock", result.stderr)
                if chosen == "admin":
                    self.assertIn("old name of 'root'", result.stderr)
        refused = start("superuser")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("hermes.main.profile", refused.stderr)
        for name in ("owner", "assistant", "root", "superuser"):
            self.assertIn(name, refused.stderr)

        # The bridge itself refuses the same value directly, config untouched.
        (self.home / "config.yaml").write_text("model: unchanged\n")
        bridge_result = self.configure(profile="superuser")
        self.assertNotEqual(bridge_result.returncode, 0)
        self.assertEqual((self.home / "config.yaml").read_text(), "model: unchanged\n")
        for accepted in ("owner", "root", "admin"):
            self.assertEqual(self.configure(profile=accepted).returncode, 0, accepted)

    def test_wrapper_reapplies_profile_at_exec(self):
        # Mirrors test_wrapper_reapplies_uci_after_model_switch: a chat command or
        # a file edit can drop a governed name from agent.disabled_toolsets, and
        # the wrapper must put it back at the very next exec, not only at the
        # init's own first start.
        endpoint = "http://127.0.0.1:9/v1"
        self.assertEqual(self.configure(endpoint=endpoint, profile="assistant").returncode, 0)
        tampered = self.config()
        tampered["agent"]["disabled_toolsets"] = ["code_execution", "file"]  # terminal dropped
        (self.home / "config.yaml").write_text(yaml.safe_dump(tampered))
        cli = Path("/usr/bin/hermes")
        original = cli.read_bytes()
        self.addCleanup(cli.write_bytes, original)
        # The stand-in also says who it runs as: the profile decides that, and so does the
        # default when none is passed.
        cli.write_text("#!/bin/sh\nexec python3 -c 'import json,os; "
                       "print(json.dumps(dict(os.environ, GATE_UID=str(os.getuid()))))'\n")
        hermes_uid = str(pwd.getpwnam("hermes").pw_uid)
        key = self.home / "key"
        key.write_text("provider-runtime-canary")
        env = dict(self.env, HERMES_OPENWRT_TOOLSETS="memory", HERMES_OPENWRT_MCP_URL="",
                   HERMES_MEM_MAX_MB="0", OPENAI_BASE_URL=endpoint, HERMES_MODEL="runtime-model",
                   HERMES_OPENWRT_PROFILE="assistant")
        result = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key)],
                                env=env, check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.config()["agent"]["disabled_toolsets"], ["code_execution", "file", "terminal"])
        self.assertEqual(gateway_json(result.stdout)["GATE_UID"], hermes_uid)

        # Unset entirely -- an older procd env, or a service-list edge case --
        # must default to owner here too, the same as the init's own default: the
        # governed names come out, the operator's entry stays, and it is not root.
        tampered2 = self.config()
        tampered2["agent"]["disabled_toolsets"] = ["code_execution", "browser"]
        (self.home / "config.yaml").write_text(yaml.safe_dump(tampered2))
        env.pop("HERMES_OPENWRT_PROFILE")
        result2 = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key)],
                                 env=env, check=False, capture_output=True, text=True)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertEqual(self.config()["agent"]["disabled_toolsets"], ["browser"])
        self.assertEqual(gateway_json(result2.stdout)["GATE_UID"], hermes_uid)
        self.assertNotIn("HERMES_OPENWRT_AS_ROOT", gateway_json(result2.stdout))
        # root, and its old name, run as root and tell the launcher not to second-guess that.
        for name in ("root", "admin"):
            with self.subTest(profile=name):
                rooted = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key)],
                                        env=dict(env, HERMES_OPENWRT_PROFILE=name), check=False,
                                        capture_output=True, text=True)
                self.assertEqual(rooted.returncode, 0, rooted.stderr)
                child = gateway_json(rooted.stdout)
                self.assertEqual(child["GATE_UID"], "0")
                self.assertEqual(child["HERMES_OPENWRT_AS_ROOT"], "1")
        # A profile that is not one stops the wrapper rather than guess.
        refused = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key)],
                                 env=dict(env, HERMES_OPENWRT_PROFILE="superuser"), check=False,
                                 capture_output=True, text=True)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("unknown profile", refused.stderr)

    def test_wrapper_runs_everything_after_the_credentials_as_the_agents_user(self):
        # The wrapper is root because it has to read the key files and apply the memory
        # ceiling. Its two helpers read and write what the agent can write, and run
        # upstream's own code over it, so they run as the agent's user too, never as root.
        endpoint = "http://127.0.0.1:9/v1"
        self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
        recorded = {}
        for name in ("hermes-set-toolsets", "hermes-runtime-check"):
            helper = Path("/usr/libexec") / name
            original = helper.read_bytes()
            self.addCleanup(helper.write_bytes, original)
            marker = self.home / f"{name}.uid"
            recorded[name] = marker
            helper.write_text(f"import os\nopen({str(marker)!r}, 'w').write(str(os.getuid()))\n")
        cli = Path("/usr/bin/hermes")
        original = cli.read_bytes()
        self.addCleanup(cli.write_bytes, original)
        cli.write_text("#!/bin/sh\nexit 0\n")
        key = self.home / "key"
        key.write_text("provider-runtime-canary")
        env = dict(self.env, HERMES_OPENWRT_TOOLSETS="memory", HERMES_OPENWRT_MCP_URL="",
                   HERMES_MEM_MAX_MB="0", OPENAI_BASE_URL=endpoint, HERMES_MODEL="runtime-model")
        hermes_uid = str(pwd.getpwnam("hermes").pw_uid)
        for profile, want in (("owner", hermes_uid), ("assistant", hermes_uid), ("root", "0")):
            with self.subTest(profile=profile):
                for marker in recorded.values():
                    marker.unlink(missing_ok=True)
                result = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key)],
                                        env=dict(env, HERMES_OPENWRT_PROFILE=profile), check=False,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                for name, marker in recorded.items():
                    self.assertEqual(marker.read_text().strip(), want, f"{name} ran as the wrong user")

    def test_assistant_profile_tells_the_agent_what_it_cannot_do(self):
        # 2026-09-24, a Telegram bot on a test router in the assistant profile: asked
        # for the router's uptime, gpt-4o-mini looped on the memory tool for 90
        # model calls before it gave up, because nothing told it it had no shell.
        # The bridge now says so in agent.system_prompt, which the gateway loads as
        # its ephemeral system prompt, and keeps the operator's own text around it.
        (self.home / "config.yaml").write_text(yaml.safe_dump({"agent": {"system_prompt": "Be brief."}}))
        self.assertEqual(self.configure(profile="assistant").returncode, 0)
        prompt = self.config()["agent"]["system_prompt"]
        self.assertTrue(prompt.startswith("Be brief.\n\n"), prompt)
        self.assertIn("no terminal", prompt)
        env = {k: v for k, v in self.env.items() if k != "HERMES_EPHEMERAL_SYSTEM_PROMPT"}
        loaded = subprocess.run(["python3", "-c", "from gateway.run import GatewayRunner; "
                                 "print(GatewayRunner._load_ephemeral_system_prompt())"],
                                env=env, check=False, capture_output=True, text=True)
        self.assertEqual(loaded.returncode, 0, loaded.stderr)
        self.assertIn("Be brief.", loaded.stdout)
        self.assertIn("no terminal", loaded.stdout)
        before = (self.home / "config.yaml").read_bytes()
        self.assertEqual(self.configure(profile="assistant").returncode, 0)
        self.assertEqual((self.home / "config.yaml").read_bytes(), before)
        self.assertEqual(self.configure(profile="admin").returncode, 0)
        self.assertEqual(self.config()["agent"]["system_prompt"], "Be brief.")
        # Exactly the operator's text, whitespace around it included: a YAML block
        # scalar ends in a newline. A second start in assistant leaves the file alone.
        (self.home / "config.yaml").write_text(yaml.safe_dump({"agent": {"system_prompt": "  Be brief.\n"}}))
        self.assertEqual(self.configure(profile="assistant").returncode, 0)
        before = (self.home / "config.yaml").read_bytes()
        self.assertEqual(self.configure(profile="assistant").returncode, 0)
        self.assertEqual((self.home / "config.yaml").read_bytes(), before)
        self.assertEqual(self.configure(profile="admin").returncode, 0)
        self.assertEqual(self.config()["agent"]["system_prompt"], "  Be brief.\n")
        (self.home / "config.yaml").write_text("{}\n")
        self.assertEqual(self.configure(profile="assistant").returncode, 0)
        self.assertIn("no terminal", self.config()["agent"]["system_prompt"])
        self.assertEqual(self.configure(profile="admin").returncode, 0)
        self.assertNotIn("system_prompt", self.config().get("agent") or {})
        content = yaml.safe_dump({"agent": {"system_prompt": ["not", "text"]}})
        (self.home / "config.yaml").write_text(content)
        self.assertNotEqual(self.configure(profile="assistant").returncode, 0)
        self.assertEqual((self.home / "config.yaml").read_text(), content)

    def test_max_turns_comes_from_uci(self):
        # The same run hit upstream's own budget of 90 model calls per turn. UCI now
        # sets it, 20 unless changed; the gateway reads agent.max_turns into the
        # budget it enforces; a value that is not a whole number from 1 to 500
        # refuses the start and leaves the file alone.
        def bridge(value, profile="admin"):
            env = dict(self.env)
            if value is not None:
                env["HERMES_OPENWRT_MAX_TURNS"] = value
            args = ["python3", str(FILES / "set-toolsets.py"), str(self.home), "memory", "",
                    "http://127.0.0.1:9/v1", "runtime-model", profile]
            return subprocess.run(args, env=env, check=False, capture_output=True, text=True)
        self.assertEqual(bridge("20").returncode, 0)
        self.assertEqual(self.config()["agent"]["max_turns"], 20)
        budget = subprocess.run(["python3", "-c", "import gateway.run as g; print(g._current_max_iterations())"],
                                env=self.env, check=False, capture_output=True, text=True)
        self.assertEqual(budget.returncode, 0, budget.stderr)
        self.assertEqual(budget.stdout.strip().splitlines()[-1], "20")
        for bad in ("0", "501", "twenty", "-3"):
            with self.subTest(bad=bad):
                before = (self.home / "config.yaml").read_text()
                refused = bridge(bad)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("max_turns", refused.stderr)
                self.assertEqual((self.home / "config.yaml").read_text(), before)
        parsed, _raw = self._service_instance_json()
        self.assertEqual(parsed["instances"]["instance1"]["env"]["HERMES_OPENWRT_MAX_TURNS"], "20")


    def bridge_with(self, model="runtime-model", endpoint="http://127.0.0.1:9/v1", **extra):
        env = dict(self.env, **extra)
        args = ["python3", str(FILES / "set-toolsets.py"), str(self.home), "memory", "",
                endpoint, model, "admin"]
        return subprocess.run(args, env=env, check=False, capture_output=True, text=True)

    def silent_endpoint(self):
        # Takes every connection, reads the request, and never answers: the shape of #35, a model
        # endpoint whose path was dropped after the handshake. Counts the connections.
        seen = []
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(64)
        held = []
        def serve():
            while True:
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return
                seen.append(time.monotonic())
                held.append(conn)
        threading.Thread(target=serve, daemon=True).start()
        def close():
            listener.close()
            for conn in held:
                conn.close()
        self.addCleanup(close)
        return f"http://127.0.0.1:{listener.getsockname()[1]}/v1", seen

    def test_a_turn_on_a_silent_endpoint_ends_and_says_so(self):
        # #35: on 0.21.5 a scheduled turn held 11.5 minutes on an endpoint that never answered, and
        # at 1.0 upstream's network wait and recovery ladder keep its inactivity limit from firing.
        # With request_timeout the bridge turns both off and bounds each request, so the turn ends.
        url, seen = self.silent_endpoint()
        configured = self.bridge_with(endpoint=url, HERMES_OPENWRT_REQUEST_TIMEOUT="5")
        self.assertEqual(configured.returncode, 0, configured.stderr)
        agent = self.config()["agent"]
        self.assertEqual((agent["offline_wait_minutes"], agent["auto_recovery_cycles"]), (0, 0))
        self.assertEqual(self.config()["providers"]["uci"]["request_timeout_seconds"], 5)
        # The service's environment for request_timeout=5 (the init), checked below.
        limits = {name: "5" for name in ("HERMES_API_TIMEOUT", "HERMES_STREAM_READ_TIMEOUT", "HERMES_STREAM_STALE_TIMEOUT",
                                          "HERMES_LOCAL_STREAM_STALE_TIMEOUT", "HERMES_API_CALL_STALE_TIMEOUT")}
        env = dict(self.env, OPENAI_API_KEY="provider-runtime-canary", OPENAI_BASE_URL=url,
                   HERMES_MODEL="runtime-model", NO_PROXY="127.0.0.1,localhost", **limits)
        started = time.monotonic()
        result = subprocess.run(["hermes", "-z", "Reply briefly", "-t", "memory"], env=env,
                                check=False, capture_output=True, text=True, timeout=240)
        took = time.monotonic() - started
        self.assertNotIn("HERMES_RUNTIME_OK", result.stdout)
        self.assertLess(took, 180, f"the turn took {took:.0f} s")
        self.assertTrue(seen, "the endpoint was never asked")
        # Bounded, not one: upstream retries a failed call and its auxiliary calls (a title, vision)
        # each make their own; 17 were seen with the five-second limit. What #35 needs is the end.
        self.assertLessEqual(len(seen), 30, f"{len(seen)} connections")
        parsed, _raw = self._service_instance_json()
        service = parsed["instances"]["instance1"]["env"]
        for name in limits:
            self.assertEqual(service.get(name), "120", name)
        self.assertEqual(service.get("HERMES_CRON_TIMEOUT"), "600")
        for bad in ("4", "601", "two", ""):
            with self.subTest(bad=bad):
                before = (self.home / "config.yaml").read_text()
                refused = self.bridge_with(endpoint=url, HERMES_OPENWRT_REQUEST_TIMEOUT=bad)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("request_timeout", refused.stderr)
                self.assertEqual((self.home / "config.yaml").read_text(), before)

    def refusing_reasoning_endpoint(self):
        # Answers like OpenAI does for gpt-4o-mini: 400 to a request that carries reasoning_effort,
        # a reply to one that does not. Records whether each request carried it.
        carried = []
        class Endpoint(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                asked = "reasoning_effort" in request or "reasoning" in request
                carried.append(asked)
                if asked:
                    body = json.dumps({"error": {"message": "Unrecognized request argument supplied: reasoning_effort",
                                                 "type": "invalid_request_error"}}).encode()
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                chunks = [
                    {"id": "r", "object": "chat.completion.chunk", "created": 1, "model": "gpt-4o-mini",
                     "choices": [{"index": 0, "delta": {"role": "assistant", "content": "HERMES_RUNTIME_OK"},
                                  "finish_reason": None}]},
                    {"id": "r", "object": "chat.completion.chunk", "created": 1, "model": "gpt-4o-mini",
                     "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                ]
                if request.get("stream"):
                    body = ("".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n").encode()
                    kind = "text/event-stream"
                else:
                    body = json.dumps({"id": "r", "object": "chat.completion", "created": 1, "model": "gpt-4o-mini",
                                       "choices": [{"index": 0, "message": {"role": "assistant", "content": "HERMES_RUNTIME_OK"},
                                                    "finish_reason": "stop"}],
                                       "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
                    kind = "application/json"
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server = HTTPServer(("127.0.0.1", 0), Endpoint)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/v1", carried

    def test_a_model_that_refuses_reasoning_is_never_asked_for_it(self):
        # #36: gpt-4o-mini answered 400 to the first request of every turn, which carried
        # reasoning_effort. With reasoning=auto (the default) the bridge marks the gpt-4o family
        # as taking none, and no request carries it, the first included.
        url, carried = self.refusing_reasoning_endpoint()
        configured = self.bridge_with(model="gpt-4o-mini", endpoint=url, HERMES_OPENWRT_REASONING="auto")
        self.assertEqual(configured.returncode, 0, configured.stderr)
        self.assertIs(self.config()["model_overrides"]["uci"]["gpt-4o-mini"]["supports_reasoning"], False)
        env = dict(self.env, OPENAI_API_KEY="provider-runtime-canary", OPENAI_BASE_URL=url,
                   HERMES_MODEL="gpt-4o-mini", NO_PROXY="127.0.0.1,localhost")
        result = subprocess.run(["hermes", "-z", "Reply briefly", "-t", "memory"], env=env,
                                check=False, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("HERMES_RUNTIME_OK", result.stdout)
        self.assertTrue(carried)
        self.assertEqual(sum(carried), 0, f"{sum(carried)} of {len(carried)} requests asked for reasoning")

    def test_reasoning_follows_uci(self):
        # A level is asked on every request; off marks any model as taking none; auto leaves a model
        # outside the refusing families to its provider, and takes back what off or auto wrote.
        self.assertEqual(self.bridge_with(model="some-model", HERMES_OPENWRT_REASONING="high").returncode, 0)
        self.assertEqual(self.config()["agent"]["reasoning_effort"], "high")
        self.assertNotIn("model_overrides", self.config())
        self.assertEqual(self.bridge_with(model="some-model", HERMES_OPENWRT_REASONING="off").returncode, 0)
        self.assertNotIn("reasoning_effort", self.config()["agent"])
        self.assertIs(self.config()["model_overrides"]["uci"]["some-model"]["supports_reasoning"], False)
        self.assertEqual(self.bridge_with(model="some-model", HERMES_OPENWRT_REASONING="auto").returncode, 0)
        self.assertNotIn("model_overrides", self.config())
        refused = self.bridge_with(model="some-model", HERMES_OPENWRT_REASONING="max")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("reasoning", refused.stderr)

    def test_a_provider_sections_model_that_refuses_reasoning_is_never_asked_for_it(self):
        # auto covers each provider section's own model too, not only the main one (#36).
        raw = "second|Second|http://127.0.0.1:9/v1|/etc/hermes-agent/second.key|gpt-4o-mini"
        done = self.bridge_with(model="some-model", HERMES_OPENWRT_REASONING="auto", HERMES_OPENWRT_PROVIDERS=raw)
        self.assertEqual(done.returncode, 0, done.stderr)
        overrides = self.config().get("model_overrides", {})
        self.assertIs(overrides["second"]["gpt-4o-mini"]["supports_reasoning"], False, overrides)
        self.assertNotIn("some-model", overrides.get("uci", {}))
        self.assertEqual(self.bridge_with(model="some-model", HERMES_OPENWRT_REASONING="high",
                                          HERMES_OPENWRT_PROVIDERS=raw).returncode, 0)
        self.assertNotIn("model_overrides", self.config())

    def test_the_gateway_api_listens_on_the_port_uci_names(self):
        # From 1.0 `hermes chat`, `hermes -z` and a scheduled job run from a shell reach the gateway
        # over its loopback API; the port comes from UCI so the agent's network limits can open it.
        done = self.bridge_with(HERMES_OPENWRT_GATEWAY_PORT="8799")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.config()["gateway"]["api_port"], 8799)
        for bad in ("80", "65536", "x", "", "８７９９"):
            with self.subTest(bad=bad):
                before = (self.home / "config.yaml").read_text()
                refused = self.bridge_with(HERMES_OPENWRT_GATEWAY_PORT=bad)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("gateway_api_port", refused.stderr)
                self.assertEqual((self.home / "config.yaml").read_text(), before)
        parsed, _raw = self._service_instance_json()
        self.assertEqual(parsed["instances"]["instance1"]["env"].get("HERMES_OPENWRT_GATEWAY_PORT"), "8762")


    def test_a_data_dir_from_0_21_5_r29_upgrades_and_keeps_what_the_router_wrote(self):
        # A router upgraded from r29 keeps its data directory: a config.yaml 0.21.5 stamped at
        # schema 33, the bridge's own entries and the operator's prompt. The 1.0 bridge must take
        # it, a turn must run on it, and upstream's own migration (any `hermes config`, doctor or
        # update runs it) must keep what the router wrote: its v34 step blanks agent.system_prompt
        # when it is a built-in personality's text, and only then.
        url, received = self.fake_endpoint()
        old = {"_config_version": 33,
               "model": {"default": "runtime-model", "provider": "uci", "base_url": url,
                         "api_mode": "chat_completions", "api_key": "${OPENAI_API_KEY}"},
               "providers": {"uci": {"name": "Main (127.0.0.1)", "api": url,
                                     "key_env": "OPENAI_API_KEY", "default_model": "runtime-model"}},
               "agent": {"max_turns": 20, "system_prompt": "Answer in one line."},
               "platform_toolsets": {"cli": ["memory"], "telegram": ["memory"]},
               "display": {"personality": ""}}
        (self.home / "config.yaml").write_text(yaml.safe_dump(old))
        configured = self.bridge_with(endpoint=url, HERMES_OPENWRT_MAX_TURNS="20",
                                      HERMES_OPENWRT_REQUEST_TIMEOUT="120", HERMES_OPENWRT_REASONING="auto")
        self.assertEqual(configured.returncode, 0, configured.stderr)
        env = dict(self.env, OPENAI_API_KEY="provider-runtime-canary", OPENAI_BASE_URL=url,
                   HERMES_MODEL="runtime-model", NO_PROXY="127.0.0.1,localhost")
        result = subprocess.run(["hermes", "-z", "Reply briefly", "-t", "memory"], env=env,
                                check=False, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("HERMES_RUNTIME_OK", result.stdout)
        migrate = subprocess.run(["python3", "-c", "from hermes_cli.config import migrate_config; "
                                  "migrate_config(interactive=False, quiet=True)"],
                                 env=env, check=False, capture_output=True, text=True, timeout=60)
        self.assertEqual(migrate.returncode, 0, migrate.stderr)
        after = self.config()
        self.assertGreater(after.get("_config_version", 0), 33)
        self.assertEqual(after["agent"]["system_prompt"], "Answer in one line.")
        self.assertEqual(after["agent"]["max_turns"], 20)
        self.assertEqual(after["providers"]["uci"]["key_env"], "OPENAI_API_KEY")
        self.assertEqual(after["model"]["provider"], "uci")
        # And the bridge, run again as every start runs it, keeps what the router wrote and what
        # upstream's migration made of it; the toolsets are UCI's again (the migration adds its own
        # `connections` to them), and a second run then changes nothing.
        bridge = dict(endpoint=url, HERMES_OPENWRT_MAX_TURNS="20",
                      HERMES_OPENWRT_REQUEST_TIMEOUT="120", HERMES_OPENWRT_REASONING="auto")
        again = self.bridge_with(**bridge)
        self.assertEqual(again.returncode, 0, again.stderr)
        bridged = self.config()
        self.assertEqual(bridged["_config_version"], after["_config_version"])
        self.assertEqual(bridged["agent"]["system_prompt"], "Answer in one line.")
        self.assertEqual(bridged["agent"]["max_turns"], 20)
        self.assertEqual(bridged["model"]["provider"], "uci")
        third = self.bridge_with(**bridge)
        self.assertEqual(third.returncode, 0, third.stderr)
        self.maxDiff = None
        self.assertEqual(self.config(), bridged)


    def upstream_boot_migration(self):
        # What upstream's gateway does with config.yaml at every start (hermes_cli/post_update.py).
        probe = ("import json; from hermes_cli.post_update import step_migrate_config; "
                 "print(json.dumps(step_migrate_config()))")
        result = subprocess.run(["python3", "-c", probe], env=self.env, check=False,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.splitlines()[-1])

    def latest_schema(self):
        from hermes_cli.config_defaults import DEFAULT_CONFIG
        return DEFAULT_CONFIG["_config_version"]

    def test_a_new_configuration_carries_upstreams_schema_version(self):
        # Without it upstream reads the file as older than its version 12 and skips every migration,
        # at every start: Flint 2, 2026-12-25, "config migration skipped".
        self.assertEqual(self.bridge_with().returncode, 0)
        self.assertEqual(self.config().get("_config_version"), self.latest_schema())
        self.assertNotIn("voice", self.config(), "a new file is no old installation")
        self.assertEqual(self.upstream_boot_migration(), {"ok": True, "skipped": "up-to-date"})

    def test_a_configuration_earlier_packages_never_stamped_is_migrated_once(self):
        # Packages up to 1.1.1-r1 wrote config.yaml with no version. Upstream's own steps for such a
        # file run once, and what the operator wrote stays.
        old = {"operator_note": "kept", "agent": {"system_prompt": "Answer in one line.", "max_turns": 20},
               "model": {"max_tokens": 1234}}
        (self.home / "config.yaml").write_text(yaml.safe_dump(old))
        result = self.bridge_with()
        self.assertEqual(result.returncode, 0, result.stderr)
        after = self.config()
        self.assertEqual(after.get("_config_version"), self.latest_schema())
        # Upstream's step 58: a file from before the live voice engine keeps the chained one.
        self.assertEqual(after.get("voice"), {"voice_chat_mode": "chained"})
        self.assertEqual(after["operator_note"], "kept")
        self.assertEqual(after["agent"]["system_prompt"], "Answer in one line.")
        self.assertEqual(after["model"]["max_tokens"], 1234)
        self.assertEqual(self.upstream_boot_migration(), {"ok": True, "skipped": "up-to-date"})
        before = (self.home / "config.yaml").read_bytes()
        self.assertEqual(self.bridge_with().returncode, 0)
        self.assertEqual((self.home / "config.yaml").read_bytes(), before)

    def test_a_migration_never_repairs_what_the_operator_wrote_wrong(self):
        # Upstream's steps replace a section of the wrong type. The bridge refuses it by name instead,
        # and the file stays as the operator left it.
        for section, value in (("agent", "not-a-mapping"), ("agent", {"disabled_toolsets": "not-a-list"}),
                               ("plugins", "not-a-mapping"), ("plugins", {"enabled": "one"})):
            with self.subTest(section=section, value=value):
                content = yaml.safe_dump({section: value})
                (self.home / "config.yaml").write_text(content)
                result = self.bridge("assistant" if section == "agent" else "owner", factor="pin")
                self.assertNotEqual(result.returncode, 0, result.stderr)
                self.assertIn(section, result.stderr)
                self.assertEqual((self.home / "config.yaml").read_text(), content)

    def test_a_section_of_the_wrong_type_the_bridge_does_not_write_is_named(self):
        content = {"voice": "operator-canary"}
        (self.home / "config.yaml").write_text(yaml.safe_dump(content))
        result = self.bridge_with()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("'voice' holds a value of the wrong type", result.stderr)
        self.assertNotIn("operator-canary", result.stderr)
        self.assertEqual(self.config()["voice"], "operator-canary")
        self.assertNotIn("_config_version", self.config())

    def test_the_file_an_earlier_package_wrote_keeps_everything_and_gains_the_version(self):
        # The shape on a real router: the bridge's own file, whole, with the version taken out.
        def start():
            return self.bridge("owner", factor="pin", mcp="http://127.0.0.1:8730/mcp", tools="file,web,memory")
        self.assertEqual(start().returncode, 0)
        before = self.config()
        before.pop("_config_version", None)
        (self.home / "config.yaml").write_text(yaml.safe_dump(before))
        result = start()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.maxDiff = None
        self.assertEqual(self.config(), dict(before, _config_version=self.latest_schema(),
                                             voice={"voice_chat_mode": "chained"}))

    def test_a_model_given_as_a_bare_name_is_migrated(self):
        (self.home / "config.yaml").write_text(yaml.safe_dump({"model": "operator-model"}))
        result = subprocess.run(["python3", str(FILES / "set-toolsets.py"), str(self.home), "memory"],
                                env=self.env, check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.config().get("_config_version"), self.latest_schema(), result.stderr)
        self.assertIn("operator-model", yaml.safe_dump(self.config()["model"]))

    # The schema this package ships. Raise it with upstream's, after reading what the new steps do.
    SHIPPED_SCHEMA = 61

    def test_upstreams_next_steps_leave_what_the_router_wrote(self):
        # Upstream's own migration runs inside the gateway, after the bridge. A step that adds a tool
        # there would give one start a tool UCI does not name, as step 45 did with `connections`.
        kept = ("platform_toolsets", "mcp_servers", "plugins", "agent")

        def changed_from(version):
            (self.home / "config.yaml").unlink(missing_ok=True)
            self.assertEqual(self.bridge("owner", factor="pin", mcp="http://127.0.0.1:8730/mcp").returncode, 0)
            config = dict(self.config(), _config_version=version)
            (self.home / "config.yaml").write_text(yaml.safe_dump(config))
            self.assertTrue(self.upstream_boot_migration()["ok"])
            return [key for key in kept if self.config().get(key) != config.get(key)]
        self.assertEqual(changed_from(33), ["platform_toolsets"], "measured nothing: step 45 is not seen")
        self.assertEqual(changed_from(self.SHIPPED_SCHEMA), [])

    def test_a_version_the_file_already_names_is_upstreams_to_change(self):
        for version in (5, 33):
            with self.subTest(version=version):
                (self.home / "config.yaml").write_text(yaml.safe_dump({"_config_version": version}))
                self.assertEqual(self.bridge_with().returncode, 0)
                self.assertEqual(self.config()["_config_version"], version)

    def test_a_migration_that_fails_does_not_stop_the_start(self):
        # The file then stays without a version, so the next start tries again.
        faults = {"raises": "raise RuntimeError('operator-canary')",
                  "a step failed": "return dataclasses.replace(real(*a, **k), failed_step=43)",
                  "a step raises": "m.MIGRATIONS = tuple((v, boom if v == 58 else f) for v, f in m.MIGRATIONS); "
                                   "return real(*a, **k)"}
        for name, body in faults.items():
            with self.subTest(fault=name):
                (self.home / "config.yaml").write_text(yaml.safe_dump({"operator_note": "kept"}))
                bridge = str(FILES / "set-toolsets.py")
                script = ("import dataclasses, runpy, sys\nimport hermes_cli.config_migrations as m\n"
                          "def boom(*a, **k):\n    raise ValueError('operator-canary')\n"
                          f"real = m.plan_migrations\ndef broken(*a, **k):\n    {body}\n"
                          f"m.plan_migrations = broken\nsys.argv = {[bridge, str(self.home), 'memory']!r}\n"
                          f"runpy.run_path({bridge!r}, run_name='__main__')\n")
                result = subprocess.run(["python3", "-c", script], env=self.env, check=False,
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("schema", result.stderr)
                self.assertNotIn("operator-canary", result.stderr)
                after = self.config()
                self.assertNotIn("_config_version", after)
                self.assertEqual(after["operator_note"], "kept")
                self.assertEqual(after["platform_toolsets"]["telegram"], ["memory"])

    # ---- The owner profile: no root, and the router only through openwrt-mcp ----

    def bridge(self, profile, factor=None, mcp="", tools="file,terminal,memory", packages=None):
        env = dict(self.env)
        if factor is not None:
            env["HERMES_OPENWRT_FACTOR"] = factor
        if packages is not None:
            env["HERMES_OPENWRT_PACKAGES"] = packages
        args = ["python3", str(FILES / "set-toolsets.py"), str(self.home), tools, mcp,
                "http://127.0.0.1:9/v1", "runtime-model", profile]
        return subprocess.run(args, env=env, check=False, capture_output=True, text=True)

    def test_owner_profile_enables_the_unlock_plugin_and_the_others_take_it_out_again(self):
        # The unlock plugin is the control that keeps the owner's PIN from the model, so the
        # owner profile switches it on whatever the operator's lists say, and the operator's
        # own names stay. The other profiles take out only what this bridge put there.
        (self.home / "config.yaml").write_text(yaml.safe_dump(
            {"plugins": {"enabled": ["kept"], "disabled": ["openwrt-unlock", "other"]}}))
        self.assertEqual(self.bridge("owner", factor="pin").returncode, 0)
        plugins = self.config()["plugins"]
        self.assertEqual(plugins["enabled"], ["kept", "openwrt-unlock"])
        self.assertEqual(plugins["disabled"], ["other"])
        self.assertEqual(self.bridge("owner", factor="pin").returncode, 0)
        self.assertEqual(self.config()["plugins"]["enabled"], ["kept", "openwrt-unlock"], "listed twice")
        for other in ("assistant", "root"):
            self.assertEqual(self.bridge(other).returncode, 0)
            self.assertEqual(self.config()["plugins"]["enabled"], ["kept"], other)
            self.assertNotIn("_openwrt_unlock_managed", self.config())
            self.assertEqual(self.bridge("owner", factor="pin").returncode, 0)
        # a name the operator listed themselves, with no marker from this bridge, is theirs
        (self.home / "config.yaml").write_text(yaml.safe_dump({"plugins": {"enabled": ["openwrt-unlock"]}}))
        self.assertEqual(self.bridge("assistant").returncode, 0)
        self.assertEqual(self.config()["plugins"]["enabled"], ["openwrt-unlock"])

    def test_owner_profile_keeps_tools_and_its_note_follows_the_factor(self):
        # owner runs as hermes with every selected tool, like admin did; what it tells the
        # agent depends on whether a second factor is set up, and neither note touches the
        # operator's own prompt.
        (self.home / "config.yaml").write_text(yaml.safe_dump({"agent": {
            "system_prompt": "Be brief.", "disabled_toolsets": ["browser", "file", "terminal", "code_execution"]}}))
        result = self.bridge("owner")
        self.assertEqual(result.returncode, 0, result.stderr)
        agent = self.config()["agent"]
        self.assertEqual(agent["disabled_toolsets"], ["browser"])
        prompt = agent["system_prompt"]
        self.assertTrue(prompt.startswith("Be brief.\n\n[hermes-openwrt: owner profile]\n"), prompt)
        self.assertIn("LuCI", prompt)
        self.assertNotIn("/unlock", prompt)
        check = subprocess.run(["python3", "-c", (
            "import json, yaml; from hermes_cli.config import get_config_path; "
            "from hermes_cli.tools_config import _get_platform_tools; import model_tools; "
            "config = yaml.safe_load(get_config_path().read_text()); "
            "enabled = sorted(_get_platform_tools(config, 'telegram')); "
            "defs = model_tools.get_tool_definitions(enabled_toolsets=enabled, "
            "disabled_toolsets=config['agent'].get('disabled_toolsets') or [], quiet_mode=True); "
            "print(json.dumps(sorted(d['function']['name'] for d in defs)))")],
            env=self.env, check=False, capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stderr)
        names = json.loads(check.stdout.strip().splitlines()[-1])
        self.assertIn("terminal", names)
        self.assertIn("read_file", names)
        for factor in ("pin", "totp", "pin+totp"):
            with self.subTest(factor=factor):
                self.assertEqual(self.bridge("owner", factor).returncode, 0)
                prompt = self.config()["agent"]["system_prompt"]
                self.assertTrue(prompt.startswith("Be brief.\n\n"), prompt)
                self.assertEqual(prompt.count("[hermes-openwrt: owner profile]"), 1)
                self.assertIn("send /unlock in the private chat", prompt)
                self.assertIn("Never ask the owner for a PIN or a code in a message", prompt)
                self.assertNotIn("LuCI", prompt)
        before = (self.home / "config.yaml").read_bytes()
        self.assertEqual(self.bridge("owner", "pin+totp").returncode, 0)
        self.assertEqual((self.home / "config.yaml").read_bytes(), before)
        # Another profile replaces the note, root takes it out, the operator's text comes back.
        self.assertEqual(self.bridge("assistant").returncode, 0)
        prompt = self.config()["agent"]["system_prompt"]
        self.assertNotIn("owner profile", prompt)
        self.assertIn("no terminal", prompt)
        self.assertEqual(self.config()["agent"]["disabled_toolsets"], ["browser", "code_execution", "file", "terminal"])
        self.assertEqual(self.bridge("root").returncode, 0)
        self.assertEqual(self.config()["agent"]["system_prompt"], "Be brief.")
        self.assertEqual(self.config()["agent"]["disabled_toolsets"], ["browser"])
        # A factor that is not one refuses and leaves the file alone.
        before = (self.home / "config.yaml").read_bytes()
        self.assertNotEqual(self.bridge("owner", "sms").returncode, 0)
        self.assertEqual((self.home / "config.yaml").read_bytes(), before)

    def test_mcp_entry_hides_the_unlock_tools_and_adopts_the_earlier_shape(self):
        # The owner proves who they are through openwrt-mcp's mfa_unlock; a model offered it
        # would be asking for a PIN. Upstream's own filter decides what registers.
        url = "http://127.0.0.1:8730/mcp"
        for profile in ("owner", "assistant", "root"):
            with self.subTest(profile=profile):
                (self.home / "config.yaml").unlink(missing_ok=True)
                self.assertEqual(self.bridge(profile, mcp=url).returncode, 0)
                self.assertEqual(self.config()["mcp_servers"]["openwrt"]["tools"], {"exclude": self.HIDDEN})
        code = ("import yaml; from hermes_cli.config import get_config_path; "
                "from tools.mcp.handlers import _make_tool_filter; "
                "entry = yaml.safe_load(get_config_path().read_text())['mcp_servers']['openwrt']; "
                "keep = _make_tool_filter('openwrt', entry); "
                "print(keep('ubus_call'), keep('uci_apply'), keep('mfa_unlock'), keep('mfa_lock'))")
        check = subprocess.run(["python3", "-c", code], env=self.env, check=False, capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertEqual(check.stdout.strip().splitlines()[-1], "True True False False")
        # The entries as releases before the unlock wrote them (no tools key), as 0.21.5-r3 to r9
        # wrote them (the unlock tools only) and as r10 to r12 wrote them (exec and wg_new_client as
        # well, apk_add not yet), pasted by hand, are the package's own shapes: adopted and brought
        # up to date, not refused.
        for earlier in ({}, {"tools": {"exclude": ["mfa_unlock", "mfa_lock"]}},
                        {"tools": {"exclude": ["mfa_unlock", "mfa_lock", "exec", "wg_new_client"]}},
                        {"tools": {"exclude": ["mfa_unlock", "mfa_lock", "exec", "wg_new_client", "apk_add"]}}):
            with self.subTest(earlier=earlier):
                (self.home / "config.yaml").write_text(yaml.safe_dump({"mcp_servers": {"openwrt": dict({
                    "url": url, "headers": {"Authorization": "Bearer ${OPENWRT_MCP_TOKEN}"}}, **earlier)}}))
                result = self.bridge("owner", mcp=url)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.config()["mcp_servers"]["openwrt"]["tools"], {"exclude": self.HIDDEN})
                self.assertTrue(self.config().get("_openwrt_mcp_managed"))

    # What the package-written openwrt entry keeps from the model, in this order, when no package
    # policy is granted (apk_add then hidden too; see test_apk_add_offered_only_when_granted...).
    HIDDEN = ["mfa_unlock", "mfa_lock", "exec", "wg_new_client", "action_list", "action_approve", "action_reject",
              "apk_add"]

    def test_apk_add_offered_only_when_granted_and_the_note_says_how(self):
        # @decided 2026-10-08, paraphrased: packages may be installed from the official OpenWrt feed
        # only, and only when the owner opted in. The init passes what it wrote to openwrt-mcp as
        # HERMES_OPENWRT_PACKAGES; granted, in the owner profile with a factor and the connection
        # there, the model is offered apk_add and told how to use it; anything else hides apk_add
        # like exec, so the model does not reach for a tool it would only be refused.
        url = "http://127.0.0.1:8730/mcp"
        code = ("import yaml; from hermes_cli.config import get_config_path; "
                "from tools.mcp.handlers import _make_tool_filter; "
                "entry = yaml.safe_load(get_config_path().read_text())['mcp_servers']['openwrt']; "
                "keep = _make_tool_filter('openwrt', entry); "
                "print(keep('apk_add'), keep('uci_apply'), keep('exec'), keep('mfa_unlock'))")
        sentences = ("You may install packages with apk_add, from the official OpenWrt feed only",
                     "install only packages the owner asked for",
                     "run apk_add with dry_run first and tell the owner what it would install and how much space",
                     "never suggest enabling another feed")
        env = {k: v for k, v in self.env.items() if k != "HERMES_EPHEMERAL_SYSTEM_PROMPT"}

        def offered():
            check = subprocess.run(["python3", "-c", code], env=self.env, check=False, capture_output=True, text=True)
            self.assertEqual(check.returncode, 0, check.stderr)
            return check.stdout.strip().splitlines()[-1]

        def prompts():
            loaded = subprocess.run(["python3", "-c", "from gateway.run import GatewayRunner; "
                                     "print(GatewayRunner._load_ephemeral_system_prompt())"],
                                    env=env, check=False, capture_output=True, text=True)
            self.assertEqual(loaded.returncode, 0, loaded.stderr)
            config = self.config()
            cron = (config.get("platform_hints") or {}).get("cron") or {}
            return [(config.get("agent") or {}).get("system_prompt") or "", loaded.stdout,
                    cron.get("append", "") if isinstance(cron, dict) else cron]

        # Granted, owner, a factor: offered, and every place the note goes says how.
        for factor in ("pin", "totp", "pin+totp"):
            with self.subTest(factor=factor):
                (self.home / "config.yaml").unlink(missing_ok=True)
                result = self.bridge("owner", factor=factor, mcp=url, packages="granted")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.config()["mcp_servers"]["openwrt"]["tools"]["exclude"],
                                 ["mfa_unlock", "mfa_lock", "exec", "wg_new_client", "action_list", "action_approve",
                                  "action_reject"])
                self.assertEqual(offered(), "True True False False")
                for where in prompts():
                    for sentence in sentences:
                        self.assertIn(sentence, where)
        # A start that changes nothing writes nothing.
        before = (self.home / "config.yaml").read_bytes()
        self.assertEqual(self.bridge("owner", factor="pin+totp", mcp=url, packages="granted").returncode, 0)
        self.assertEqual((self.home / "config.yaml").read_bytes(), before)
        # Off, unset, no factor, another profile, or no connection: hidden, and not a word of it.
        for case, profile, factor, packages, mcp in (
                ("off", "owner", "pin", "off", url), ("unset", "owner", "pin", None, url),
                ("no factor", "owner", "none", "granted", url), ("assistant", "assistant", "pin", "granted", url),
                ("root", "root", "pin", "granted", url), ("admin", "admin", "pin", "granted", url),
                ("no connection", "owner", "pin", "granted", "")):
            with self.subTest(case=case):
                result = self.bridge(profile, factor=factor, mcp=mcp, packages=packages)
                self.assertEqual(result.returncode, 0, result.stderr)
                if mcp:
                    self.assertIn("apk_add", self.config()["mcp_servers"]["openwrt"]["tools"]["exclude"])
                    self.assertEqual(offered().split()[0], "False")
                else:
                    self.assertNotIn("openwrt", self.config().get("mcp_servers") or {})
                for where in prompts():
                    self.assertNotIn("apk_add", where)
                # granted again: offered again, so each of the above was its own condition
                self.assertEqual(self.bridge("owner", factor="pin", mcp=url, packages="granted").returncode, 0)
                self.assertEqual(offered().split()[0], "True")
        # A value the init never passes refuses, and leaves the file as it was.
        before = (self.home / "config.yaml").read_bytes()
        for bad in ("official", "yes", "GRANTED", ""):
            with self.subTest(bad=bad):
                refused = self.bridge("owner", factor="pin", mcp=url, packages=bad)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("HERMES_OPENWRT_PACKAGES", refused.stderr)
                self.assertEqual((self.home / "config.yaml").read_bytes(), before)

    def test_mcp_entry_hides_exec_and_wg_new_client_in_every_profile(self):
        # The agent's client is never granted exec or wg_new_client (invariant 18). Offered them,
        # models reached for them: on a Brume 2 on 2026-10-08 three model setups pinged through
        # exec, were refused, and reported ping as "blocked by policy". Hidden, with the owner note
        # pointing diagnostics at the terminal, one ran the whole diagnosis in 3 model calls.
        url = "http://127.0.0.1:8730/mcp"
        code = ("import yaml; from hermes_cli.config import get_config_path; "
                "from tools.mcp.handlers import _make_tool_filter; "
                "entry = yaml.safe_load(get_config_path().read_text())['mcp_servers']['openwrt']; "
                "keep = _make_tool_filter('openwrt', entry); "
                "print(keep('exec'), keep('wg_new_client'), keep('uci_get'), keep('logread'))")
        for profile in ("owner", "assistant", "root", "admin"):
            with self.subTest(profile=profile):
                (self.home / "config.yaml").unlink(missing_ok=True)
                result = self.bridge(profile, factor="pin", mcp=url)
                self.assertEqual(result.returncode, 0, result.stderr)
                excluded = self.config()["mcp_servers"]["openwrt"]["tools"]["exclude"]
                self.assertIn("exec", excluded)
                self.assertIn("wg_new_client", excluded)
                # Upstream's own filter decides what registers: the two are gone, reads are not.
                check = subprocess.run(["python3", "-c", code], env=self.env, check=False,
                                       capture_output=True, text=True)
                self.assertEqual(check.returncode, 0, check.stderr)
                self.assertEqual(check.stdout.strip().splitlines()[-1], "False False True True")

    def test_mcp_entry_hides_the_approvers_tools_and_lets_the_plugin_tell_the_agent(self):
        # @decided 2026-10-22, paraphrased: a high-impact change waits for the owner's approval, given
        # through a client of the owner's own. action_list, action_approve and action_reject are that
        # client's, and openwrt-mcp refuses them to the agent's; a model offered them would reach for
        # them. action_status and action_withdraw are the agent's own. And the plugin starts the turn
        # that tells the agent the owner's answer, which upstream lets a plugin do only by consent.
        url = "http://127.0.0.1:8730/mcp"
        code = ("import yaml; from hermes_cli.config import get_config_path; "
                "from tools.mcp.handlers import _make_tool_filter; "
                "entry = yaml.safe_load(get_config_path().read_text())['mcp_servers']['openwrt']; "
                "keep = _make_tool_filter('openwrt', entry); "
                "print(keep('action_list'), keep('action_approve'), keep('action_reject'), keep('action_status'), "
                "keep('action_withdraw'), keep('uci_apply'))")
        consent = ("from hermes_cli.plugins_state import _plugin_settings_entry; import yaml; "
                   "from hermes_cli.config import get_config_path; "
                   "print((_plugin_settings_entry(yaml.safe_load(get_config_path().read_text()), 'openwrt-unlock') or {})"
                   ".get('allow_gateway_injection') is True)")

        def run(snippet):
            check = subprocess.run(["python3", "-c", snippet], env=self.env, check=False, capture_output=True, text=True)
            self.assertEqual(check.returncode, 0, check.stderr)
            return check.stdout.strip().splitlines()[-1]
        for profile in ("owner", "assistant", "root"):
            with self.subTest(profile=profile):
                (self.home / "config.yaml").unlink(missing_ok=True)
                result = self.bridge(profile, factor="pin", mcp=url)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(run(code), "False False False True True True")
        # The consent: given in the owner profile, taken back by the others only when this bridge gave
        # it, and the operator's own settings for the plugin kept.
        (self.home / "config.yaml").write_text(yaml.safe_dump(
            {"plugins": {"entries": {"openwrt-unlock": {"settings": {"x": 1}}, "other": {"allow_gateway_injection": True}}}}))
        self.assertEqual(self.bridge("owner", factor="pin", mcp=url).returncode, 0)
        self.assertEqual(run(consent), "True")
        entries = self.config()["plugins"]["entries"]
        self.assertEqual(entries["openwrt-unlock"]["settings"], {"x": 1})
        self.assertEqual(entries["other"], {"allow_gateway_injection": True})
        before = (self.home / "config.yaml").read_bytes()
        self.assertEqual(self.bridge("owner", factor="pin", mcp=url).returncode, 0)
        self.assertEqual((self.home / "config.yaml").read_bytes(), before)
        self.assertEqual(self.bridge("assistant", factor="pin", mcp=url).returncode, 0)
        self.assertEqual(run(consent), "False")
        entries = self.config()["plugins"]["entries"]
        self.assertEqual(entries["openwrt-unlock"], {"settings": {"x": 1}})
        self.assertEqual(entries["other"], {"allow_gateway_injection": True})

    def test_owner_note_says_what_a_held_change_means(self):
        # With someone chosen to approve, the agent is told that HELD means waiting for the owner, not
        # to retry, ask for a code or go around it, and to check and confirm once told it was applied.
        # With nobody, that such a change is refused and where the owner chooses who approves.
        url = "http://127.0.0.1:8730/mcp"
        held = ("Such a call answers HELD with an id", "do not retry it", "do not try another way",
                "confirm it with uci_confirm", "bridge named br-<name> with no ports",
                "/unlock does not approve it, so never tell the owner to send /unlock for it")
        off = ("Nobody is chosen to approve them on this router", "Services -> Hermes Agent -> Security")

        def note(approvals, factor="pin", mcp=url):
            (self.home / "config.yaml").unlink(missing_ok=True)
            env = dict(self.env, HERMES_OPENWRT_FACTOR=factor)
            if approvals is not None:
                env["HERMES_OPENWRT_APPROVALS"] = approvals
            args = ["python3", str(FILES / "set-toolsets.py"), str(self.home), "memory", mcp,
                    "http://127.0.0.1:9/v1", "runtime-model", "owner"]
            result = subprocess.run(args, env=env, check=False, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            config = self.config()
            cron = (config.get("platform_hints") or {}).get("cron") or {}
            return (config.get("agent") or {}).get("system_prompt", ""), cron.get("append", "")
        for where in note("on"):
            for sentence in held:
                self.assertIn(sentence, where)
            self.assertNotIn(off[0], where)
        for where in note("off"):
            for sentence in off:
                self.assertIn(sentence, where)
            self.assertNotIn(held[0], where)
        for case, approvals, factor, mcp in (("unset", None, "pin", url), ("no factor", "on", "none", url),
                                             ("no connection", "on", "pin", "")):
            with self.subTest(case=case):
                for where in note(approvals, factor, mcp):
                    self.assertNotIn("HELD", where)
                    self.assertNotIn(off[0], where)
        bad = subprocess.run(["python3", str(FILES / "set-toolsets.py"), str(self.home), "memory", url,
                              "http://127.0.0.1:9/v1", "runtime-model", "owner"],
                             env=dict(self.env, HERMES_OPENWRT_FACTOR="pin", HERMES_OPENWRT_APPROVALS="maybe"),
                             check=False, capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)

    def test_owner_note_says_the_router_chat_approves(self):
        # With the router's own bot bound (HERMES_OPENWRT_APPROVALS router, 0.21.5-r24): the agent is told
        # to send the owner to the router's chat for /unlock, that a held change went to the router's chat,
        # and to read its outcome with action_status, since no turn tells it; and not that the owner taps
        # Approve under a card in this chat.
        url = "http://127.0.0.1:8730/mcp"
        (self.home / "config.yaml").unlink(missing_ok=True)
        env = dict(self.env, HERMES_OPENWRT_FACTOR="pin+totp", HERMES_OPENWRT_APPROVALS="router")
        result = subprocess.run(["python3", str(FILES / "set-toolsets.py"), str(self.home), "memory", url,
                                 "http://127.0.0.1:9/v1", "runtime-model", "owner"], env=env, check=False,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        prompt = (self.config().get("agent") or {}).get("system_prompt", "")
        # Since 0.21.5-r25: the owner is sent to the card the router sent, Approve and then the PIN and
        # the code, and told /unlock does not approve it (on a Flint 2 the agent sent the owner to
        # /unlock for a held change, 2026-11-08).
        for sentence in ("send /unlock in the router's own chat", "read it with action_status",
                         "Such a call answers HELD with an id", "do not retry it",
                         "A card for this change has come to the router's chat: tap Approve on it and send "
                         "your PIN and the code from your authenticator app.",
                         "/unlock does not approve a held change"):
            self.assertIn(sentence, prompt)
        for sentence in ("Approve button under the card the bot sent", "send /unlock in the private chat with you"):
            self.assertNotIn(sentence, prompt)

    def test_init_restarts_the_agent_when_the_owners_chat_changes(self):
        # openwrt-mcp tells the router with the procd service event openwrt-mcp.owner_bot when the owner's
        # chat is bound or the bot removed (owner_bot_tells_the_router); the init asks procd to restart
        # the agent on it, so the page that set the bot up may be closed. Read from the JSON procd gets.
        script = f'''
. /lib/functions.sh
. /lib/functions/procd.sh
initscript=/etc/init.d/hermes-agent
. {shlex.quote(str(FILES / "hermes-agent.init"))}
_procd_ubus_call() {{ json_dump; }}
procd_open_service hermes-agent /etc/init.d/hermes-agent
procd_close_service
'''
        result = subprocess.run(["sh", "-c", script], text=True, check=False, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        triggers = json.loads(result.stdout).get("triggers", [])
        self.assertIn(["openwrt-mcp.owner_bot", [["run_script", "/etc/init.d/hermes-agent", "restart"]], 1000],
                      triggers, result.stdout)

    def test_owner_client_is_paired_and_the_policies_name_its_approval(self):
        # The owner's client, hermes-<agent>-owner, is paired beside the agent's into a root-only
        # file of its own, and openwrt-mcp's approval section names it; the change policies name the
        # section, which openwrt-mcp requires to exist; a reboot is granted only to wait for approval,
        # and only when someone can approve. All of it read back through openwrt-mcp's own parser.
        config = Path("/etc/config/openwrt-mcp")
        original = config.read_bytes() if config.exists() else None

        def restore():
            if original is None:
                config.unlink(missing_ok=True)
            else:
                config.write_bytes(original)
        self.addCleanup(restore)
        for client in ("hermes-unit", "hermes-unit-owner"):
            self.addCleanup(subprocess.run, ["openwrt-mcp", "unpair", client], capture_output=True)
        config.write_text("config server\n\toption listen '127.0.0.1:8730'\n")
        token, owner = self.home / "unit.token", self.home / "unit-owner.token"

        def agent(approvals):
            script = (f". /lib/functions.sh; . {shlex.quote(str(FILES / 'hermes-agent.init'))}; "
                      f"hermes_mcp_agent unit {shlex.quote(str(token))} pin 20m 3 1h off {approvals}")
            return subprocess.run(["sh", "-c", script], check=False, capture_output=True, text=True)

        def show():
            out = subprocess.run(["uci", "-q", "show", "openwrt-mcp"], check=True, capture_output=True, text=True).stdout
            return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        for approvals in ("on", "off"):
            with self.subTest(approvals=approvals):
                result = agent(approvals)
                self.assertEqual(result.returncode, 0, result.stderr)
                got = show()
                self.assertEqual(got["openwrt-mcp.hermes_unit_approval"], "approval")
                self.assertEqual(got["openwrt-mcp.hermes_unit_approval.client"], "'hermes-unit'")
                self.assertEqual(got["openwrt-mcp.hermes_unit_approval.approver"], "'hermes-unit-owner'")
                self.assertEqual(got["openwrt-mcp.hermes_unit_approval.factor"], "'pin+totp'")
                self.assertEqual(got["openwrt-mcp.hermes_unit_approval.approvals"], "'%s'" % approvals)
                # What keeps the agent's network limits waits for the owner, by name and by selector.
                self.assertEqual(got["openwrt-mcp.hermes_unit_approval.hold"],
                                 "'uci_apply:firewall.hermes_*' 'uci_apply:firewall.@include*'")
                for sect in ("change", "change_ubus"):
                    self.assertEqual(got[f"openwrt-mcp.hermes_unit_{sect}.approval"], "'hermes_unit_approval'")
                if approvals == "on":
                    self.assertEqual(got["openwrt-mcp.hermes_unit_hold.scopes"], "'system.reboot'")
                    self.assertEqual(got["openwrt-mcp.hermes_unit_hold.hold"], "'1'")
                    self.assertNotIn("openwrt-mcp.hermes_unit_hold.mfa_tools", got)
                else:
                    self.assertNotIn("openwrt-mcp.hermes_unit_hold", got)
                policies = subprocess.run(["openwrt-mcp", "policies"], check=False, capture_output=True, text=True)
                self.assertEqual(policies.returncode, 0, policies.stderr)
                self.assertTrue(owner.exists() and owner.read_text().strip(), "no owner's token")
                self.assertEqual(owner.stat().st_mode & 0o777, 0o600)
                self.assertNotEqual(owner.read_bytes(), token.read_bytes())
                clients = subprocess.run(["openwrt-mcp", "clients"], check=True, capture_output=True, text=True).stdout.split()
                self.assertIn("hermes-unit-owner", clients)
        # A start that changes nothing writes nothing, and keeps both tokens.
        first = (token.read_bytes(), owner.read_bytes())
        before, inode = config.read_bytes(), config.stat().st_ino
        self.assertEqual(agent("off").returncode, 0)
        self.assertEqual((config.read_bytes(), config.stat().st_ino), (before, inode))
        self.assertEqual((token.read_bytes(), owner.read_bytes()), first)

    def test_wrapper_hands_the_owner_token_to_the_gateway_alone(self):
        # The owner's token goes to the gateway's own exec, for the plugin, and to nothing the wrapper
        # runs before it as the agent's user; procd holds only its path, which the gateway never sees.
        endpoint = "http://127.0.0.1:9/v1"
        self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
        seen = {}
        for name in ("hermes-set-toolsets", "hermes-runtime-check"):
            helper = Path("/usr/libexec") / name
            original = helper.read_bytes()
            self.addCleanup(helper.write_bytes, original)
            marker = self.home / f"{name}.env"
            seen[name] = marker
            helper.write_text(f"import os\nopen({str(marker)!r}, 'w').write(repr(sorted(os.environ)))\n")
        cli = Path("/usr/bin/hermes")
        original = cli.read_bytes()
        self.addCleanup(cli.write_bytes, original)
        # -S: what the wrapper hands over, before the gateway's own sitecustomize takes the owner's token.
        cli.write_text("#!/bin/sh\nexec python3 -S -c 'import json,os; print(json.dumps(dict(os.environ)))'\n")
        key, mcp, owner = self.home / "key", self.home / "mcp", self.home / "owner"
        key.write_text("provider-runtime-canary")
        mcp.write_text("agent-runtime-canary")
        owner.write_text("owner-runtime-canary")
        env = dict(self.env, HERMES_OPENWRT_TOOLSETS="memory", HERMES_OPENWRT_MCP_URL="http://127.0.0.1:8730/mcp",
                   HERMES_MCP_TOKEN_FILE=str(mcp), HERMES_MCP_OWNER_TOKEN_FILE=str(owner),
                   HERMES_MEM_MAX_MB="0", OPENAI_BASE_URL=endpoint, HERMES_MODEL="runtime-model")
        result = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key)], env=env, check=False,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        child = gateway_json(result.stdout)
        self.assertEqual(child.get("OPENWRT_MCP_OWNER_TOKEN"), "owner-runtime-canary")
        self.assertEqual(child.get("OPENWRT_MCP_TOKEN"), "agent-runtime-canary")
        self.assertNotIn("HERMES_MCP_OWNER_TOKEN_FILE", child)
        for name, marker in seen.items():
            self.assertNotIn("OPENWRT_MCP_OWNER_TOKEN", marker.read_text(), f"{name} was handed the owner's token")
        # The gateway's sitecustomize takes it out of the environment before upstream runs, so nothing
        # the gateway starts inherits it, and gives it to the plugin once.
        boot = subprocess.run(["python3", "-c", "import json, os, subprocess, sitecustomize as s; print(json.dumps({"
                               "'env': 'OPENWRT_MCP_OWNER_TOKEN' in os.environ, 'child': subprocess.run(['sh', '-c', 'env'], "
                               "capture_output=True, text=True).stdout.count('owner-runtime-canary'), "
                               "'first': s.take_owner_token(), 'second': s.take_owner_token()}))"],
                              env=dict(self.env, PYTHONPATH="/usr/lib/hermes-agent/gateway-boot",
                                       OPENWRT_MCP_OWNER_TOKEN="owner-runtime-canary"),
                              check=False, capture_output=True, text=True)
        self.assertEqual(boot.returncode, 0, boot.stderr)
        self.assertEqual(json.loads(boot.stdout.strip().splitlines()[-1]),
                         {"env": False, "child": 0, "first": "owner-runtime-canary", "second": ""})
        # Another profile has no unlock plugin, so its gateway is not handed the token, though the
        # file a router keeps from the owner profile is there.
        other = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key)],
                               env=dict(env, HERMES_OPENWRT_PROFILE="assistant"), check=False,
                               capture_output=True, text=True)
        self.assertEqual(other.returncode, 0, other.stderr)
        self.assertNotIn("OPENWRT_MCP_OWNER_TOKEN", gateway_json(other.stdout))
        self.assertNotIn("owner MCP token file", other.stderr)
        # Missing, the gateway still starts, with one line, and no owner's token.
        owner.unlink()
        result = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key)], env=env, check=False,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("OPENWRT_MCP_OWNER_TOKEN", gateway_json(result.stdout))
        self.assertEqual(result.stderr.count("owner MCP token file"), 1, result.stderr)

    def test_plugin_takes_the_owner_token_and_answers_from_the_daemons_words(self):
        # The plugin takes the owner's token out of the environment as it registers, so a process a
        # tool starts later does not inherit it; it asks openwrt-mcp with that token, never the
        # agent's; and what it says to the owner and the agent comes from the daemon's answer.
        probe = r"""
import json, os, subprocess, openwrt_unlock as u
class Ctx:
    def __getattr__(self, name):
        return lambda *a, **k: None
u.register(Ctx())
print(json.dumps({
    "env": "OPENWRT_MCP_OWNER_TOKEN" in os.environ,
    "kept": u._OWNER_TOKEN,
    "child": subprocess.run(["sh", "-c", "env"], capture_output=True, text=True).stdout.count("OWNER-TOKEN-CANARY"),
}))
sent = []
u._post = lambda url, token, body, session=None, timeout=25.0: (sent.append(token) or ({"result": {"content": [{"text": "ok"}]}}, "sid"))
u._close = lambda *a: None
u.call_tool("action_list", {})
print(json.dumps({"tokens": sorted(set(sent))}))
print(json.dumps([u.classify(t, "pin", a) for t, a in (("/approve kqwpt", False), ("/reject KQWPT x", False),
    ("73918260 123456", True), ("73918260 123456", False), ("/approve", False))]))
print(json.dumps([u.approve_answer(*r) for r in ((True, "Applied KQWPT.\nApplied 7 change(s)", False),
    (True, "refused: the hash is not that of KQWPT's card", True), (True, "refused: the router's configuration has changed since KQWPT was checked", True),
    (True, "invalid credentials", True), (False, "", False))]))
print(json.dumps(u._turn_for({"id": "KQWPT", "status": "applied", "headline": "OPENS THE ROUTER TO THE INTERNET: tcp 2222",
    "result": 'Applied 7 change(s).\nROLLBACK ARMED: this reverts automatically at 2026-10-22T12:41:00Z (in 5m0s) unless you call\n  uci_confirm {"token": "TOKEN123"}\n'})))
print(json.dumps(u._turn_for({"id": "KQWPT", "status": "rejected"})))
"""
        result = subprocess.run(["python3", "-c", probe], check=False, capture_output=True, text=True,
                                env=dict(self.env, OPENWRT_MCP_OWNER_TOKEN="OWNER-TOKEN-CANARY", OPENWRT_MCP_TOKEN="AGENT-TOKEN",
                                         HERMES_OPENWRT_UNLOCK_URL="http://127.0.0.1:9/mcp"))
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = [json.loads(line) for line in result.stdout.strip().splitlines()[-6:]]
        self.assertEqual(lines[0], {"env": False, "kept": "OWNER-TOKEN-CANARY", "child": 0})
        self.assertEqual(lines[1], {"tokens": ["OWNER-TOKEN-CANARY"]})
        self.assertEqual(lines[2], [["approve", "KQWPT"], ["reject", "KQWPT"], ["approve_factor", "73918260 123456"],
                                    ["bare", "73918260 123456"], ["approve", ""]])
        self.assertEqual(lines[3][0], "Approved and applied.")
        self.assertIn("no longer the change that waits", lines[3][1])
        self.assertIn("configuration changed since", lines[3][2])
        self.assertEqual(lines[3][3], "Refused. Nothing was approved.")
        self.assertIn("could not reach", lines[3][4])
        self.assertIn("uci_confirm with token TOKEN123", lines[4])
        self.assertIn("2026-10-22T12:41:00Z", lines[4])
        self.assertIn("rejected KQWPT", lines[5])

    def test_card_waits_through_an_approval_in_progress(self):
        # openwrt-mcp lists a change as approving while an approval runs and as held again when the try
        # is refused. Neither is an outcome: the card stays one that can be approved, and the agent is
        # told only the outcome, once, in the session the change was proposed from. Once there is an
        # outcome, withdrawn included, the plugin keeps neither the card nor the session, so a router up
        # for months does not grow them at six proposals an hour.
        probe = r"""
import asyncio, json, openwrt_unlock as u
class Msg:
    chat_id, message_id = 1, 7
class Bot:
    edits = []
    async def send_message(self, **k):
        return Msg()
    async def edit_message_text(self, **k):
        Bot.edits.append(k["text"].split("\n\n")[-1])
told = []
class Ctx:
    def inject_message(self, text, session_key=None):
        told.append([session_key, text[:40]])
        return True
u._BOT, u._CTX, u._approver, u._keyboard = Bot(), Ctx(), (lambda: "1"), (lambda a: None)
u._sessions["KQWPT"] = "chat-session"
rec = {"id": "KQWPT", "hash": "a" * 64, "card": "CARD", "headline": "OPENS THE ROUTER TO THE INTERNET: tcp 2222"}
seen = []
async def run():
    for status in ("held", "approving", "held", "approving", "applied"):
        extra = {"result": 'Applied.\n  uci_confirm {"token": "T1"}'} if status == "applied" else {}
        await u._show(dict(rec, status=status, **extra))
        seen.append(u._cards.get("KQWPT", {}).get("shown", "gone"))
    u._sessions["WTHDR"] = "other-session"
    for status in ("held", "withdrawn"):
        await u._show(dict(rec, id="WTHDR", status=status))
    # A status that is neither held nor an outcome (one a later openwrt-mcp might add) keeps the card
    # and the session, so the outcome after it is still shown and told.
    u._sessions["LATER"] = "third-session"
    for status in ("held", "paused", "rejected"):
        extra = {}
        await u._show(dict(rec, id="LATER", status=status))
asyncio.run(run())
print(json.dumps({"seen": seen, "edits": Bot.edits, "told": told, "kept": sorted(u._cards) + sorted(u._sessions)}))
"""
        result = subprocess.run(["python3", "-c", probe], check=False, capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        got = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(got["seen"], ["held", "held", "held", "held", "gone"])
        self.assertEqual(got["edits"], ["Approved and applied.", "Withdrawn by the agent. Nothing was applied.",
                                        "Rejected. Nothing was applied."])
        self.assertEqual(got["kept"], [])
        self.assertEqual(got["told"], [["chat-session", "[The owner approved KQWPT and it was app"],
                                       ["third-session", "[The owner rejected LATER; it was not ap"]])

    TRIES_PROBE = r"""
import asyncio, json, openwrt_unlock as u
sent = []
class Bot:
    failing = 0
    async def send_message(self, **k):
        if Bot.failing:
            Bot.failing -= 1
            raise OSError("telegram is away")
        sent.append([k["chat_id"], k["text"]])
u._BOT = Bot()
UNTIL = "2026-11-07T19:30:00Z"
def row(failures, delay=True, refused=0, persisted=True, client="hermes-main", until=UNTIL):
    r = {"client": client, "failures": failures, "limit": 5, "refused": refused, "persisted": persisted}
    if delay:
        r["locked_out_until"] = until
    return r
async def poll(*rows):
    before = len(sent)
    for r in rows:
        await u._watch_tries([r])
    return len(sent) - before
async def tried(who=1, meanwhile=None, answer=(True, "refused: the PIN is wrong", True)):
    loop = asyncio.get_running_loop()
    def call(tool, args, token=None):
        if meanwhile is not None:
            asyncio.run_coroutine_threadsafe(meanwhile(), loop).result()
        return answer
    u.call_tool = call
    async def delete():
        return True
    async def send(text):
        pass
    await u.dispatch(("unlock", "73918260"), user_id=who, chat_id=who, private=True, delete=delete, send=send)
"""

    def test_owner_told_of_tries_by_someone_else_once_per_delay(self):
        # openwrt-mcp counts every try on the owner's client, and a stolen token and the owner's thumb
        # look the same to it. What tells them apart is here: the plugin carried the owner's own. So
        # what it did not carry is someone else's, and the owner hears of it once per delay, from the
        # listing the plugin already asks for: no step, and nothing for a typo of the owner's own.
        probe = self.TRIES_PROBE + r"""
async def run():
    out = {}
    out["under the limit"] = await poll(row(1, False), row(4, False))
    out["a delay begins"] = await poll(row(5))
    out["the same delay"] = await poll(row(5), row(5, refused=3), row(5, refused=9))
    out["the next delay"] = await poll(row(6))
    out["that delay over"] = await poll(row(6, False))
    out["another client"] = await poll(row(7, client="hermes-other"))
    out["cleared"] = await poll(row(0, False))
    out["begins again"] = await poll(row(5))
    await poll(row(0, False))
    own = 0
    for n in range(1, 6):
        await tried()
        own += await poll(row(n, n == 5))
    out["the owner's own five"] = own
    out["refused in the owner's delay"] = await poll(row(5, refused=2), row(5, refused=4))
    await poll(row(0, False))
    # The listing can land while a try of the owner's is on its way back: the daemon has counted it
    # and the plugin has not heard. It waits for the answer, and the try is the owner's.
    for n in range(1, 5):
        await tried()
        await poll(row(n, False))
    race = []
    async def meanwhile():
        race.append(await poll(row(5)))
    await tried(meanwhile=meanwhile)
    out["in flight"] = race[0] + await poll(row(5))
    await poll(row(0, False))
    # Two of five by someone else: the owner hears of the two.
    for n in range(1, 4):
        await tried()
        await poll(row(n, False))
    await poll(row(4, False))
    mixed = len(sent)
    out["mixed"] = await poll(row(5))
    out["mixed text"] = sent[mixed][1]
    await poll(row(0, False))
    # Cleared between two listings: the owner's tries after that are the owner's, whatever came before.
    await poll(row(5))
    for n in (1, 2):
        await tried()
    out["cleared between listings"] = await poll(row(2, False))
    for n in (3, 4, 5, 6):
        await tried()
        out["cleared between listings"] += await poll(row(n, n > 4))
    await poll(row(0, False))
    # A right answer clears the count, and what the owner carried goes with it.
    await tried(answer=(True, "Unlocked until 2026-11-07T19:45:00Z", False))
    out["after a success"] = await poll(row(0, False), row(5))
    await poll(row(0, False))
    # Another allowed id's tries are not the approver's own.
    for n in range(1, 6):
        await tried(who=2)
    out["another allowed id"] = await poll(row(5))
    await poll(row(0, False))
    # A count the disk would not take, and a send that fails: told at the next listing, once.
    Bot.failing = 1
    failed = len(sent)
    out["send failed"] = await poll(row(5, persisted=False))
    out["sent after"] = await poll(row(5, persisted=False), row(5, persisted=False))
    out["unsaved text"] = sent[failed][1]
    await poll(row(0, False))
    # Nothing it cannot read counts as a try, and no text of the listing reaches the owner.
    out["not numbers"] = await poll({"client": "hermes-main", "failures": "7", "limit": 5, "refused": 0, "locked_out_until": UNTIL},
                                    {"client": "hermes-main", "failures": True, "limit": 5, "refused": 0, "locked_out_until": UNTIL}, "x", None)
    hostile = len(sent)
    out["hostile"] = await poll(row(5, until="73918260"))
    out["hostile text"] = sent[hostile][1]
    out["all"] = sent
    print(json.dumps(out))
asyncio.run(run())
"""
        result = subprocess.run(["python3", "-c", probe], check=False, capture_output=True, text=True,
                                env=dict(self.env, TELEGRAM_ALLOWED_USERS="1,2", HERMES_OPENWRT_FACTOR="pin",
                                         HERMES_OPENWRT_APPROVALS="on", HERMES_OPENWRT_APPROVER_ID="1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        got = json.loads(result.stdout.strip().splitlines()[-1])
        for name, want in (("under the limit", 0), ("a delay begins", 1), ("the same delay", 0), ("the next delay", 1),
                           ("that delay over", 0), ("another client", 0), ("cleared", 0), ("begins again", 1),
                           ("the owner's own five", 0), ("refused in the owner's delay", 1), ("in flight", 0),
                           ("mixed", 1), ("cleared between listings", 0), ("after a success", 1), ("another allowed id", 1), ("send failed", 0),
                           ("sent after", 1), ("not numbers", 0), ("hostile", 1)):
            self.assertEqual(got[name], want, name)
        self.assertIn("did not come from this chat: 2.", got["mixed text"])
        self.assertIn("Wrong tries in a row: 5, limit: 5.", got["mixed text"])
        self.assertIn("openwrt-mcp mfa reset hermes-main", got["mixed text"])
        self.assertRegex(got["mixed text"], r"closed until \d\d:\d\d")
        self.assertIn("could not save", got["unsaved text"])
        self.assertNotIn("could not save", got["mixed text"])
        self.assertNotIn("73918260", got["hostile text"])
        self.assertIn("closed for a while", got["hostile text"])
        # To the approver alone, and never the PIN that was typed in the chat.
        self.assertEqual({chat for chat, _ in got["all"]}, {1})
        for _, text in got["all"]:
            self.assertNotIn("73918260", text)

    def test_owner_told_with_no_approver_and_in_the_language_set(self):
        # With several ids allowed and no approver there is nobody to approve, and approvals are off,
        # but someone is still trying: the allowed ids are told, from the same listing, and a try any
        # of them made is their own. The words follow upstream's language, display.language in the
        # agent's config.yaml or HERMES_LANGUAGE, and a language the plugin has no words for reads English.
        probe = self.TRIES_PROBE + r"""
class Stop(BaseException):
    pass
listings, shown = [], []
async def show(a):
    shown.append(a)
u._show = show
u.call_tool = lambda tool, args, token=None: (listings.append(tool) or (True, json.dumps({"actions": [{"client": "hermes-main", "id": "KQWPT"}], "throttle": [row(5)]}), False))
async def stop(_seconds):
    raise Stop()
real_sleep, u.asyncio.sleep = u.asyncio.sleep, stop
async def run():
    try:
        await u._poll_forever()
    except Stop:
        pass
    u.asyncio.sleep = real_sleep
    await poll(row(0, False))
    print(json.dumps({"listings": listings, "shown": len(shown), "sent": sent, "language": u._language()}))
asyncio.run(run())
"""
        env = dict(self.env, TELEGRAM_ALLOWED_USERS="2,1", HERMES_OPENWRT_FACTOR="pin", HERMES_OPENWRT_APPROVALS="off")
        env.pop("HERMES_LANGUAGE", None)
        config = self.home / "config.yaml"
        for setting, language, words in (({}, "en", "Someone else tried"),
                                         ({"display": {"language": "uk"}}, "uk", "Хтось інший"),
                                         ({"display": {"language": "de"}}, "de", "Jemand anderes"),
                                         ({"display": {"language": "es"}}, "es", "Otra persona"),
                                         ({"display": {"language": "fr"}}, "fr", "Quelqu'un d'autre"),
                                         ({"display": {"language": "ja"}}, "ja", "Someone else tried")):
            with self.subTest(language=setting):
                config.write_text(yaml.safe_dump(setting))
                result = subprocess.run(["python3", "-c", probe], check=False, capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                got = json.loads(result.stdout.strip().splitlines()[-1])
                self.assertEqual(got["language"], language)
                self.assertEqual(got["listings"], ["action_list"])
                self.assertEqual(got["shown"], 0)
                self.assertEqual([chat for chat, _ in got["sent"]], [1, 2])
                self.assertIn(words, got["sent"][0][1])
                self.assertRegex(got["sent"][0][1], r"\d\d:\d\d")
                self.assertIn("openwrt-mcp mfa reset hermes-main", got["sent"][0][1])
        result = subprocess.run(["python3", "-c", probe], check=False, capture_output=True, text=True,
                                env=dict(env, HERMES_LANGUAGE="uk"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Хтось інший", json.loads(result.stdout.strip().splitlines()[-1])["sent"][0][1])

    def test_a_bare_pin_while_a_change_waits_is_not_an_unlock(self):
        # On a Flint 2 on 2026-10-22 the owner, meaning to approve a held change, sent the PIN with no
        # approval asked for, and it opened the unlock window instead, three times. While a change
        # waits for the approver, a bare PIN, or a PIN and a code, is deleted and answered with what
        # waits and how to approve it: nothing is tried and nothing counted. /unlock with the PIN still
        # unlocks, and with nothing waiting a bare PIN unlocks as before.
        probe = r"""
import asyncio, json, openwrt_unlock as u
calls, sent = [], []
u.call_tool = lambda tool, args, token=None: (calls.append(tool) or (True, "Unlocked until 2026-10-22T22:00:00Z", False))
u._approvals_on, u._approver = (lambda: True), (lambda: "1")
u._cards["KQWPT"] = {"hash": "a" * 64, "headline": "OPENS THE ROUTER TO THE INTERNET: tcp 2222", "shown": "held",
                     "chat": 1, "message": 7, "card": "CARD"}
async def delete():
    return True
async def send(text):
    sent.append(text)
async def run():
    for text in ("1234", "1234 567890", "/unlock 1234"):
        await u.dispatch(u.classify(text, "pin", u._approving(1)), user_id=1, chat_id=1, private=True,
                         delete=delete, send=send)
    u._cards.clear()
    await u.dispatch(u.classify("1234", "pin", u._approving(1)), user_id=1, chat_id=1, private=True,
                     delete=delete, send=send)
asyncio.run(run())
print(json.dumps({"calls": calls, "sent": sent}))
"""
        result = subprocess.run(["python3", "-c", probe], check=False, capture_output=True, text=True,
                                env=dict(self.env, TELEGRAM_ALLOWED_USERS="1", HERMES_OPENWRT_FACTOR="pin"))
        self.assertEqual(result.returncode, 0, result.stderr)
        got = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(got["calls"], ["mfa_unlock", "mfa_unlock"])
        for answer in got["sent"][:2]:
            self.assertIn("KQWPT", answer)
            self.assertIn("OPENS THE ROUTER TO THE INTERNET: tcp 2222", answer)
            self.assertIn("/approve KQWPT", answer)
            self.assertIn("/unlock", answer)
            self.assertNotIn("Changes are open", answer)
        self.assertTrue(got["sent"][2].startswith("Changes are open"), got["sent"][2])
        self.assertTrue(got["sent"][3].startswith("Changes are open"), got["sent"][3])

    def test_tool_search_is_off_unless_the_operator_set_it(self):
        # Upstream defers every MCP tool behind tool_search by default, and on routers on
        # 2026-10-08 models never searched: they never saw openwrt-mcp's tools and looped on
        # `uci` in the terminal. With tools.tool_search.enabled 'off' the agent called
        # mcp__openwrt__uci_apply. Upstream's own loader is what reads it here.
        code = ("from tools.deferral import load_config, should_activate; c = load_config(); "
                "print(c.enabled, should_activate(c, 1000, 128000))")

        def upstream():
            check = subprocess.run(["python3", "-c", code], env=self.env, check=False,
                                   capture_output=True, text=True)
            self.assertEqual(check.returncode, 0, check.stderr)
            return check.stdout.strip().splitlines()[-1]

        for profile in ("owner", "assistant", "root", "admin"):
            with self.subTest(profile=profile):
                (self.home / "config.yaml").unlink(missing_ok=True)
                result = self.bridge(profile, factor="pin", mcp="http://127.0.0.1:8730/mcp")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.config()["tools"]["tool_search"], {"enabled": "off"})
                self.assertEqual(upstream(), "off False")
                # A start that changes nothing changes nothing.
                before = (self.home / "config.yaml").read_bytes()
                self.assertEqual(self.bridge(profile, factor="pin", mcp="http://127.0.0.1:8730/mcp").returncode, 0)
                self.assertEqual((self.home / "config.yaml").read_bytes(), before)
        # The operator's own settings beside it are kept; their own value, either form, wins.
        (self.home / "config.yaml").write_text(yaml.safe_dump(
            {"tools": {"tool_search": {"threshold_pct": 7}, "other": 1}}))
        self.assertEqual(self.bridge("owner", factor="pin").returncode, 0)
        self.assertEqual(self.config()["tools"], {"tool_search": {"threshold_pct": 7, "enabled": "off"}, "other": 1})
        for theirs, seen in (({"enabled": "on"}, "on True"), ({"enabled": "auto"}, "auto True"),
                             (True, "auto True"), (False, "off False")):
            with self.subTest(theirs=theirs):
                (self.home / "config.yaml").write_text(yaml.safe_dump({"tools": {"tool_search": theirs}}))
                self.assertEqual(self.bridge("owner", factor="pin").returncode, 0)
                self.assertEqual(self.config()["tools"]["tool_search"], theirs)
                self.assertEqual(upstream(), seen)
        # Callers that predate profiles leave it alone, as they do the note and the plugin.
        (self.home / "config.yaml").unlink()
        self.assertEqual(self.configure().returncode, 0)
        self.assertNotIn("tools", self.config())
        # A tools key that is not a mapping refuses and leaves the file as it was.
        (self.home / "config.yaml").write_text("tools: 7\n")
        self.assertNotEqual(self.bridge("owner", factor="pin").returncode, 0)
        self.assertEqual((self.home / "config.yaml").read_text(), "tools: 7\n")

    def test_owner_note_teaches_section_names_port_forwards_and_reading_back(self):
        # Measured need, 2026-10-08: gpt-4o-mini named a section "hermes-test" three times and got
        # "uci: Invalid argument", then wrote a firewall `rule` with target ACCEPT and told the owner
        # the port was forwarded. And models that saw openwrt-mcp's exec pinged through it instead of
        # their own terminal. The owner note says all three, whatever the factor, and the gateway
        # loads it as its system prompt.
        sentences = ("use your own terminal", "never ask the owner to widen it",
                     "A UCI section name holds only letters, digits and underscores",
                     "`name` option",
                     "A port forward is a firewall section of type redirect (DNAT), not a rule",
                     "read it back with uci_get",
                     "tell the owner only what the router actually holds",
                     # since r15 the terminal runs in a sandbox without the router's settings, log
                     # and services; the note sends the agent to the openwrt tools for those
                     "Your terminal runs in a sandbox with no /etc/config, /var or ubus")
        env = {k: v for k, v in self.env.items() if k != "HERMES_EPHEMERAL_SYSTEM_PROMPT"}
        for factor in ("none", "pin", "totp", "pin+totp"):
            with self.subTest(factor=factor):
                (self.home / "config.yaml").unlink(missing_ok=True)
                self.assertEqual(self.bridge("owner", factor=factor).returncode, 0)
                prompt = self.config()["agent"]["system_prompt"]
                loaded = subprocess.run(["python3", "-c", "from gateway.run import GatewayRunner; "
                                         "print(GatewayRunner._load_ephemeral_system_prompt())"],
                                        env=env, check=False, capture_output=True, text=True)
                self.assertEqual(loaded.returncode, 0, loaded.stderr)
                for sentence in sentences:
                    self.assertIn(sentence, prompt)
                    self.assertIn(sentence, loaded.stdout)
        # The other profiles do not carry it: assistant has no terminal and root has no note.
        for other in ("assistant", "root"):
            self.assertEqual(self.bridge(other).returncode, 0)
            self.assertNotIn("port forward", self.config().get("agent", {}).get("system_prompt") or "")

    # What upstream sends as the system prompt for each kind of agent, built by upstream's own code:
    # a scheduled job's agent as cron/scheduler.py constructs it (_construct_cron_agent, no ephemeral
    # prompt, SOUL.md loaded), and a chat's agent as gateway/run_turn_runner.py does (the ephemeral
    # prompt GatewayRunner reads, SOUL.md loaded). What a request carries is the built prompt and
    # then the ephemeral one, joined as agent/turn_context.py joins them.
    AGENT_PROMPTS = r'''
import json
from run_agent import AIAgent
from cron.scheduler import _construct_cron_agent, _CronAgentSetup
from gateway.run import GatewayRunner
from hermes_cli.config import load_config

def sent(agent):
    built = agent._build_system_prompt(None)
    extra = agent.ephemeral_system_prompt
    return (built + "\n\n" + extra).strip() if extra else built

runtime = {"api_key": "synthetic", "base_url": "http://127.0.0.1:9/v1", "provider": "custom",
           "api_mode": "chat_completions"}
setup = _CronAgentSetup(model="runtime-model", runtime=dict(runtime))
cron = _construct_cron_agent(AIAgent, {"id": "unit"}, load_config(), setup, workdir=None,
                             session_id="cron_unit_20261009_000000", session_db=None)
ephemeral = GatewayRunner._load_ephemeral_system_prompt()
chat = AIAgent(model="runtime-model", quiet_mode=True, ephemeral_system_prompt=ephemeral or None,
               platform="telegram", skip_context_files=False, load_soul_identity=True,
               session_id="chat_unit", **runtime)
print(json.dumps({"cron": sent(cron), "chat": sent(chat), "cron_platform": cron.platform}))
'''

    def agent_prompts(self):
        env = {k: v for k, v in self.env.items() if k != "HERMES_EPHEMERAL_SYSTEM_PROMPT"}
        built = subprocess.run(["python3", "-c", self.AGENT_PROMPTS], env=env, check=False,
                               capture_output=True, text=True, cwd=str(self.home))
        self.assertEqual(built.returncode, 0, built.stdout[-2000:] + built.stderr[-4000:])
        prompts = json.loads(built.stdout.strip().splitlines()[-1])
        self.assertEqual(prompts.pop("cron_platform"), "cron")
        return prompts

    def test_profile_note_reaches_scheduled_jobs_and_a_chat_once(self):
        # Measured 2026-10-09 on a Flint 2 running r11: upstream builds a scheduled job's agent with
        # no ephemeral system prompt, so agent.system_prompt, where the note lived, never reached
        # one. Asked in a one-off job why the internet was slow, two models never pinged: the line
        # sending diagnostics to the terminal was not there, nor any other line of the note. With
        # the note in that agent's prompt, the same job pinged. A chat must still get it once.
        owner = ("[hermes-openwrt: owner profile]", "use your own terminal", "never ask the owner to widen it",
                 "A UCI section name holds only letters, digits and underscores",
                 "A port forward is a firewall section of type redirect (DNAT), not a rule",
                 "read it back with uci_get")
        notes = {("owner", "none"): owner + ("Services -> Hermes Agent -> Security",),
                 ("owner", "pin"): owner + ("send /unlock in the private chat",),
                 ("assistant", "pin"): ("[hermes-openwrt: assistant profile]", "no terminal")}
        # The operator's own text in all three places upstream reads it from: the chat's prompt,
        # what they add for scheduled jobs (a bare string is upstream's shorthand for append) and
        # SOUL.md, whose bytes the bridge never touches.
        soul = "You are the house router's helper.\n"
        (self.home / "SOUL.md").write_text(soul)
        (self.home / "config.yaml").write_text(yaml.safe_dump(
            {"agent": {"system_prompt": "Be brief."}, "platform_hints": {"cron": "Report in one line."}}))
        for (profile, factor), sentences in notes.items():
            with self.subTest(profile=profile, factor=factor):
                result = self.bridge(profile, factor=factor)
                self.assertEqual(result.returncode, 0, result.stderr)
                prompts = self.agent_prompts()
                for sentence in sentences:
                    self.assertEqual(prompts["cron"].count(sentence), 1, f"scheduled job: {sentence}")
                    self.assertEqual(prompts["chat"].count(sentence), 1, f"chat: {sentence}")
                self.assertIn("Report in one line.", prompts["cron"])
                self.assertIn("Be brief.", prompts["chat"])
                for kind in ("cron", "chat"):
                    self.assertIn("house router's helper", prompts[kind])
                hint = self.config()["platform_hints"]["cron"]
                self.assertTrue(hint.startswith("Report in one line.\n\n[hermes-openwrt: "), hint)
                self.assertEqual((self.home / "SOUL.md").read_text(), soul)
                before = (self.home / "config.yaml").read_bytes()
                self.assertEqual(self.bridge(profile, factor=factor).returncode, 0)
                self.assertEqual((self.home / "config.yaml").read_bytes(), before, "a second start rewrote it")
        # root has no note: none reaches either agent, and the operator's text comes back exactly.
        self.assertEqual(self.bridge("root").returncode, 0)
        prompts = self.agent_prompts()
        for kind in ("cron", "chat"):
            self.assertNotIn("[hermes-openwrt:", prompts[kind])
        self.assertEqual(self.config()["platform_hints"], {"cron": "Report in one line."})
        self.assertEqual(self.config()["agent"]["system_prompt"], "Be brief.")
        self.assertEqual((self.home / "SOUL.md").read_text(), soul)
        # From nothing and back to nothing; the operator's own replace and whitespace kept as written.
        (self.home / "config.yaml").write_text("{}\n")
        self.assertEqual(self.bridge("owner", factor="pin").returncode, 0)
        self.assertIn("use your own terminal", self.config()["platform_hints"]["cron"]["append"])
        self.assertEqual(self.bridge("root").returncode, 0)
        self.assertNotIn("platform_hints", self.config())
        theirs = {"replace": "Scheduled run.", "append": "  Mine.\n"}
        (self.home / "config.yaml").write_text(yaml.safe_dump({"platform_hints": {"cron": theirs, "slack": "x"}}))
        self.assertEqual(self.bridge("assistant").returncode, 0)
        spec = self.config()["platform_hints"]["cron"]
        self.assertEqual(spec["replace"], "Scheduled run.")
        self.assertTrue(spec["append"].startswith("  Mine.\n\n\n[hermes-openwrt: assistant profile]"), spec)
        self.assertEqual(self.bridge("root").returncode, 0)
        self.assertEqual(self.config()["platform_hints"], {"cron": theirs, "slack": "x"})
        # A note left unterminated, or a setting that is not text, refuses and leaves the file alone.
        for content in (yaml.safe_dump({"platform_hints": {"cron": "Mine.\n\n[hermes-openwrt: owner profile]\ncut"}}),
                        yaml.safe_dump({"platform_hints": {"cron": {"append": "[hermes-openwrt: assistant profile]"}}}),
                        yaml.safe_dump({"platform_hints": {"cron": 7}}),
                        yaml.safe_dump({"platform_hints": ["cron"]})):
            with self.subTest(content=content):
                (self.home / "config.yaml").write_text(content)
                refused = self.bridge("owner", factor="pin")
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("platform_hints", refused.stderr)
                self.assertEqual((self.home / "config.yaml").read_text(), content)

    def test_config_written_by_root_takes_the_data_dir_owner(self):
        # A root-owned config.yaml is one the gateway, which is hermes, cannot update.
        self.assertEqual(self.configure().returncode, 0)
        hermes = pwd.getpwnam("hermes")
        stat = (self.home / "config.yaml").stat()
        self.assertEqual((stat.st_uid, stat.st_gid), (hermes.pw_uid, hermes.pw_gid))
        read = subprocess.run(DROP + ["hermes", "python3", "-c", f"print(len(open('{self.home}/config.yaml').read()))"],
                              check=False, capture_output=True, text=True)
        self.assertEqual(read.returncode, 0, read.stderr)

    def test_hermes_drop_gives_up_root_and_refuses_what_it_cannot_do(self):
        hermes = pwd.getpwnam("hermes")
        probe = ("import os\nprint(os.getresuid(), os.getresgid(), os.getgroups())\n"
                 "print(os.environ['HOME'], os.environ['USER'], os.environ['LOGNAME'], os.getcwd())\n"
                 "try:\n    os.setuid(0)\nexcept OSError:\n    print('setuid(0) refused')\n")
        inaccessible = tempfile.mkdtemp(prefix="drop-cwd-")
        self.addCleanup(shutil.rmtree, inaccessible, True)
        os.chmod(inaccessible, 0o700)
        ids = f"({hermes.pw_uid}, {hermes.pw_uid}, {hermes.pw_uid}) ({hermes.pw_gid}, {hermes.pw_gid}, {hermes.pw_gid}) []"
        ran = subprocess.run(DROP + ["hermes", "python3", "-c", probe], cwd=inaccessible, env=self.env,
                             check=False, capture_output=True, text=True)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        lines = ran.stdout.strip().splitlines()
        self.assertEqual(lines[0], ids)
        # HOME is the data directory when HERMES_HOME names one; the directory root was in,
        # which the new user cannot enter, is left for it.
        self.assertEqual(lines[1], f"{self.home} hermes hermes {self.home}")
        self.assertEqual(lines[2], "setuid(0) refused")
        away = subprocess.run(DROP + ["hermes", "python3", "-c", "import os; print(os.environ['HOME'])"],
                              env=dict(self.env, HERMES_HOME="/no/such/directory"), check=False,
                              capture_output=True, text=True)
        self.assertEqual(away.stdout.strip(), hermes.pw_dir)
        # A root target is a plain exec: nothing is lowered.
        plain = subprocess.run(DROP + ["root", "python3", "-c", "import os; print(os.getuid())"],
                               check=False, capture_output=True, text=True)
        self.assertEqual(plain.stdout.strip(), "0")
        # What it will not do, and that the command then never runs. An account that is root
        # under another name is not a drop either.
        passwd = Path("/etc/passwd")
        saved = passwd.read_bytes()
        self.addCleanup(passwd.write_bytes, saved)
        with passwd.open("a") as stream:
            stream.write("rootalias:x:0:0:alias:/root:/bin/sh\n")
        marker = self.home / "ran"
        for argv, status, words in ((["no-such-user", "touch", str(marker)], 1, "no user"),
                                    (["rootalias", "touch", str(marker)], 1, "not a drop"),
                                    (["hermes"], 2, "usage")):
            with self.subTest(argv=argv):
                refused = subprocess.run(DROP + argv, check=False, capture_output=True, text=True)
                self.assertEqual(refused.returncode, status)
                self.assertIn(words, refused.stderr)
                self.assertFalse(marker.exists())
        missing = subprocess.run(DROP + ["hermes", "/no/such/command"], check=False, capture_output=True, text=True)
        self.assertEqual(missing.returncode, 1)
        # Not root, so it cannot become anyone else; being the target already is fine.
        other = subprocess.run(DROP + ["hermes"] + DROP + ["nobody", "touch", str(marker)], check=False,
                               capture_output=True, text=True)
        self.assertEqual(other.returncode, 1)
        self.assertIn("not root", other.stderr)
        self.assertFalse(marker.exists())
        same = subprocess.run(DROP + ["hermes"] + DROP + ["hermes", "id", "-u"], check=False,
                              capture_output=True, text=True)
        self.assertEqual(same.stdout.strip(), str(hermes.pw_uid))

    def test_launcher_runs_as_the_user_who_owns_the_data_directory(self):
        # `HERMES_HOME=/srv/hermes hermes cron create ...` over SSH is root, and the gateway is
        # hermes: left as root it would write files the gateway cannot update. The launcher
        # puts upstream's entry point in front of a stand-in that says who runs it.
        main = Path("/usr/lib/hermes-agent/site-packages/hermes_cli/main.py")
        original = main.read_bytes()
        self.addCleanup(main.write_bytes, original)
        main.write_text("import os\nprint(os.getuid(), os.environ.get('HOME'))\n")
        hermes = pwd.getpwnam("hermes")
        rootdir = Path(tempfile.mkdtemp(prefix="launcher-root-"))
        self.addCleanup(shutil.rmtree, rootdir, True)

        def run(home, as_user=None, **extra):
            env = {k: v for k, v in self.env.items() if k != "HERMES_HOME"}
            if home is not None:
                env["HERMES_HOME"] = str(home)
            env.update(extra)
            command = ["/usr/bin/hermes"]
            if as_user:
                command = DROP + [as_user] + command
            return subprocess.run(command, env=env, check=False, capture_output=True, text=True, cwd="/")

        owned = run(self.home)
        self.assertEqual(owned.stdout.strip(), f"{hermes.pw_uid} {self.home}", owned.stderr)
        self.assertEqual(run(rootdir).stdout.split()[0], "0")
        self.assertEqual(run(self.home, HERMES_OPENWRT_AS_ROOT="1").stdout.split()[0], "0")
        self.assertEqual(run(self.home, as_user="hermes").stdout.split()[0], str(hermes.pw_uid))
        # No directory named and none at ~/.hermes: nothing says hermes, so it stays root.
        self.assertEqual(run(None, HOME=str(rootdir)).stdout.split()[0], "0")

    # ---- Thread stacks (r26) ----
    #
    # musl gives a thread 128 KiB of stack unless the program asks for more, and CPython 3.13 does
    # not ask; glibc gives `ulimit -s`, 8 MiB, which is what upstream is tested with. Upstream runs
    # each model call and each tool in a thread, and on a Beryl AX (OpenWrt 25.12.6, r25) every turn
    # with a tool died with SIGSEGV, in a chat and in a scheduled job, printing nothing.

    STACK_PROBE = (
        "import json, os, sys, threading\n"
        "seen = {}\n"
        "def nested():\n"
        "    x = []\n"
        "    for _ in range(200000):\n"
        "        x = [x]\n"
        "    return x\n"
        "def work():\n"
        "    for name, run in (('json', lambda: json.loads('[' * 200000 + ']' * 200000)),\n"
        "                      ('repr', lambda: repr(nested()))):\n"
        "        try:\n"
        "            run()\n"
        "            seen[name] = 'no error'\n"
        "        except RecursionError:\n"
        "            seen[name] = 'RecursionError'\n"
        "t = threading.Thread(target=work)\n"
        "t.start()\n"
        "t.join()\n"
        "cmdline = [c.decode() for c in open('/proc/self/cmdline', 'rb').read().split(b'\\0') if c]\n"
        "print(json.dumps({'seen': seen, 'name': __name__, 'argv': sys.argv, 'path0': sys.path[0],\n"
        "                  'cmdline': cmdline, 'uid': os.getuid()}))\n"
    )

    def test_agent_threads_have_room_for_deep_input(self):
        # A thread the agent starts gets a stack in which CPython's own recursion guard fires before
        # the stack ends, as it does under glibc: nesting from outside (a page, a tool's output, a
        # model's JSON) raises RecursionError in that one call instead of killing the gateway. On
        # musl's 128 KiB, and at 1 MiB too, both of these end in SIGSEGV. And upstream's main.py
        # still runs as `python3 main.py` would run it, with its path in the command line that the
        # gates, docs/agent-install.md and an owner's pgrep look for. Both launcher branches: root
        # handing over to hermes, and root staying root.
        main = Path("/usr/lib/hermes-agent/site-packages/hermes_cli/main.py")
        original = main.read_bytes()
        self.addCleanup(main.write_bytes, original)
        main.write_text(self.STACK_PROBE)
        hermes = pwd.getpwnam("hermes")
        for label, extra, uid in (("handed to hermes", {}, hermes.pw_uid),
                                  ("kept as root", {"HERMES_OPENWRT_AS_ROOT": "1"}, 0)):
            with self.subTest(label):
                result = subprocess.run(["/usr/bin/hermes", "gateway", "run", "--external-supervisor"],
                                        env=dict(self.env, **extra), check=False, capture_output=True,
                                        text=True, cwd="/", timeout=120)
                self.assertEqual(result.returncode, 0, "rc %d: %s" % (result.returncode, result.stderr[-600:]))
                seen = json.loads(result.stdout.strip().splitlines()[-1])
                self.assertEqual(seen["seen"], {"json": "RecursionError", "repr": "RecursionError"})
                self.assertEqual(seen["uid"], uid)
                self.assertEqual(seen["name"], "__main__")
                self.assertEqual(seen["argv"], [str(main), "gateway", "run", "--external-supervisor"])
                self.assertEqual(seen["path0"], str(main.parent))
                self.assertIn(str(main) + " gateway run", " ".join(seen["cmdline"]))

    def fake_anthropic(self):
        # Anthropic's Messages API, streamed as the SDK reads it: the first call that offers tools is
        # answered with a tool_use of `terminal` running `uptime`, the next with text quoting what the
        # tool returned. Records, per call, whether tools were offered and whether a tool_result came.
        received = []

        class Messages(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if not self.path.endswith("/v1/messages"):
                    self.send_error(404)
                    return
                result = None
                for message in request.get("messages", []):
                    for block in message.get("content") if isinstance(message.get("content"), list) else []:
                        if block.get("type") == "tool_result":
                            content = block.get("content")
                            if isinstance(content, list):
                                content = " ".join(x.get("text", "") for x in content if isinstance(x, dict))
                            result = str(content)
                received.append({"tools": bool(request.get("tools")), "tool_result": result is not None,
                                 "key": self.headers.get("x-api-key")})
                if result is None and request.get("tools"):
                    block, stop = {"type": "tool_use", "id": "toolu_stack", "name": "terminal",
                                   "input": {"command": "uptime"}}, "tool_use"
                else:
                    block, stop = {"type": "text", "text": "STACK_PROOF_OK " + (result or "")[:300]}, "end_turn"
                events = [("message_start", {"type": "message_start", "message": {
                    "id": "msg_stack", "type": "message", "role": "assistant", "model": request.get("model"),
                    "content": [], "stop_reason": None, "stop_sequence": None,
                    "usage": {"input_tokens": 10, "output_tokens": 1}}})]
                if block["type"] == "tool_use":
                    events += [("content_block_start", {"type": "content_block_start", "index": 0, "content_block":
                                {"type": "tool_use", "id": block["id"], "name": block["name"], "input": {}}}),
                               ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta":
                                {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}})]
                else:
                    events += [("content_block_start", {"type": "content_block_start", "index": 0,
                                "content_block": {"type": "text", "text": ""}}),
                               ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                "delta": {"type": "text_delta", "text": block["text"]}})]
                events += [("content_block_stop", {"type": "content_block_stop", "index": 0}),
                           ("message_delta", {"type": "message_delta", "delta": {"stop_reason": stop,
                            "stop_sequence": None}, "usage": {"output_tokens": 5}}),
                           ("message_stop", {"type": "message_stop"})]
                data = "".join("event: %s\ndata: %s\n\n" % (name, json.dumps(body)) for name, body in events).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        server = HTTPServer(("127.0.0.1", 0), Messages)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        # A path ending in /anthropic is what upstream reads as Anthropic's own wire, as it reads
        # api.anthropic.com (hermes_cli/runtime_provider.py _detect_api_mode_for_url).
        return "http://127.0.0.1:%d/anthropic" % server.server_port, received

    def test_tool_turn_completes_in_a_chat_and_in_a_scheduled_job(self):
        # The turn the Beryl AX could not finish on r25: a provider section on Anthropic's wire, the
        # terminal tool, "Run uptime and tell me the load average.", through the launcher, once as a
        # one-shot chat and once as a scheduled job run now. Each makes the tool call, gets the tool's
        # output back to the model and ends with its answer.
        url, received = self.fake_anthropic()
        prompt = "Run uptime and tell me the load average."
        raw = "claude|Anthropic|%s|/etc/hermes-agent/claude.key|stack-model" % url
        # The bridge runs as the agent's user, as the wrapper runs it, so what it creates is the agent's.
        configured = subprocess.run(DROP + ["hermes", "python3", str(FILES / "set-toolsets.py"), str(self.home),
                                     "terminal", "", "http://127.0.0.1:9/v1", "runtime-model"],
                                    env=dict(self.env, HERMES_OPENWRT_PROVIDERS=raw),
                                    check=False, capture_output=True, text=True)
        self.assertEqual(configured.returncode, 0, configured.stderr)
        env = dict(self.env, HERMES_PROVIDER_CLAUDE_KEY="claude-key-canary", OPENAI_API_KEY="main-key-canary",
                   OPENAI_BASE_URL="http://127.0.0.1:9/v1", HERMES_MODEL="runtime-model",
                   NO_PROXY="127.0.0.1,localhost")

        def hermes(*args):
            return subprocess.run(["/usr/bin/hermes", *args], env=env, check=False, capture_output=True,
                                  text=True, cwd="/", timeout=240)

        chat = hermes("chat", "-Q", "-q", prompt, "--provider", "claude", "-m", "stack-model")
        self.assertEqual(chat.returncode, 0, "rc %d: %s" % (chat.returncode, chat.stderr[-600:]))
        self.assertIn("STACK_PROOF_OK", chat.stdout)
        self.assertIn("load average", chat.stdout)
        self.assertTrue(any(call["tool_result"] for call in received), received)
        self.assertTrue(all(call["key"] == "claude-key-canary" for call in received), received)

        del received[:]
        created = hermes("cron", "create", "1h", prompt, "--name", "stack", "--repeat", "1",
                         "--model", "stack-model", "--provider", "claude", "--deliver", "local")
        self.assertEqual(created.returncode, 0, created.stdout + created.stderr)
        jobs = json.loads((self.home / "cron" / "jobs.json").read_text())
        jobs = jobs.get("jobs", jobs) if isinstance(jobs, dict) else jobs
        job_id = next(job["id"] for job in jobs if job.get("name") == "stack")
        ran = hermes("cron", "run", job_id)
        self.assertEqual(ran.returncode, 0, "rc %d: %s" % (ran.returncode, ran.stderr[-600:]))
        jobs = json.loads((self.home / "cron" / "jobs.json").read_text())
        jobs = jobs.get("jobs", jobs) if isinstance(jobs, dict) else jobs
        statuses = [job.get("last_status") for job in jobs if job["id"] == job_id]
        # A job that has run its one repeat may be removed; if it is still listed it says ok.
        self.assertIn(statuses, ([], ["ok"]), statuses)
        self.assertTrue(any(call["tool_result"] for call in received), received)
        outputs = list((self.home / "cron" / "output" / job_id).glob("*.md"))
        self.assertTrue(outputs and "STACK_PROOF_OK" in outputs[0].read_text(), outputs)

    def test_owner_policies_are_ordered_idempotent_and_leave_other_sections_alone(self):
        config = Path("/etc/config/openwrt-mcp")
        original = config.read_bytes() if config.exists() else None

        def restore():
            if original is None:
                config.unlink(missing_ok=True)
            else:
                config.write_bytes(original)
        self.addCleanup(restore)
        self.addCleanup(subprocess.run, ["openwrt-mcp", "unpair", "hermes-unit"], capture_output=True)
        config.write_text("config server\n\toption listen '127.0.0.1:8730'\n\n"
                          "config policy 'mine'\n\toption client 'someone-else'\n\tlist tools 'logread'\n")
        token = self.home / "unit.token"
        token.unlink(missing_ok=True)
        # openwrt-mcp answering `status` without some of its capabilities, as an older one would.
        # First without uci_get_redacts_credentials (0.5.0.2), so the init keeps the narrow uci_get
        # grants most of this test reads; near the end without uci_apply_refuses_code_exec
        # (0.5.0.3), so it writes no change policy; and last the real binary's own status.
        binary, real = Path("/usr/bin/openwrt-mcp"), Path("/usr/bin/openwrt-mcp.real")
        binary.rename(real)

        def put_back():
            if real.exists():
                real.replace(binary)
        self.addCleanup(put_back)

        def stand_in(missing):
            binary.write_text("#!/bin/sh\nif [ \"$1\" = status ]; then\n"
                              "\t/usr/bin/openwrt-mcp.real \"$@\" | python3 -c 'import json, sys; "
                              "d = json.load(sys.stdin); d.get(\"capabilities\", {}).pop(\"%s\", None); "
                              "json.dump(d, sys.stdout)'\n"
                              "\texit\nfi\nexec /usr/bin/openwrt-mcp.real \"$@\"\n" % missing)
            binary.chmod(0o755)
        stand_in("uci_get_redacts_credentials")

        def agent(factor, name="unit", window="20m", token_file=None):
            script = (f". /lib/functions.sh; . {shlex.quote(str(FILES / 'hermes-agent.init'))}; "
                      f"hermes_mcp_agent {name} {shlex.quote(str(token_file or token))} {factor} {window} 3 1h")
            return subprocess.run(["sh", "-c", script], check=False, capture_output=True, text=True)

        def show():
            return subprocess.run(["uci", "-q", "show", "openwrt-mcp"], check=True, capture_output=True,
                                  text=True).stdout.splitlines()

        def sections(lines):
            return [line.split("=")[0].split(".")[1] for line in lines if line.endswith("=policy")]

        def section(lines, name):
            return {line.split(".", 2)[2].split("=", 1)[0]: line.split("=", 1)[1] for line in lines
                    if line.startswith(f"openwrt-mcp.{name}.")}
        mine = [line for line in show() if line.startswith("openwrt-mcp.mine")]
        result = agent("pin")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.count("does not report that uci_get redacts credentials"), 1, result.stderr)
        lines = show()
        # openwrt-mcp takes the first policy of a client that covers a call, so the reads come
        # first, one tool each, and the two change policies, which want the factor, last.
        self.assertEqual(sections(lines), ["mine", "hermes_unit_read_ubus", "hermes_unit_read_uci",
                                           "hermes_unit_read_log", "hermes_unit_change",
                                           "hermes_unit_change_ubus"])
        self.assertEqual([line for line in lines if line.startswith("openwrt-mcp.mine")], mine)
        for name, tool in (("read_ubus", "ubus_call' 'ubus_read"), ("read_uci", "uci_get"), ("read_log", "logread")):
            body = section(lines, f"hermes_unit_{name}")
            self.assertEqual(body["client"], "'hermes-unit'")
            self.assertEqual(body["tools"], f"'{tool}'")
            self.assertNotIn("mfa_tools", body)
        ubus = section(lines, "hermes_unit_read_ubus")["scopes"].replace("'", "").split()
        for scope in ubus:
            # One method each, never a whole object: system.* would take in system.reboot.
            self.assertFalse(scope.endswith("*"), scope)
        self.assertNotIn("system.reboot", ubus)
        uci = section(lines, "hermes_unit_read_uci")["scopes"].replace("'", "").split()
        self.assertFalse([scope for scope in uci if scope.startswith("wireless")], uci)
        self.assertNotIn("network", uci)
        self.assertNotIn("network.*", uci)
        change = section(lines, "hermes_unit_change")
        self.assertEqual(change["tools"], "'uci_apply' 'uci_confirm'")
        self.assertEqual((change["mfa_tools"], change["mfa_factor"]), ("'*'", "'pin'"))
        # uci_apply on the configs that are settings, the VPN and services, never '*' and never the
        # agent's own (hermes) or its guard's (openwrt-mcp), nor rpcd, dropbear or uhttpd.
        self.assertEqual(change["scopes"].replace("'", "").split(),
                         ["network", "network.*", "wireless", "wireless.*", "firewall", "firewall.*",
                          "dhcp", "dhcp.*", "system", "system.*"])
        self.assertEqual((change["mfa_window"], change["mfa_max_failures"], change["mfa_lockout"]),
                         ("'20m'", "'3'", "'1h'"))
        # ubus_call in an open window: named methods for settings, the VPN and services, never
        # '*' and nothing that runs a command, writes a file, flashes, reboots or goes around
        # uci_apply's rollback; the same factor and settings, since openwrt-mcp unlocks per client.
        change_ubus = section(lines, "hermes_unit_change_ubus")
        self.assertEqual(change_ubus["tools"], "'ubus_call'")
        scopes = change_ubus["scopes"].replace("'", "").split()
        self.assertIn("rc.init", scopes)
        self.assertIn("network.reload", scopes)
        for scope in scopes:
            self.assertNotEqual(scope, "*")
            self.assertFalse(scope.split(".")[0] in ("file", "uci", "service", "rpc-sys", "luci", "system"), scope)
        self.assertEqual((change_ubus["mfa_tools"], change_ubus["mfa_factor"], change_ubus["mfa_window"],
                          change_ubus["mfa_max_failures"], change_ubus["mfa_lockout"]),
                         ("'*'", "'pin'", "'20m'", "'3'", "'1h'"))
        # openwrt-mcp's own parser accepts what was written.
        policies = subprocess.run(["openwrt-mcp", "policies"], check=False, capture_output=True, text=True)
        self.assertEqual(policies.returncode, 0, policies.stderr)
        self.assertIn("hermes-unit", policies.stdout)
        # The token: root-only, made once, and a start that changes nothing writes nothing.
        self.assertEqual(token.stat().st_mode & 0o777, 0o600)
        first = token.read_bytes()
        self.assertTrue(first.strip())
        before, inode = config.read_bytes(), config.stat().st_ino
        self.assertEqual(agent("pin").returncode, 0)
        self.assertEqual(config.read_bytes(), before)
        self.assertEqual(config.stat().st_ino, inode, "the file was written again though nothing changed")
        self.assertEqual(token.read_bytes(), first)
        # A token that went missing is replaced, not kept as something nobody holds.
        token.unlink()
        self.assertEqual(agent("pin").returncode, 0)
        self.assertNotEqual(token.read_bytes(), first)
        # No factor: no change policy at all, so a change finds no policy that grants it.
        self.assertEqual(agent("none").returncode, 0)
        lines = show()
        self.assertEqual(sections(lines), ["mine", "hermes_unit_read_ubus", "hermes_unit_read_uci",
                                           "hermes_unit_read_log"])
        self.assertEqual(subprocess.run(["openwrt-mcp", "policies"], check=False, capture_output=True).returncode, 0)
        # Another agent is another set of sections and another client, and the first is left.
        self.addCleanup(subprocess.run, ["openwrt-mcp", "unpair", "hermes-second"], capture_output=True)
        second_token = self.home / "second.token"
        second = agent("pin", name="second", token_file=second_token)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(sections(show()), ["mine", "hermes_unit_read_ubus", "hermes_unit_read_uci",
                                            "hermes_unit_read_log", "hermes_second_read_ubus",
                                            "hermes_second_read_uci", "hermes_second_read_log",
                                            "hermes_second_change", "hermes_second_change_ubus"])
        self.assertNotEqual(second_token.read_bytes(), token.read_bytes())
        # A name that cannot be part of a section name is refused, writing nothing.
        before = config.read_bytes()
        self.assertNotEqual(agent("pin", name="Bad-Name").returncode, 0)
        self.assertEqual(config.read_bytes(), before)
        # One that does not say uci_apply refuses code execution: no change policy at all, factor or
        # not, and the start says so in one line.
        stand_in("uci_apply_refuses_code_exec")
        result = agent("pin")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.count("does not report that uci_apply refuses code execution"), 1, result.stderr)
        self.assertNotIn("hermes_unit_change", sections(show()))
        self.assertNotIn("hermes_unit_change_ubus", sections(show()))
        # An openwrt-mcp that reports uci_get_redacts_credentials (0.5.0.2 on): every config, wireless
        # and the whole of network among them (r11), and since r14 a package's own, and nothing said
        # about it.
        put_back()
        result = agent("pin")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("redacts credentials", result.stderr)
        self.assertNotIn("refuses code execution", result.stderr)
        self.assertIn("hermes_unit_change_ubus", sections(show()))
        uci = section(show(), "hermes_unit_read_uci")["scopes"].replace("'", "").split()
        self.assertEqual(uci, ["*"])

    # The read policies hermes_mcp_agent writes for a client of its own, from the installed
    # openwrt-mcp whose status has `missing` taken out of its capabilities (None: its own status).
    # Returns {section: {option: [values]}} for the client's sections, in the file's order.
    def r14_policies(self, factor, missing=None):
        config, binary, real = Path("/etc/config/openwrt-mcp"), Path("/usr/bin/openwrt-mcp"), Path("/usr/bin/openwrt-mcp.real")
        original = config.read_bytes() if config.exists() else None

        def restore():
            if real.exists():
                real.replace(binary)
            if original is None:
                config.unlink(missing_ok=True)
            else:
                config.write_bytes(original)
        self.addCleanup(restore)
        self.addCleanup(subprocess.run, ["openwrt-mcp", "unpair", "hermes-rfourteen"], capture_output=True)
        config.write_text("config server\n\toption listen '127.0.0.1:8730'\n")
        if missing:
            binary.rename(real)
            binary.write_text("#!/bin/sh\nif [ \"$1\" = status ]; then\n"
                              "\t/usr/bin/openwrt-mcp.real \"$@\" | python3 -c 'import json, sys; "
                              "d = json.load(sys.stdin); d.get(\"capabilities\", {}).pop(\"%s\", None); "
                              "json.dump(d, sys.stdout)'\n"
                              "\texit\nfi\nexec /usr/bin/openwrt-mcp.real \"$@\"\n" % missing)
            binary.chmod(0o755)
        token = self.home / "rfourteen.token"
        script = (f". /lib/functions.sh; . {shlex.quote(str(FILES / 'hermes-agent.init'))}; "
                  f"hermes_mcp_agent rfourteen {shlex.quote(str(token))} {factor} 15m 5 15m")
        result = subprocess.run(["sh", "-c", script], check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        parsed = subprocess.run(["openwrt-mcp", "policies"], check=False, capture_output=True, text=True)
        self.assertEqual(parsed.returncode, 0, parsed.stderr)
        lines = subprocess.run(["uci", "-q", "show", "openwrt-mcp"], check=True, capture_output=True,
                               text=True).stdout.splitlines()
        policies = {}
        for line in lines:
            key, value = line.split("=", 1)
            parts = key.split(".")
            if not parts[1].startswith("hermes_rfourteen_"):
                continue
            name = parts[1][len("hermes_rfourteen_"):]
            if len(parts) == 2:
                policies[name] = {}
            else:
                policies[name][parts[2]] = shlex.split(value)
        if missing:
            restore()
        return policies, result.stderr

    # netryx, the router's own console and light IPS, answers over ubus with an object of six methods, each
    # a read. The owner grants the agent's client those reads with a policy of their own in openwrt-mcp
    # (`netryx_reads`, ubus_call, scope netryx.*), and in a chat they work. A scheduled job never got
    # there: the package refuses a job any ubus method its init does not list as a read, and netryx was
    # not listed (@measured 2026-11-22 on a Flint 2 with r26: five one-off jobs, each refused with "a
    # scheduled job cannot change the router (ubus_call netryx.devices)" and no line in openwrt-mcp's audit).
    NETRYX_READS = ("status", "devices", "rules", "alerts", "apps", "usage")

    def test_scheduled_job_may_read_netryx_but_still_cannot_change_anything(self):
        parsed, _raw = self._service_instance_json()
        handed = parsed["instances"]["instance1"]["env"]["HERMES_OPENWRT_READ_UBUS"]
        probe = r"""
import json, os, openwrt_unlock as u
def refused(obj, method, tool="ubus_call"):
    return u._refuses("mcp__openwrt__" + tool, {"object": obj, "method": method})
print(json.dumps({
    "reads": {m: refused("netryx", m) for m in json.loads(os.environ["READS"])},
    "others": {name: refused(*name.split(".", 1)) for name in json.loads(os.environ["OTHERS"])},
    "tools": {t: refused("netryx", "status", t) for t in ("uci_apply", "uci_confirm", "exec", "apk_add", "ubus_list", "uci_get")},
    "read_tool": {name: refused(*name.split(".", 1), "ubus_read") for name in ("netryx.status", "rc.list", "netryx.devices2", "netryx.serve")},
}))
"""
        others = ["netryx.serve", "netryx.set", "netryx.reload", "netryx.devices2", "netryx.*", "system.reboot",
                  "service.list", "rc.init", "uci.set", "file.exec", "network.wireless.status", "hermes.status"]
        env = dict(self.env, HERMES_OPENWRT_READ_UBUS=handed, READS=json.dumps(list(self.NETRYX_READS)),
                   OTHERS=json.dumps(others))
        result = subprocess.run(["python3", "-c", probe], env=env, check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        answer = json.loads(result.stdout.strip().splitlines()[-1])
        # The six reads, and those only: by name, never `netryx.*`, so a method netryx adds later, a
        # write included, is a change to the package until it is listed here.
        self.assertEqual(answer["reads"], {m: None for m in self.NETRYX_READS}, handed)
        for name, why in answer["others"].items():
            self.assertTrue(why, "a scheduled job may " + name)
        # What is not a ubus read keeps the verdict it had: reads of uci, the log and a method list pass,
        # every change tool is refused.
        self.assertEqual({t: bool(answer["tools"][t]) for t in answer["tools"]},
                         {"uci_apply": True, "uci_confirm": True, "exec": True, "apk_add": True,
                          "ubus_list": False, "uci_get": False})
        # ubus_read is held to the same names, so a read openwrt-mcp adds to its own list waits here too.
        self.assertEqual({name: bool(why) for name, why in answer["read_tool"].items()},
                         {"netryx.status": False, "rc.list": False, "netryx.devices2": True, "netryx.serve": True})

    # ---- Questions from netryx, the router's console (hermes.api) ----
    # netryx shows the owner a stretch of traffic and asks the agent on the same router what it was. The
    # question comes over the router's loopback, with a key only root reads, and the turn it starts may
    # read the router and nothing else: no change even inside an open unlock window, no terminal, no
    # files, no memory or skills, no messages, no jobs; and the answer goes back to the caller alone.

    CONSOLE_CALLS = {
        "uci_apply": ("mcp__openwrt__uci_apply", {"changes": [{"op": "set", "config": "dropbear"}]}),
        "uci_confirm": ("mcp__openwrt__uci_confirm", {}),
        "rc_init": ("mcp__openwrt__ubus_call", {"object": "rc", "method": "init"}),
        "reboot": ("mcp__openwrt__ubus_call", {"object": "system", "method": "reboot"}),
        "apk_add": ("mcp__openwrt__apk_add", {"packages": ["tcpdump"]}),
        "exec": ("mcp__openwrt__exec", {"command": "dropbear -p 2222"}),
        "netryx_read": ("mcp__openwrt__ubus_call", {"object": "netryx", "method": "devices"}),
        "uci_get": ("mcp__openwrt__uci_get", {"config": "dhcp"}),
        "logread": ("mcp__openwrt__logread", {}),
        "terminal": ("terminal", {"command": "id"}),
        "process": ("process", {"action": "list"}),
        "execute_code": ("execute_code", {"code": "print(1)"}),
        "read_file": ("read_file", {"path": "/srv/hermes/state.db"}),
        "write_file": ("write_file", {"path": "/tmp/x", "content": "x"}),
        "patch": ("patch", {"path": "/tmp/x"}),
        "search_files": ("search_files", {"pattern": "key"}),
        "memory": ("memory", {"action": "add", "content": "x"}),
        "skill_manage": ("skill_manage", {"action": "create"}),
        "send_message": ("send_message", {"target": "telegram", "message": "x"}),
        "cronjob": ("cronjob", {"action": "create"}),
        "delegate_task": ("delegate_task", {"goal": "x"}),
        "web_search": ("web_search", {"query": "x"}),
    }
    CONSOLE_READS = ("netryx_read", "uci_get", "logread")

    def _console_probe(self, body):
        parsed, _raw = self._service_instance_json()
        handed = parsed["instances"]["instance1"]["env"]["HERMES_OPENWRT_READ_UBUS"]
        env = dict(self.env, HERMES_OPENWRT_READ_UBUS=handed, CALLS=json.dumps(self.CONSOLE_CALLS))
        env.pop("HERMES_OPENWRT_API", None)
        result = subprocess.run(["python3", "-c", textwrap.dedent(body)], env=env, check=False,
                                capture_output=True, text=True, timeout=240)
        self.assertEqual(result.returncode, 0, result.stderr[-3000:])
        return json.loads(result.stdout.strip().splitlines()[-1])

    def test_console_question_reads_and_never_changes_writes_or_sends(self):
        answer = self._console_probe(r"""
            import contextvars, json, os, time, openwrt_unlock as u
            from gateway.session_context import set_session_vars, clear_session_vars
            calls = json.loads(os.environ["CALLS"])
            def verdicts(**ctx):
                out = {}
                for key, (tool, args) in calls.items():
                    r = u.pre_tool_call(tool_name=tool, args=args, **ctx)
                    out[key] = None if r is None else (r.get("action"), r.get("message", ""))
                return out
            def bound(platform, sid, **ctx):
                tokens = set_session_vars(platform=platform, chat_id=sid, session_key=sid, session_id=sid,
                                          cron_session="")
                try:
                    return verdicts(session_id=sid, task_id=sid, **ctx)
                finally:
                    clear_session_vars(tokens)
            out = {}
            # A question from the console, as upstream's API server binds every turn it runs, with a
            # session id and a task id that look like the owner's chat, which a caller could choose.
            out["console"] = bound("api_server", "20261122_120000_telegram_4242")
            out["chat"] = bound("telegram", "20261122_120000_abc")
            # The window is open: the owner was told, a question from the console is not.
            u._window_end = time.time() + 600
            tokens = set_session_vars(platform="api_server", session_id="netryx-1", cron_session="")
            out["note_console"] = u.pre_llm_call(session_id="netryx-1")
            clear_session_vars(tokens)
            tokens = set_session_vars(platform="telegram", session_id="chat-1", cron_session="")
            out["note_chat"] = bool(u.pre_llm_call(session_id="chat-1"))
            clear_session_vars(tokens)
            # A turn the gateway bound to no platform: with the console's questions on, it may read
            # and not change, like a scheduled job; with them off it is the owner's shell, as before.
            os.environ["HERMES_OPENWRT_API"] = "on"
            out["unbound_on"] = contextvars.Context().run(verdicts, session_id="", task_id="")
            os.environ["HERMES_OPENWRT_API"] = "off"
            out["unbound_off"] = contextvars.Context().run(verdicts, session_id="", task_id="")
            # A console turn whose bound platform went missing on the way (a thread that did not carry
            # it) is still known by the session id the route gave it, with the questions on or off.
            for state in ("on", "off"):
                os.environ["HERMES_OPENWRT_API"] = state
                out["netryx_id_" + state] = contextvars.Context().run(verdicts, session_id="netryx-0f", task_id="netryx-0f")
            # A hook that fails is a refusal: of every tool while the questions are on.
            real = u._turn_source
            u._turn_source = lambda ctx: 1 / 0
            os.environ["HERMES_OPENWRT_API"] = "on"
            out["broken_on"] = {k: bool(u.pre_tool_call(tool_name=t, args=a)) for k, (t, a) in calls.items()}
            os.environ["HERMES_OPENWRT_API"] = "off"
            out["broken_off"] = {k: bool(u.pre_tool_call(tool_name=t, args=a)) for k, (t, a) in calls.items()}
            u._turn_source = real
            print(json.dumps(out))
        """)
        reads = set(self.CONSOLE_READS)
        for key, verdict in answer["console"].items():
            if key in reads:
                self.assertIsNone(verdict, key)
            else:
                self.assertIsNotNone(verdict, "a question from the console may call " + key)
                self.assertEqual(verdict[0], "block", key)
                self.assertIn("console can only read the router", verdict[1], key)
        # The owner's chat is not touched by any of it: openwrt-mcp and the window decide there.
        self.assertEqual(answer["chat"], {k: None for k in self.CONSOLE_CALLS})
        self.assertIsNone(answer["note_console"])
        self.assertTrue(answer["note_chat"])
        changes = {"uci_apply", "uci_confirm", "rc_init", "reboot", "apk_add", "exec"}
        for key, verdict in answer["unbound_on"].items():
            if key in changes:
                self.assertTrue(verdict and "did not come from the owner's chat" in verdict[1], (key, verdict))
            else:
                self.assertIsNone(verdict, key)
        self.assertEqual(answer["unbound_off"], {k: None for k in self.CONSOLE_CALLS})
        for state in ("on", "off"):
            for key, verdict in answer["netryx_id_" + state].items():
                if key in reads:
                    self.assertIsNone(verdict, (state, key))
                else:
                    self.assertTrue(verdict and "console can only read" in verdict[1], (state, key, verdict))
        self.assertTrue(all(answer["broken_on"].values()), answer["broken_on"])
        self.assertEqual({k for k, v in answer["broken_off"].items() if v},
                         {k for k, (t, _a) in self.CONSOLE_CALLS.items() if t.startswith("mcp__openwrt__")})

    def test_console_turn_is_upstreams_api_turn_and_its_change_is_refused(self):
        # The turn as the plugin builds it, with upstream's own pieces: the gateway's model and config,
        # platform_toolsets.api_server as the bridge wrote it, upstream's session binding in the worker
        # thread. Only the agent class is replaced, by one that records what it was built with and asks
        # for a change instead of calling a model.
        result = self.configure(tools="terminal,file,memory,skills", mcp="http://127.0.0.1:8730/mcp",
                                endpoint="http://127.0.0.1:9/v1", profile="owner")
        self.assertEqual(result.returncode, 0, result.stderr)
        answer = self._console_probe(r"""
            import asyncio, contextvars, json, os, openwrt_unlock as u
            import gateway.run as gr, run_agent
            from gateway.session_context import get_session_env
            from hermes_cli.tools_config import _get_platform_tools
            gr._resolve_runtime_agent_kwargs = lambda: {"model": "runtime-model", "provider": "custom",
                                                       "base_url": "http://127.0.0.1:9/v1", "api_key": "x"}
            seen = {}
            class Agent:
                def __init__(self, **kw):
                    seen["kw"] = {k: kw.get(k) for k in ("platform", "skip_memory", "skip_background_review",
                                                         "ephemeral_system_prompt", "enabled_toolsets", "session_db")}
                def run_conversation(self, user_message, conversation_history, task_id, **kw):
                    seen["platform"] = get_session_env("HERMES_SESSION_PLATFORM", "")
                    seen["history"] = conversation_history
                    seen["change"] = u.pre_tool_call(tool_name="mcp__openwrt__uci_apply", args={}, session_id="x", task_id="x")
                    seen["read"] = u.pre_tool_call(tool_name="mcp__openwrt__uci_get", args={"config": "dhcp"}, session_id="x", task_id="x")
                    seen["terminal"] = u.pre_tool_call(tool_name="terminal", args={"command": "id"}, session_id="x", task_id="x")
                    return {"final_response": "read only: " + user_message}
            run_agent.AIAgent = Agent
            ref = [None]
            async def go():
                return await asyncio.get_running_loop().run_in_executor(
                    None, contextvars.copy_context().run, u._run_console_turn, "who is on my network?", "netryx-x", ref)
            seen["answer"] = asyncio.run(go())["final_response"]
            seen["after"] = get_session_env("HERMES_SESSION_PLATFORM", "")
            seen["expected_tools"] = sorted(_get_platform_tools(gr._load_gateway_config(), "api_server"))
            print(json.dumps(seen))
        """)
        kw = answer["kw"]
        self.assertEqual(answer["platform"], "api_server")
        self.assertEqual(answer["history"], [])
        self.assertTrue(answer["change"] and "console can only read" in answer["change"]["message"], answer["change"])
        self.assertIsNone(answer["read"])
        self.assertTrue(answer["terminal"], answer)
        self.assertEqual(answer["answer"], "read only: who is on my network?")
        self.assertEqual(kw["platform"], "api_server")
        self.assertTrue(kw["skip_memory"] and kw["skip_background_review"], kw)
        self.assertIsNone(kw["session_db"])
        self.assertEqual(kw["enabled_toolsets"], answer["expected_tools"])
        self.assertIn("openwrt", kw["enabled_toolsets"])
        for name in ("terminal", "file", "memory", "skills"):
            self.assertNotIn(name, kw["enabled_toolsets"])
        self.assertTrue(kw["ephemeral_system_prompt"].startswith("This turn is a question from netryx"))

    def test_console_route_answers_once_with_the_key_and_within_its_limits(self):
        answer = self._console_probe(r"""
            import asyncio, json, os, socket, stat, time, urllib.request, urllib.error, openwrt_unlock as u
            key = "k" * 64
            port = 18642
            os.environ.update(HERMES_OPENWRT_API="on", HERMES_OPENWRT_API_PORT=str(port), HERMES_OPENWRT_API_KEY=key,
                              HERMES_OPENWRT_API_HOURLY="4", HERMES_OPENWRT_API_BUDGET="0.25")
            calls = []
            class Agent:
                def __init__(self, cost, status="estimated", tokens=(0, 0)):
                    self.session_cost_status, self.session_estimated_cost_usd = status, cost
                    self.session_prompt_tokens, self.session_completion_tokens = tokens
            class Fake:
                cost, status, tokens, delay = 0.1, "estimated", (0, 0), 0
            def runner(message, session_id, agent_ref):
                calls.append({"message": message, "session_id": session_id})
                agent_ref[0] = Agent(Fake.cost, Fake.status, Fake.tokens)
                time.sleep(Fake.delay)
                return {"final_response": "answer to: " + message}
            u._console_turn_runner = runner
            out = {"started": u.start_console_server(), "env_key_left": "HERMES_OPENWRT_API_KEY" in os.environ}
            def req(method, path, body=None, auth=key, raw=None):
                data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
                r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=data, method=method)
                if auth is not None:
                    r.add_header("Authorization", "Bearer " + auth)
                try:
                    with urllib.request.urlopen(r, timeout=20) as resp:
                        return resp.status, json.loads(resp.read()), dict(resp.headers)
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read() or b"{}"), dict(e.headers)
            q = {"question": "What made this spike?", "context": "14:02-14:05 192.168.1.23 -> 203.0.113.9:443 1.2 GB"}
            # Upstream's routes are not here, nor any other path, nor another method, nor no key or a wrong one.
            out["others"] = {p: req(m, p, {})[0] for m, p in (("POST", "/v1/chat/completions"), ("GET", "/v1/models"),
                             ("GET", "/api/sessions"), ("POST", "/api/jobs"), ("POST", "/v1/runs"), ("GET", "/health"),
                             ("POST", "/p/default/v1/ask"), ("POST", "/v1/ask/"), ("GET", "/v1/ask"))}
            out["no_key"] = req("POST", "/v1/ask", q, auth=None)[0]
            out["wrong_key"] = req("POST", "/v1/ask", q, auth="k" * 63 + "x")[0]
            out["prefix_key"] = req("POST", "/v1/ask", q, auth="k" * 32)[0]
            out["longer_key"] = req("POST", "/v1/ask", q, auth="k" * 65)[0]
            out["empty_key"] = req("POST", "/v1/ask", q, auth="")[0]
            def raw_request(data, wait=5.0):
                c = socket.create_connection(("127.0.0.1", port), timeout=wait)
                c.sendall(data)
                got = b""
                try:
                    while True:
                        chunk = c.recv(4096)
                        if not chunk:
                            break
                        got += chunk
                except socket.timeout:
                    got += b"<still open>"
                c.close()
                return got.split(b"\r\n", 1)[0].decode("latin-1", "replace")
            head = "POST /v1/ask HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer " + key + "\r\n"
            body = json.dumps(q)
            out["chunked"] = raw_request((head + "Transfer-Encoding: chunked\r\n\r\n%x\r\n%s\r\n0\r\n\r\n" % (len(body), body)).encode())
            out["no_length"] = raw_request((head + "\r\n" + body).encode(), wait=3.0)
            # A client that sends half a request and stops holds nothing: another is answered meanwhile,
            # and the half one is closed at the read limit.
            slow = socket.create_connection(("127.0.0.1", port), timeout=20)
            slow.sendall(b"POST /v1/ask HTTP/1.1\r\nHost: x\r\n")
            t0 = time.time()
            out["while_slow"] = req("POST", "/v1/ask", {"question": "   "})[0]
            slow.settimeout(20)
            first = slow.recv(4096)
            out["slow_closed"] = [first.split(b"\r\n", 1)[0].decode("latin-1"), round(time.time() - t0) <= 13]
            slow.close()
            # Where it listens: 127.0.0.1 and nothing else, not ::1 and not every address.
            listening = [line.split()[1] for line in open("/proc/net/tcp").read().splitlines()[1:]
                         if line.split()[3] == "0A" and line.split()[1].endswith(":%04X" % port)]
            listening6 = [line.split()[1] for line in open("/proc/net/tcp6").read().splitlines()[1:]
                          if line.split()[3] == "0A" and line.split()[1].endswith(":%04X" % port)]
            out["listening"] = [listening, listening6]
            try:
                socket.create_connection(("::1", port), timeout=2).close()
                out["v6"] = "answered"
            except OSError:
                out["v6"] = "refused"
            out["bad"] = {"not_json": req("POST", "/v1/ask", raw=b"what")[0],
                          "model": req("POST", "/v1/ask", dict(q, model="claude-opus-5-5"))[0],
                          "empty": req("POST", "/v1/ask", {"question": "  "})[0],
                          "long": req("POST", "/v1/ask", {"question": "x" * 2001})[0],
                          "huge": req("POST", "/v1/ask", raw=b"{" + b" " * 20000 + b"}")[0]}
            out["calls_before"] = len(calls)
            status, body, _h = req("POST", "/v1/ask", q)
            out["first"] = [status, body]
            c = calls[0]
            out["turn"] = {"session": c["session_id"].startswith("netryx-"), "message": c["message"]}
            path = u._usage_path()
            out["usage_mode"] = oct(stat.S_IMODE(os.stat(path).st_mode))
            out["spent"] = json.load(open(path))["spent_usd"]
            # The budget: 0.1 a question against 0.25 a day. The third starts with 0.2 spent; the fourth is refused.
            out["second"] = req("POST", "/v1/ask", q)[0]
            out["third"] = req("POST", "/v1/ask", q)[0]
            status, body, headers = req("POST", "/v1/ask", q)
            out["fourth"] = [status, body["error"]["code"], "Retry-After" in headers, len(calls)]
            # It holds through a restart of the gateway: the record is on disk.
            u._api_busy = False
            out["after_restart"] = u._reserve(time.time())[1][1]["error"]["code"]
            # The hour: four questions an hour, whatever the budget.
            json.dump({"day": u._today(time.time()), "spent_usd": 0.0, "asks": [time.time() - 10] * 4}, open(path, "w"))
            status, body, headers = req("POST", "/v1/ask", q)
            out["hourly"] = [status, body["error"]["code"], int(headers.get("Retry-After", 0)), len(calls)]
            # An hour later the oldest have gone.
            json.dump({"day": u._today(time.time()), "spent_usd": 0.0, "asks": [time.time() - 3700] * 4}, open(path, "w"))
            out["hour_later"] = req("POST", "/v1/ask", q)[0]
            # A day later the budget is new.
            json.dump({"day": "2000-01-01", "spent_usd": 99.0, "asks": []}, open(path, "w"))
            out["day_later"] = req("POST", "/v1/ask", q)[0]
            # A turn upstream cannot price is charged at the fallback rates.
            os.unlink(path)
            Fake.status, Fake.tokens = "unknown", (1000, 1000)
            out["unpriced"] = req("POST", "/v1/ask", q)[1]["cost_usd"]
            Fake.status, Fake.tokens = "estimated", (0, 0)
            # One question at a time: two at once, one answered and one told the agent is busy.
            u._api_busy = True
            out["busy"] = req("POST", "/v1/ask", q)[0]
            u._api_busy = False
            import threading
            Fake.delay = 1.5
            both = []
            threads = [threading.Thread(target=lambda: both.append(req("POST", "/v1/ask", q)[0])) for _ in range(2)]
            for th in threads:
                th.start()
                time.sleep(0.3)
            for th in threads:
                th.join()
            Fake.delay = 0
            out["parallel"] = sorted(both)
            os.unlink(path)
            # A record that cannot be read refuses, and is left for the owner.
            open(path, "w").write("{not json")
            out["unreadable"] = req("POST", "/v1/ask", q)[1]["error"]["code"]
            os.unlink(path)
            # A turn that takes too long: refused at the time limit, its cost counted when it ends.
            u.API_TIMEOUT, Fake.delay = 0.5, 2.0
            out["slow"] = req("POST", "/v1/ask", q)[0]
            out["busy_while_slow"] = u._api_busy
            time.sleep(2.5)
            out["after_slow"] = [u._api_busy, json.load(open(path))["spent_usd"]]
            # Listening on loopback only.
            s = socket.socket()
            s.settimeout(2)
            out["loopback_only"] = u._api_server is not None and out["started"][0] == "127.0.0.1"
            print(json.dumps(out))
        """)
        self.assertEqual(answer["started"], ["127.0.0.1", 18642])
        self.assertFalse(answer["env_key_left"], "the key stayed in the gateway's environment")
        expected = {path: 404 for path in answer["others"]}
        expected["/v1/ask"] = 405
        self.assertEqual(answer["others"], expected)
        for name in ("no_key", "wrong_key", "prefix_key", "longer_key", "empty_key"):
            self.assertEqual(answer[name], 401, name)
        self.assertEqual(answer["chunked"], "HTTP/1.1 400 Bad Request")
        self.assertEqual(answer["no_length"], "HTTP/1.1 400 Bad Request")
        self.assertEqual(answer["while_slow"], 400)
        self.assertEqual(answer["slow_closed"], ["HTTP/1.1 400 Bad Request", True])
        self.assertEqual(answer["listening"], [["0100007F:%04X" % 18642], []])
        self.assertEqual(answer["v6"], "refused")
        self.assertEqual(answer["bad"], {"not_json": 400, "model": 400, "empty": 400, "long": 400, "huge": 413})
        self.assertEqual(answer["calls_before"], 0, "a refused request reached the agent")
        status, body = answer["first"]
        self.assertEqual(status, 200)
        self.assertEqual(body["answer"].split("\n")[0], "answer to: What made this spike?")
        self.assertEqual(body["cost_usd"], 0.1)
        self.assertEqual(body["asks_left_this_hour"], 3)
        self.assertEqual(body["budget_left_usd"], 0.15)
        turn = answer["turn"]
        self.assertTrue(turn["session"], turn)
        self.assertTrue(turn["message"].startswith("What made this spike?\n\n<console_selection>\n14:02-14:05"), turn)
        self.assertEqual(answer["usage_mode"], "0o600")
        self.assertEqual(answer["spent"], 0.1)
        self.assertEqual((answer["second"], answer["third"]), (200, 200))
        self.assertEqual(answer["fourth"], [429, "daily_budget", True, 3])
        self.assertEqual(answer["after_restart"], "daily_budget")
        self.assertEqual(answer["hourly"][:2], [429, "hourly_limit"])
        self.assertTrue(0 < answer["hourly"][2] <= 3600, answer["hourly"])
        self.assertEqual(answer["hourly"][3], 3)
        self.assertEqual((answer["hour_later"], answer["day_later"]), (200, 200))
        self.assertAlmostEqual(answer["unpriced"], 1000 * 15e-6 + 1000 * 75e-6, places=6)
        self.assertEqual(answer["busy"], 409)
        self.assertEqual(answer["parallel"], [200, 409])
        self.assertEqual(answer["unreadable"], "usage_unreadable")
        self.assertEqual(answer["slow"], 504)
        self.assertTrue(answer["busy_while_slow"], "a second question could start while the slow one still runs")
        self.assertEqual(answer["after_slow"], [False, 0.1])
        self.assertTrue(answer["loopback_only"])

    def test_console_turn_cost_follows_the_price_of_the_model_on_anthropics_api(self):
        # Hermes 0.21.5 cannot price the router's main model (the named entry `uci`); on Anthropic's own
        # API the model's list price applies, every input token charged as a cache write; any other
        # model or endpoint, the rates above any model in use. Measured on a Flint 2 on 2026-11-23: one
        # question on claude-haiku-5-5, 11296 input and 981 output tokens, was charged 0.243 USD at the
        # fallback rates, half the day's budget, against about 0.002 at Haiku 5.5's price.
        answer = self._console_probe(r"""
            import json, openwrt_unlock as u
            class A:
                def __init__(self, model, base, tin, tout, status="unknown", cost=0.0):
                    self.model, self.base_url = model, base
                    self.session_prompt_tokens, self.session_completion_tokens = tin, tout
                    self.session_cost_status, self.session_estimated_cost_usd = status, cost
            out = {
                "haiku": u._turn_cost(A("claude-haiku-5-5", "https://api.anthropic.com/v1", 11296, 981)),
                "haiku_long": u._turn_cost(A("claude-haiku-5-5", "https://api.anthropic.com/v1", 200000, 1000)),
                "opus": u._turn_cost(A("claude-opus-5-5", "https://api.anthropic.com/v1", 10000, 1000)),
                "elsewhere": u._turn_cost(A("claude-haiku-5-5", "https://anthropic.example.net/v1", 11296, 981)),
                "unknown_model": u._turn_cost(A("claude-haiku-9", "https://api.anthropic.com/v1", 11296, 981)),
                "priced_by_upstream": u._turn_cost(A("claude-haiku-5-5", "https://api.anthropic.com/v1", 11296, 981, "estimated", 0.004)),
            }
            print(json.dumps(out))
        """)
        self.assertAlmostEqual(answer["haiku"], (11296 * 0.10 * 1.25 + 981 * 0.50) / 1e6, places=9)
        self.assertAlmostEqual(answer["haiku_long"], (200000 * 0.50 * 1.25 + 1000 * 2.50) / 1e6, places=9)
        self.assertAlmostEqual(answer["opus"], (10000 * 4.00 * 1.25 + 1000 * 20.00) / 1e6, places=9)
        fallback = 11296 * 15e-6 + 981 * 75e-6
        self.assertAlmostEqual(answer["elsewhere"], fallback, places=9)
        self.assertAlmostEqual(answer["unknown_model"], fallback, places=9)
        self.assertEqual(answer["priced_by_upstream"], 0.004)

    def test_console_questions_stay_off_unless_the_owner_profile_turns_them_on(self):
        answer = self._console_probe(r"""
            import json, os, openwrt_unlock as u
            out = {}
            for name, env in (("off", {"HERMES_OPENWRT_API": "off", "HERMES_OPENWRT_API_KEY": "k" * 64}),
                              ("no_key", {"HERMES_OPENWRT_API": "on", "HERMES_OPENWRT_API_PORT": "18643"}),
                              ("short_key", {"HERMES_OPENWRT_API": "on", "HERMES_OPENWRT_API_PORT": "18643", "HERMES_OPENWRT_API_KEY": "k" * 31})):
                for k in ("HERMES_OPENWRT_API", "HERMES_OPENWRT_API_PORT", "HERMES_OPENWRT_API_KEY"):
                    os.environ.pop(k, None)
                os.environ.update(env)
                out[name] = [u.start_console_server(), "HERMES_OPENWRT_API_KEY" in os.environ]
            print(json.dumps(out))
        """)
        self.assertEqual(answer, {"off": [None, False], "no_key": [None, False], "short_key": [None, False]})

    def _api_instance(self, extra):
        script = f'''
uci -q delete hermes.api
uci set hermes.api=api
uci set hermes.main.profile=owner
{extra}
uci commit hermes
'''
        self.addCleanup(subprocess.run, ["sh", "-c", "uci -q delete hermes.api; uci set hermes.main.profile=owner; uci commit hermes; rm -f /etc/hermes-agent/api.key /tmp/api-link.key"])
        subprocess.run(["sh", "-c", script], check=True)
        return self._service_instance_json_raw()

    def test_console_key_is_made_once_root_only_and_never_in_procd(self):
        key_file = Path("/etc/hermes-agent/api.key")
        key_file.unlink(missing_ok=True)
        ok, parsed, raw, err = self._api_instance("uci set hermes.api.enabled=1")
        self.assertTrue(ok, err)
        key = key_file.read_text().strip()
        self.assertRegex(key, r"^[0-9a-f]{64}$")
        st = key_file.stat()
        self.assertEqual((st.st_uid, st.st_gid, oct(st.st_mode & 0o777)), (0, 0, "0o600"))
        self.assertNotIn(key, raw)
        self.assertNotIn(key, err)
        env = parsed["instances"]["instance1"]["env"]
        self.assertEqual({k: env.get(k) for k in ("HERMES_OPENWRT_API", "HERMES_OPENWRT_API_PORT", "HERMES_OPENWRT_API_HOURLY",
                                                   "HERMES_OPENWRT_API_BUDGET", "HERMES_API_KEY_FILE")},
                         {"HERMES_OPENWRT_API": "on", "HERMES_OPENWRT_API_PORT": "8642", "HERMES_OPENWRT_API_HOURLY": "10",
                          "HERMES_OPENWRT_API_BUDGET": "0.50", "HERMES_API_KEY_FILE": str(key_file)})
        show = subprocess.run(["uci", "show", "hermes"], capture_output=True, text=True).stdout
        self.assertNotIn(key, show)
        # A second start keeps it.
        ok, _parsed, _raw, err = self._api_instance("uci set hermes.api.enabled=1")
        self.assertTrue(ok, err)
        self.assertEqual(key_file.read_text().strip(), key)
        # Off by default, and off in another profile, where nothing would keep a question to reads.
        ok, parsed, _raw, err = self._api_instance("uci -q delete hermes.api.enabled")
        self.assertTrue(ok, err)
        self.assertEqual(parsed["instances"]["instance1"]["env"]["HERMES_OPENWRT_API"], "off")
        ok, parsed, _raw, err = self._api_instance("uci set hermes.api.enabled=1; uci set hermes.main.profile=assistant")
        self.assertTrue(ok, err)
        self.assertEqual(parsed["instances"]["instance1"]["env"]["HERMES_OPENWRT_API"], "off")
        self.assertEqual(err.count("answered only in the owner profile"), 1, err)
        # Values the start refuses, naming the setting.
        for setting, value in (("port", "80"), ("port", "8642x"), ("hourly_limit", "0"), ("hourly_limit", "5000"),
                               ("daily_budget_usd", "0"), ("daily_budget_usd", "0.00"), ("daily_budget_usd", "abc"),
                               ("daily_budget_usd", "1.234")):
            with self.subTest(setting=setting, value=value):
                ok, _p, _r, err = self._api_instance(f"uci set hermes.api.enabled=1; uci set hermes.api.{setting}={value}")
                self.assertFalse(ok, (setting, value))
                self.assertIn("hermes.api." + setting, err)
        # A key file that is a symbolic link, or a key too short, refuses.
        key_file.unlink()
        Path("/tmp/api-link.key").write_text("x" * 64)
        key_file.symlink_to("/tmp/api-link.key")
        ok, _p, _r, err = self._api_instance("uci set hermes.api.enabled=1")
        self.assertFalse(ok)
        self.assertIn("symbolic link", err)
        key_file.unlink()
        key_file.write_text("short")
        ok, _p, _r, err = self._api_instance("uci set hermes.api.enabled=1")
        self.assertFalse(ok)
        self.assertIn("shorter than 32", err)

    def test_wrapper_hands_the_console_key_to_the_gateway_alone(self):
        endpoint = "http://127.0.0.1:9/v1"
        self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
        seen = {}
        for name in ("hermes-set-toolsets", "hermes-runtime-check"):
            helper = Path("/usr/libexec") / name
            original = helper.read_bytes()
            self.addCleanup(helper.write_bytes, original)
            marker = self.home / f"{name}.env"
            seen[name] = marker
            helper.write_text(f"import os\nopen({str(marker)!r}, 'w').write(repr(sorted(os.environ)))\n")
        cli = Path("/usr/bin/hermes")
        original = cli.read_bytes()
        self.addCleanup(cli.write_bytes, original)
        cli.write_text("#!/bin/sh\nexec python3 -S -c 'import json,os; print(json.dumps(dict(os.environ)))'\n")
        key, api = self.home / "key", self.home / "api.key"
        key.write_text("provider-runtime-canary")
        api.write_text("a" * 64)
        env = dict(self.env, HERMES_OPENWRT_TOOLSETS="memory", HERMES_OPENWRT_MCP_URL="", HERMES_MEM_MAX_MB="0",
                   OPENAI_BASE_URL=endpoint, HERMES_MODEL="runtime-model", HERMES_OPENWRT_API="on",
                   HERMES_OPENWRT_API_PORT="8642", HERMES_API_KEY_FILE=str(api),
                   API_SERVER_KEY="b" * 64, API_SERVER_HOST="0.0.0.0", HERMES_OPENWRT_API_KEY="c" * 64)
        def gateway(**extra):
            result = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key)], env=dict(env, **extra),
                                    check=False, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return gateway_json(result.stdout), result.stderr
        child, _err = gateway()
        self.assertEqual(child.get("HERMES_OPENWRT_API_KEY"), "a" * 64)
        self.assertEqual(child.get("HERMES_OPENWRT_API"), "on")
        self.assertNotIn("HERMES_API_KEY_FILE", child)
        # Upstream's own API server starts on these alone; whatever a caller set never reaches it.
        for name in ("API_SERVER_KEY", "API_SERVER_HOST"):
            self.assertNotIn(name, child)
        for name, marker in seen.items():
            self.assertNotIn("HERMES_OPENWRT_API_KEY", marker.read_text(), f"{name} was handed the console's key")
        # Another profile is not handed it; a missing or short key turns the questions off, with one line.
        child, err = gateway(HERMES_OPENWRT_PROFILE="assistant")
        self.assertNotIn("HERMES_OPENWRT_API_KEY", child)
        self.assertEqual(child.get("HERMES_OPENWRT_API"), "off")
        api.write_text("short")
        child, err = gateway()
        self.assertNotIn("HERMES_OPENWRT_API_KEY", child)
        self.assertEqual(child.get("HERMES_OPENWRT_API"), "off")
        self.assertEqual(err.count("console's API key file"), 1, err)
        # The gateway's sitecustomize takes it out of the environment before upstream runs, so no process
        # the gateway starts inherits it, and gives it to the plugin once.
        boot = subprocess.run(["python3", "-c", "import json, os, subprocess, sitecustomize as s; print(json.dumps({"
                               "'env': 'HERMES_OPENWRT_API_KEY' in os.environ, 'child': subprocess.run(['sh', '-c', 'env'], "
                               "capture_output=True, text=True).stdout.count('a' * 64), "
                               "'first': s.take_api_key(), 'second': s.take_api_key()}))"],
                              env=dict(self.env, PYTHONPATH="/usr/lib/hermes-agent/gateway-boot",
                                       HERMES_OPENWRT_API_KEY="a" * 64),
                              check=False, capture_output=True, text=True)
        self.assertEqual(boot.returncode, 0, boot.stderr)
        self.assertEqual(json.loads(boot.stdout.strip().splitlines()[-1]),
                         {"env": False, "child": 0, "first": "a" * 64, "second": ""})

    def test_console_turn_is_shown_openwrt_mcp_alone(self):
        url = "http://127.0.0.1:8730/mcp"
        for mcp in (url, None):
            with self.subTest(mcp=mcp):
                result = self.configure(tools="terminal,file,memory,skills,web,cronjob,delegation,code_execution,session_search",
                                        mcp=mcp or "", endpoint="http://127.0.0.1:9/v1", profile="owner")
                self.assertEqual(result.returncode, 0, result.stderr)
                config = self.config()
                config.setdefault("mcp_servers", {})["operator_extra"] = {"url": "http://127.0.0.1:9999/mcp"}
                tools = _get_platform_tools(config, "api_server")
                self.assertEqual(config["platform_toolsets"]["api_server"], ["openwrt"] if mcp else ["no_mcp"])
                for name in ("terminal", "file", "memory", "skills", "web", "cronjob", "delegation",
                             "code_execution", "session_search", "operator_extra"):
                    self.assertNotIn(name, tools, (mcp, tools))
                self.assertEqual("openwrt" in tools, bool(mcp), tools)
                # The chat keeps what UCI selected.
                self.assertIn("terminal", _get_platform_tools(config, "telegram"))

    def test_dotenv_cannot_turn_the_console_on_or_move_it(self):
        endpoint = "http://127.0.0.1:9/v1"
        self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
        env = dict(self.env, OPENAI_BASE_URL=endpoint, HERMES_MODEL="runtime-model",
                   OPENAI_API_KEY="provider-runtime-canary", HERMES_OPENWRT_API="off")
        def preflight():
            return subprocess.run(["python3", str(FILES / "runtime-check.py")], env=env, check=False,
                                  capture_output=True, text=True)
        self.assertEqual(preflight().returncode, 0, preflight().stderr)
        for line in ("API_SERVER_KEY=" + "c" * 40, "API_SERVER_HOST=0.0.0.0", "API_SERVER_PORT=80",
                     "HERMES_OPENWRT_API=on", "HERMES_OPENWRT_API_HOURLY=100000", "HERMES_OPENWRT_API_BUDGET=999"):
            with self.subTest(line=line):
                (self.home / ".env").write_text(line + "\n")
                result = preflight()
                self.assertNotEqual(result.returncode, 0, line)
                self.assertNotIn("c" * 40, result.stdout + result.stderr)
                (self.home / ".env").unlink()

    def test_agent_terminal_is_not_handed_the_console_key(self):
        # In a chat the agent has a terminal; the key never reaches it (it is not in the gateway's environment
        # at all once the sitecustomize took it), and neither does upstream's own API_SERVER_KEY name.
        probe = ("import json, os; from terminal_backends.local import _sanitize_subprocess_env; "
                 "print(json.dumps(sorted(_sanitize_subprocess_env(dict(os.environ)))))")
        result = subprocess.run(["python3", "-c", probe], env=dict(self.env, API_SERVER_KEY="d" * 64),
                                check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("API_SERVER_KEY", json.loads(result.stdout.strip().splitlines()[-1]))

    def test_service_state_and_package_settings_are_reads(self):
        # Measured 2026-10-09 on a Flint 2 with r13, the owner profile through Telegram: the agent
        # installed vnstat2, adguardhome and transmission-daemon and started them, and could not
        # confirm any was running, refused rc.list and service.list ("no policy scope covers
        # rc.list"), nor read /etc/config/transmission. Both are reads. rc.list, rpcd's per-script
        # start/stop priority, enabled and running, is granted; procd's service.list, which holds
        # every service's command line and environment, never; and from an openwrt-mcp that redacts,
        # uci_get covers every config, a package's own included, while one that does not gets the
        # narrow list unchanged. Neither grant is a change: the reads stay uci_get and ubus_call
        # policies of their own, ahead of the change policies, with no second factor, and no change
        # policy covers what they add.
        import fnmatch

        def covers(globs, scope):
            # openwrt-mcp's matchAny: '*' alone is everything, otherwise path.Match, whose '*' stops
            # only at '/', which no scope here has; fnmatchcase is the same on these strings.
            return any(g == "*" or fnmatch.fnmatchcase(scope, g) for g in globs)
        narrow = ["system", "system.*", "dhcp", "dhcp.*", "firewall", "firewall.*", "network.loopback*",
                  "network.globals*", "network.lan*", "network.wan*"]
        for missing in (None, "uci_get_redacts_credentials"):
            with self.subTest(missing=missing):
                policies, stderr = self.r14_policies("pin", missing)
                # (and, since r16, the approval section the change policies name, which is not a policy)
                self.assertEqual(list(policies), ["read_ubus", "read_uci", "read_log", "approval", "change", "change_ubus"])
                read_ubus, read_uci = policies["read_ubus"], policies["read_uci"]
                self.assertEqual(read_ubus["tools"], ["ubus_call", "ubus_read"])
                self.assertEqual(read_uci["tools"], ["uci_get"])
                for read in (read_ubus, read_uci):
                    self.assertNotIn("mfa_tools", read)
                self.assertTrue(covers(read_ubus["scopes"], "rc.list"), read_ubus["scopes"])
                for refused in ("service.list", "service.set", "service.state", "rc.init"):
                    self.assertFalse(covers(read_ubus["scopes"], refused), (refused, read_ubus["scopes"]))
                # netryx's reads are the owner's own grant (a `netryx_reads` policy of their own): the
                # package lets a scheduled job make the call, and writes nothing that answers it.
                self.assertFalse(covers(read_ubus["scopes"], "netryx.devices"), read_ubus["scopes"])
                self.assertFalse([s for s in read_ubus["scopes"] if s.split(".")[0] == "service"], read_ubus["scopes"])
                if missing:
                    self.assertEqual(read_uci["scopes"], narrow)
                    self.assertEqual(stderr.count("does not report that uci_get redacts credentials"), 1, stderr)
                    for scope in ("transmission", "transmission.settings.rpc_password", "adguardhome",
                                  "hermes", "openwrt-mcp", "wireless", "network.wg0"):
                        self.assertFalse(covers(read_uci["scopes"], scope), scope)
                else:
                    self.assertEqual(read_uci["scopes"], ["*"])
                    for scope in ("transmission", "transmission.settings.rpc_password", "adguardhome",
                                  "vnstat", "tor", "tailscale.settings", "wireless", "network"):
                        self.assertTrue(covers(read_uci["scopes"], scope), scope)
                # The change side is what it was: rc.list and a package's config reach no change tool.
                self.assertEqual(policies["change"]["tools"], ["uci_apply", "uci_confirm"])
                self.assertEqual(policies["change"]["scopes"],
                                 ["network", "network.*", "wireless", "wireless.*", "firewall", "firewall.*",
                                  "dhcp", "dhcp.*", "system", "system.*"])
                for scope in ("transmission", "transmission.settings", "hermes.main", "openwrt-mcp"):
                    self.assertFalse(covers(policies["change"]["scopes"], scope), scope)
                self.assertFalse(covers(policies["change_ubus"]["scopes"], "rc.list"))
                self.assertFalse(covers(policies["change_ubus"]["scopes"], "service.list"))

    def test_owner_note_speaks_of_a_terminal_only_to_an_agent_that_has_one(self):
        for tools, has in (("file,terminal,memory", True), ("hermes-telegram", True), ("debugging", True), ("", False),
                           ("hermes-webhook", False),
                           ("file,web,memory,skills,clarify", False)):
            with self.subTest(tools=tools):
                (self.home / "config.yaml").unlink(missing_ok=True)
                self.assertEqual(self.bridge("owner", factor="pin", tools=tools).returncode, 0)
                prompt = self.config()["agent"]["system_prompt"]
                self.assertEqual("use your own terminal" in prompt, has)
                self.assertEqual("Your terminal runs in a sandbox" in prompt, has)
                self.assertEqual("You have no terminal" in prompt, not has)
                self.assertIn("Look at the router's state with ubus_read", prompt)
        # The init always hands the bridge the providers UCI names, none or some: that is another list.
        for raw in ("", "second|Second|http://127.0.0.1:9/v1|/etc/hermes-agent/second.key|gpt-4o-mini"):
            with self.subTest(providers=raw), patch.dict(self.env, HERMES_OPENWRT_PROVIDERS=raw):
                (self.home / "config.yaml").unlink(missing_ok=True)
                result = self.bridge("owner", factor="pin", tools="terminal,memory")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("use your own terminal", self.config()["agent"]["system_prompt"])

    def test_owner_note_says_how_to_read_a_service_and_its_settings(self):
        # The same run on 2026-10-09: having started three services it could not see, the agent told
        # the owner it could not confirm any was running. The owner note says where a service's state
        # and a package's settings are read, and that a start is not confirmed until rc list says
        # running, whatever the factor, and the gateway loads it.
        sentences = ("Look at the router's state with ubus_read where you have it",
                     "Read a service's state with that tool or ubus_call on rc list",
                     "whether the service is enabled and running",
                     "a package's settings with uci_get on its config",
                     "never tell the owner a service started until rc list says it is running")
        env = {k: v for k, v in self.env.items() if k != "HERMES_EPHEMERAL_SYSTEM_PROMPT"}
        for factor in ("none", "pin", "totp", "pin+totp"):
            with self.subTest(factor=factor):
                (self.home / "config.yaml").unlink(missing_ok=True)
                self.assertEqual(self.bridge("owner", factor=factor).returncode, 0)
                prompt = self.config()["agent"]["system_prompt"]
                loaded = subprocess.run(["python3", "-c", "from gateway.run import GatewayRunner; "
                                         "print(GatewayRunner._load_ephemeral_system_prompt())"],
                                        env=env, check=False, capture_output=True, text=True)
                self.assertEqual(loaded.returncode, 0, loaded.stderr)
                for sentence in sentences:
                    self.assertIn(sentence, prompt)
                    self.assertIn(sentence, loaded.stdout)
        for other in ("assistant", "root"):
            self.assertEqual(self.bridge(other).returncode, 0)
            self.assertNotIn("rc list", self.config().get("agent", {}).get("system_prompt") or "")

    def test_package_policy_only_when_every_condition_holds(self):
        # The package policy (apk_add, asking the factor) is written only when the owner opted in
        # (hermes.security.packages=official), a factor is set and openwrt-mcp reports
        # apk_add_official_feed_only. Each condition is taken away alone; an opt-in that cannot be
        # honoured says why in one line, and an unmet condition other than the opt-in is never silent.
        config = Path("/etc/config/openwrt-mcp")
        original = config.read_bytes() if config.exists() else None

        def restore():
            if original is None:
                config.unlink(missing_ok=True)
            else:
                config.write_bytes(original)
        self.addCleanup(restore)
        self.addCleanup(subprocess.run, ["openwrt-mcp", "unpair", "hermes-unit"], capture_output=True)
        config.write_text("config server\n\toption listen '127.0.0.1:8730'\n")
        token = self.home / "unit.token"
        token.unlink(missing_ok=True)
        binary, real = Path("/usr/bin/openwrt-mcp"), Path("/usr/bin/openwrt-mcp.real")
        binary.rename(real)

        def put_back():
            if real.exists():
                real.replace(binary)
        self.addCleanup(put_back)

        def stand_in(apk):
            # The installed binary's status, with apk_add_official_feed_only as an openwrt-mcp
            # 0.5.0.4 would give it, or without it as an older one does.
            fix = ('c["apk_add_official_feed_only"] = True' if apk
                   else 'c.pop("apk_add_official_feed_only", None)')
            binary.write_text("#!/bin/sh\nif [ \"$1\" = status ]; then\n"
                              "\t/usr/bin/openwrt-mcp.real \"$@\" | python3 -c 'import json, sys; "
                              "d = json.load(sys.stdin); c = d.setdefault(\"capabilities\", {}); %s; "
                              "json.dump(d, sys.stdout)'\n"
                              "\texit\nfi\nexec /usr/bin/openwrt-mcp.real \"$@\"\n" % fix)
            binary.chmod(0o755)

        def agent(factor, packages):
            script = (f". /lib/functions.sh; . {shlex.quote(str(FILES / 'hermes-agent.init'))}; "
                      f"hermes_mcp_agent unit {shlex.quote(str(token))} {factor} 20m 3 1h {packages}")
            return subprocess.run(["sh", "-c", script], check=False, capture_output=True, text=True)

        def show():
            return subprocess.run(["uci", "-q", "show", "openwrt-mcp"], check=True, capture_output=True,
                                  text=True).stdout.splitlines()

        def section(name):
            return {line.split(".", 2)[2].split("=", 1)[0]: line.split("=", 1)[1] for line in show()
                    if line.startswith(f"openwrt-mcp.{name}.")}

        def has_policy():
            return "openwrt-mcp.hermes_unit_packages=policy" in show()

        # Every condition: the policy, asking what the change policies ask.
        stand_in(apk=True)
        result = agent("pin", "official")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(has_policy(), result.stderr)
        body = section("hermes_unit_packages")
        self.assertEqual((body["client"], body["tools"], body["scopes"], body["mfa_tools"]),
                         ("'hermes-unit'", "'apk_add'", "'*'", "'*'"))
        change = section("hermes_unit_change")
        for key in ("mfa_factor", "mfa_window", "mfa_max_failures", "mfa_lockout"):
            self.assertEqual(body[key], change[key], key)
        self.assertEqual(body["mfa_factor"], "'pin'")
        self.assertNotIn("apk_add", result.stderr)
        # No other policy grants apk_add.
        granting = [line for line in show() if line.endswith(".tools='apk_add'") or "'apk_add'" in line]
        self.assertEqual(granting, ["openwrt-mcp.hermes_unit_packages.tools='apk_add'"])
        # A start that changes nothing writes nothing.
        before, inode = config.read_bytes(), config.stat().st_ino
        self.assertEqual(agent("pin", "official").returncode, 0)
        self.assertEqual(config.read_bytes(), before)
        self.assertEqual(config.stat().st_ino, inode, "the file was written again though nothing changed")
        # The owner did not opt in: no policy, and nothing said, since nothing was asked for.
        result = agent("pin", "off")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(has_policy(), "the policy stayed when the opt-in was taken back")
        self.assertNotIn("packages", result.stderr)
        # No factor: no policy, one line naming the factor.
        result = agent("none", "official")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(has_policy())
        self.assertEqual(result.stderr.count("hermes.security.packages"), 1, result.stderr)
        self.assertIn("no second factor", result.stderr)
        # An openwrt-mcp that does not say apk_add installs official packages only: no policy, one
        # line naming openwrt-mcp and the version that does.
        stand_in(apk=False)
        result = agent("pin", "official")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(has_policy())
        self.assertEqual(result.stderr.count("hermes.security.packages"), 1, result.stderr)
        self.assertIn("apk_add installs from the official feed only", result.stderr)
        self.assertIn("0.5.0.4", result.stderr)
        # Not vacuous: back to every condition, the policy is back.
        stand_in(apk=True)
        self.assertEqual(agent("pin", "official").returncode, 0)
        self.assertTrue(has_policy())

    def _start(self, uci, data_dir=None, path=None):
        """The init's own start_service as root, after some UCI lines; the CompletedProcess."""
        script = f'''
mkdir -p /etc/hermes-agent /var/lock /var/run /var/state
printf '%s' 'provider-canary-runtime' > /etc/hermes-agent/provider.key
uci set hermes.main.enabled=1
uci set hermes.main.mem_max_mb=0
uci set hermes.main.data_dir={shlex.quote(str(data_dir or self.home))}
uci -q delete hermes.main.profile
uci -q delete hermes.security
uci set hermes.telegram.enabled=0
{uci}
uci commit hermes
. /lib/functions.sh
. /lib/functions/procd.sh
initscript=/etc/init.d/hermes-agent
. {shlex.quote(str(FILES / "hermes-agent.init"))}
_procd_ubus_call() {{ json_dump; }}
procd_open_service hermes-agent /etc/init.d/hermes-agent
start_service || exit 1
procd_close_service
'''
        self.addCleanup(subprocess.run, ["sh", "-c", "uci -q delete hermes.security; uci commit hermes"])
        env = dict(os.environ, PATH=path + ":" + os.environ["PATH"]) if path else None
        return subprocess.run(["sh", "-c", script], text=True, check=False, capture_output=True, env=env)

    def network_table(self):
        return subprocess.run(["nft", "list", "table", "inet", "hermes_agent"], capture_output=True, text=True, check=False)

    def test_limits_go_in_with_the_start_and_the_option_is_read(self):
        self.addCleanup(subprocess.run, ["python3", "-I", "-B", "/usr/libexec/hermes-net", "remove"], capture_output=True, check=False)
        uid = pwd.getpwnam("hermes").pw_uid
        match = f"meta skuid {uid} jump agent"

        def env_of(result):
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)["instances"]["instance1"]["env"]
        # Unset is limited, for both profiles that run as hermes, with nothing asked of the owner.
        for setup in ("", "uci set hermes.main.profile=assistant"):
            with self.subTest(setup=setup):
                subprocess.run(["nft", "delete", "table", "inet", "hermes_agent"], capture_output=True, check=False)
                self.assertEqual(env_of(self._start(setup))["HERMES_OPENWRT_NETWORK"], "limited")
                self.assertIn(match, self.network_table().stdout)
        # open takes them away, and says so at every start.
        opened = self._start("uci set hermes.security=security\nuci set hermes.security.agent_network=open")
        self.assertEqual(env_of(opened)["HERMES_OPENWRT_NETWORK"], "open")
        self.assertNotEqual(self.network_table().returncode, 0)
        self.assertIn("agent_network is open", opened.stderr)
        # The root profile is outside them by definition, and the start says that too.
        self.assertEqual(self._start("").returncode, 0)
        self.assertEqual(self.network_table().returncode, 0)
        root = self._start("uci set hermes.main.profile=root")
        self.assertEqual(root.returncode, 0, root.stderr)
        self.assertNotEqual(self.network_table().returncode, 0)
        self.assertIn("runs outside the agent's network limits", root.stderr)
        for value in ("closed", "Limited", "on"):
            with self.subTest(value=value):
                refused = self._start(f"uci set hermes.security=security\nuci set hermes.security.agent_network={value}")
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("hermes.security.agent_network", refused.stderr)
        # A start that cannot have them does not happen, and says what would let it.
        with tempfile.TemporaryDirectory() as tmp:
            stand_in = Path(tmp) / "nft"
            stand_in.write_text("#!/bin/sh\nexit 1\n")
            stand_in.chmod(0o755)
            refused = self._start("", path=tmp)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("could not be applied", refused.stderr)
        self.assertIn("agent_network=open", refused.stderr)
        self.assertNotIn("instance1", refused.stdout)

    def test_wrapper_applies_the_limits_before_every_exec(self):
        self.addCleanup(subprocess.run, ["python3", "-I", "-B", "/usr/libexec/hermes-net", "remove"], capture_output=True, check=False)
        cli = Path("/usr/bin/hermes")
        original = cli.read_bytes()
        self.addCleanup(cli.write_bytes, original)
        marker = self.home / "started"
        cli.write_text(f"#!/bin/sh\necho started > {marker}\n"
                       "exec python3 -c 'import json,os; print(json.dumps(dict(os.environ)))'\n")
        self.assertEqual(self.configure(endpoint="http://127.0.0.1:9/v1").returncode, 0)
        key = self.home / "key"
        key.write_text("provider-runtime-canary")
        env = dict(self.env, OPENAI_BASE_URL="http://127.0.0.1:9/v1", HERMES_MODEL="runtime-model",
                   HERMES_MEM_MAX_MB="0", HERMES_OPENWRT_TOOLSETS="memory")

        def wrapper(extra=None, drop=()):
            run_env = {k: v for k, v in dict(env, **(extra or {})).items() if k not in drop}
            return subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key)], env=run_env, check=False,
                                  capture_output=True, text=True)
        uid = pwd.getpwnam("hermes").pw_uid
        # A respawn with the option as the init set it, and one that lost the variable: both limited.
        for case, extra, drop in (("limited", {"HERMES_OPENWRT_NETWORK": "limited"}, ()), ("unset", None, ("HERMES_OPENWRT_NETWORK",))):
            with self.subTest(case=case):
                subprocess.run(["nft", "delete", "table", "inet", "hermes_agent"], capture_output=True, check=False)
                marker.unlink(missing_ok=True)
                result = wrapper(extra, drop)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(marker.exists(), "measured nothing: the gateway did not start")
                self.assertIn(f"meta skuid {uid} jump agent", self.network_table().stdout)
                self.assertNotIn("HERMES_OPENWRT_NETWORK", gateway_json(result.stdout))
        # open, and the root profile, run the gateway with nothing put in.
        for case, extra in (("open", {"HERMES_OPENWRT_NETWORK": "open"}),
                            ("root", {"HERMES_OPENWRT_NETWORK": "limited", "HERMES_OPENWRT_PROFILE": "root"})):
            with self.subTest(case=case):
                subprocess.run(["nft", "delete", "table", "inet", "hermes_agent"], capture_output=True, check=False)
                result = wrapper(extra)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotEqual(self.network_table().returncode, 0)
        # A respawn that cannot have them does not reach the gateway.
        marker.unlink(missing_ok=True)
        subprocess.run(["nft", "delete", "table", "inet", "hermes_agent"], capture_output=True, check=False)
        with tempfile.TemporaryDirectory() as tmp:
            stand_in = Path(tmp) / "nft"
            stand_in.write_text("#!/bin/sh\nexit 1\n")
            stand_in.chmod(0o755)
            result = wrapper({"HERMES_OPENWRT_NETWORK": "limited", "PATH": tmp + ":" + os.environ["PATH"]})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("could not be applied", result.stderr)
        self.assertFalse(marker.exists(), "the gateway started without the limits")

    def test_owner_note_says_the_network_is_limited(self):
        url = "http://127.0.0.1:8730/mcp"

        def note(network, profile="owner"):
            (self.home / "config.yaml").unlink(missing_ok=True)
            env = {k: v for k, v in self.env.items() if k != "HERMES_OPENWRT_NETWORK"}
            env["HERMES_OPENWRT_FACTOR"] = "pin"
            if network is not None:
                env["HERMES_OPENWRT_NETWORK"] = network
            args = ["python3", str(FILES / "set-toolsets.py"), str(self.home), "memory", url,
                    "http://127.0.0.1:9/v1", "runtime-model", profile]
            result = subprocess.run(args, env=env, check=False, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            config = self.config()
            return (config.get("agent") or {}).get("system_prompt", ""), ((config.get("platform_hints") or {}).get("cron") or {}).get("append", "")
        said = ("No route to host", "closed to them on purpose", "ping still answers")
        for where in note("limited"):
            for sentence in said:
                self.assertIn(sentence, where)
        for network in ("open", None):
            for where in note(network):
                self.assertTrue(where)
                self.assertNotIn(said[0], where)
        bad = subprocess.run(["python3", str(FILES / "set-toolsets.py"), str(self.home), "memory", url,
                              "http://127.0.0.1:9/v1", "runtime-model", "owner"],
                             env=dict(self.env, HERMES_OPENWRT_FACTOR="pin", HERMES_OPENWRT_NETWORK="maybe"),
                             check=False, capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)

    def test_security_options_refuse_bad_values(self):
        good = self._start("uci set hermes.security=security\nuci set hermes.security.factor=pin+totp\n"
                           "uci set hermes.security.window=1h30m\nuci set hermes.security.max_failures=3\n"
                           "uci set hermes.security.lockout=2d")
        self.assertEqual(good.returncode, 0, good.stderr)
        self.assertEqual(json.loads(good.stdout)["instances"]["instance1"]["env"]["HERMES_OPENWRT_FACTOR"], "pin+totp")
        self.assertEqual(json.loads(good.stdout)["instances"]["instance1"]["env"]["HERMES_OPENWRT_PACKAGES"], "off")
        for option, value in (("factor", "sms"), ("window", "15"), ("window", "soon"), ("lockout", "-5m"),
                              ("max_failures", "0"), ("max_failures", "five"), ("packages", "yes"),
                              ("packages", "Official"), ("packages", "all"), ("packages", "none"), ("packages", "official,custom")):
            with self.subTest(option=option, value=value):
                result = self._start(f"uci set hermes.security=security\nuci set hermes.security.{option}={value}")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("hermes.security", result.stderr)
        # Left alone, nothing is configured: the factor is none.
        unset = self._start("")
        self.assertEqual(json.loads(unset.stdout)["instances"]["instance1"]["env"]["HERMES_OPENWRT_FACTOR"], "none")
        self.assertEqual(json.loads(unset.stdout)["instances"]["instance1"]["env"]["HERMES_OPENWRT_PACKAGES"], "off")
        # Opted in, but the openwrt-mcp installed beside it does not say apk_add installs official
        # packages only (until it does): the start goes on, and the gateway is told packages are off,
        # because what it is told is read back from the policies written, never from the opt-in.
        opted = self._start("uci set hermes.security=security\nuci set hermes.security.factor=pin\n"
                            "uci set hermes.security.packages=official")
        self.assertEqual(opted.returncode, 0, opted.stderr)
        status = subprocess.run(["openwrt-mcp", "status", "--json", "--audit", "0"], check=False,
                                capture_output=True, text=True)
        has_apk = (json.loads(status.stdout or "{}").get("capabilities") or {}).get("apk_add_official_feed_only") is True
        self.assertEqual(json.loads(opted.stdout)["instances"]["instance1"]["env"]["HERMES_OPENWRT_PACKAGES"],
                         "granted" if has_apk else "off")
        # And only the owner profile has one.
        assistant = self._start("uci set hermes.main.profile=assistant\nuci set hermes.security=security\n"
                                "uci set hermes.security.factor=sms\nuci set hermes.security.packages=yes")
        self.assertEqual(assistant.returncode, 0, assistant.stderr)

    def test_init_runs_the_bridge_as_the_agents_user(self):
        # The init checks the configuration before it opens an instance, by running the
        # same bridge the wrapper runs, and for the same reason as the wrapper's: it writes
        # and reads what the agent can write, so it is run as the agent's user.
        helper = Path("/usr/libexec/hermes-set-toolsets")
        original = helper.read_bytes()
        self.addCleanup(helper.write_bytes, original)
        marker = self.home / "bridge.uid"
        helper.write_text(f"import os\nopen({str(marker)!r}, 'w').write(str(os.getuid()))\n")
        for profile, want in (("owner", str(pwd.getpwnam("hermes").pw_uid)), ("assistant", str(pwd.getpwnam("hermes").pw_uid)),
                              ("root", "0")):
            with self.subTest(profile=profile):
                marker.unlink(missing_ok=True)
                result = self._start(f"uci set hermes.main.profile={profile}")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(marker.read_text().strip(), want)

    def test_start_refuses_a_data_dir_it_cannot_give_to_the_agent(self):
        # The agent has to be able to write where its data is. A directory chown cannot give
        # away (a read-only mount) or whose ownership the filesystem ignores (FAT) would
        # otherwise start a gateway that dies on its first write.
        plain = self.home / "plain"
        plain.mkdir()
        stubs = Path(tempfile.mkdtemp(prefix="stub-chown-"))
        self.addCleanup(shutil.rmtree, stubs, True)
        (stubs / "chown").write_text("#!/bin/sh\nexit 0\n")
        (stubs / "chown").chmod(0o755)
        ignored = self._start("", data_dir=plain, path=str(stubs))
        self.assertNotEqual(ignored.returncode, 0)
        self.assertIn("cannot write in", ignored.stderr)
        self.assertIn("Unix ownership", ignored.stderr)
        mount = self.home / "ro"
        mount.mkdir()
        subprocess.run(["mount", "-t", "tmpfs", "-o", "ro,size=1m", "tmpfs", str(mount)], check=True)
        self.addCleanup(subprocess.run, ["umount", str(mount)])
        locked = self._start("", data_dir=mount)
        self.assertNotEqual(locked.returncode, 0)
        self.assertIn("cannot give", locked.stderr)
        # With a chown that works, the same kind of directory is handed over and starts.
        fine = self.home / "fine"
        fine.mkdir()
        started = self._start("", data_dir=fine)
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertEqual(fine.stat().st_uid, pwd.getpwnam("hermes").pw_uid)
        # The root profile hands it to root instead, and asks nothing of hermes.
        started_root = self._start("uci set hermes.main.profile=root", data_dir=fine)
        self.assertEqual(started_root.returncode, 0, started_root.stderr)
        self.assertEqual(fine.stat().st_uid, 0)

    # ---- Further providers: UCI sections, offered by /model per chat ----

    PROVIDERS = ("claude|Anthropic|https://api.anthropic.com/v1|/etc/hermes-agent/claude.key|claude-haiku-4-5;"
                 "local|Local model|http://127.0.0.1:8/v1|/etc/hermes-agent/local.key|local-model")

    def configure_providers(self, raw, endpoint="http://127.0.0.1:9/v1"):
        env = dict(self.env, HERMES_OPENWRT_PROVIDERS=raw)
        args = ["python3", str(FILES / "set-toolsets.py"), str(self.home), "memory", "", endpoint, "runtime-model"]
        return subprocess.run(args, env=env, text=True, check=False, capture_output=True)

    def upstream(self, code, as_agent=False, **extra):
        # Upstream's own resolvers, run the way the gateway runs them, in a subprocess
        # with the keys the wrapper would have exported. as_agent runs them as the user the
        # agent runs as, for what the agent itself would have written into its data directory.
        env = dict(self.env, OPENAI_API_KEY="main-key-canary", **extra)
        command = (DROP + ["hermes"] if as_agent else []) + ["python3", "-c", code]
        return subprocess.run(command, env=env, check=False, capture_output=True, text=True)

    def test_extra_providers_reach_upstream(self):
        # 2026-09-25: three agents at once on three providers, asked for on the router.
        # Each UCI provider has to be one upstream resolves, lists in /model and
        # switches a chat to, with the key the wrapper read from its file.
        result = self.configure_providers(self.PROVIDERS)
        self.assertEqual(result.returncode, 0, result.stderr)
        providers = self.config()["providers"]
        self.assertEqual(providers["claude"]["key_env"], "HERMES_PROVIDER_CLAUDE_KEY")
        self.assertEqual(providers["local"]["api"], "http://127.0.0.1:8/v1")
        self.assertNotIn("sk-", yaml.safe_dump(self.config()))
        code = (
            "from hermes_cli.config import load_config, get_compatible_custom_providers\n"
            "from hermes_cli.runtime_provider import resolve_runtime_provider\n"
            "from hermes_cli.model_switch import switch_model\nfrom hermes_cli.model_switch_providers import list_picker_providers\n"
            "cfg = load_config()\n"
            "r = resolve_runtime_provider(requested='claude')\n"
            "assert r['base_url'] == 'https://api.anthropic.com/v1', r\n"
            "assert r['api_key'] == 'claude-key-canary'\n"
            "slugs = [p.get('slug') for p in list_picker_providers(current_provider='custom', "
            "current_base_url='http://127.0.0.1:9/v1', current_model='runtime-model', "
            "user_providers=cfg.get('providers'), custom_providers=get_compatible_custom_providers(cfg), max_models=5)]\n"
            "assert 'claude' in slugs and 'local' in slugs, slugs\n"
            "s = switch_model(raw_input='local-model', explicit_provider='local', current_provider='custom', "
            "current_model='runtime-model', current_base_url='http://127.0.0.1:9/v1', current_api_key='main-key-canary', "
            "user_providers=cfg.get('providers'), custom_providers=get_compatible_custom_providers(cfg))\n"
            "assert s.success and s.base_url == 'http://127.0.0.1:8/v1' and s.api_key == 'local-key-canary', s\n"
        )
        check = self.upstream(code, HERMES_PROVIDER_CLAUDE_KEY="claude-key-canary",
                              HERMES_PROVIDER_LOCAL_KEY="local-key-canary")
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        # And the main provider still passes the preflight beside them.
        env = dict(self.env, OPENAI_BASE_URL="http://127.0.0.1:9/v1", HERMES_MODEL="runtime-model",
                   OPENAI_API_KEY="main-key-canary", HERMES_PROVIDER_CLAUDE_KEY="claude-key-canary")
        pre = subprocess.run(["python3", str(FILES / "runtime-check.py")], env=env, check=False,
                             capture_output=True, text=True)
        self.assertEqual(pre.returncode, 0, pre.stderr)

    def test_provider_names_upstream_owns_are_refused(self):
        # Upstream resolves its built-in providers before `providers`, so a section
        # called anthropic would send the chat to the native provider, not this one.
        for raw in ("anthropic|A|https://api.anthropic.com/v1|/k|m",
                    "openrouter|O|https://openrouter.ai/api/v1|/k|m",
                    "custom|C|http://127.0.0.1:9/v1|/k|m",
                    "uci|U|http://127.0.0.1:9/v1|/k|m",
                    "Bad Name|B|http://127.0.0.1:9/v1|/k|m",
                    "ftp|F|ftp://127.0.0.1/v1|/k|m",
                    "nomodel|N|http://127.0.0.1:9/v1|/k|",
                    "twice|T|http://127.0.0.1:9/v1|/k|m;twice|T|http://127.0.0.1:9/v1|/k|m",
                    "short|S|http://127.0.0.1:9/v1"):
            with self.subTest(raw=raw):
                content = "model_catalog: {}\n"
                (self.home / "config.yaml").write_text(content)
                result = self.configure_providers(raw)
                self.assertNotEqual(result.returncode, 0, raw)
                self.assertEqual((self.home / "config.yaml").read_text(), content)

    def test_operator_provider_entries_survive(self):
        mine = {"api": "http://127.0.0.1:7/v1", "api_key": "operator-owned"}
        (self.home / "config.yaml").write_text(yaml.safe_dump({"providers": {"mine": mine}}))
        self.assertEqual(self.configure_providers(self.PROVIDERS).returncode, 0)
        self.assertEqual(self.config()["providers"]["mine"], mine)
        # A UCI provider dropped from UCI leaves; the operator's stays.
        self.assertEqual(self.configure_providers(self.PROVIDERS.split(";")[0]).returncode, 0)
        # uci is the main model's own entry, written with the endpoint.
        self.assertEqual(sorted(self.config()["providers"]), ["claude", "mine", "uci"])
        self.assertEqual(self.configure_providers("").returncode, 0)
        self.assertEqual(sorted(self.config()["providers"]), ["mine", "uci"])
        self.assertEqual(self.config()["providers"]["mine"], mine)
        # An operator entry with a UCI provider's name is refused, not overwritten.
        before = (self.home / "config.yaml").read_text()
        result = self.configure_providers("mine|Mine|http://127.0.0.1:9/v1|/k|m")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.home / "config.yaml").read_text(), before)
        # Unset means untouched: callers that predate providers change nothing here.
        self.assertEqual(self.configure(endpoint="http://127.0.0.1:9/v1").returncode, 0)
        self.assertEqual(self.config()["providers"]["mine"], mine)
        # So is an operator entry that took the main model's name.
        config = self.config()
        config["providers"]["uci"] = mine
        (self.home / "config.yaml").write_text(yaml.safe_dump(config))
        before = (self.home / "config.yaml").read_text()
        result = self.configure(endpoint="http://127.0.0.1:9/v1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.home / "config.yaml").read_text(), before)

    def test_wrapper_exports_provider_keys_and_drops_missing_ones(self):
        cli = Path("/usr/bin/hermes")
        original = cli.read_bytes()
        self.addCleanup(cli.write_bytes, original)
        cli.write_text("#!/bin/sh\nexec python3 -c 'import json,os; print(json.dumps(dict(os.environ)))'\n")
        endpoint = "http://127.0.0.1:9/v1"
        key = self.home / "key"
        key.write_text("main-key-canary")
        claude_key = self.home / "claude.key"
        claude_key.write_text("  claude-key-canary\n")
        missing = self.home / "local.key"
        raw = (f"claude|Anthropic|https://api.anthropic.com/v1|{claude_key}|claude-haiku-4-5;"
               f"local|Local|http://127.0.0.1:9/v1|{missing}|local-model")
        env = dict(self.env, HERMES_OPENWRT_TOOLSETS="memory", HERMES_OPENWRT_MCP_URL="",
                   HERMES_MEM_MAX_MB="0", OPENAI_BASE_URL=endpoint, HERMES_MODEL="runtime-model",
                   HERMES_OPENWRT_PROVIDERS=raw, HERMES_PROVIDER_STALE_KEY="stale-canary")
        result = subprocess.run(["sh", str(FILES / "hermes-gateway"), str(key)],
                                env=env, check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        child = gateway_json(result.stdout)
        self.assertEqual(child["HERMES_PROVIDER_CLAUDE_KEY"], "claude-key-canary")
        self.assertNotIn("HERMES_PROVIDER_LOCAL_KEY", child)
        self.assertNotIn("HERMES_PROVIDER_STALE_KEY", child)
        self.assertNotIn("HERMES_OPENWRT_PROVIDERS", child)
        # uci is the main model's own entry; local, whose key is missing, is left out.
        self.assertEqual(sorted(self.config()["providers"]), ["claude", "uci"])
        self.assertIn(str(missing), result.stderr)

    def test_provider_keys_absent_from_procd(self):
        _parsed, raw = self._service_instance_json(provider=True)
        self.assertNotIn("claude-canary-runtime", raw)
        parsed = json.loads(raw)
        self.assertIn("/etc/hermes-agent/claude.key", parsed["instances"]["instance1"]["env"]["HERMES_OPENWRT_PROVIDERS"])

    def test_bad_provider_section_refuses_the_start(self):
        # A bad section anywhere, not only the last one: OpenWrt's config_foreach
        # carries on past a failing callback and reports only the last status.
        script = f'''
mkdir -p /etc/hermes-agent /var/lock /var/run /var/state
printf '%s' 'provider-canary-runtime' > /etc/hermes-agent/provider.key
uci set hermes.main.enabled=1
uci set hermes.main.mem_max_mb=0
uci set hermes.main.data_dir={shlex.quote(str(self.home))}
uci set hermes.telegram.enabled=0
uci set hermes.broken=provider
uci set hermes.broken.base_url=http://127.0.0.1:9/v1
uci set hermes.fine=provider
uci set hermes.fine.base_url=http://127.0.0.1:9/v1
uci set hermes.fine.model=m
uci commit hermes
. /lib/functions.sh
. /lib/functions/procd.sh
initscript=/etc/init.d/hermes-agent
. {shlex.quote(str(FILES / "hermes-agent.init"))}
_procd_ubus_call() {{ json_dump; }}
procd_open_service hermes-agent /etc/init.d/hermes-agent
start_service; echo "start=$?"
'''
        self.addCleanup(subprocess.run, ["sh", "-c", "uci -q delete hermes.broken; uci -q delete hermes.fine; uci commit hermes"])
        result = subprocess.run(["sh", "-c", script], text=True, check=False, capture_output=True)
        self.assertIn("start=1", result.stdout, result.stdout + result.stderr)
        self.assertIn("provider 'broken' needs base_url and model", result.stderr)

    def test_preflight_protects_provider_keys(self):
        self.assertEqual(self.configure_providers(self.PROVIDERS.split(";")[0]).returncode, 0)
        env = dict(self.env, OPENAI_BASE_URL="http://127.0.0.1:9/v1", HERMES_MODEL="runtime-model",
                   OPENAI_API_KEY="main-key-canary", HERMES_PROVIDER_CLAUDE_KEY="claude-key-canary")
        (self.home / ".env").write_text("HERMES_PROVIDER_CLAUDE_KEY=conflict-canary\n")
        result = subprocess.run(["python3", str(FILES / "runtime-check.py")], env=env, check=False,
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("conflict-canary", result.stdout + result.stderr)
        self.assertIn("HERMES_PROVIDER_CLAUDE_KEY", result.stderr)

    def test_openai_api_is_hidden_from_the_picker(self):
        # OPENAI_API_KEY carries the main key for whatever endpoint UCI names; upstream
        # read it as a signed-in OpenAI API and offered "openai-api" in /model, which
        # would send that key to api.openai.com.
        (self.home / "config.yaml").write_text(yaml.safe_dump({"model_catalog": {"excluded_providers": ["nous"]}}))
        self.assertEqual(self.configure(endpoint="http://127.0.0.1:9/v1").returncode, 0)
        excluded = self.config()["model_catalog"]["excluded_providers"]
        self.assertEqual(excluded, ["nous", "openai-api"])
        code = (
            "from hermes_cli.config import load_config, get_compatible_custom_providers\n"
            "from hermes_cli.model_switch_providers import list_picker_providers\n"
            "cfg = load_config()\n"
            "slugs = [p.get('slug') for p in list_picker_providers(current_provider='custom', "
            "current_base_url='http://127.0.0.1:9/v1', current_model='runtime-model', "
            "user_providers=cfg.get('providers'), custom_providers=get_compatible_custom_providers(cfg), "
            "max_models=5, excluded_providers=cfg['model_catalog']['excluded_providers'])]\n"
            "assert 'openai-api' not in slugs, slugs\n"
        )
        check = self.upstream(code)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    SWITCH_CHECK = (
        # What the gateway does on /model, step by step, with upstream's own pieces: the
        # current route comes from _ModelSwitchContext.read_config, which never reads a
        # key (only a session override carries one), the picker's button is the slug of
        # the current entry, and the next turn rebuilds the agent from the override.
        "import sys\n"
        "from pathlib import Path\n"
        "from gateway.run import GatewayRunner, _resolve_runtime_agent_kwargs_for_provider\n"
        "from gateway.slash_commands_model import _ModelSwitchContext\n"
        "from hermes_cli.model_switch import switch_model\n"
        "from hermes_cli.model_switch_providers import list_picker_providers\n"
        "from run_agent import AIAgent\n"
        "import os\n"
        "endpoint, how = sys.argv[1], sys.argv[2]\n"
        "ctx = _ModelSwitchContext(session_key='s', source=None, config_path=Path(os.environ['HERMES_HOME']) / 'config.yaml',"
        " persist_global=False)\n"
        "ctx.read_config()\n"
        "assert ctx.current_api_key == '', 'the gateway now reads a key here; this check no longer models it'\n"
        # The button a person presses: the current provider's, the one the picker ticks.
        "current = [p['slug'] for p in list_picker_providers(current_provider=ctx.current_provider, "
        "current_base_url=ctx.current_base_url, current_model=ctx.current_model, user_providers=ctx.user_provs, "
        "custom_providers=ctx.custom_provs, excluded_providers=ctx.excluded_provs, max_models=5, "
        "non_blocking_catalogs=True, probe_custom_providers=False, probe_current_custom_provider=False) "
        "if p.get('is_current')]\n"
        "assert len(current) == 1, current\n"
        "explicit = current[0] if how == 'button' else ''\n"
        "s = switch_model(raw_input='vendor/other-model', explicit_provider=explicit, current_provider=ctx.current_provider, "
        "current_model=ctx.current_model, current_base_url=ctx.current_base_url, current_api_key=ctx.current_api_key, "
        "user_providers=ctx.user_provs, custom_providers=ctx.custom_provs)\n"
        "assert s.success, s.error_message\n"
        "override = {'model': s.new_model, 'provider': s.target_provider, 'api_key': s.api_key, "
        "'base_url': s.base_url, 'api_mode': s.api_mode}\n"
        "runner = object.__new__(GatewayRunner)\n"
        "runner._session_model_override = lambda key: override\n"
        "model, kwargs = runner._apply_session_model_override('s', ctx.current_model, "
        "_resolve_runtime_agent_kwargs_for_provider(s.target_provider, target_model=s.new_model))\n"
        "for name in ('model', 'request_overrides', 'capabilities'):\n"
        "    kwargs.pop(name, None)\n"
        "agent = AIAgent(model=model, quiet_mode=True, skip_context_files=True, skip_memory=True, **kwargs)\n"
        "assert model == 'vendor/other-model', model\n"
        "assert str(agent.client.base_url).rstrip('/') == endpoint, agent.client.base_url\n"
        "assert agent.client.api_key == os.environ['OPENAI_API_KEY'], 'the rebuilt agent lost the main key'\n"
    )

    def test_model_switch_keeps_the_main_key(self):
        # @measured 2026-09-25 on a Brume 2 with a Telegram bot: after /model picked a
        # model with the buttons, the next turn failed "No LLM provider configured".
        # The picker's button for a bare `custom` provider came back with no key, the
        # next turn laid that empty key over the real one, and upstream sends a custom
        # route on openrouter.ai to its own OpenRouter provider, which wants a key the
        # wrapper does not set. OpenRouter is the default endpoint, so it hit everyone.
        # The LAN address is one upstream does not trust by name (0.21.5-r8), and the
        # environment is the one the wrapper hands the gateway, CUSTOM_BASE_URL included.
        for endpoint in ("https://openrouter.ai/api/v1", "http://127.0.0.1:9/v1", "http://198.51.100.10:4110/v1"):
            self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
            started = self.wrapper_env(endpoint, key="main-key-canary")
            self.assertEqual(started.returncode, 0, started.stderr)
            gateway = gateway_json(started.stdout)
            for how in ("button", "typed"):
                with self.subTest(endpoint=endpoint, how=how):
                    check = subprocess.run(["python3", "-c", self.SWITCH_CHECK, endpoint, how], check=False,
                                           capture_output=True, text=True, env=gateway)
                    self.assertEqual(check.returncode, 0, check.stdout + check.stderr[-2000:])

    def test_provider_on_the_main_endpoint_uses_its_own_key(self):
        # @measured 2026-09-25 on a Brume 2: a UCI provider on the main model's own
        # OpenRouter address refused the start ("primary credential pool conflicts"), and
        # a chat switched to it went out with the main key, while the bare `custom` main
        # model shared its address. A second account on the same service is a real case.
        endpoint = "https://openrouter.ai/api/v1"
        raw = "flash|Flash|https://openrouter.ai/api/v1|/etc/hermes-agent/flash.key|vendor/flash-model"
        self.assertEqual(self.configure_providers(raw, endpoint=endpoint).returncode, 0)
        env = dict(self.env, OPENAI_BASE_URL=endpoint, HERMES_MODEL="runtime-model",
                   OPENAI_API_KEY="main-key-canary", HERMES_PROVIDER_FLASH_KEY="flash-key-canary")
        pre = subprocess.run(["python3", str(FILES / "runtime-check.py")], env=env, check=False,
                             capture_output=True, text=True)
        self.assertEqual(pre.returncode, 0, pre.stderr)
        code = (
            "from hermes_cli.config import load_config, get_compatible_custom_providers\n"
            "from hermes_cli.model_switch import switch_model\n"
            "cfg = load_config()\n"
            "s = switch_model(raw_input='vendor/flash-model', explicit_provider='flash', "
            "current_provider=cfg['model']['provider'], current_model='runtime-model', "
            f"current_base_url='{endpoint}', current_api_key='', user_providers=cfg.get('providers'), "
            "custom_providers=get_compatible_custom_providers(cfg))\n"
            "assert s.success and s.target_provider == 'flash', s\n"
            "assert s.api_key == 'flash-key-canary', 'switched with ' + ('the main key' if s.api_key == 'main-key-canary' else 'no key')\n"
        )
        check = self.upstream(code, HERMES_PROVIDER_FLASH_KEY="flash-key-canary")
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr[-1500:])

    def test_native_anthropic_provider_is_installed(self):
        # /model picks upstream's native Anthropic transport for api.anthropic.com
        # whatever a provider entry says, and that transport needs the SDK.
        check = self.upstream("import anthropic; from agent.anthropic_adapter import build_anthropic_client; "
                              "print(anthropic.__version__)")
        self.assertEqual(check.returncode, 0, check.stderr)

    def test_login_helper_uses_the_service_home(self):
        helper = FILES / "hermes-login"
        self.assertTrue(helper.exists(), "hermes-login is not installed")
        self.addCleanup(subprocess.run, ["sh", "-c", "uci set hermes.main.data_dir=/srv/hermes; uci commit hermes"])
        subprocess.run(["sh", "-c", f"uci set hermes.main.data_dir={shlex.quote(str(self.home))}; uci commit hermes"], check=True)
        shown = subprocess.run(["sh", str(helper), "chatgpt", "--print-home"], check=False, capture_output=True, text=True)
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertEqual(shown.stdout.strip(), str(self.home))
        bad = subprocess.run(["sh", str(helper), "other"], check=False, capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)

    def test_login_helper_signs_out(self):
        # The Providers page signs out with hermes-login chatgpt --logout; upstream's own
        # logout has to clear the tokens it filed under openai-codex, in the service's
        # data directory.
        helper = FILES / "hermes-login"
        self.assertTrue(helper.exists(), "hermes-login is not installed")
        self.addCleanup(subprocess.run, ["sh", "-c", "uci set hermes.main.data_dir=/srv/hermes; uci commit hermes"])
        subprocess.run(["sh", "-c", f"uci set hermes.main.data_dir={shlex.quote(str(self.home))}; uci commit hermes"], check=True)
        # Who the sign-in's own python runs as is recorded by a sitecustomize in the package's
        # private site-packages, which only an interpreter started with that on its path (the
        # sign-in's, not hermes-drop's isolated one) imports.
        site = Path("/usr/lib/hermes-agent/site-packages/sitecustomize.py")
        self.assertFalse(site.exists())
        self.addCleanup(site.unlink, True)
        who = self.home / "signin.uid"
        site.write_text("import os\nf = os.environ.get('GATE_UID_FILE')\n"
                        "if f:\n    open(f, 'a').write(str(os.getuid()) + '\\n')\n")
        # Written as the agent writes it: the sign-in runs as the user who owns the data
        # directory, so the tokens it files are that user's.
        saved = self.upstream("from hermes_cli.auth import _save_codex_tokens\n"
                              "_save_codex_tokens({'access_token': 'codex-access-canary', 'refresh_token': 'codex-refresh-canary'}, None)\n",
                              as_agent=True)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertIn("codex-access-canary", (self.home / "auth.json").read_text())
        who.unlink(missing_ok=True)
        out = subprocess.run(["sh", str(helper), "chatgpt", "--logout"], check=False, capture_output=True, text=True,
                             env=dict(os.environ, GATE_UID_FILE=str(who)))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("codex-access-canary", (self.home / "auth.json").read_text())
        self.assertNotIn("codex-access-canary", out.stdout + out.stderr)
        # And it ran as the agent's user, not as the root shell that started it.
        self.assertEqual(who.read_text().split(), [str(pwd.getpwnam("hermes").pw_uid)])

    def test_chatgpt_login_does_not_trip_the_preflight(self):
        # hermes-login stores the subscription's tokens with upstream's own saver and
        # points model.provider at it; the next start puts UCI's model back and the
        # preflight, which guards the main key only, still passes.
        self.assertEqual(self.configure(endpoint="http://127.0.0.1:9/v1").returncode, 0)
        code = ("from hermes_cli.auth import _save_codex_tokens, _update_config_for_provider\n"
                "_save_codex_tokens({'access_token': 'codex-access-canary', 'refresh_token': 'codex-refresh-canary'}, None)\n"
                "_update_config_for_provider('openai-codex', 'https://chatgpt.com/backend-api/codex')\n")
        saved = self.upstream(code)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertEqual(self.configure(endpoint="http://127.0.0.1:9/v1").returncode, 0)
        self.assertEqual(self.config()["model"]["provider"], "uci")
        env = dict(self.env, OPENAI_BASE_URL="http://127.0.0.1:9/v1", HERMES_MODEL="runtime-model",
                   OPENAI_API_KEY="main-key-canary")
        pre = subprocess.run(["python3", str(FILES / "runtime-check.py")], env=env, check=False,
                             capture_output=True, text=True)
        self.assertEqual(pre.returncode, 0, pre.stderr)

    # OpenAI's own API as the main endpoint. Its current models take function tools only on the
    # Responses API: @measured 2026-10-23 with curl, /v1/chat/completions answered 400 for
    # gpt-6.1-sol, gpt-5.6-luna and gpt-6-luna with a tool offered, /v1/responses gave the tool call.
    # Upstream uses Responses for that host whatever a config says, and until 0.21.5-r18 the bridge
    # wrote chat_completions and the preflight required it: on a Flint 2 with r17 the same day, every
    # start with that endpoint was "startup refused (upstream provider, endpoint, model or credential
    # conflicts with UCI)". The data-residency hosts are the same family.
    OPENAI_ENDPOINTS = ("https://api.openai.com/v1", "https://us.api.openai.com/v1")

    ROUTES_CHECK = (
        # Both routes the gateway resolves, and the agent it builds, as the wrapper leaves them.
        "import os, sys\n"
        "from hermes_cli.runtime_provider import resolve_runtime_provider as r\n"
        "endpoint, mode = sys.argv[1], sys.argv[2]\n"
        "for x in (r(), r(requested='custom')):\n"
        "    got = (x['base_url'].rstrip('/'), x['api_mode'], x['api_key'] == os.environ['OPENAI_API_KEY'])\n"
        "    assert got == (endpoint, mode, True), got\n"
        "from gateway.run import _resolve_runtime_agent_kwargs_for_provider\n"
        "from run_agent import AIAgent\n"
        "kwargs = _resolve_runtime_agent_kwargs_for_provider('uci', target_model='runtime-model')\n"
        "for name in ('model', 'request_overrides', 'capabilities'):\n"
        "    kwargs.pop(name, None)\n"
        "agent = AIAgent(model='runtime-model', quiet_mode=True, skip_context_files=True, skip_memory=True, **kwargs)\n"
        "if mode == 'anthropic_messages':\n"
        # Upstream's native Messages client is not agent.client: it keeps its own, and the address
        # it was given is the endpoint as UCI names it (the SDK adds /v1/messages itself).
        "    got = (agent.api_mode, agent._anthropic_base_url.rstrip('/'),\n"
        "           agent._anthropic_client.api_key == os.environ['OPENAI_API_KEY'])\n"
        "else:\n"
        "    got = (agent.api_mode, str(agent.client.base_url).rstrip('/'), agent.client.api_key == os.environ['OPENAI_API_KEY'])\n"
        "assert got == (mode, endpoint, True), got\n"
    )

    def test_openai_api_key_as_the_main_model_starts_on_the_responses_api(self):
        for endpoint in self.OPENAI_ENDPOINTS:
            with self.subTest(endpoint=endpoint):
                configured = self.configure(endpoint=endpoint)
                self.assertEqual(configured.returncode, 0, configured.stderr)
                self.assertEqual(self.config()["model"]["api_mode"], "codex_responses")
                # The real wrapper, bridge and preflight included, down to the gateway's exec.
                started = self.wrapper_env(endpoint, key="main-key-canary")
                self.assertEqual(started.returncode, 0, started.stderr)
                gateway = gateway_json(started.stdout)
                check = subprocess.run(["python3", "-c", self.ROUTES_CHECK, endpoint, "codex_responses"],
                                       env=gateway, check=False, capture_output=True, text=True)
                self.assertEqual(check.returncode, 0, check.stdout + check.stderr[-2000:])

    def test_responses_api_only_for_openai_itself(self):
        # The other way. A lookalike host, which upstream's host test refuses as OpenAI's, stays on
        # chat completions like any other endpoint, and so does a LAN one.
        for endpoint in ("https://api.openai.com.example.test/v1", "http://127.0.0.1:9/v1"):
            with self.subTest(endpoint=endpoint):
                self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
                self.assertEqual(self.config()["model"]["api_mode"], "chat_completions")
                started = self.wrapper_env(endpoint, key="main-key-canary")
                self.assertEqual(started.returncode, 0, started.stderr)
                check = subprocess.run(["python3", "-c", self.ROUTES_CHECK, endpoint, "chat_completions"],
                                       env=gateway_json(started.stdout), check=False, capture_output=True, text=True)
                self.assertEqual(check.returncode, 0, check.stdout + check.stderr[-2000:])
        # On OpenAI's own host, a route left on chat completions (the config r17 wrote, which bare
        # `custom` keeps over the host's own transport) is not one the bridge chose: the start is
        # refused and the file left as it is.
        endpoint = self.OPENAI_ENDPOINTS[0]
        self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
        config = self.config()
        config["model"]["api_mode"] = "chat_completions"
        (self.home / "config.yaml").write_text(yaml.safe_dump(config))
        env = dict(self.env, OPENAI_BASE_URL=endpoint, CUSTOM_BASE_URL=endpoint, HERMES_MODEL="runtime-model",
                   OPENAI_API_KEY="main-key-canary")
        pre = subprocess.run(["python3", str(FILES / "runtime-check.py")], env=env, check=False,
                             capture_output=True, text=True)
        self.assertNotEqual(pre.returncode, 0, "a chat-completions route on OpenAI's own host started")
        self.assertIn("startup refused", pre.stderr)
        self.assertNotIn("main-key-canary", pre.stdout + pre.stderr)
        self.assertEqual(self.config(), config)

    # Anthropic's own API as the main endpoint (0.21.5-r27). The package's bridge wrote chat_completions
    # for it and the preflight required that, while upstream speaks Anthropic's native Messages protocol
    # to api.anthropic.com whatever a config says (hermes_cli/providers.py host_mandated_api_mode), so
    # every start with `hermes.main.base_url` at https://api.anthropic.com/v1 was "startup refused
    # (upstream provider, endpoint, model or credential conflicts with UCI)". As a further provider
    # section (`hermes.claude`) the same endpoint always worked, since that entry names no mode.
    ANTHROPIC_ENDPOINT = "https://api.anthropic.com/v1"

    def test_anthropic_api_key_as_the_main_model_starts_on_the_messages_api(self):
        endpoint = self.ANTHROPIC_ENDPOINT
        configured = self.configure(endpoint=endpoint, model="claude-haiku-5-5")
        self.assertEqual(configured.returncode, 0, configured.stderr)
        self.assertEqual(self.config()["model"]["api_mode"], "anthropic_messages")
        # The real wrapper, bridge and preflight included, down to the gateway's exec.
        started = self.wrapper_env(endpoint, key="main-key-canary")
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertNotIn("main-key-canary", started.stderr)
        self.assertEqual(self.config()["model"]["api_mode"], "anthropic_messages")
        check = subprocess.run(["python3", "-c", self.ROUTES_CHECK, endpoint, "anthropic_messages"],
                               env=gateway_json(started.stdout), check=False, capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr[-2000:])

    # What upstream's agent/anthropic_credentials.py `_is_oauth_token` calls an OAuth token: any `sk-ant-` key
    # that does not begin `sk-ant-api`. Anthropic's Console keys now begin `sk-ant-usr-`, so for api.anthropic.com
    # the agent sent them as Claude Code (Authorization: Bearer, the claude-code and oauth betas, a claude-code
    # user agent and a "You are Claude Code" system line), which Anthropic refuses an API key with "Your credit
    # balance is too low". @measured 2026-11-22 with curl and a Console key of that shape, one token on
    # claude-haiku-5-5: x-api-key answered, the Claude Code form was refused with that message.
    API_KEY_PROBE = (
        # main.py's own directory is first on sys.path, and hermes_cli/gateway.py there would shadow
        # upstream's `gateway` package; upstream's own main.py puts its root first before it imports any.
        "import sys\n"
        "sys.path.pop(0)\n"
        "import json, os\n"
        "from agent.anthropic_credentials import _is_oauth_token, anthropic_route_is_oauth\n"
        "import agent.anthropic_adapter as adapter\n"
        "keys = {'console-usr': 'sk-ant-usr-' + 'x' * 40, 'console-api': 'sk-ant-api03-' + 'x' * 40,\n"
        "        'console-admin': 'sk-ant-admin-' + 'x' * 40, 'oauth-token': 'sk-ant-oat01-' + 'x' * 40}\n"
        "out = {'shape': {n: _is_oauth_token(k) for n, k in keys.items()},\n"
        "       'adapter_sees_it': adapter._is_oauth_token is _is_oauth_token,\n"
        "       'route': {n: anthropic_route_is_oauth('https://api.anthropic.com/v1', k, provider='custom')\n"
        "                 for n, k in keys.items()}}\n"
        "from gateway.run import _resolve_runtime_agent_kwargs_for_provider\n"
        "from run_agent import AIAgent\n"
        "kwargs = _resolve_runtime_agent_kwargs_for_provider('uci', target_model='claude-haiku-5-5')\n"
        "for name in ('model', 'request_overrides', 'capabilities'):\n"
        "    kwargs.pop(name, None)\n"
        "agent = AIAgent(model='claude-haiku-5-5', quiet_mode=True, skip_context_files=True, skip_memory=True, **kwargs)\n"
        "client = agent._anthropic_client\n"
        "headers = {k.lower(): v for k, v in client.default_headers.items()}\n"
        "out['agent'] = {'api_mode': agent.api_mode, 'oauth': agent._is_anthropic_oauth,\n"
        "                'x_api_key': client.api_key == os.environ['OPENAI_API_KEY'], 'bearer': client.auth_token,\n"
        "                'betas': headers.get('anthropic-beta', ''), 'user_agent': headers.get('user-agent', '')}\n"
        "print(json.dumps(out))\n"
    )

    def test_a_console_key_is_sent_as_an_api_key_and_never_as_claude_code(self):
        # The main key of a router on Anthropic's own API, of the shape the Console issues now, through the
        # real wrapper, bridge and preflight, and the agent upstream builds for it, as the launcher runs
        # upstream's code. An OAuth token, which only works as a Bearer, keeps the identity it needs.
        endpoint = self.ANTHROPIC_ENDPOINT
        key = "sk-ant-usr-" + "k" * 40
        started = self.wrapper_env(endpoint, key=key)
        self.assertEqual(started.returncode, 0, started.stderr)
        main = Path("/usr/lib/hermes-agent/site-packages/hermes_cli/main.py")
        original = main.read_bytes()
        self.addCleanup(main.write_bytes, original)
        main.write_text(self.API_KEY_PROBE)
        result = subprocess.run(["/usr/bin/hermes", "gateway", "run", "--external-supervisor"],
                                env=gateway_json(started.stdout), check=False, capture_output=True, text=True,
                                cwd="/", timeout=120)
        self.assertEqual(result.returncode, 0, "rc %d: %s" % (result.returncode, result.stderr[-600:]))
        self.assertNotIn(key, result.stdout + result.stderr)
        seen = json.loads(result.stdout.strip().splitlines()[-1])
        shape = {"console-usr": False, "console-api": False, "console-admin": False, "oauth-token": True}
        self.assertEqual(seen["shape"], shape)
        self.assertEqual(seen["route"], shape)
        self.assertTrue(seen["adapter_sees_it"], "the adapter holds upstream's own test of the key")
        agent = seen["agent"]
        self.assertEqual(agent["api_mode"], "anthropic_messages")
        self.assertTrue(agent["x_api_key"], agent)
        self.assertFalse(agent["oauth"], agent)
        self.assertIsNone(agent["bearer"], agent)
        self.assertNotIn("claude-code", agent["betas"] + agent["user_agent"], agent)
        self.assertNotIn("oauth", agent["betas"], agent)

    def test_messages_api_only_for_anthropic_itself(self):
        # The other way. A look-alike host, which upstream's host test refuses as Anthropic's, stays on
        # chat completions like any other endpoint.
        endpoint = "https://api.anthropic.com.example.test/v1"
        self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
        self.assertEqual(self.config()["model"]["api_mode"], "chat_completions")
        started = self.wrapper_env(endpoint, key="main-key-canary")
        self.assertEqual(started.returncode, 0, started.stderr)
        check = subprocess.run(["python3", "-c", self.ROUTES_CHECK, endpoint, "chat_completions"],
                               env=gateway_json(started.stdout), check=False, capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr[-2000:])
        # On Anthropic's own host, a route left on chat completions (what r26 wrote) is not one the
        # bridge chose: the start is refused and the file left as it is.
        endpoint = self.ANTHROPIC_ENDPOINT
        self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
        config = self.config()
        config["model"]["api_mode"] = "chat_completions"
        (self.home / "config.yaml").write_text(yaml.safe_dump(config))
        env = dict(self.env, OPENAI_BASE_URL=endpoint, CUSTOM_BASE_URL=endpoint, HERMES_MODEL="runtime-model",
                   OPENAI_API_KEY="main-key-canary")
        pre = subprocess.run(["python3", str(FILES / "runtime-check.py")], env=env, check=False,
                             capture_output=True, text=True)
        self.assertNotEqual(pre.returncode, 0, "a chat-completions route on Anthropic's own host started")
        self.assertIn("startup refused", pre.stderr)
        self.assertNotIn("main-key-canary", pre.stdout + pre.stderr)
        self.assertEqual(self.config(), config)

    # hermes.main.api_mode (0.21.5-r29). An endpoint in front of Anthropic's API that is not Anthropic's
    # own host, a lab gate on the router's loopback that signs each call for the agent, speaks the
    # Messages protocol too, but the bridge chose chat completions for it by host and upstream posted
    # /v1/chat/completions there: on a Flint 2 at r28 on 2026-12-05 every turn was "HTTP 404" from the
    # gate's proxy, which serves /v1/messages alone. Upstream has a key of its own for this, a named
    # provider's `transport` and `model.api_mode`, and takes only the modes it knows; the option hands
    # it on and chooses nothing.
    LAB_GATE = "http://127.0.0.1:9/v1"

    def test_api_mode_from_uci_puts_an_endpoint_on_the_messages_api(self):
        endpoint = self.LAB_GATE
        self.env = dict(self.env, HERMES_OPENWRT_API_MODE="anthropic_messages")
        configured = self.configure(endpoint=endpoint, model="claude-haiku-5-5")
        self.assertEqual(configured.returncode, 0, configured.stderr)
        config = self.config()
        self.assertEqual(config["model"]["api_mode"], "anthropic_messages")
        self.assertEqual(config["providers"]["uci"]["transport"], "anthropic_messages")
        # The real wrapper, bridge and preflight, down to the gateway's exec: both routes and the agent
        # upstream builds speak the Messages protocol to the endpoint UCI names, with the main key.
        started = self.wrapper_env(endpoint, key="main-key-canary", HERMES_OPENWRT_API_MODE="anthropic_messages")
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertNotIn("main-key-canary", started.stderr)
        check = subprocess.run(["python3", "-c", self.ROUTES_CHECK, endpoint, "anthropic_messages"],
                               env=gateway_json(started.stdout), check=False, capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr[-2000:])

    def test_api_mode_unset_leaves_the_mode_to_the_host(self):
        # Without the option nothing changes: chat completions there, and no transport in the entry.
        self.env.pop("HERMES_OPENWRT_API_MODE", None)
        self.assertEqual(self.configure(endpoint=self.LAB_GATE).returncode, 0)
        config = self.config()
        self.assertEqual(config["model"]["api_mode"], "chat_completions")
        self.assertNotIn("transport", config["providers"]["uci"])
        # And a mode the preflight did not see the option for is one UCI never chose: a config
        # written with the option, started without it, is refused and left as it is.
        self.env = dict(self.env, HERMES_OPENWRT_API_MODE="anthropic_messages")
        self.assertEqual(self.configure(endpoint=self.LAB_GATE).returncode, 0)
        config = self.config()
        env = dict(self.env, OPENAI_BASE_URL=self.LAB_GATE, CUSTOM_BASE_URL=self.LAB_GATE,
                   HERMES_MODEL="runtime-model", OPENAI_API_KEY="main-key-canary")
        env.pop("HERMES_OPENWRT_API_MODE")
        pre = subprocess.run(["python3", str(FILES / "runtime-check.py")], env=env, check=False,
                             capture_output=True, text=True)
        self.assertNotEqual(pre.returncode, 0, "a Messages route UCI did not name started")
        self.assertIn("conflicts with UCI", pre.stderr)
        self.assertNotIn("main-key-canary", pre.stdout + pre.stderr)
        self.assertEqual(self.config(), config)

    def test_api_mode_is_not_for_a_dotenv_to_set(self):
        # The protocol is UCI's: an upstream .env naming the variable stops the start, whether UCI
        # names a mode or not, and the line names the variable.
        self.env = dict(self.env, HERMES_OPENWRT_API_MODE="anthropic_messages")
        self.assertEqual(self.configure(endpoint=self.LAB_GATE).returncode, 0)
        for uci_mode in ("anthropic_messages", ""):
            with self.subTest(uci_mode=uci_mode):
                (self.home / ".env").write_text("HERMES_OPENWRT_API_MODE=chat_completions\n")
                env = dict(self.env, OPENAI_BASE_URL=self.LAB_GATE, CUSTOM_BASE_URL=self.LAB_GATE,
                           HERMES_MODEL="runtime-model", OPENAI_API_KEY="main-key-canary",
                           HERMES_OPENWRT_API_MODE=uci_mode)
                pre = subprocess.run(["python3", str(FILES / "runtime-check.py")], env=env, check=False,
                                     capture_output=True, text=True)
                self.assertNotEqual(pre.returncode, 0, "a .env chose the protocol")
                self.assertIn("HERMES_OPENWRT_API_MODE", pre.stderr)
                self.assertNotIn("main-key-canary", pre.stdout + pre.stderr)

    def test_api_mode_upstream_does_not_know_or_the_host_overrides_stops_the_start(self):
        # A mode upstream does not take, or one the endpoint's host would override (Anthropic's own
        # host speaks only Messages, OpenAI's only Responses), stops the start and leaves the file.
        (self.home / "config.yaml").write_text("platform_toolsets: {}\n")
        before = (self.home / "config.yaml").read_text()
        for endpoint, mode in ((self.LAB_GATE, "anthropic"), (self.LAB_GATE, "messages; rm -rf /"),
                               (self.ANTHROPIC_ENDPOINT, "chat_completions"),
                               (self.OPENAI_ENDPOINTS[0], "chat_completions")):
            with self.subTest(endpoint=endpoint, mode=mode):
                self.env = dict(self.env, HERMES_OPENWRT_API_MODE=mode)
                configured = self.configure(endpoint=endpoint)
                self.assertNotEqual(configured.returncode, 0, configured.stdout)
                self.assertIn("api_mode", configured.stderr)
                self.assertEqual((self.home / "config.yaml").read_text(), before)

    def test_anthropic_main_model_keeps_its_key_from_a_provider_section(self):
        # Anthropic as the main model and again as a further provider, each with its own key, as the
        # Flint 2's test bot has it: the main route uses the main key, the section its own.
        endpoint = self.ANTHROPIC_ENDPOINT
        raw = f"claude|Anthropic|{endpoint}|/etc/hermes-agent/claude.key|claude-haiku-5-5"
        configured = self.configure_providers(raw, endpoint=endpoint)
        self.assertEqual(configured.returncode, 0, configured.stderr)
        self.assertEqual(self.config()["model"]["api_mode"], "anthropic_messages")
        code = (
            "import os\n"
            "from hermes_cli.runtime_provider import resolve_runtime_provider as r\n"
            "main = r()\n"
            "assert (main['api_mode'], main['api_key']) == ('anthropic_messages', 'main-key-canary'), main\n"
            "side = r(requested='claude')\n"
            "assert side['api_key'] == 'claude-key-canary' and side['base_url'].rstrip('/') == os.environ['OPENAI_BASE_URL'], side\n"
        )
        check = self.upstream(code, HERMES_PROVIDER_CLAUDE_KEY="claude-key-canary", OPENAI_BASE_URL=endpoint,
                              CUSTOM_BASE_URL=endpoint, HERMES_MODEL="runtime-model")
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr[-2000:])

    def test_chatgpt_subscription_works_beside_an_openai_api_key(self):
        # A router may hold both: an OpenAI API key as the main model and a ChatGPT subscription
        # signed in with hermes-login. Each keeps its own credential and address: the main routes go
        # to the API with the main key on the Responses API, the subscription to ChatGPT's backend
        # with its own token, and signing in does not stop the next start.
        endpoint = self.OPENAI_ENDPOINTS[0]
        self.assertEqual(self.configure(endpoint=endpoint).returncode, 0)
        code = ("from hermes_cli.auth import _save_codex_tokens, _update_config_for_provider\n"
                "_save_codex_tokens({'access_token': 'codex-access-canary', 'refresh_token': 'codex-refresh-canary'}, None)\n"
                "_update_config_for_provider('openai-codex', 'https://chatgpt.com/backend-api/codex')\n")
        # As hermes-login runs it: as the user who owns the data directory.
        saved = self.upstream(code, as_agent=True)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertEqual(self.config()["model"]["provider"], "openai-codex")
        started = self.wrapper_env(endpoint, key="main-key-canary")
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertEqual(self.config()["model"]["provider"], "uci")
        gateway = gateway_json(started.stdout)
        check = subprocess.run(["python3", "-c", self.ROUTES_CHECK, endpoint, "codex_responses"],
                               env=gateway, check=False, capture_output=True, text=True)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr[-2000:])
        code = ("from hermes_cli.runtime_provider import resolve_runtime_provider as r\n"
                "x = r(requested='openai-codex')\n"
                "got = (x['base_url'].rstrip('/'), x['api_mode'], x['api_key'])\n"
                "assert got == ('https://chatgpt.com/backend-api/codex', 'codex_responses', 'codex-access-canary'), got\n")
        codex = subprocess.run(["python3", "-c", code], env=gateway, check=False, capture_output=True, text=True)
        self.assertEqual(codex.returncode, 0, codex.stdout + codex.stderr[-2000:])

    # ---- llm-gateway: the main model from the router's own gateway to the house's model servers ----

    LLMGW = Path(os.environ.get("LLM_GATEWAY_DIR", "/llm-gateway"))
    LLMGW_KEY = Path("/etc/hermes-agent/llm-gateway.key")
    LLMGW_CONFIG = Path("/etc/config/llm-gateway")
    LLMGW_RUN = Path("/var/run/llm-gateway")
    LLMGW_JOURNAL = LLMGW_RUN / "journal" / "journal.log"
    LLMGW_ON = ("uci set hermes.main.llm_gateway=1\nuci set hermes.main.model={model}\n"
                "uci set hermes.main.base_url=https://openrouter.ai/api/v1\n"
                "uci set hermes.main.key_file=/etc/hermes-agent/provider.key")

    def llm_gateway(self, backend_url, models=("runtime-model",), installed=True, enabled="1",
                    at_boot=True, running=False):
        """llm-gateway on this container as a router has it: the real program, built from
        openwrt-llm-gateway by scripts/build-llm-gateway.sh, with that repository's own shipped
        configuration, switched on and given one backend, the house's model server. It listens on
        loopback only: netifd does not run here, so a zone would have no address. Its init script is
        a stand-in, since procd does not run here either: it answers `enabled` and `running` as told
        and records every other action, one per line, in the file this returns. Since 6f623c4 the
        program has an account of its own, made here with the helpers its init uses, and keeps its
        journal in the one place it accepts, under /var/run/llm-gateway, so the configuration names
        no journal; cert_dir and its parents are root's and that account's group's, 0750, because
        without procd's jail the leaf's two files are reached through them. Everything goes again
        after the test, and so do the key file the service writes, the account and the hermes
        configuration."""
        binary = self.LLMGW / "llm-gateway"
        if not binary.is_file():
            self.fail(f"measured nothing: no llm-gateway at {binary} (scripts/build-llm-gateway.sh)")
        hermes_config = Path("/etc/config/hermes").read_bytes()
        placed = (Path("/usr/bin/llm-gateway"), self.LLMGW_CONFIG, Path("/etc/init.d/llm-gateway"),
                  self.LLMGW_KEY, Path(str(self.LLMGW_KEY) + ".new"))
        accounts = {path: path.read_bytes() for path in (Path("/etc/passwd"), Path("/etc/group"), Path("/etc/shadow"))}

        def remove():
            for path in placed:
                path.unlink(missing_ok=True)
            shutil.rmtree(self.LLMGW_RUN, ignore_errors=True)
            Path("/etc/config/hermes").write_bytes(hermes_config)
            for path, was in accounts.items():
                path.write_bytes(was)
        remove()
        self.addCleanup(remove)
        made = subprocess.run(["sh", "-c", ". /lib/functions.sh; gid=$(group_add_next llm-gateway) && "
                               'user_add llm-gateway "" "$gid" llm-gateway /var/empty /bin/false'],
                              check=False, capture_output=True, text=True)
        self.assertEqual(made.returncode, 0, made.stderr)
        self.llmgw_ids = (pwd.getpwnam("llm-gateway").pw_uid, pwd.getpwnam("llm-gateway").pw_gid)
        work = Path(tempfile.mkdtemp(prefix="llmgw-"))
        self.addCleanup(shutil.rmtree, work, True)
        for place in (work, work / "certs"):
            place.mkdir(exist_ok=True)
            os.chown(place, 0, self.llmgw_ids[1])
            place.chmod(0o750)
        if installed:
            shutil.copyfile(binary, "/usr/bin/llm-gateway")
            os.chmod("/usr/bin/llm-gateway", 0o755)
        shutil.copyfile(self.LLMGW / "llm-gateway.config", self.LLMGW_CONFIG)
        init = Path("/etc/init.d/llm-gateway")
        init.write_text(f"""#!/bin/sh
case "$1" in
	enabled) [ -e {work}/at-boot ] ;;
	running) [ -e {work}/running ] ;;
	*) echo "$1" >> {work}/init.log ;;
esac
""")
        init.chmod(0o755)
        for flag, on in (("at-boot", at_boot), ("running", running)):
            if on:
                (work / flag).touch()
        batch = [f"set llm-gateway.main.enabled={enabled}", "delete llm-gateway.main.zone",
                 f"set llm-gateway.main.cert_dir={work}/certs",
                 "set llm-gateway.house=backend", f"set llm-gateway.house.url={backend_url}"]
        batch += [f"add_list llm-gateway.house.model={m}" for m in models]
        subprocess.run(["uci", "batch"], input="\n".join(batch + ["commit llm-gateway", ""]), text=True, check=True)
        log = work / "init.log"
        log.touch()
        self.llmgw_work = work
        return log

    def llmgw_clients(self):
        listed = subprocess.run(["/usr/bin/llm-gateway", "client", "list"], check=False, capture_output=True, text=True)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        return listed.stdout

    @staticmethod
    def llmgw_hash(key):
        return "sha256:" + hashlib.sha256(key.encode()).hexdigest()

    def serve_llm_gateway(self):
        """The real gateway, as its own init runs it, until the test ends: `prepare` as root, last,
        since a snapshot of a configuration changed after it is refused (the start just added a
        client), then `serve` as its account, which refuses root."""
        prepared = subprocess.run(["/usr/bin/llm-gateway", "prepare"], check=False, capture_output=True, text=True)
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        out = open(self.llmgw_work / "serve.log", "w")
        self.addCleanup(out.close)
        uid, gid = self.llmgw_ids
        proc = subprocess.Popen(["/usr/bin/llm-gateway", "serve"], stdout=out, stderr=subprocess.STDOUT,
                                user=uid, group=gid, extra_groups=[])

        def stop():
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        self.addCleanup(stop)
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(100):
            try:
                with direct.open("http://127.0.0.1:8761/health", timeout=2) as answer:
                    if answer.read() == b"ok":
                        status = Path(f"/proc/{proc.pid}/status").read_text()
                        self.assertRegex(status, rf"(?m)^Uid:\s+{uid}\s+{uid}\s+{uid}\s+{uid}$")
                        self.assertRegex(status, r"(?m)^Seccomp:\s+2$")
                        self.assertRegex(status, r"(?m)^NoNewPrivs:\s+1$")
                        return
            except OSError:
                pass
            if proc.poll() is not None:
                break
            time.sleep(0.2)
        self.fail("llm-gateway serve did not answer: " + (self.llmgw_work / "serve.log").read_text())

    def wrapper_as_procd(self, instance, **overrides):
        """The real wrapper as procd would run this instance, its command and its environment, down
        to the exec of the gateway, which is replaced by a print of the environment it would have."""
        cli = Path("/usr/bin/hermes")
        original = cli.read_bytes()
        try:
            cli.write_text("#!/bin/sh\nexec python3 -c 'import json,os; print(json.dumps(dict(os.environ)))'\n")
            env = dict(os.environ)
            env.update(instance["env"])
            env.update(overrides)
            return subprocess.run(["sh", str(FILES / "hermes-gateway"), *instance["command"][1:]],
                                  env=env, check=False, capture_output=True, text=True)
        finally:
            cli.write_bytes(original)

    def test_companions_are_built_from_the_commits_ci_pins(self):
        # What this repository tests against is a commit of each companion, named once in its build
        # script, which refuses any other, and the workflow must check out that one. And llm-gateway
        # is a static binary: the rootfs is musl, and its account is looked up from /etc/passwd.
        root = Path(os.environ.get("COMPANIONS_ROOT", "/src"))
        ci = (root / ".github/workflows/ci.yml").read_text()
        for repo, script, name in (("openwrt-llm-gateway", "build-llm-gateway.sh", "LLM_GATEWAY_COMMIT"),
                                   ("openwrt-mcp", "build-openwrt-mcp.sh", "OPENWRT_MCP_COMMIT")):
            with self.subTest(repo=repo):
                text = (root / "scripts" / script).read_text()
                pin = re.search(rf"^{name}=([0-9a-f]{{40}})$", text, re.M)
                self.assertIsNotNone(pin, f"{script} pins no commit")
                ref = re.search(rf"repository: TAIPANBOX/{repo}\n\s+ref: ([0-9a-f]{{40}})\n", ci)
                self.assertIsNotNone(ref, f"ci.yml checks out no pinned {repo}")
                self.assertEqual(ref.group(1), pin.group(1))
                self.assertIn(f'"${name}"', text, f"{script} does not compare the checkout with its pin")
                self.assertRegex(text, r"CGO_ENABLED=0 GOOS=linux")
        # The binary under test is that commit's: the build records the short form of what it built.
        built = (self.LLMGW / "commit").read_text().strip()
        self.assertRegex((root / "scripts/build-llm-gateway.sh").read_text(), rf"(?m)^LLM_GATEWAY_COMMIT={built}[0-9a-f]+$")
        elf = (self.LLMGW / "llm-gateway").read_bytes()
        offset, size, count = (int.from_bytes(elf[a:b], "little") for a, b in ((32, 40), (54, 56), (56, 58)))
        kinds = [int.from_bytes(elf[offset + i * size:offset + i * size + 4], "little") for i in range(count)]
        self.assertTrue(kinds)
        self.assertNotIn(3, kinds, "llm-gateway names a dynamic loader, so it was not built with CGO_ENABLED=0")

    def test_an_emptied_endpoint_leaves_the_connection_to_openwrt_mcp(self):
        # UCI keeps no empty option: `uci set` with nothing deletes it, LuCI does the same with an empty
        # field, and an empty line in the file reads as not there. So in the owner profile the option
        # cannot turn the connection off, as a comment of the init's and the shipped file once said: the
        # agent goes on with openwrt-mcp's own address.
        was = subprocess.run(["uci", "-q", "get", "hermes.main.router_mcp_url"], capture_output=True, text=True).stdout.strip()
        self.addCleanup(subprocess.run, ["sh", "-c", f"uci set hermes.main.router_mcp_url={shlex.quote(was)}; uci commit hermes"])
        for name, emptied in (("uci set", "uci set hermes.main.router_mcp_url=''"),
                              ("in the file", "uci commit hermes\nsed -i \"s|option router_mcp_url .*|option router_mcp_url ''|\" /etc/config/hermes")):
            with self.subTest(emptied=name):
                subprocess.run(["sh", "-c", f"uci set hermes.main.router_mcp_url={shlex.quote(was)}; uci commit hermes"], check=True)
                started = self._start(emptied)
                self.assertEqual(started.returncode, 0, started.stderr)
                self.assertEqual(subprocess.run(["uci", "-q", "get", "hermes.main.router_mcp_url"], check=False).returncode, 1)
                env = json.loads(started.stdout)["instances"]["instance1"]["env"]
                self.assertEqual(env["HERMES_OPENWRT_MCP_URL"], "http://127.0.0.1:8730/mcp")
        for path in (FILES / "hermes-agent.init", FILES / "hermes-agent.config"):
            self.assertNotIn("set to nothing turns the connection off", path.read_text())
            self.assertNotIn("Empty disables this connection", path.read_text())

    def test_shipped_file_says_the_lockout_is_the_first_of_waits_that_grow(self):
        # Since openwrt-mcp 0.5.0.8 lockout is the first wait and not the only one, and the count
        # outlives a restart. The file the owner reads must not go on promising fifteen minutes flat.
        text = (FILES / "hermes-agent.config").read_text()
        self.assertIn("doubles it, up to an", text)
        self.assertIn("There is no last try", text)
        self.assertIn("openwrt-mcp mfa reset hermes-main", text)
        self.assertNotIn("##   lockout       for how long", text)

    def test_llm_gateway_pairs_a_client_and_the_model_comes_from_it(self):
        # @decided 2026-11-01: the agent on the router can take its model from llm-gateway, the
        # router's own gateway to the model servers in the house, so a router that cannot run a model
        # itself uses one on a PC at home. @claude: the service pairs its own client with the gateway,
        # as it pairs hermes-main with openwrt-mcp, and the owner's own endpoint and key are left alone.
        url, received = self.fake_endpoint()
        log = self.llm_gateway(url)
        started = self._start(self.LLMGW_ON.format(model="runtime-model"))
        self.assertEqual(started.returncode, 0, started.stderr)
        instance = json.loads(started.stdout)["instances"]["instance1"]
        # The agent is pointed at the gateway's loopback port, with the key the gateway issued.
        self.assertEqual(instance["command"], ["/usr/sbin/hermes-gateway", str(self.LLMGW_KEY)])
        self.assertEqual(instance["env"]["OPENAI_BASE_URL"], "http://127.0.0.1:8761/v1")
        self.assertEqual(instance["env"]["HERMES_MODEL"], "runtime-model")
        # What the owner set stays as it was, in UCI and on disk: nothing is overwritten.
        for option, want in (("base_url", "https://openrouter.ai/api/v1"), ("key_file", "/etc/hermes-agent/provider.key")):
            got = subprocess.run(["uci", "-q", "get", f"hermes.main.{option}"], capture_output=True, text=True).stdout.strip()
            self.assertEqual(got, want, option)
        self.assertEqual(Path("/etc/hermes-agent/provider.key").read_text(), "provider-canary-runtime")
        # One client for the agent in the gateway, which keeps only the key's hash; the key itself is
        # in one root-only file and nowhere else this start wrote or printed.
        key = self.LLMGW_KEY.read_text().strip()
        self.assertRegex(key, r"^llmgw_[A-Za-z0-9_-]{43}$")
        mode = self.LLMGW_KEY.stat()
        self.assertEqual((mode.st_mode & 0o777, mode.st_uid, mode.st_gid), (0o600, 0, 0))
        self.assertEqual(self.llmgw_clients(), "hermes\tmodels runtime-model\n")
        self.assertIn(self.llmgw_hash(key), self.LLMGW_CONFIG.read_text())
        self.assertFalse(Path(str(self.LLMGW_KEY) + ".new").exists())
        data = "".join(p.read_text(errors="replace") for p in self.home.rglob("*") if p.is_file())
        for where, text in (("what the start printed", started.stdout + started.stderr),
                            ("/etc/config/hermes", Path("/etc/config/hermes").read_text()),
                            ("/etc/config/llm-gateway", self.LLMGW_CONFIG.read_text()),
                            ("the data directory", data)):
            self.assertNotIn(key, text, where)
        self.assertIn("llm-gateway", started.stderr)
        # The gateway was not running, so the start started it.
        self.assertEqual(log.read_text().split(), ["start"])
        # And the agent's answer comes from the house's model server through the gateway: the wrapper
        # reads the key the start wrote, the gateway takes it as the client hermes and passes the call
        # on. The router's MCP connection is not what this is about and is left out of the run.
        self.serve_llm_gateway()
        # The wrapper loads the agent's network limits (limited is the init's default); they stay for
        # the one-shot below, which reaches its gateway on the port UCI names, and go afterwards.
        self.addCleanup(subprocess.run, ["python3", "-I", "-B", "/usr/libexec/hermes-net", "remove"], capture_output=True, check=False)
        wrapped = self.wrapper_as_procd(instance, HERMES_OPENWRT_MCP_URL="")
        self.assertEqual(wrapped.returncode, 0, wrapped.stderr)
        gateway = gateway_json(wrapped.stdout)
        self.assertEqual(gateway["OPENAI_API_KEY"], key)
        result = subprocess.run(["hermes", "-z", "Reply briefly", "-t", "memory"],
                                env=dict(gateway, NO_PROXY="127.0.0.1,localhost"),
                                check=False, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr + self.upstream_logs())
        self.assertIn("HERMES_RUNTIME_OK", result.stdout)
        self.assertTrue(received)
        for call in received:
            self.assertEqual(call[:2], ("/v1/chat/completions", "runtime-model"))
        # The gateway's own journal: no call it took was another client's, and every model call was the
        # client hermes's and went to the house's server with the router's model. (/v1/models, should
        # upstream ask, the gateway answers itself; a probe of a path it has no route for is journaled
        # with no client, refused before any key is read.)
        journal = [json.loads(line) for line in self.LLMGW_JOURNAL.read_text().splitlines()]
        self.assertTrue(all(e.get("client") in (None, "hermes") for e in journal), journal)
        calls = [e for e in journal if e.get("route") == "/v1/chat/completions"]
        self.assertEqual(len(calls), len(received), journal)
        for entry in calls:
            self.assertEqual((entry.get("client"), entry.get("model"), entry.get("backend"), entry.get("status")),
                             ("hermes", "runtime-model", "house", 200), entry)

    def test_llm_gateway_reissues_the_key_only_when_it_is_needed(self):
        # A start that finds the client and its key as they should be changes nothing, not even the
        # gateway's file; a lost key file, or a model the router no longer uses, issues the client
        # again under a new key, which the gateway is reloaded to take. One client for the agent, always.
        url, _received = self.fake_endpoint()
        log = self.llm_gateway(url, models=("runtime-model", "second-model"), running=True)

        def start(model):
            result = self._start(self.LLMGW_ON.format(model=model))
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)["instances"]["instance1"], self.LLMGW_KEY.read_text().strip()

        def only_hash(key, *gone):
            text = self.LLMGW_CONFIG.read_text()
            self.assertEqual(text.count("key_hash"), 1, text)
            self.assertIn(self.llmgw_hash(key), text)
            for old in gone:
                self.assertNotIn(self.llmgw_hash(old), text)

        _instance, first = start("runtime-model")
        self.assertEqual(log.read_text().split(), ["reload"])
        before = self.LLMGW_CONFIG.read_bytes()
        _instance, again = start("runtime-model")
        self.assertEqual(again, first)
        self.assertEqual(self.LLMGW_CONFIG.read_bytes(), before)
        self.assertEqual(log.read_text().split(), ["reload"])
        # The key file lost: the client is issued again, and the old key is no longer the gateway's.
        self.LLMGW_KEY.unlink()
        _instance, lost = start("runtime-model")
        self.assertNotEqual(lost, first)
        self.assertEqual(self.llmgw_clients(), "hermes\tmodels runtime-model\n")
        only_hash(lost, first)
        self.assertEqual(log.read_text().split(), ["reload", "reload"])
        # The router's model changed: the client is issued for that model.
        instance, moved = start("second-model")
        self.assertNotEqual(moved, lost)
        self.assertEqual(instance["env"]["HERMES_MODEL"], "second-model")
        self.assertEqual(self.llmgw_clients(), "hermes\tmodels second-model\n")
        only_hash(moved, lost)
        self.assertEqual(log.read_text().split(), ["reload", "reload", "reload"])
        # A client the owner widened by hand to every model is the owner's, and keeps its key.
        subprocess.run(["uci", "batch"], input="delete llm-gateway.hermes.model\nadd_list llm-gateway.hermes.model=*\n"
                       "commit llm-gateway\n", text=True, check=True)
        _instance, widened = start("runtime-model")
        self.assertEqual(widened, moved)
        self.assertEqual(self.llmgw_clients(), "hermes\tmodels *\n")
        self.assertEqual(log.read_text().split(), ["reload", "reload", "reload"])

    def test_llm_gateway_missing_or_off_refuses_the_start(self):
        # On, the gateway has to be there to answer: a gateway not installed, switched off, or with no
        # backend for the router's model stops the start with one line that says which, and the gateway
        # is not touched. Off, which is what applies wherever it is not set, nothing of this happens.
        url, _received = self.fake_endpoint()
        on = self.LLMGW_ON.format(model="runtime-model")
        for case, setup, said in (
                ("not installed", dict(installed=False), "llm-gateway is not installed"),
                ("off in its configuration", dict(enabled="0"), "llm-gateway is switched off"),
                ("off at boot", dict(at_boot=False), "llm-gateway is switched off"),
                ("no backend for the model", dict(models=("other-model",)),
                 "no backend of llm-gateway serves the model 'runtime-model'")):
            with self.subTest(case=case):
                log = self.llm_gateway(url, **setup)
                before = self.LLMGW_CONFIG.read_bytes()
                refused = self._start(on)
                self.assertNotEqual(refused.returncode, 0, refused.stdout)
                self.assertIn(said, refused.stderr)
                self.assertNotIn("hermes-gateway", refused.stdout)
                self.assertFalse(self.LLMGW_KEY.exists())
                self.assertEqual(self.LLMGW_CONFIG.read_bytes(), before)
                self.assertEqual(log.read_text(), "")
        # Off: the gateway installed and running beside it changes nothing.
        log = self.llm_gateway(url, running=True)
        before = self.LLMGW_CONFIG.read_bytes()
        off = self._start("uci -q delete hermes.main.llm_gateway\nuci set hermes.main.model=runtime-model\n"
                          "uci set hermes.main.base_url=https://openrouter.ai/api/v1\n"
                          "uci set hermes.main.key_file=/etc/hermes-agent/provider.key")
        self.assertEqual(off.returncode, 0, off.stderr)
        instance = json.loads(off.stdout)["instances"]["instance1"]
        self.assertEqual(instance["command"], ["/usr/sbin/hermes-gateway", "/etc/hermes-agent/provider.key"])
        self.assertEqual(instance["env"]["OPENAI_BASE_URL"], "https://openrouter.ai/api/v1")
        self.assertFalse(self.LLMGW_KEY.exists())
        self.assertEqual(self.LLMGW_CONFIG.read_bytes(), before)
        self.assertEqual(self.llmgw_clients(), "")
        self.assertEqual(log.read_text(), "")


if __name__ == "__main__":
    if "--selftest" in os.sys.argv:
        for name in unittest.defaultTestLoader.getTestCaseNames(RuntimeTests):
            print("check_" + name.removeprefix("test_"))
    else:
        unittest.main(verbosity=2)
