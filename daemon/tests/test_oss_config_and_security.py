"""Tests for OSS readiness: LLM presets, env overrides, security hardening, and CLI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from focus_cockpit import cli
from focus_cockpit.api.app import create_app
from focus_cockpit.config import (
    LLM_PRESETS,
    LLMConfig,
    ProfileConfig,
    apply_llm_preset,
    load_profile,
    save_profile,
)
from focus_cockpit.deep_link import open_deep_link
from focus_cockpit.ingest.jira import _build_jql
from focus_cockpit.ingest.mcp_config import _parse_server_entry, is_read_only_tool
from focus_cockpit.ingest.scheduler import IngestionScheduler
from focus_cockpit.llm import chat_json, probe_llm, resolve_llm_api_key
from focus_cockpit.models import SourceHealthDTO, SourceHealthStatus


def test_llm_presets_and_env_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    profile_path = tmp_path / "profile.yaml"
    cfg = LLMConfig(preset="lmstudio", model="qwen3-8b")
    assert cfg.provider == "openai_compatible"
    assert cfg.base_url == LLM_PRESETS["lmstudio"]["base_url"]
    assert cfg.model == "qwen3-8b"

    updated = apply_llm_preset(cfg, preset="disabled")
    assert updated.provider == "disabled"
    assert updated.base_url == ""

    profile = ProfileConfig(llm=LLMConfig(preset="ollama"))
    save_profile(profile, profile_path)

    monkeypatch.setenv("FOCUS_COCKPIT_LLM_PRESET", "mlx")
    monkeypatch.setenv("FOCUS_COCKPIT_LLM_MODEL", "custom/mlx-4b")
    monkeypatch.setenv("FOCUS_COCKPIT_LLM_DISABLE_THINKING", "true")
    monkeypatch.setenv("FOCUS_COCKPIT_PORT", "8899")
    monkeypatch.setenv("FOCUS_COCKPIT_CORS_ORIGINS", "http://127.0.0.1:3000,http://localhost:3000")

    loaded = load_profile(profile_path)
    assert loaded.llm.preset == "mlx"
    assert loaded.llm.provider == "openai_compatible"
    assert loaded.llm.model == "custom/mlx-4b"
    assert loaded.llm.disable_thinking is True
    assert loaded.server.port == 8899
    assert loaded.server.cors_origins == ["http://127.0.0.1:3000", "http://localhost:3000"]


def test_save_profile_permissions(tmp_path: Path) -> None:
    profile_path = tmp_path / "cfg" / "profile.yaml"
    save_profile(ProfileConfig(), profile_path)
    assert profile_path.exists()
    # Owner-only rw (0o600) on POSIX filesystems.
    assert (profile_path.stat().st_mode & 0o777) == 0o600


@pytest.mark.asyncio
async def test_llm_client_disabled_retry_and_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    disabled = LLMConfig(preset="disabled")
    assert await chat_json(disabled, [{"role": "user", "content": "hi"}]) is None
    probe_disabled = await probe_llm(disabled)
    assert probe_disabled["status"] == "disabled"

    monkeypatch.setenv("MY_LOCAL_LLM_KEY", "test-secret-token")
    llm = LLMConfig(
        provider="openai_compatible",
        base_url="http://127.0.0.1:8080/v1",
        model="local-qwen",
        api_key_env="MY_LOCAL_LLM_KEY",
        json_mode=True,
    )
    assert resolve_llm_api_key(llm) == "test-secret-token"

    calls: list[dict[str, Any]] = []

    async def fake_post(self, url: str, json: dict[str, Any], headers: dict[str, str] | None = None):
        calls.append({"url": url, "json": json, "headers": headers})
        if "response_format" in json:
            return httpx.Response(400, json={"error": "unsupported"}, request=httpx.Request("POST", url))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"ok": true}'}}]},
            request=httpx.Request("POST", url),
        )

    with patch("httpx.AsyncClient.post", new=fake_post):
        out = await chat_json(llm, [{"role": "user", "content": "hi"}])
    assert out == '{"ok": true}'
    assert len(calls) == 2
    assert calls[0]["headers"] == {"Authorization": "Bearer test-secret-token"}
    assert "response_format" in calls[0]["json"]
    assert "response_format" not in calls[1]["json"]


@pytest.mark.asyncio
async def test_llm_client_ollama_disable_thinking_and_probe() -> None:
    llm = LLMConfig(
        provider="ollama",
        base_url="http://127.0.0.1:11434",
        model="qwen3:8b",
        disable_thinking=True,
        max_tokens=256,
    )
    captured: dict[str, Any] = {}

    async def fake_post(self, url: str, json: dict[str, Any], headers: dict[str, str] | None = None):
        captured["url"] = url
        captured["json"] = json
        return httpx.Response(
            200,
            json={"message": {"content": '{"requires_my_action": false}'}},
            request=httpx.Request("POST", url),
        )

    async def fake_get(self, url: str, headers: dict[str, str] | None = None):
        return httpx.Response(
            200,
            json={"models": [{"name": "qwen3:8b"}, {"name": "llama3.2:3b"}]},
            request=httpx.Request("GET", url),
        )

    with patch("httpx.AsyncClient.post", new=fake_post), patch("httpx.AsyncClient.get", new=fake_get):
        out = await chat_json(llm, [{"role": "user", "content": "test"}])
        status = await probe_llm(llm)

    assert out is not None
    assert captured["url"] == "http://127.0.0.1:11434/api/chat"
    assert captured["json"]["think"] is False
    assert captured["json"]["options"]["num_predict"] == 256
    assert status["status"] == "ok"
    assert status["model_available"] is True


def test_cors_and_ws_origin_security(tmp_path: Path) -> None:
    profile = ProfileConfig()
    assert "*" not in profile.server.cors_origins

    app = create_app(
        db_path=tmp_path / "sec.db",
        profile=profile,
        start_background_tasks=False,
    )
    client = TestClient(app)

    # Disallowed origin gets no wildcard ACAO header.
    resp = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert resp.status_code == 200
    assert resp.headers.get("access-control-allow-origin") is None

    # Allowed origin is echoed.
    resp_ok = client.get("/api/health", headers={"Origin": "http://127.0.0.1:1420"})
    assert resp_ok.headers.get("access-control-allow-origin") == "http://127.0.0.1:1420"

    # WebSocket rejects foreign browser origin.
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/state", headers={"Origin": "https://evil.example"}):
            pass
    assert exc_info.value.code == 1008

    # WebSocket allows local UI origin.
    with client.websocket_connect("/ws/state", headers={"Origin": "http://127.0.0.1:1420"}) as ws:
        msg = ws.receive_json()
        assert msg["type"] == "state_update"


def test_deep_link_allowlist_and_tmux_validation() -> None:
    res = open_deep_link(terminal_target="Calculator")
    assert res["ok"] is False
    assert res["action"] == "reject_terminal_target"

    res_tmux = open_deep_link(terminal_target="tmux:;rm -rf /")
    assert res_tmux["ok"] is False
    assert res_tmux["action"] == "tmux_focus"


def test_mcp_env_expansion_and_expanded_read_only_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_MCP_TOKEN", "expanded-val")
    spec = _parse_server_entry(
        "slack",
        {
            "type": "http",
            "url": "http://127.0.0.1:9999/mcp",
            "headers": {"Authorization": "Bearer ${TEST_MCP_TOKEN}"},
            "env": {"API_KEY": "${TEST_MCP_TOKEN}"},
        },
    )
    assert spec is not None
    assert spec.headers["Authorization"] == "Bearer expanded-val"
    assert spec.env["API_KEY"] == "expanded-val"

    assert is_read_only_tool("search_messages") is True
    assert is_read_only_tool("trigger_incident") is False
    assert is_read_only_tool("approve_pr") is False
    assert is_read_only_tool("deploy_service") is False
    assert is_read_only_tool("resolve_alert") is False


def test_jira_jql_escaping() -> None:
    profile = ProfileConfig()
    profile.jira.current_sprint_only = False
    profile.user_handles.jira_user = 'alex"dev\\test'
    jql = _build_jql(profile, '2026-01-01"bad')
    assert r'comment ~ "alex\"dev\\test"' in jql
    assert r'updated >= "2026-01-01\"bad"' in jql


@pytest.mark.asyncio
async def test_scheduler_respects_disabled_sources(tmp_path: Path) -> None:
    from focus_cockpit.db import Database

    db = Database(tmp_path / "sched.db")
    profile = ProfileConfig()
    profile.sources.gmail = False
    profile.sources.sentry = False

    scheduler = IngestionScheduler(db, profile)
    gmail_dto = await scheduler._run_source_once("gmail")
    sentry_dto = await scheduler._run_source_once("sentry")
    db.close()

    assert isinstance(gmail_dto, SourceHealthDTO)
    assert gmail_dto.status == SourceHealthStatus.unconfigured
    assert "Disabled" in gmail_dto.detail
    assert sentry_dto.status == SourceHealthStatus.unconfigured
    assert "Disabled" in sentry_dto.detail


def test_cli_model_commands(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    profile_path = tmp_path / "profile.yaml"
    monkeypatch.setenv("FOCUS_COCKPIT_PROFILE", str(profile_path))

    rc = cli.main(["model", "list-presets"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "ollama" in out and "lmstudio" in out and "mlx" in out and "disabled" in out

    rc = cli.main(["model", "set", "--profile", str(profile_path), "--preset", "lmstudio", "--model", "qwen3-4b"])
    assert rc == 0
    loaded = load_profile(profile_path, apply_env=False)
    assert loaded.llm.preset == "lmstudio"
    assert loaded.llm.provider == "openai_compatible"
    assert loaded.llm.model == "qwen3-4b"

    rc = cli.main(["model", "show"])
    assert rc == 0
    show_out = capsys.readouterr().out
    assert "qwen3-4b" in show_out

    rc = cli.main(["model", "set", "--profile", str(profile_path), "--preset", "disabled", "--check"])
    assert rc == 0
    check_out = capsys.readouterr().out
    assert "disabled" in check_out.lower()
