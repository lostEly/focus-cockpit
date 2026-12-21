# Focus Cockpit

A 100% local attention and workstream dispatcher for engineers running multiple Claude Code sessions alongside Slack, GitHub, Jira, Sentry, Gmail, and PagerDuty. Zero cloud telemetry, zero write side effects against external tools.

> **Platform Status:** macOS 13+ is the primary target for the native Tauri v2 HUD (window dimming, click-through ghost mode, tray icon, global hotkeys). The Python daemon and browser UI also run on Linux. See [`REQUIREMENTS.md`](REQUIREMENTS.md) for the full compatibility matrix.

## Architecture

```mermaid
flowchart LR
    Hooks["Claude Code Hooks\n(claude-hook.sh)"] -->|POST /api/ingest/claude| API
    GH["GitHub CLI\n(gh api graphql / pr view)"] --> Sched["Ingestion Scheduler"]
    MCP["Read-Only MCP Gateway\n(Slack · Jira · Sentry · Gmail)"] --> Sched
    PD["PagerDuty\n(REST API / iCal On-Duty Gate)"] --> Sched
    Sched --> DB[("SQLite WAL + FTS5\n~/.focus-cockpit/cockpit.db")]
    Sched --> Enrich["Local LLM Enricher\n(Ollama / OpenAI-Compatible / Disabled)"]
    Enrich --> Corr["Workstream Correlator"]
    Corr --> DB
    DB --> Rank["FOCUS / TRIAGE Ranker"]
    Rank --> API["FastAPI + WebSocket\n127.0.0.1:7777"]
    API -->|WS /ws/state| UI["Tauri v2 / Vite UI\nSidebar HUD + 5-Tab Radar"]
    API --> Precheck["Read-Only Precheck Runner\n(claude -p --allowedTools Read,Grep,Glob)"]
```

## Capabilities

### Core Engine
- **Local-First Persistence:** SQLite (WAL mode + FTS5 full-text search) across 8 core tables (`workstreams`, `raw_events`, `attention_items`, `claude_sessions`, `shadow_ledger`, `app_state`, `feedback_rules`, `precheck_results`) and 2 FTS5 indexes.
- **One-Shot LLM Enrichment + Deterministic Fallback:** Enriches each event only when `content_hash` changes. Falls back seamlessly to a deterministic rule-based classifier when the model server is offline or set to `disabled`.
- **Cross-Tool Workstream Correlation:** Automatically links Jira keys, GitHub PRs, local repos/branches, Claude Code sessions, and Slack threads into unified workstreams with stale detection and auto-resolution.
- **Deterministic Priority Ranking:** Additive scoring across category base weight, urgency, logarithmic aging, active-focus affinity, and `FOCUS` / `TRIAGE` mode modifiers.
- **Read-Only Guarantee:** Hard `ReadOnlyViolationError` guard in `MCPGatewayClient` blocks mutating MCP tools. Pre-checks run `claude -p` strictly with `--allowedTools Read,Grep,Glob`.
- **Feedback Learning:** Clicking **Not Noise** saves correction rules injected as few-shot guidance into future enrichment prompts.

### Ingestion Connectors & Auth

| Source | Direction | Auth / Mechanism | Configurable Disable |
| :--- | :--- | :--- | :---: |
| **Claude Code** | Push + Fallback Pull | `scripts/claude-hook.sh` (`UserPromptSubmit`, `Notification`, `PreToolUse`, `Stop`, `SessionEnd`) + `~/.claude/projects/*/*.jsonl` watcher | `sources.claude: false` |
| **GitHub** | Pull (180s) | `gh` CLI (`gh api graphql` + `gh pr view`); supports GHES via `github.host` | `sources.github: false` |
| **Slack** | Pull (90s) | Read-Only MCP server (JSON & Markdown responses, full thread fetch, auto-defuse on teammate claim, auto-resolve on reply/checkmark) | `sources.slack: false` |
| **Jira** | Pull (600s) | Read-Only MCP server (Atlassian Rovo v2 & generic JQL search, `current_sprint_only` filter, watermark tracking) | `sources.jira: false` |
| **Sentry** | Pull (180s) | Read-Only MCP server (project/query filters, spike delta detection, optional PagerDuty on-duty gating) | `sources.sentry: false` |
| **Gmail** | Pull (900s) | Read-Only MCP server (primary unread threads, bulk/newsletter filtering with escalation preservation) | `sources.gmail: false` |
| **PagerDuty** | On-Duty Gate | REST API v2 (`PAGERDUTY_API_TOKEN`) or iCal feed (`PAGERDUTY_ICAL_URL`) + manual UI override (`on` / `off` / `auto`) | Omit token & iCal URL |
| **Manual Capture** | Push | Quick Dump bar (`⌥Space`) / `POST /api/ingest/manual` | Always available |

### Desktop HUD & Radar Console
- **Edge Sidebar HUD (`#/sidebar`):** Always-on-top panel with pin/unpin ghost mode (`⌥P`, macOS alpha dimming + click-through), collapsible `36px` rail (`⌥\`), left/right edge docking, system tray menu, Active Focus breadcrumb + live timer, Claude Sessions strip (`WAITING_APPROVAL`, `WAITING_INPUT`, `READY`, `RUNNING`, `IDLE`), grouped Up Next queue (`⌥1`–`⌥5` deep-jump), and Quick Dump footer (`⌥Space`).
- **5-Tab Radar Console (`#/radar`):**
  1. **Workstreams Board** — Priority-tiered cross-tool cards, inline breadcrumb editor, PR/Jira/diff badges, priority override arrows.
  2. **Knowledge Inbox** — Ad-hoc asks filterable by effort (`~2m`, `~15m`, `~30m+`), `Pre-Check` draft answers with file:line references, waiting-reply section.
  3. **Held & Snoozed** — Safely deferred items with quick reopen/done actions.
  4. **Muted Noise** — Transparent audit feed with exact mute reasons and `Not Noise` rule creation/deletion.
  5. **Shadow Ledger** — Completed non-ticket work with `Today` / `This Week` / `All` filters and `Copy Standup` Markdown export.
- **Top Bar:** Global debounced FTS5 search (`⌘K`/`Ctrl+K`), `FOCUS`/`TRIAGE` toggle, On-Duty toggle, Priority People editor, Source Health popover, and manual `Sync` trigger.
- **Dev Design Gallery (`#/samples`):** Enabled in dev mode (or via `VITE_ENABLE_SAMPLES=true`).

## Quickstart

### 1. Run the setup script

```bash
./scripts/setup.sh
```

Supports non-interactive mode and direct local model selection:

```bash
./scripts/setup.sh --non-interactive --llm-preset ollama --llm-model qwen3:8b --pull-model
```

Or install manually with `make install`. See [`REQUIREMENTS.md`](REQUIREMENTS.md) for prerequisites.

### 2. Seed demo data & start the daemon

```bash
make seed
make daemon
```

Verify health (including live LLM reachability check):

```bash
curl -s "http://127.0.0.1:7777/api/health?check_llm=true"
```

### 3. Open the browser UI

In a second terminal:

```bash
make ui
```

Open `http://127.0.0.1:1420`. Live updates stream over `ws://127.0.0.1:7777/ws/state`.

### 4. Native Tauri v2 desktop app (macOS-first)

Requires Rust (`rustup`). See [`REQUIREMENTS.md`](REQUIREMENTS.md) for OS build dependencies:

```bash
make tauri
```

## Easy Local Model Configuration

Switch local models with **one command** (updates `~/.focus-cockpit/profile.yaml`):

```bash
# List all built-in presets (ollama, lmstudio, mlx, llama_cpp, vllm, disabled)
daemon/.venv/bin/focus-cockpit model list-presets

# Switch to Ollama with a different model
daemon/.venv/bin/focus-cockpit model set --preset ollama --model qwen3:4b --check

# Switch to LM Studio
daemon/.venv/bin/focus-cockpit model set --preset lmstudio --model qwen3-8b --check

# Switch to Apple Silicon mlx_lm.server
daemon/.venv/bin/focus-cockpit model set --preset mlx --model mlx-community/Qwen3-8B-4bit --check

# Switch to zero-LLM deterministic mode
daemon/.venv/bin/focus-cockpit model set --preset disabled

# Inspect active settings & env overrides
daemon/.venv/bin/focus-cockpit model show
```

### Temporary Overrides via Environment Variables or CLI Flags

Override without editing `profile.yaml`:

```bash
FOCUS_COCKPIT_LLM_PRESET=lmstudio FOCUS_COCKPIT_LLM_MODEL=qwen3-8b make daemon
# or
daemon/.venv/bin/focus-cockpit serve --llm-preset ollama --llm-model qwen3:4b
```

If an OpenAI-compatible server rejects `response_format={"type": "json_object"}` (common with `mlx_lm.server` or older `llama.cpp` builds), Focus Cockpit automatically retries without it. For reasoning models on Ollama, pass `--disable-thinking` (sets `"think": false`). For authenticated local gateways, set `api_key_env` to the name of an environment variable holding your token (or export `FOCUS_COCKPIT_LLM_API_KEY`).

See [`.env.example`](.env.example) and [`config/profile.example.yaml`](config/profile.example.yaml) for every supported setting.

## Configuration (`profile.yaml`)

Default path: `~/.focus-cockpit/profile.yaml` (override with `FOCUS_COCKPIT_PROFILE`). File permissions are automatically tightened to `0o600` (`0o700` on `~/.focus-cockpit/`).

Key sections:
- `user_handles`, `owned_services`, `local_repos`, `knowledge_domains`, `team_tags`, `priority_people`
- `llm` (`preset`, `provider`, `base_url`, `model`, `api_key_env`, `timeout_seconds`, `temperature`, `max_tokens`, `json_mode`, `disable_thinking`)
- `sources` (toggle individual pollers on/off) & `polling` (intervals in seconds)
- `mcp` (`config_paths`, `servers` with `${ENV_VAR}` expansion)
- `sentry`, `pagerduty`, `jira`, `github`, `gmail`, `claude`, `precheck`, `triage`, `filters`, `server`

## Claude Code Hooks

Install idempotent hooks into `~/.claude/settings.json` (creates a timestamped backup first):

```bash
make install-hooks
```

Preview or uninstall cleanly:

```bash
daemon/.venv/bin/focus-cockpit install-hooks --dry-run
daemon/.venv/bin/focus-cockpit install-hooks --uninstall
```

`scripts/claude-hook.sh` posts asynchronously (never stalls Claude Code) and automatically reads `server.host`/`server.port` from `~/.focus-cockpit/profile.yaml` unless `FOCUS_COCKPIT_URL` is set.

## CLI Reference

```bash
focus-cockpit serve [--host HOST] [--port PORT] [--reload] [--llm-preset PRESET] [--llm-provider PROVIDER] [--llm-model MODEL] [--llm-base-url URL]
focus-cockpit model {show,list-presets,set,check}
focus-cockpit doctor [--strict]
focus-cockpit seed-demo [--clear]
focus-cockpit backfill [--days 10] [--sources github,slack,jira,claude] [--json]
focus-cockpit install-hooks [--dry-run] [--uninstall]
```

## Verification & Open-Source Checks

```bash
make test         # Run Python pytest suite + TypeScript check + Vitest suite
make doctor       # Verify Python, profile, LLM endpoint, CLIs, and hooks
make check-leaks  # Scan for secrets, personal home paths, and forbidden local files
```

## Documentation

- [`REQUIREMENTS.md`](REQUIREMENTS.md) — Platform matrix, toolchains, RAM budgets, LLM & connector prerequisites
- [`TECHNICAL_SPEC.md`](TECHNICAL_SPEC.md) — Architecture, data model, ranking formula, and design rationale
- [`SECURITY.md`](SECURITY.md) — Local-only security model, read-only guard, and reporting policy
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — Dev workflow, anonymization rules, and PR checklist
