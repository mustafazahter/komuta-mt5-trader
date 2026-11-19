"""Repository checks: manifests, combined image, EA source sanity, scripts, ai_bot_local shell."""

import re
import subprocess
import sys
import types
from pathlib import Path

import pytest

from stack_kit import Stack, load_plugins

from conftest import ROOT, Env
from mt5_trader.core import TRADE_COMMANDS

SPEC = ROOT.parent / "stack-spec" / "tools" / "validate_stack.py"


def _validator():
    if not SPEC.exists():
        pytest.skip("stack-spec repo not next to this repo")
    pytest.importorskip("yaml")
    return [sys.executable, str(SPEC)]


@pytest.mark.parametrize("manifest", ["komuta.yaml", *sorted(p.relative_to(ROOT).as_posix()
                                                         for p in (ROOT / "examples").glob("*.yaml"))])
def test_manifests_validate(manifest):
    r = subprocess.run(_validator() + [str(ROOT / manifest), "--allow-placeholders", "--strict"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_default_manifest_is_safe():
    text = (ROOT / "komuta.yaml").read_text()
    assert re.search(r"name: MODE\n\s+value: demo", text)
    assert re.search(r"name: HTTP_HOST\n\s+value: 127\.0\.0\.1", text)
    assert "containerPort: 8081" not in text and "signIn: true" in text
    assert "name: LIVE_ACK" not in text


def test_bridge_open_example_requires_roundtrip():
    text = (ROOT / "examples" / "komuta-kopru-acik.yaml").read_text()
    assert "signIn" not in re.sub(r"#.*", "", text)
    assert re.search(r"BRIDGE_REQUIRE_CONFIRM_ROUNDTRIP\n\s+value: \"true\"", text)


def test_env_example_has_no_values_for_secrets():
    for line in (ROOT / ".env.example").read_text().splitlines():
        if re.match(r"^(BRIDGE_TOKEN|EA_TOKEN|HOOK_SECRET|TELEGRAM_BOT_TOKEN|ALLOWED_CHAT_IDS|PASSWORD|LIVE_ACK)=", line):
            assert line.endswith("="), line


def test_combined_dockerfile_tracks_root_dockerfile():
    root = (ROOT / "Dockerfile").read_text().split("FROM debian:trixie-slim\n", 1)[1]
    combined = (ROOT / "deploy" / "combined" / "Dockerfile").read_text()
    for line in root.splitlines():
        if line.strip() and not line.startswith("#"):
            assert line in combined, f"combined Dockerfile is missing: {line}"
    assert "ARG AI_BOT_SRC" in combined and "BRIDGE_MT5_URL=local" in combined


def test_shell_scripts_parse():
    for sh in [*(ROOT / "deploy" / "mt5").glob("*.sh"), *(ROOT / "scripts").glob("*.sh")]:
        r = subprocess.run(["bash", "-n", str(sh)], capture_output=True, text=True)
        assert r.returncode == 0, (sh.name, r.stderr)


def test_ea_source_covers_protocol():
    src = (ROOT / "mt5" / "KomutaBridgeEA.mq5").read_text()
    for cmd in TRADE_COMMANDS:
        assert f'type == "{cmd}"' in src, cmd
    for needle in ('ACCOUNT_TRADE_MODE_DEMO', 'g_mode == "live"', "g_liveAck", '"expires_at"', "FindCmd(cmdId)",
                   "WinInetPost", "WebRequest(", "komuta_ea_token.txt", '\\"type\\":\\"pending_filled\\"',
                   '\\"type\\":\\"closed\\"', '\\"type\\":\\"opened\\"', '\\"type\\":\\"placed\\"'):
        assert needle in src, needle
    code = re.sub(r"//[^\n]*", "", src)
    code = re.sub(r'"(\\.|[^"\\\n])*"', '""', code)
    code = re.sub(r"'(\\.|[^'\\])'", "''", code)
    assert code.count("{") == code.count("}")
    assert code.count("[") == code.count("]")


def test_ai_bot_local_shell(monkeypatch):
    calls = []
    fake = types.ModuleType("ai_bot")
    fake.setup = lambda stack, bot: calls.append((stack, bot))
    monkeypatch.setitem(sys.modules, "ai_bot", fake)
    e = Env()
    sentinel = object()
    e.stack.telegram_bot = sentinel
    monkeypatch.setenv("AI_BOT_ENABLED", "false")
    load_plugins(e.stack, ROOT / "plugins")
    assert calls == []
    e2 = Env()
    e2.stack.telegram_bot = sentinel
    monkeypatch.setenv("AI_BOT_ENABLED", "true")
    load_plugins(e2.stack, ROOT / "plugins")
    assert e2.stack.plugin_errors == [] and calls == [(e2.stack, sentinel)]


def test_main_refuses_same_ports(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HTTP_PORT", "9000")
    monkeypatch.setenv("EA_PORT", "9000")
    from mt5_trader.main import main
    assert main() == 2
