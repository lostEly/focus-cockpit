"""Claude Code hook ingestion and ~/.claude/projects JSONL fallback watcher."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from focus_cockpit.correlator import _extract_jira_key
from focus_cockpit.db import Database, utc_now_iso
from focus_cockpit.models import (
    ClaudeIngestRequest,
    ClaudeSessionDTO,
    ClaudeSessionState,
    EventSource,
    RawEventRecord,
)

logger = logging.getLogger(__name__)

_APPROVAL_KEYWORDS = ("approve", "approval", "permission", "allow", "confirm")
_RUNNING_EVENTS = {"userpromptsubmit", "pretooluse", "posttooluse"}
_READY_EVENTS = {"stop"}
_IDLE_EVENTS = {"sessionend"}
_NON_CONVERSATION_TYPES = frozenset(
    {
        "cost-state",
        "api-request-route",
        "api-request",
        "api-request-blob",
        "api-request-shape",
        "relocated",
        "file-history-snapshot",
        "file-history-delta",
        "atis-latch",
        "queue-operation",
        "attachment",
        "tools-used",
        "custom-title",
        "agent-name",
        "last-prompt",
        "summary",
        "system",
        "mode",
        "permission-mode",
        "pr-link",
        "progress",
    }
)
_CONVERSATION_TYPES = frozenset({"assistant", "user", "tool_result"})
_GENERIC_BRANCHES = frozenset({"main", "master", "dev", "develop", "head"})


def _norm_path(path: str | None) -> str | None:
    if not path:
        return None
    return os.path.normpath(os.path.expanduser(path.strip()))


def match_workstream_for_session(
    db: Database,
    *,
    cwd: str | None,
    git_branch: str | None,
    summary: str | None,
    state: ClaudeSessionState,
) -> str | None:
    """Link a Claude session to a workstream by Jira key, non-generic branch, or unambiguous active repo."""
    all_ws = db.list_workstreams(include_resolved=True)
    if not all_ws:
        return None
    active_ws = [ws for ws in all_ws if ws.status != "resolved"]

    summary_key = _extract_jira_key(summary)
    if summary_key:
        target = summary_key.upper()
        for ws in active_ws:
            if ws.jira_key and ws.jira_key.upper() == target:
                return ws.id
        for ws in all_ws:
            if ws.jira_key and ws.jira_key.upper() == target:
                return ws.id

    branch_key = _extract_jira_key(git_branch)
    if branch_key:
        target = branch_key.upper()
        for ws in active_ws:
            if ws.jira_key and ws.jira_key.upper() == target:
                return ws.id

    branch_clean = (git_branch or "").strip()
    if branch_clean and branch_clean.lower() not in _GENERIC_BRANCHES:
        branch_lower = branch_clean.lower()
        for ws in active_ws:
            if ws.git_branch and ws.git_branch.strip().lower() == branch_lower:
                return ws.id

    if state != ClaudeSessionState.IDLE and cwd and not (summary_key or branch_key):
        norm_cwd = _norm_path(cwd)
        if norm_cwd:
            repo_matches = []
            for ws in active_ws:
                ws_norm = _norm_path(ws.repo_path)
                if ws_norm and (
                    ws_norm == norm_cwd or norm_cwd.startswith(ws_norm + os.sep)
                ):
                    repo_matches.append(ws)
            if len(repo_matches) == 1:
                return repo_matches[0].id
            pinned = next((ws for ws in repo_matches if ws.is_pinned_focus), None)
            if pinned is not None:
                return pinned.id

    return None


def map_hook_event_to_state(event_name: str, message_tail: str | None = None) -> ClaudeSessionState:
    """Map a Claude Code hook event name and message text to ClaudeSessionState."""
    normalized = (event_name or "").strip().lower()
    if normalized in _RUNNING_EVENTS:
        return ClaudeSessionState.RUNNING
    if normalized == "notification":
        text = (message_tail or "").lower()
        if any(keyword in text for keyword in _APPROVAL_KEYWORDS):
            return ClaudeSessionState.WAITING_APPROVAL
        return ClaudeSessionState.WAITING_INPUT
    if normalized in _READY_EVENTS:
        return ClaudeSessionState.READY
    if normalized in _IDLE_EVENTS:
        return ClaudeSessionState.IDLE
    return ClaudeSessionState.RUNNING


def get_git_diff_stat(cwd: str) -> str | None:
    """Run `git -C <cwd> diff --shortstat` safely and return a concise string or None."""
    if not cwd:
        return None
    path = Path(cwd).expanduser()
    if not path.is_dir():
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(path), "diff", "--shortstat"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    output = proc.stdout.strip()
    return output or None


def _summarize_text(text: str | None, *, max_len: int = 240) -> str | None:
    if not text:
        return None
    collapsed = " ".join(text.strip().split())
    if not collapsed:
        return None
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max_len - 3].rstrip() + "..."


def _compute_hash(session_id: str, state: ClaudeSessionState, summary: str) -> str:
    digest_input = f"{session_id}|{state.value}|{summary}".encode("utf-8")
    return hashlib.sha256(digest_input).hexdigest()


def _extract_transcript_title(
    transcript_path: str | None,
    *,
    tail_bytes: int = 65536,
) -> str | None:
    if not transcript_path:
        return None
    path = Path(transcript_path).expanduser()
    if not path.is_file():
        return None
    records = _read_jsonl_tail(path, tail_bytes)
    if not records:
        return None
    for rec in reversed(records):
        rtype = str(rec.get("type") or "").lower()
        if rtype == "custom-title" and rec.get("customTitle"):
            return str(rec["customTitle"]).strip()
        if rtype == "agent-name" and rec.get("agentName"):
            return str(rec["agentName"]).strip()
    return None


def _extract_transcript_summary(
    transcript_path: str | None,
    *,
    tail_bytes: int = 65536,
) -> str | None:
    if not transcript_path:
        return None
    path = Path(transcript_path).expanduser()
    if not path.is_file():
        return None
    records = _read_jsonl_tail(path, tail_bytes)
    if not records:
        return None
    custom_title: str | None = None
    explicit_summary: str | None = None
    last_assistant_text: str | None = None
    last_prompt: str | None = None
    for rec in reversed(records):
        rtype = str(rec.get("type") or "").lower()
        if custom_title is None:
            if rtype == "custom-title" and rec.get("customTitle"):
                custom_title = str(rec["customTitle"]).strip()
            elif rtype == "agent-name" and rec.get("agentName"):
                custom_title = str(rec["agentName"]).strip()
        if explicit_summary is None and rtype == "summary" and rec.get("summary"):
            explicit_summary = str(rec["summary"]).strip()
        if last_prompt is None and rtype == "last-prompt" and rec.get("lastPrompt"):
            last_prompt = str(rec["lastPrompt"]).strip()
        if last_assistant_text is None and rtype == "assistant":
            txt = _extract_message_text(rec.get("message"))
            if txt.strip():
                last_assistant_text = txt.strip()
    return _summarize_text(custom_title or explicit_summary or last_assistant_text or last_prompt)


def _emit_ready_event(
    db: Database,
    session: ClaudeSessionDTO,
    *,
    event_name: str,
    message_tail: str | None,
    updated_at: str,
    on_event: Callable[[RawEventRecord], Any] | None = None,
) -> RawEventRecord:
    summary_text = message_tail or session.last_summary or ""
    content_hash = _compute_hash(
        session.session_id,
        ClaudeSessionState.READY,
        f"{summary_text}|{session.diff_stat or ''}",
    )
    event_payload = {
        "session_id": session.session_id,
        "cwd": session.cwd,
        "repo_name": session.repo_name,
        "git_branch": session.git_branch,
        "state": ClaudeSessionState.READY.value,
        "event": event_name,
        "message_tail": summary_text,
        "diff_stat": session.diff_stat,
        "terminal_target": session.terminal_target,
        "category_hint": "AGENT_BLOCKED",
        "urgency_hint": 2,
    }
    raw_event, changed = db.upsert_raw_event(
        source=EventSource.claude,
        external_ref=f"{session.session_id}:ready",
        payload=event_payload,
        content_hash=content_hash,
        ingested_at=updated_at,
    )
    if changed and on_event is not None:
        on_event(raw_event)
    return raw_event


def process_claude_hook(
    db: Database,
    payload: ClaudeIngestRequest,
    *,
    on_event: Callable[[RawEventRecord], Any] | None = None,
) -> tuple[ClaudeSessionDTO, RawEventRecord | None]:
    """Process a Claude Code hook event, updating session state and queue events."""
    if db.is_claude_session_dismissed(payload.session_id):
        db.resolve_agent_blocked_for_session(payload.session_id)
        dismissed = db.get_claude_session(payload.session_id, include_dismissed=True)
        assert dismissed is not None
        return dismissed, None

    state = map_hook_event_to_state(payload.event, payload.message_tail)
    raw_summary = payload.message_tail.strip() if payload.message_tail else ""
    if not raw_summary and payload.tool_name:
        raw_summary = f"Tool: {payload.tool_name}"
    last_summary = _summarize_text(raw_summary)

    diff_stat = payload.diff_stat
    if diff_stat is None and state in (ClaudeSessionState.READY, ClaudeSessionState.IDLE):
        diff_stat = get_git_diff_stat(payload.cwd)

    updated_at = payload.timestamp or utc_now_iso()
    previous = db.get_claude_session(payload.session_id)
    if state == ClaudeSessionState.READY:
        transcript_title = _extract_transcript_title(payload.transcript_path)
        if not last_summary:
            last_summary = _extract_transcript_summary(payload.transcript_path) or (
                previous.last_summary if previous is not None else None
            )
        elif transcript_title and transcript_title.lower() not in last_summary.lower():
            last_summary = _summarize_text(f"{transcript_title} — {last_summary}")

    matched_ws_id = (
        previous.workstream_id
        if previous is not None and previous.workstream_id
        else match_workstream_for_session(
            db,
            cwd=payload.cwd,
            git_branch=payload.git_branch or (previous.git_branch if previous else None),
            summary=last_summary or (previous.last_summary if previous else None),
            state=state,
        )
    )

    session = db.upsert_claude_session(
        session_id=payload.session_id,
        workstream_id=matched_ws_id,
        cwd=payload.cwd,
        git_branch=payload.git_branch,
        state=state,
        last_summary=last_summary,
        diff_stat=diff_stat,
        terminal_target=payload.terminal_target,
        updated_at=updated_at,
    )

    raw_event: RawEventRecord | None = None

    if state in (ClaudeSessionState.WAITING_APPROVAL, ClaudeSessionState.WAITING_INPUT):
        summary_for_hash = last_summary or state.value
        content_hash = _compute_hash(payload.session_id, state, summary_for_hash)
        event_payload = {
            "session_id": payload.session_id,
            "cwd": payload.cwd,
            "repo_name": session.repo_name,
            "git_branch": payload.git_branch or session.git_branch,
            "state": state.value,
            "event": payload.event,
            "message_tail": payload.message_tail,
            "tool_name": payload.tool_name,
            "terminal_target": payload.terminal_target or session.terminal_target,
            "category_hint": "AGENT_BLOCKED",
            "urgency_hint": 3 if state == ClaudeSessionState.WAITING_APPROVAL else 2,
        }
        raw_event, changed = db.upsert_raw_event(
            source=EventSource.claude,
            external_ref=f"{payload.session_id}:waiting",
            payload=event_payload,
            content_hash=content_hash,
            ingested_at=updated_at,
        )
        if changed and on_event is not None:
            on_event(raw_event)
    elif state == ClaudeSessionState.READY:
        db.resolve_agent_blocked_for_session(payload.session_id)
        raw_event = _emit_ready_event(
            db,
            session,
            event_name=payload.event,
            message_tail=last_summary or raw_summary,
            updated_at=updated_at,
            on_event=on_event,
        )
    elif state == ClaudeSessionState.IDLE:
        db.resolve_agent_blocked_for_session(payload.session_id)
    elif state == ClaudeSessionState.RUNNING:
        db.resolve_agent_blocked_for_session(payload.session_id)

    return session, raw_event


def _parse_iso_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _extract_message_text(message: Any) -> str:
    if isinstance(message, str):
        return message
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                btype = block.get("type")
                if btype == "text" and block.get("text"):
                    parts.append(str(block["text"]))
                elif btype == "tool_use" and block.get("name"):
                    parts.append(f"Tool: {block['name']}")
        return " ".join(parts)
    return ""


def _read_jsonl_tail(path: Path, tail_bytes: int) -> list[dict[str, Any]]:
    try:
        file_size = path.stat().st_size
        with path.open("rb") as fh:
            if file_size > tail_bytes:
                fh.seek(file_size - tail_bytes)
                raw = fh.read().decode("utf-8", errors="replace")
                newline_idx = raw.find("\n")
                if newline_idx != -1:
                    raw = raw[newline_idx + 1 :]
            else:
                raw = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return []

    records: list[dict[str, Any]] = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            records.append(obj)
    return records


def _last_conversation_timestamp(records: list[dict[str, Any]]) -> datetime | None:
    for rec in reversed(records):
        rtype = str(rec.get("type") or "").lower()
        if rtype in _CONVERSATION_TYPES:
            return _parse_iso_timestamp(rec.get("timestamp"))
    return None


def _last_conversation_meta(
    records: list[dict[str, Any]],
    mtime_age_seconds: float,
    now: datetime,
) -> tuple[str | None, float]:
    for rec in reversed(records):
        rtype = str(rec.get("type") or "").lower()
        if rtype in _CONVERSATION_TYPES:
            effective_age = mtime_age_seconds
            conv_ts = _parse_iso_timestamp(rec.get("timestamp"))
            if conv_ts is not None:
                conv_age = max(0.0, (now - conv_ts).total_seconds())
                effective_age = max(mtime_age_seconds, conv_age)
            return rtype, effective_age
    return None, mtime_age_seconds


def _infer_state_from_records(
    records: list[dict[str, Any]],
    mtime_age_seconds: float,
    *,
    now: datetime | None = None,
) -> tuple[ClaudeSessionState, str | None]:
    if not records:
        return ClaudeSessionState.IDLE, None

    custom_title: str | None = None
    last_prompt: str | None = None
    explicit_summary: str | None = None
    last_conv: dict[str, Any] | None = None

    for rec in reversed(records):
        rtype = str(rec.get("type") or "").lower()
        if custom_title is None:
            if rtype == "custom-title" and rec.get("customTitle"):
                custom_title = str(rec["customTitle"]).strip()
            elif rtype == "agent-name" and rec.get("agentName"):
                custom_title = str(rec["agentName"]).strip()
        if last_prompt is None and rtype == "last-prompt" and rec.get("lastPrompt"):
            last_prompt = str(rec["lastPrompt"]).strip()
        if explicit_summary is None and rtype == "summary" and rec.get("summary"):
            explicit_summary = str(rec["summary"]).strip()
        if last_conv is None and rtype in _CONVERSATION_TYPES:
            last_conv = rec

    if last_conv is None:
        return (
            ClaudeSessionState.IDLE,
            _summarize_text(custom_title or explicit_summary or last_prompt),
        )

    effective_age = mtime_age_seconds
    conv_ts = _parse_iso_timestamp(last_conv.get("timestamp"))
    if conv_ts is not None:
        conv_age = max(0.0, ((now or datetime.now(UTC)) - conv_ts).total_seconds())
        effective_age = max(mtime_age_seconds, conv_age)

    target_entry = last_conv
    entry_type = str(target_entry.get("type") or "").lower()
    message = target_entry.get("message")
    conv_text = _extract_message_text(message)
    if not conv_text and target_entry.get("summary"):
        conv_text = str(target_entry["summary"])
    if not conv_text and target_entry.get("content"):
        conv_text = _extract_message_text({"content": target_entry["content"]})

    stop_reason = None
    if isinstance(message, dict):
        stop_reason = message.get("stop_reason")

    lower_text = (conv_text or "").lower()

    if entry_type == "assistant":
        if stop_reason == "tool_use":
            state = (
                ClaudeSessionState.RUNNING
                if effective_age < 120
                else ClaudeSessionState.WAITING_INPUT
            )
        elif any(k in lower_text for k in _APPROVAL_KEYWORDS) and "?" in lower_text:
            state = ClaudeSessionState.WAITING_INPUT
        elif lower_text.rstrip().endswith("?"):
            state = ClaudeSessionState.WAITING_INPUT
        else:
            state = ClaudeSessionState.IDLE
    elif entry_type in ("user", "tool_result"):
        state = (
            ClaudeSessionState.RUNNING
            if effective_age < 180
            else ClaudeSessionState.IDLE
        )
    else:
        state = ClaudeSessionState.IDLE

    if state in (ClaudeSessionState.WAITING_APPROVAL, ClaudeSessionState.WAITING_INPUT) and conv_text:
        if custom_title:
            summary = _summarize_text(f"{custom_title} — {conv_text}", max_len=240)
        else:
            summary = _summarize_text(conv_text)
    else:
        summary = _summarize_text(custom_title or explicit_summary or last_prompt or conv_text)

    return state, summary


def scan_claude_projects(
    db: Database,
    projects_dir: Path | None = None,
    *,
    stale_hook_seconds: int = 30,
    active_window_seconds: int = 6 * 3600,
    tail_bytes: int = 65536,
    on_event: Callable[[RawEventRecord], Any] | None = None,
) -> list[ClaudeSessionDTO]:
    """Scan ~/.claude/projects/*/*.jsonl as a fallback when hooks are absent or stale."""
    base_dir = (projects_dir or (Path.home() / ".claude" / "projects")).expanduser()
    if not base_dir.is_dir():
        return []

    now = datetime.now(UTC)
    updated_sessions: list[ClaudeSessionDTO] = []

    try:
        candidates = sorted(base_dir.glob("*/*.jsonl"))
    except OSError:
        return []

    for jsonl_path in candidates:
        try:
            stat = jsonl_path.stat()
        except OSError:
            continue

        mtime_dt = datetime.fromtimestamp(stat.st_mtime, tz=UTC)
        mtime_age = max(0.0, (now - mtime_dt).total_seconds())
        if mtime_age > active_window_seconds:
            continue

        session_id = jsonl_path.stem
        if db.is_claude_session_dismissed(session_id):
            continue
        existing = db.get_claude_session(session_id)
        existing_dt: datetime | None = None
        if existing is not None:
            existing_dt = _parse_iso_timestamp(existing.updated_at)
            if existing_dt is not None:
                hook_age = (now - existing_dt).total_seconds()
                if hook_age < stale_hook_seconds:
                    continue
                if (
                    existing.state != ClaudeSessionState.RUNNING
                    and existing_dt >= mtime_dt - timedelta(seconds=2)
                ):
                    continue

        records = _read_jsonl_tail(jsonl_path, tail_bytes)
        if not records:
            continue

        last_conv_dt = _last_conversation_timestamp(records)
        if (
            existing is not None
            and existing.state == ClaudeSessionState.IDLE
            and existing_dt is not None
            and last_conv_dt is not None
            and last_conv_dt <= existing_dt
        ):
            continue

        cwd: str | None = None
        git_branch: str | None = None
        for rec in reversed(records):
            if cwd is None and rec.get("cwd"):
                cwd = str(rec["cwd"])
            if git_branch is None and rec.get("gitBranch"):
                git_branch = str(rec["gitBranch"])
            elif git_branch is None and rec.get("git_branch"):
                git_branch = str(rec["git_branch"])
            if cwd is not None and git_branch is not None:
                break

        if not cwd:
            cwd = str(jsonl_path.parent)

        state, summary = _infer_state_from_records(records, mtime_age, now=now)
        last_conv_type, last_conv_age = _last_conversation_meta(records, mtime_age, now)
        promoted_to_ready = False
        if existing is not None and state == ClaudeSessionState.IDLE:
            if (
                existing.state == ClaudeSessionState.RUNNING
                and last_conv_type == "assistant"
                and last_conv_age < 600
                and (existing_dt is None or mtime_dt > existing_dt - timedelta(seconds=2))
            ):
                state = ClaudeSessionState.READY
                promoted_to_ready = True
            elif existing.state == ClaudeSessionState.READY:
                state = ClaudeSessionState.READY

        matched_ws_id = match_workstream_for_session(
            db,
            cwd=cwd,
            git_branch=git_branch,
            summary=summary,
            state=state,
        )
        updated_at = mtime_dt.isoformat().replace("+00:00", "Z")
        session = db.upsert_claude_session(
            session_id=session_id,
            workstream_id=matched_ws_id,
            cwd=cwd,
            git_branch=git_branch,
            state=state,
            last_summary=summary,
            updated_at=updated_at,
        )
        if promoted_to_ready:
            _emit_ready_event(
                db,
                session,
                event_name="Stop",
                message_tail=summary,
                updated_at=updated_at,
                on_event=on_event,
            )
        updated_sessions.append(session)

    return updated_sessions
