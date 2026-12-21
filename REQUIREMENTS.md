# Requirements & Prerequisites

Focus Cockpit is a **100% local** application. It runs as a Python daemon (`FastAPI` + SQLite WAL/FTS5) paired with a React/Vite UI and an optional native Tauri v2 desktop shell.

---

## 1. Platform Support Matrix

| Surface | macOS 13+ (Apple Silicon / Intel) | Linux (x86_64 / arm64) | Windows |
| :--- | :---: | :---: | :---: |
| Python daemon (`focus-cockpit`) | Full | Full | Experimental (untested) |
| Browser UI (`make ui` / Vite) | Full | Full | Experimental |
| Native Tauri v2 HUD (Sidebar + Radar) | **Primary target** (ghost alpha dimming, menu bar tray, `⌥P`/`⌥Space`/`⌥1..5`, Terminal/iTerm2 focus) | Partial (no macOS alpha dimming; click-through disabled for safety) | Not yet supported |
| Claude Code hooks (`scripts/claude-hook.sh`) | Full | Full | Requires Git Bash / WSL |
| Deep-jump URL opening | Full (`open`) | Basic (`xdg-open`) | Not yet supported |

---

## 2. Core Toolchain Requirements

### Required (Daemon + Browser UI)
- **Python `>= 3.12`** (with `venv` and `pip`)
- **Node.js `>= 20.0.0`** and **npm**
- **`git`** (for branch/diff enrichment in Claude Code hooks)
- **`curl`** (for Claude Code hook delivery)

### Optional (Native Desktop Build)
- **Rust toolchain (`>= 1.77`)** via `rustup`
- **macOS:** Xcode Command Line Tools (`xcode-select --install`)
- **Linux:** WebKitGTK 4.1, `libayatana-appindicator3`, and Tauri v2 system libraries (see [Tauri v2 prerequisites](https://v2.tauri.app/start/prerequisites/))

---

## 3. Python & JavaScript Dependencies

- **Backend (canonical: [`daemon/pyproject.toml`](daemon/pyproject.toml)):**
  - `fastapi>=0.115`
  - `uvicorn[standard]>=0.30`
  - `pydantic>=2.0`
  - `pyyaml>=6.0`
  - `httpx>=0.27`
  - `mcp>=2.0,<3.0`
  - Dev: `pytest>=8.0`, `pytest-asyncio>=0.24`
  - Convenience mirrors: [`daemon/requirements.txt`](daemon/requirements.txt), [`daemon/requirements-dev.txt`](daemon/requirements-dev.txt)
- **Frontend (canonical: [`desktop/package.json`](desktop/package.json)):**
  - React 19, Vite 6, Tailwind CSS 4, TypeScript 5.8, Lucide React, Tauri v2 JS API & Opener plugin.
  - Note: No external CDN font downloads are made at runtime.

---

## 4. Local LLM Backend Options & Memory Budget

Focus Cockpit runs LLM enrichment **once per new or changed event** (`content_hash` deduplication) and gracefully falls back to a deterministic classifier when no model server is reachable or when `preset: disabled` is selected.

| Mode / Model Tier | RAM / Unified Memory (while warm) | Recommended For | Example Setup |
| :--- | :--- | :--- | :--- |
| **`disabled` (Zero-LLM)** | `0 MB` | Low-RAM machines, CI, strict offline testing | `focus-cockpit model set --preset disabled` |
| **3B–4B quantized** (e.g. `qwen3:4b`, `llama3.2:3b`) | `~2.5–3.5 GB` | 16 GB laptops running heavy IDEs/Docker | `focus-cockpit model set --preset ollama --model qwen3:4b` |
| **8B 4-bit quantized** (default: `qwen3:8b`) | `~5–6 GB` | 24–48 GB machines (balanced speed & JSON accuracy) | `focus-cockpit model set --preset ollama --model qwen3:8b` |
| **14B 4-bit quantized** (e.g. `qwen3:14b`) | `~9–11 GB` | 36–64+ GB workstations | `focus-cockpit model set --preset ollama --model qwen3:14b` |

*Daemon baseline:* `< 120 MB` RSS (Python + SQLite WAL). Tauri WebView shell: `~80–150 MB` RSS.

### Supported Local LLM Servers

| Preset Name | Protocol | Default Base URL | Notes |
| :--- | :--- | :--- | :--- |
| `ollama` | Ollama `/api/chat` | `http://127.0.0.1:11434` | Supports `think: false` via `disable_thinking: true` |
| `lmstudio` | OpenAI-compatible | `http://127.0.0.1:1234/v1` | Start Local Server in LM Studio |
| `mlx` | OpenAI-compatible | `http://127.0.0.1:8080/v1` | Apple Silicon `mlx_lm.server`; `json_mode: false` by default |
| `llama_cpp` | OpenAI-compatible | `http://127.0.0.1:8080/v1` | `llama-server` |
| `vllm` | OpenAI-compatible | `http://127.0.0.1:8000/v1` | Supports optional Bearer auth via `api_key_env` |
| `disabled` | None | *(none)* | Deterministic rule-based classifier only |

---

## 5. External Connector Prerequisites (All Optional)

Each ingestion source is optional and can be enabled/disabled in `~/.focus-cockpit/profile.yaml` under `sources:`:

| Source | Mechanism | Prerequisites & Auth |
| :--- | :--- | :--- |
| **Claude Code** | Hook push (`POST /api/ingest/claude`) + JSONL fallback watcher | `bash`/`curl`/`git` + `python3` (or `jq`); install hooks with `make install-hooks` |
| **GitHub** | `gh api graphql` + `gh pr view` | [`gh` CLI](https://cli.github.com/) installed and authenticated (`gh auth login`). Supports GHES via `github.host`. |
| **Slack** | Read-Only MCP Gateway | Configured Slack MCP server in Claude MCP configs or `profile.yaml` `mcp.servers` |
| **Jira** | Read-Only MCP Gateway | Configured Jira / Atlassian MCP server (supports Atlassian Rovo v2 & generic JQL search) |
| **Sentry** | Read-Only MCP Gateway | Configured Sentry MCP server; optional PagerDuty on-duty gating |
| **Gmail** | Read-Only MCP Gateway | Configured Gmail MCP server (read-only thread search) |
| **PagerDuty** *(on-duty gating)* | REST API v2 or WebCal/iCal `.ics` feed | `PAGERDUTY_API_TOKEN` env var (recommended) or `PAGERDUTY_ICAL_URL` env var |
| **Pre-Check** *(read-only draft answers)* | `claude -p --allowedTools Read,Grep,Glob` | Claude CLI (`claude`) installed on `PATH` and local repos mapped in `profile.yaml` |

Verify your environment at any time with:

```bash
make doctor
```
