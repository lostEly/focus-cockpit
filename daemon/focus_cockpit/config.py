"""Configuration, presets, environment overrides, and profile loading for Focus Cockpit."""

from __future__ import annotations

import os
from contextlib import suppress
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator

LLMPresetName = Literal["custom", "ollama", "lmstudio", "mlx", "llama_cpp", "vllm", "disabled"]
LLMProviderName = Literal["ollama", "openai_compatible", "disabled"]

DEFAULT_CORS_ORIGINS: list[str] = [
    "http://localhost:1420",
    "http://127.0.0.1:1420",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "tauri://localhost",
    "https://tauri.localhost",
]

LLM_PRESETS: dict[str, dict[str, Any]] = {
    "ollama": {
        "provider": "ollama",
        "base_url": "http://127.0.0.1:11434",
        "model": "qwen3:8b",
        "json_mode": True,
        "disable_thinking": False,
        "description": "Local Ollama daemon (default: qwen3:8b)",
    },
    "lmstudio": {
        "provider": "openai_compatible",
        "base_url": "http://127.0.0.1:1234/v1",
        "model": "local-model",
        "json_mode": True,
        "disable_thinking": False,
        "description": "LM Studio local OpenAI-compatible server",
    },
    "mlx": {
        "provider": "openai_compatible",
        "base_url": "http://127.0.0.1:8080/v1",
        "model": "mlx-community/Qwen3-8B-4bit",
        "json_mode": False,
        "disable_thinking": False,
        "description": "Apple Silicon mlx_lm.server (4-bit quantized)",
    },
    "llama_cpp": {
        "provider": "openai_compatible",
        "base_url": "http://127.0.0.1:8080/v1",
        "model": "local-model",
        "json_mode": True,
        "disable_thinking": False,
        "description": "llama.cpp llama-server OpenAI-compatible endpoint",
    },
    "vllm": {
        "provider": "openai_compatible",
        "base_url": "http://127.0.0.1:8000/v1",
        "model": "Qwen/Qwen3-8B",
        "json_mode": True,
        "disable_thinking": False,
        "description": "vLLM local OpenAI-compatible inference server",
    },
    "disabled": {
        "provider": "disabled",
        "base_url": "",
        "model": "",
        "json_mode": False,
        "disable_thinking": False,
        "description": "Disable LLM calls and use deterministic classifier only",
    },
}


def get_data_dir() -> Path:
    """Resolve the Focus Cockpit data directory from env vars or default."""
    return Path(
        os.environ.get("FOCUS_COCKPIT_DATA_DIR", str(Path.home() / ".focus-cockpit"))
    ).expanduser()


def get_db_path() -> Path:
    """Resolve the SQLite database path from env vars or default."""
    return Path(
        os.environ.get("FOCUS_COCKPIT_DB_PATH", str(get_data_dir() / "cockpit.db"))
    ).expanduser()


def get_profile_path() -> Path:
    """Resolve profile.yaml path from env vars or default."""
    return Path(
        os.environ.get("FOCUS_COCKPIT_PROFILE", str(get_data_dir() / "profile.yaml"))
    ).expanduser()


# Backwards-compatible module-level defaults evaluated at import time.
DATA_DIR = get_data_dir()
DB_PATH = get_db_path()
PROFILE_PATH = get_profile_path()


class UserHandles(BaseModel):
    slack_id: str = ""
    slack_display: str = ""
    github_login: str = ""
    jira_user: str = ""
    email: str = ""


class LocalRepo(BaseModel):
    name: str
    path: str
    service: str = ""


class LLMConfig(BaseModel):
    preset: LLMPresetName = "custom"
    provider: LLMProviderName = "ollama"
    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3:8b"
    api_key_env: str = ""
    timeout_seconds: float = 20.0
    temperature: float = 0.1
    max_tokens: int | None = None
    json_mode: bool = True
    disable_thinking: bool = False

    @model_validator(mode="before")
    @classmethod
    def _expand_preset(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        preset = str(data.get("preset") or "custom").strip().lower()
        if preset == "custom" or preset not in LLM_PRESETS:
            return data
        defaults = LLM_PRESETS[preset]
        merged = dict(data)
        merged["preset"] = preset
        for key in ("provider", "base_url", "model", "json_mode", "disable_thinking"):
            if key not in merged or merged[key] is None:
                merged[key] = defaults[key]
        return merged


class PollingConfig(BaseModel):
    claude_watcher_s: int = 15
    slack_s: int = 90
    github_s: int = 180
    sentry_s: int = 180
    jira_s: int = 600
    gmail_s: int = 900
    ranker_s: int = 10


class SourcesConfig(BaseModel):
    claude: bool = True
    slack: bool = True
    github: bool = True
    sentry: bool = True
    jira: bool = True
    gmail: bool = True


class MCPConfig(BaseModel):
    config_paths: list[str] = Field(default_factory=list)
    servers: dict[str, dict[str, Any]] = Field(default_factory=dict)


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 7777
    cors_origins: list[str] = Field(default_factory=lambda: list(DEFAULT_CORS_ORIGINS))


class SentryConfig(BaseModel):
    organization: str = ""
    project: str = ""
    query: str = "is:unresolved"
    period: str = "14d"
    sort: str = "date"
    only_when_on_duty: bool = False


class PagerDutyConfig(BaseModel):
    region: Literal["us", "eu"] = "eu"
    api_token_env: str = "PAGERDUTY_API_TOKEN"
    schedule_ids: list[str] = Field(default_factory=list)
    ical_url: str = ""
    ical_url_env: str = "PAGERDUTY_ICAL_URL"
    user_email: str = ""


class JiraConfig(BaseModel):
    current_sprint_only: bool = True


class GitHubConfig(BaseModel):
    host: str = "github.com"
    bot_reviewers: list[str] = Field(
        default_factory=lambda: ["devin-ai-integration", "copilot-pull-request-reviewer"]
    )


class GmailConfig(BaseModel):
    query: str = "in:inbox is:unread category:primary"
    max_results: int = 25
    account_index: int = 0


class PrecheckConfig(BaseModel):
    binary: str = "claude"
    timeout_seconds: float = 120.0
    allowed_tools: list[str] = Field(default_factory=lambda: ["Read", "Grep", "Glob"])


class ClaudeConfig(BaseModel):
    projects_dir: str = "~/.claude/projects"
    stale_hook_seconds: int = 30
    active_window_hours: float = 6.0


class TriageConfig(BaseModel):
    tomorrow_hour: int = 9
    stale_hours: float = 3.0


class FiltersConfig(BaseModel):
    bot_senders: list[str] = Field(default_factory=list)
    extra_stopwords: list[str] = Field(default_factory=list)
    summary_language: str = "English"
    waiting_keywords: list[str] = Field(
        default_factory=lambda: ["help", "please", "could you", "can you"]
    )


class ProfileConfig(BaseModel):
    user_handles: UserHandles = Field(default_factory=UserHandles)
    owned_services: list[str] = Field(default_factory=list)
    local_repos: list[LocalRepo] = Field(default_factory=list)
    knowledge_domains: list[str] = Field(default_factory=list)
    team_tags: list[str] = Field(default_factory=list)
    priority_people: list[str] = Field(default_factory=list)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    polling: PollingConfig = Field(default_factory=PollingConfig)
    sources: SourcesConfig = Field(default_factory=SourcesConfig)
    mcp: MCPConfig = Field(default_factory=MCPConfig)
    sentry: SentryConfig = Field(default_factory=SentryConfig)
    pagerduty: PagerDutyConfig = Field(default_factory=PagerDutyConfig)
    jira: JiraConfig = Field(default_factory=JiraConfig)
    github: GitHubConfig = Field(default_factory=GitHubConfig)
    gmail: GmailConfig = Field(default_factory=GmailConfig)
    precheck: PrecheckConfig = Field(default_factory=PrecheckConfig)
    claude: ClaudeConfig = Field(default_factory=ClaudeConfig)
    triage: TriageConfig = Field(default_factory=TriageConfig)
    filters: FiltersConfig = Field(default_factory=FiltersConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)


def ensure_data_dir(data_dir: Path | None = None) -> Path:
    """Create the Focus Cockpit data directory with owner-only permissions (0o700)."""
    target = (data_dir or get_data_dir()).expanduser()
    target.mkdir(parents=True, exist_ok=True)
    with suppress(OSError):
        os.chmod(target, 0o700)
    return target


def _strip_none_values(data: dict[str, Any]) -> dict[str, Any]:
    """Drop keys with None values recursively so Pydantic falls back to defaults."""
    cleaned: dict[str, Any] = {}
    for key, value in data.items():
        if value is None:
            continue
        if isinstance(value, dict):
            cleaned[key] = _strip_none_values(value)
        else:
            cleaned[key] = value
    return cleaned


def _parse_bool_env(raw: str | None) -> bool | None:
    if raw is None:
        return None
    low = raw.strip().lower()
    if low in {"1", "true", "yes", "on"}:
        return True
    if low in {"0", "false", "no", "off"}:
        return False
    return None


def active_env_overrides() -> dict[str, str]:
    """Return a dict of currently set Focus Cockpit runtime override env vars."""
    keys = (
        "FOCUS_COCKPIT_LLM_PRESET",
        "FOCUS_COCKPIT_LLM_PROVIDER",
        "FOCUS_COCKPIT_LLM_BASE_URL",
        "FOCUS_COCKPIT_LLM_MODEL",
        "FOCUS_COCKPIT_LLM_API_KEY_ENV",
        "FOCUS_COCKPIT_LLM_API_KEY",
        "FOCUS_COCKPIT_LLM_TIMEOUT",
        "FOCUS_COCKPIT_LLM_TEMPERATURE",
        "FOCUS_COCKPIT_LLM_MAX_TOKENS",
        "FOCUS_COCKPIT_LLM_JSON_MODE",
        "FOCUS_COCKPIT_LLM_DISABLE_THINKING",
        "FOCUS_COCKPIT_HOST",
        "FOCUS_COCKPIT_PORT",
        "FOCUS_COCKPIT_CORS_ORIGINS",
    )
    return {
        k: ("(set)" if k == "FOCUS_COCKPIT_LLM_API_KEY" else os.environ[k])
        for k in keys
        if os.environ.get(k) not in (None, "")
    }


def _apply_env_overrides(data: dict[str, Any]) -> dict[str, Any]:
    """Apply FOCUS_COCKPIT_* env var overrides on top of parsed YAML dict."""
    result = dict(data)
    llm_raw = result.get("llm")
    llm: dict[str, Any] = dict(llm_raw) if isinstance(llm_raw, dict) else {}

    preset_env = os.environ.get("FOCUS_COCKPIT_LLM_PRESET", "").strip().lower()
    if preset_env and preset_env in LLM_PRESETS:
        llm["preset"] = preset_env
        for key in ("provider", "base_url", "model", "json_mode", "disable_thinking"):
            llm[key] = LLM_PRESETS[preset_env][key]

    if val := os.environ.get("FOCUS_COCKPIT_LLM_PROVIDER", "").strip():
        llm["provider"] = val
    if (val := os.environ.get("FOCUS_COCKPIT_LLM_BASE_URL")) is not None and val.strip():
        llm["base_url"] = val.strip()
    if (val := os.environ.get("FOCUS_COCKPIT_LLM_MODEL")) is not None and val.strip():
        llm["model"] = val.strip()
    if val := os.environ.get("FOCUS_COCKPIT_LLM_API_KEY_ENV", "").strip():
        llm["api_key_env"] = val
    if val := os.environ.get("FOCUS_COCKPIT_LLM_TIMEOUT", "").strip():
        with suppress(ValueError):
            llm["timeout_seconds"] = float(val)
    if val := os.environ.get("FOCUS_COCKPIT_LLM_TEMPERATURE", "").strip():
        with suppress(ValueError):
            llm["temperature"] = float(val)
    if val := os.environ.get("FOCUS_COCKPIT_LLM_MAX_TOKENS", "").strip():
        with suppress(ValueError):
            llm["max_tokens"] = int(val)
    if (parsed_bool := _parse_bool_env(os.environ.get("FOCUS_COCKPIT_LLM_JSON_MODE"))) is not None:
        llm["json_mode"] = parsed_bool
    if (parsed_bool := _parse_bool_env(os.environ.get("FOCUS_COCKPIT_LLM_DISABLE_THINKING"))) is not None:
        llm["disable_thinking"] = parsed_bool

    if llm:
        result["llm"] = llm

    server_raw = result.get("server")
    server: dict[str, Any] = dict(server_raw) if isinstance(server_raw, dict) else {}
    if val := os.environ.get("FOCUS_COCKPIT_HOST", "").strip():
        server["host"] = val
    if val := os.environ.get("FOCUS_COCKPIT_PORT", "").strip():
        with suppress(ValueError):
            server["port"] = int(val)
    if val := os.environ.get("FOCUS_COCKPIT_CORS_ORIGINS", "").strip():
        origins = [o.strip() for o in val.split(",") if o.strip()]
        if origins:
            server["cors_origins"] = origins
    if server:
        result["server"] = server

    return result


def apply_llm_preset(
    current: LLMConfig,
    *,
    preset: str | None = None,
    provider: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    api_key_env: str | None = None,
    timeout_seconds: float | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    json_mode: bool | None = None,
    disable_thinking: bool | None = None,
) -> LLMConfig:
    """Return a new LLMConfig with preset defaults applied, then explicit overrides."""
    data = current.model_dump()
    if preset is not None:
        norm = preset.strip().lower()
        if norm not in LLM_PRESETS and norm != "custom":
            raise ValueError(
                f"Unknown LLM preset '{preset}'. Valid presets: {', '.join(LLM_PRESETS)}"
            )
        data["preset"] = norm
        if norm in LLM_PRESETS:
            defaults = LLM_PRESETS[norm]
            for key in ("provider", "base_url", "model", "json_mode", "disable_thinking"):
                data[key] = defaults[key]
    if provider is not None:
        data["provider"] = provider
    if base_url is not None:
        data["base_url"] = base_url
    if model is not None:
        data["model"] = model
    if api_key_env is not None:
        data["api_key_env"] = api_key_env
    if timeout_seconds is not None:
        data["timeout_seconds"] = timeout_seconds
    if temperature is not None:
        data["temperature"] = temperature
    if max_tokens is not None:
        data["max_tokens"] = max_tokens
    if json_mode is not None:
        data["json_mode"] = json_mode
    if disable_thinking is not None:
        data["disable_thinking"] = disable_thinking
    return LLMConfig.model_validate(data)


def load_profile(path: Path | None = None, *, apply_env: bool = True) -> ProfileConfig:
    """Load profile.yaml, returning defaults when missing/empty and applying env overrides."""
    profile_path = (path or get_profile_path()).expanduser()
    cleaned: dict[str, Any] = {}
    if profile_path.exists():
        raw = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            cleaned = _strip_none_values(raw)

    if apply_env:
        cleaned = _apply_env_overrides(cleaned)

    return ProfileConfig.model_validate(cleaned)


def save_profile(profile: ProfileConfig, path: Path | None = None) -> Path:
    """Persist ProfileConfig to YAML with owner-only permissions (0o600)."""
    profile_path = (path or get_profile_path()).expanduser()
    profile_path.parent.mkdir(parents=True, exist_ok=True)
    with suppress(OSError):
        os.chmod(profile_path.parent, 0o700)
    rendered = yaml.safe_dump(
        profile.model_dump(mode="json"),
        sort_keys=False,
        allow_unicode=True,
    )
    profile_path.write_text(rendered, encoding="utf-8")
    with suppress(OSError):
        os.chmod(profile_path, 0o600)
    return profile_path
