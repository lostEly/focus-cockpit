# Focus Cockpit — Product & Technical Specification

> This document captures the implemented architecture and design rationale of Focus Cockpit. For setup and quick usage, see [`README.md`](README.md); for prerequisites and RAM budgets, see [`REQUIREMENTS.md`](REQUIREMENTS.md).

## 1. Purpose & Problem Statement

### 1.1 The Problem
Software engineers running parallel AI coding agents (Claude Code) alongside Slack, Jira, GitHub, Sentry, Gmail, and PagerDuty face **working-memory eviction**, not a lack of task trackers:
1. **Multi-Agent Context Loss:** Running 2–5 Claude Code sessions simultaneously turns the engineer into an air-traffic controller. Interruptions erase mental state of what each session was doing or waiting on.
2. **The Knowledge-Keeper Trap:**
   - **Noisy `@team` tags:** Group mentions force costly context switches only to discover the message belongs to another sub-domain or was already answered by a teammate.
   - **Untracked "Shadow Tasks":** Ad-hoc Slack requests (*"can you check / confirm / verify X?"*) have no Jira ticket. Once viewed in Slack, the unread badge disappears, forcing the engineer to hold the obligation in working memory.
3. **Invisible Workload vs. Deadlines:** Hours spent daily on ad-hoc verifications, PR reviews, and prod checks never appear on Jira boards.
4. **Security Boundary:** Many organizations prohibit connecting internal Slack/Jira/GitHub/Sentry to third-party cloud SaaS planners. Everything runs **100% locally**.

### 1.2 Product Goal
A **100% local attention & workstream dispatcher** (macOS-first native shell + cross-platform daemon/browser UI):
1. **Edge Sidebar (Always-Visible HUD):** A narrow screen-edge panel showing current focus, live Claude session states, and a dynamically ranked queue of actionable items with 1-click context jumping.
2. **Radar Dashboard (On-Demand Window):** A 5-tab workspace grouping cross-tool workstreams, batching ad-hoc knowledge-keeper requests, tracking held/snoozed items, auditing muted noise, and logging completed shadow work.

### 1.3 Explicit Non-Goals
- **Not a cloud service:** Zero external servers; all state and LLM inference stay on `localhost`.
- **Not a chat/ticket client replacement:** Does not send automated Slack replies or mutate Jira statuses; it **deep-links** into native tools.
- **Not pure-LLM list sorting:** LLMs classify individual events once; deterministic math ranks the queue so ordering is stable, fast, and explainable.

---

## 2. Core Domain Model

| Entity | Definition | Why It Exists |
| :--- | :--- | :--- |
| **`RawEvent`** | Immutable payload from a source (Claude hook/scan, Slack thread, `gh` PR state, Jira issue, Sentry alert, Gmail thread, manual capture). | Decouples source polling/webhooks from triage logic and enables idempotent `content_hash` deduplication. |
| **`Workstream`** | A logical unit of delivery correlating a Jira key (`PROJ-123`), Git branch/PR, local repo/Claude sessions, and related threads. Holds an auto-updated 1-line `breadcrumb`. | Collapses scattered tool signals belonging to one feature/bug into **1 mental object**. |
| **`AttentionItem`** | A stateful, actionable unit (`active`, `held`, `snoozed`, `waiting_reply`, `resolved`, `muted`). | Survives Slack's "mark as read" behavior; persists until actually resolved or auto-defused. |
| **`OperatingMode`** | `FOCUS` (deep work / shield active) or `TRIAGE` (between meetings / clearing quick asks). | Prevents 2-minute non-urgent asks from shredding deep-work blocks. |

---

## 3. System Architecture & Tech Stack

```mermaid
flowchart LR
    subgraph Sources["External & Local Sources"]
        CC["Claude Code\n(Hooks + ~/.claude)"]
        MCP["Read-Only MCP Gateway\n(Slack, Jira, Sentry, Gmail)"]
        GH["GitHub\n(gh CLI)"]
        PD["PagerDuty\n(REST API / iCal Gate)"]
        HK["Quick Capture\n(Global Hotkey)"]
    end

    subgraph Daemon["Local Backend Daemon (127.0.0.1)"]
        ING["Ingestion Scheduler"]
        DB[("SQLite\n(WAL + FTS5)")]
        LLM["LLM Client\n(Ollama / OpenAI-Compatible / Disabled)"]
        RANK["Deterministic\nPriority Engine"]
        WS["FastAPI + WebSocket"]
        PRE["Read-Only Precheck\n(claude -p)"]
    end

    subgraph UI["Tauri v2 / Vite App"]
        HUD["Window 1: Edge Sidebar\n(Always-Visible HUD)"]
        RAD["Window 2: Radar Console\n(5-Tab Triage Dashboard)"]
    end

    CC -->|HTTP POST Push| ING
    MCP -->|Read-Only MCP SDK| ING
    GH -->|Subprocess Pull| ING
    PD -->|On-Duty Gate| ING
    HK -->|HTTP POST| ING
    ING --> DB
    DB -->|New/Changed Event| LLM
    LLM -->|Structured Tags| DB
    DB --> RANK
    RANK -->|Live Queue State| WS
    WS <--> HUD
    WS <--> RAD
    WS --> PRE
```

### 3.1 Stack Choices & Rationale

| Component | Choice | Rationale |
| :--- | :--- | :--- |
| **Desktop Shell & UI** | **Tauri v2** + **React 19 / TypeScript / Tailwind 4** | Lightweight native windowing, always-on-top frameless screen-edge panel, tray icon, global shortcuts, and multi-window sharing one frontend bundle. |
| **Local Daemon** | **Python 3.12 (`FastAPI` + `asyncio`)** | First-class official `mcp` client SDK (`>=2.0`), subprocess management (`gh`, `claude`), built-in `sqlite3`, clean async schedulers. |
| **Database** | **SQLite (WAL mode + FTS5)** | Zero-ops local persistence, concurrent read/write safety, instant full-text search across items and shadow ledger. |
| **Local LLM Runtime** | **Ollama / LM Studio / `mlx_lm.server` / `llama.cpp` / vLLM / Disabled** | A 4-bit 8B model (e.g., `qwen3:8b`) uses ~5–6 GB RAM (e.g., comfortable alongside heavy IDEs and Docker on a 32–48 GB workstation), and smaller 3B/4B or `disabled` modes support tighter memory budgets. |

---

## 4. Data Ingestion & Source Integrations

### 4.1 Claude Code Sessions (Real-Time Push + Local Fallback)
- **Push:** Global Claude Code hooks in `~/.claude/settings.json` (`UserPromptSubmit`, `Notification`, `PreToolUse`, `Stop`, `SessionEnd`) execute `scripts/claude-hook.sh`, which enriches with `git` branch and terminal target and asynchronously `POST`s to `/api/ingest/claude`.
- **Fallback Watcher:** Scans `~/.claude/projects/*/*.jsonl` modification times when hooks are absent or stale.
- **Session States:** `WAITING_APPROVAL`, `WAITING_INPUT`, `READY` (turn complete awaiting human review), `RUNNING`, `IDLE`.

### 4.2 Read-Only MCP Gateway (Slack, Jira, Sentry, Gmail)
- Parses existing Claude MCP configs (OS-aware paths on macOS/Linux/Windows) merged with `profile.yaml` `mcp.servers` (`${ENV_VAR}` expansion supported).
- Enforces `is_read_only_tool()` before every call (`ReadOnlyViolationError` on mutating tool names).
- **Slack (default 90s):** Mentions, DMs, team tags, active workstream Jira keys, and full thread replies (JSON or Markdown formats). Auto-defuses claimed asks and auto-resolves threads answered by the user or marked with completed reactions / merged PRs.
- **Sentry (default 180s):** Unresolved issues filtered by `project`/`query`/`organization`, event-count spike detection, and optional PagerDuty on-duty gating.
- **Jira (default 600s):** Assigned issues & blockers (Atlassian Rovo v2 or generic JQL search), `current_sprint_only` toggle, incremental watermark tracking, safe JQL escaping.
- **Gmail (default 900s):** Primary unread threads with configurable query/limit/account index, filtering automated bulk/newsletters while preserving escalation alerts.

### 4.3 GitHub (`gh` CLI)
- Polls `gh api graphql` every 180s using existing local `gh` authentication (optional GHES via `github.host`).
- Tracks open authored PRs needing action (failing CI, `CHANGES_REQUESTED`, unresolved threads), open review requests, and recently merged PRs (auto-resolving linked workstreams).
- Uses `gh pr view` (120s TTL cache) to reconcile Slack PR review threads.

### 4.4 PagerDuty On-Duty Gating
- Resolves on-duty status via manual override (`on`/`off`/`auto`) → 300s DB cache → REST API v2 (`/oncalls` via `PAGERDUTY_API_TOKEN`) → WebCal/iCal feed (`PAGERDUTY_ICAL_URL`).
- Suppresses Sentry alerts when `sentry.only_when_on_duty: true` and the user is off duty.

### 4.5 Retrospective Backfill
- `focus-cockpit backfill --days 10` seeds recent GitHub, Slack, Jira, and Claude history, logs merged/reviewed PRs to the Shadow Ledger, and prints tuning signals (`team_tags`, `slack_channels`, `frequent_senders`, `jira_prefixes`, `github_repos`) to speed up `profile.yaml` setup.

---

## 5. Intelligence Pipeline: Classification vs. Ranking

### 5.1 Configuration (`~/.focus-cockpit/profile.yaml` + Env Vars)
All personal context, LLM settings, source enable/disable toggles, polling intervals, filters, and server bind/CORS options are configurable via YAML, `focus-cockpit model set`, or `FOCUS_COCKPIT_*` env vars.

### 5.2 Stage 1: Local LLM Event Enricher (`daemon/focus_cockpit/llm.py` + `enricher.py`)
Runs only on new/changed `RawEvent`s (`content_hash` changed). Unified `chat_json()` supports Ollama, OpenAI-compatible servers (with automatic retry if `response_format` is rejected), optional Bearer auth via `api_key_env`, `think: false` toggle, and `disabled` deterministic mode. Outputs strict JSON (`requires_my_action`, `category`, `effort_bucket`, `urgency`, `claimed_or_answered_by_other`, `resolved_by_me`, `workstream_key_hint`, `imperative_summary`, `mute_or_rank_reason`) followed by deterministic per-source guardrails.

### 5.3 Workstream Correlation & Topic Reconciliation
1. Exact Jira key match (`[A-Z]+-\d+`, ignoring false-positive technical prefixes).
2. PR URL and transitive Slack archive reference linking.
3. Local repo path / owned service matching.
4. Cached LLM topic matching (`topic_match_hash`) with strict domain-token overlap guards and stale-link repair.

### 5.4 Stage 2: Deterministic Priority Formula (`ranker.py`)
Every active `AttentionItem` gets a numeric score:

$$\text{Score} = W_{\text{category}} + (15 \times \text{Urgency}_{0..3}) + \text{Aging}(t_{\text{wait}}) + B_{\text{affinity}} + M_{\text{mode}}$$

- **Base Weights ($W_{\text{category}}$):** `PROD_INCIDENT` (100) > `AGENT_BLOCKED` (90) > `DIRECT_ASK` from priority person (75) > `PR_ACTION` (65) > `DIRECT_ASK` general (55) > `TEAM_ASK_UNCLAIMED` (45) > `PR_REVIEW_REQUEST` (40) > `PLANNED_TICKET` (30).
- **Aging:** Logarithmic rise capped at `+25` over 4 hours.
- **Workstream Affinity:** `+35` when matching the pinned Active Focus workstream.
- **Mode Modifier:**
  - `FOCUS`: unrelated `DIRECT_ASK`, `TEAM_ASK_UNCLAIMED`, `PR_REVIEW_REQUEST` with `urgency < 2` get `-60` (moved to `held`).
  - `TRIAGE`: `MICRO_2M` and `SHORT_15M` items get `+30`.

---

## 6. User Interface

### 6.1 Surface 1: Edge Sidebar (Always-Visible HUD)
- Docked left or right (`280px` expanded, `36px` collapsed rail via `⌥\`).
- Pin/unpin ghost mode (`⌥P`): macOS pairs `set_ignore_cursor_events(true)` with `NSWindow` alpha dimming (`0.45`). Non-macOS skips click-through to prevent invisible lockouts.
- System tray menu (`Pin/Unpin HUD`, `Open Radar`, `Dock Left`/`Right`, `Quit`).
- Zones: Active Focus header (`FOCUS`/`TRIAGE` toggle + breadcrumb + timer), Claude Sessions strip, grouped Up Next queue (`⌥1`–`⌥5` deep-jump), Quick Dump footer (`⌥Space`).

### 6.2 Surface 2: Radar Console (5 Tabs)
1. **Workstreams Board:** Priority-grouped cards with inline breadcrumb edit, priority override arrows, pin/complete, PR/Jira/diff badges.
2. **Knowledge Inbox:** Effort/held filters, 1-click `Pre-Check` draft answers, waiting-reply section.
3. **Held & Snoozed:** Deferred queue with quick reopen/done controls.
4. **Muted Noise:** Chronological audit feed with mute reasons, `Not Noise` feedback rule creation, and rule deletion.
5. **Shadow Ledger:** Completed non-ticket work with `Today` / `This Week` / `All` filters and `Copy Standup` Markdown export.
- Top bar includes debounced FTS5 search (`⌘K`/`Ctrl+K`), `Load Demo Data`, On-Duty toggle, Priority People popover, Source Health popover, and manual `Sync`.

### 6.3 Read-Only Pre-Check (`precheck.py`)
Spawns `claude -p <prompt> --allowedTools Read,Grep,Glob --output-format json` in the matched local repository directory (local files only; no MCP write tools or shell commands) and streams pending → running → completed/failed states over WebSocket.

---

## 7. SQLite Data Schema (Implemented Tables)

Managed with idempotent migrations in `daemon/focus_cockpit/db.py`:

- `workstreams` — `id`, `title`, `jira_key`, `jira_status`, `repo_path`, `git_branch`, `pr_url`, `pr_status`, `status`, `uncommitted_diff_stat`, `breadcrumb`, `priority_override`, `is_pinned_focus`, `resolved_at`, `updated_at`
- `raw_events` — `id`, `source`, `external_ref`, `deep_link`, `content_hash`, `payload_json`, `ingested_at`
- `attention_items` — `id`, `raw_event_id`, `workstream_id`, `status`, `category`, `effort_bucket`, `urgency`, `imperative_summary`, `llm_reason`, `sender`, `channel_or_context`, `is_priority_person`, `priority_override`, `priority_score`, `score_breakdown_json`, `topic_match_hash`, `snoozed_until`, `created_at`, `resolved_at`
- `claude_sessions` — `session_id`, `workstream_id`, `cwd`, `git_branch`, `state`, `last_summary`, `diff_stat`, `terminal_target`, `topic_match_hash`, `topic_match_reason`, `dismissed_at`, `updated_at`
- `shadow_ledger` — `id`, `item_id`, `source`, `category`, `summary`, `deep_link`, `completed_at`
- `app_state` — key/value runtime state (`operating_mode`, `focus_started_at`, `jira_last_watermark`, `sentry_counts_json`, PagerDuty cache/override, etc.)
- `feedback_rules` — user override rules created from `Not Noise` clicks
- `precheck_results` — background read-only pre-check status, draft answer, and file:line references
- FTS5 virtual tables: `attention_items_fts` and `shadow_ledger_fts` (kept in sync via SQLite triggers)

---

## 8. Implementation Status

- [x] **Milestone 1 — Skeleton, Claude Hooks & Edge Sidebar** (FastAPI + SQLite WAL/FTS5 + WebSocket, hook script + fallback watcher, Tauri v2 Sidebar HUD + ghost/pin + tray + quick dump)
- [x] **Milestone 2 — Local LLM Enricher & Slack Triage** (Ollama / OpenAI-compatible / disabled client + presets, MCP read-only guard, Slack full-thread defuse/resolve, Muted Noise Audit, Shadow Work Ledger)
- [x] **Milestone 3 — GitHub, Sentry, Jira, Gmail, PagerDuty & Workstreams** (`gh` CLI poller, MCP pollers, PagerDuty on-duty gating, Workstream correlator + LLM topic reconciliation, Workstreams Board, backfill)
- [x] **Milestone 4 — Polish, Pre-Check & Open-Source Prep** (`36px` rail, feedback rules, read-only `claude -p` pre-check, setup script, leak scanner, requirements & security hardening)
