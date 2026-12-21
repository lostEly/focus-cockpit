"""Thread-safe SQLite (WAL + FTS5) persistence layer for Focus Cockpit."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from focus_cockpit.models import (
    AttentionItemDTO,
    ClaudeSessionDTO,
    ClaudeSessionState,
    EffortBucket,
    EventSource,
    FeedbackRuleDTO,
    ItemCategory,
    ItemStatus,
    PrecheckReference,
    PrecheckResult,
    PrecheckStatus,
    RawEventRecord,
    ScoreBreakdown,
    ShadowLedgerEntryDTO,
    WorkstreamDTO,
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS workstreams (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    jira_key TEXT,
    jira_status TEXT,
    repo_path TEXT,
    git_branch TEXT,
    pr_url TEXT,
    pr_status TEXT,
    breadcrumb TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    is_pinned_focus INTEGER NOT NULL DEFAULT 0,
    uncommitted_diff_stat TEXT,
    priority_override TEXT,
    updated_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS raw_events (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    external_ref TEXT NOT NULL,
    deep_link TEXT,
    content_hash TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    ingested_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_raw_events_source_ref
    ON raw_events(source, external_ref);

CREATE TABLE IF NOT EXISTS attention_items (
    id TEXT PRIMARY KEY,
    raw_event_id TEXT NOT NULL REFERENCES raw_events(id) ON DELETE CASCADE,
    workstream_id TEXT REFERENCES workstreams(id) ON DELETE SET NULL,
    status TEXT NOT NULL,
    category TEXT NOT NULL,
    effort_bucket TEXT NOT NULL,
    urgency INTEGER NOT NULL DEFAULT 0,
    imperative_summary TEXT NOT NULL,
    llm_reason TEXT,
    sender TEXT,
    channel_or_context TEXT,
    is_priority_person INTEGER NOT NULL DEFAULT 0,
    priority_override TEXT,
    priority_score REAL NOT NULL DEFAULT 0,
    score_breakdown_json TEXT NOT NULL DEFAULT '{}',
    snoozed_until TEXT,
    topic_match_hash TEXT,
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_attention_items_raw_event
    ON attention_items(raw_event_id);
CREATE INDEX IF NOT EXISTS idx_attention_items_status_score
    ON attention_items(status, priority_score DESC);
CREATE INDEX IF NOT EXISTS idx_attention_items_workstream
    ON attention_items(workstream_id);

CREATE TABLE IF NOT EXISTS claude_sessions (
    session_id TEXT PRIMARY KEY,
    workstream_id TEXT REFERENCES workstreams(id) ON DELETE SET NULL,
    cwd TEXT NOT NULL,
    git_branch TEXT,
    state TEXT NOT NULL,
    last_summary TEXT,
    diff_stat TEXT,
    terminal_target TEXT,
    topic_match_hash TEXT,
    topic_match_reason TEXT,
    dismissed_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shadow_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id TEXT REFERENCES attention_items(id) ON DELETE SET NULL,
    source TEXT NOT NULL,
    category TEXT NOT NULL,
    summary TEXT NOT NULL,
    deep_link TEXT,
    completed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS feedback_rules (
    id TEXT PRIMARY KEY,
    item_id TEXT REFERENCES attention_items(id) ON DELETE SET NULL,
    source TEXT NOT NULL,
    pattern_summary TEXT NOT NULL,
    original_category TEXT NOT NULL,
    corrected_category TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS precheck_results (
    id TEXT PRIMARY KEY,
    item_id TEXT NOT NULL REFERENCES attention_items(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    repo_path TEXT,
    draft_answer TEXT,
    references_json TEXT NOT NULL DEFAULT '[]',
    error TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_precheck_item_created
    ON precheck_results(item_id, created_at DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS attention_items_fts USING fts5(
    item_id UNINDEXED,
    imperative_summary,
    llm_reason,
    sender,
    channel_or_context
);

CREATE TRIGGER IF NOT EXISTS trg_attention_items_ai
AFTER INSERT ON attention_items BEGIN
    INSERT INTO attention_items_fts(item_id, imperative_summary, llm_reason, sender, channel_or_context)
    VALUES (new.id, new.imperative_summary, COALESCE(new.llm_reason, ''), COALESCE(new.sender, ''), COALESCE(new.channel_or_context, ''));
END;

CREATE TRIGGER IF NOT EXISTS trg_attention_items_ad
AFTER DELETE ON attention_items BEGIN
    DELETE FROM attention_items_fts WHERE item_id = old.id;
END;

CREATE TRIGGER IF NOT EXISTS trg_attention_items_au
AFTER UPDATE OF imperative_summary, llm_reason, sender, channel_or_context ON attention_items BEGIN
    DELETE FROM attention_items_fts WHERE item_id = old.id;
    INSERT INTO attention_items_fts(item_id, imperative_summary, llm_reason, sender, channel_or_context)
    VALUES (new.id, new.imperative_summary, COALESCE(new.llm_reason, ''), COALESCE(new.sender, ''), COALESCE(new.channel_or_context, ''));
END;

CREATE VIRTUAL TABLE IF NOT EXISTS shadow_ledger_fts USING fts5(
    ledger_id UNINDEXED,
    summary,
    category,
    source
);

CREATE TRIGGER IF NOT EXISTS trg_shadow_ledger_ai
AFTER INSERT ON shadow_ledger BEGIN
    INSERT INTO shadow_ledger_fts(ledger_id, summary, category, source)
    VALUES (CAST(new.id AS TEXT), new.summary, new.category, new.source);
END;

CREATE TRIGGER IF NOT EXISTS trg_shadow_ledger_ad
AFTER DELETE ON shadow_ledger BEGIN
    DELETE FROM shadow_ledger_fts WHERE ledger_id = CAST(old.id AS TEXT);
END;

CREATE TRIGGER IF NOT EXISTS trg_shadow_ledger_au
AFTER UPDATE OF summary, category, source ON shadow_ledger BEGIN
    DELETE FROM shadow_ledger_fts WHERE ledger_id = CAST(old.id AS TEXT);
    INSERT INTO shadow_ledger_fts(ledger_id, summary, category, source)
    VALUES (CAST(new.id AS TEXT), new.summary, new.category, new.source);
END;
"""

_UNSET: Any = object()
_FTS_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format with trailing Z."""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def sanitize_fts_query(query: str) -> str:
    """Convert arbitrary user input into a safe FTS5 MATCH expression."""
    tokens = _FTS_TOKEN_RE.findall(query)
    if not tokens:
        return ""
    return " AND ".join(f'"{token}"*' for token in tokens)


def _str_enum_value(val: Any) -> str:
    return val.value if hasattr(val, "value") else str(val)


def _row_to_raw_event(row: sqlite3.Row) -> RawEventRecord:
    return RawEventRecord(
        id=row["id"],
        source=EventSource(row["source"]),
        external_ref=row["external_ref"],
        deep_link=row["deep_link"],
        content_hash=row["content_hash"],
        payload=json.loads(row["payload_json"]),
        ingested_at=row["ingested_at"],
    )


def _row_to_workstream(row: sqlite3.Row) -> WorkstreamDTO:
    keys = row.keys()
    return WorkstreamDTO(
        id=row["id"],
        title=row["title"],
        jira_key=row["jira_key"],
        jira_status=row["jira_status"] if "jira_status" in keys else None,
        repo_path=row["repo_path"],
        git_branch=row["git_branch"],
        pr_url=row["pr_url"],
        pr_status=row["pr_status"],
        breadcrumb=row["breadcrumb"],
        status=(row["status"] if "status" in keys and row["status"] else "active"),
        is_pinned_focus=bool(row["is_pinned_focus"]),
        uncommitted_diff_stat=row["uncommitted_diff_stat"],
        priority_override=(
            row["priority_override"] if "priority_override" in keys else None
        ),
        updated_at=row["updated_at"],
        resolved_at=row["resolved_at"] if "resolved_at" in keys else None,
    )


def _row_to_attention_item(row: sqlite3.Row) -> AttentionItemDTO:
    keys = row.keys()
    raw_breakdown = json.loads(row["score_breakdown_json"] or "{}")
    breakdown = (
        ScoreBreakdown.model_validate(raw_breakdown)
        if isinstance(raw_breakdown, dict)
        else ScoreBreakdown()
    )
    return AttentionItemDTO(
        id=row["id"],
        raw_event_id=row["raw_event_id"],
        source=EventSource(row["source"]),
        deep_link=row["deep_link"],
        workstream_id=row["workstream_id"],
        workstream_title=row["workstream_title"],
        status=ItemStatus(row["status"]),
        category=ItemCategory(row["category"]),
        effort_bucket=EffortBucket(row["effort_bucket"]),
        urgency=int(row["urgency"]),
        imperative_summary=row["imperative_summary"],
        llm_reason=row["llm_reason"],
        sender=row["sender"],
        channel_or_context=row["channel_or_context"],
        is_priority_person=bool(row["is_priority_person"]),
        priority_override=(
            row["priority_override"] if "priority_override" in keys else None
        ),
        priority_score=float(row["priority_score"]),
        score_breakdown=breakdown,
        snoozed_until=row["snoozed_until"],
        created_at=row["created_at"],
        resolved_at=row["resolved_at"],
    )


def _row_to_claude_session(row: sqlite3.Row) -> ClaudeSessionDTO:
    cwd = row["cwd"]
    return ClaudeSessionDTO(
        session_id=row["session_id"],
        workstream_id=row["workstream_id"],
        cwd=cwd,
        repo_name=Path(cwd).name if cwd else None,
        git_branch=row["git_branch"],
        state=ClaudeSessionState(row["state"]),
        last_summary=row["last_summary"],
        diff_stat=row["diff_stat"],
        terminal_target=row["terminal_target"],
        updated_at=row["updated_at"],
    )


def _row_to_shadow_ledger(row: sqlite3.Row) -> ShadowLedgerEntryDTO:
    return ShadowLedgerEntryDTO(
        id=int(row["id"]),
        item_id=row["item_id"],
        source=EventSource(row["source"]),
        category=ItemCategory(row["category"]),
        summary=row["summary"],
        deep_link=row["deep_link"],
        completed_at=row["completed_at"],
    )


def _row_to_feedback_rule(row: sqlite3.Row) -> FeedbackRuleDTO:
    return FeedbackRuleDTO(
        id=row["id"],
        item_id=row["item_id"],
        source=EventSource(row["source"]),
        pattern_summary=row["pattern_summary"],
        original_category=ItemCategory(row["original_category"]),
        corrected_category=ItemCategory(row["corrected_category"]),
        note=row["note"],
        created_at=row["created_at"],
    )


def _row_to_precheck(row: sqlite3.Row) -> PrecheckResult:
    raw_refs = json.loads(row["references_json"] or "[]")
    refs = [PrecheckReference.model_validate(ref) for ref in raw_refs]
    return PrecheckResult(
        id=row["id"],
        item_id=row["item_id"],
        status=PrecheckStatus(row["status"]),
        repo_path=row["repo_path"],
        draft_answer=row["draft_answer"],
        references=refs,
        error=row["error"],
        created_at=row["created_at"],
        completed_at=row["completed_at"],
    )


_ATTENTION_ITEM_SELECT = """
SELECT
    a.id,
    a.raw_event_id,
    r.source AS source,
    r.deep_link AS deep_link,
    a.workstream_id,
    w.title AS workstream_title,
    a.status,
    a.category,
    a.effort_bucket,
    a.urgency,
    a.imperative_summary,
    a.llm_reason,
    a.sender,
    a.channel_or_context,
    a.is_priority_person,
    a.priority_override,
    a.priority_score,
    a.score_breakdown_json,
    a.snoozed_until,
    a.created_at,
    a.resolved_at
FROM attention_items a
JOIN raw_events r ON r.id = a.raw_event_id
LEFT JOIN workstreams w ON w.id = a.workstream_id
"""


class Database:
    """Thread-safe SQLite database wrapper using WAL mode and FTS5 indexes."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.executescript(_SCHEMA_SQL)
            self._migrate_workstreams_table()
            self._migrate_attention_items_table()
            self._migrate_claude_sessions_table()
            self._conn.commit()

    def _migrate_workstreams_table(self) -> None:
        """Idempotently add lifecycle columns to existing workstreams tables and backfill jira_status."""
        existing_cols = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(workstreams)").fetchall()
        }
        migrations = (
            ("status", "TEXT NOT NULL DEFAULT 'active'"),
            ("jira_status", "TEXT"),
            ("priority_override", "TEXT"),
            ("resolved_at", "TEXT"),
        )
        for col_name, col_def in migrations:
            if col_name not in existing_cols:
                self._conn.execute(
                    f"ALTER TABLE workstreams ADD COLUMN {col_name} {col_def}"
                )

        # Backfill jira_status from matching Jira raw_events when still NULL.
        self._conn.execute(
            """
            UPDATE workstreams
            SET jira_status = (
                SELECT json_extract(r.payload_json, '$.status')
                FROM raw_events r
                WHERE r.source = 'jira'
                  AND UPPER(r.external_ref) = UPPER(workstreams.jira_key)
                ORDER BY r.ingested_at DESC
                LIMIT 1
            )
            WHERE jira_status IS NULL
              AND jira_key IS NOT NULL
              AND EXISTS (
                  SELECT 1
                  FROM raw_events r
                  WHERE r.source = 'jira'
                    AND UPPER(r.external_ref) = UPPER(workstreams.jira_key)
                    AND json_extract(r.payload_json, '$.status') IS NOT NULL
              )
            """
        )

    def _migrate_attention_items_table(self) -> None:
        """Idempotently add priority_override and topic_match_hash columns to existing attention_items tables."""
        existing_cols = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(attention_items)").fetchall()
        }
        for col_name, col_def in (
            ("priority_override", "TEXT"),
            ("topic_match_hash", "TEXT"),
        ):
            if col_name not in existing_cols:
                self._conn.execute(
                    f"ALTER TABLE attention_items ADD COLUMN {col_name} {col_def}"
                )

    def _migrate_claude_sessions_table(self) -> None:
        """Idempotently add topic_match_hash and topic_match_reason columns to existing claude_sessions tables."""
        existing_cols = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(claude_sessions)").fetchall()
        }
        for col_name, col_def in (
            ("topic_match_hash", "TEXT"),
            ("topic_match_reason", "TEXT"),
            ("dismissed_at", "TEXT"),
        ):
            if col_name not in existing_cols:
                self._conn.execute(
                    f"ALTER TABLE claude_sessions ADD COLUMN {col_name} {col_def}"
                )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # --- Raw Events ---

    def upsert_raw_event(
        self,
        *,
        source: EventSource | str,
        external_ref: str,
        payload: dict[str, Any],
        content_hash: str,
        deep_link: str | None = None,
        event_id: str | None = None,
        ingested_at: str | None = None,
    ) -> tuple[RawEventRecord, bool]:
        """Insert or update a raw event. Returns (record, changed)."""
        source_str = _str_enum_value(source)
        eid = event_id or f"{source_str}:{external_ref}"
        now = ingested_at or utc_now_iso()
        payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)

        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM raw_events WHERE id = ?",
                (eid,),
            ).fetchone()

            if existing is None:
                self._conn.execute(
                    """
                    INSERT INTO raw_events(id, source, external_ref, deep_link, content_hash, payload_json, ingested_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (eid, source_str, external_ref, deep_link, content_hash, payload_json, now),
                )
                self._conn.commit()
                row = self._conn.execute("SELECT * FROM raw_events WHERE id = ?", (eid,)).fetchone()
                return _row_to_raw_event(row), True

            if existing["content_hash"] == content_hash:
                return _row_to_raw_event(existing), False

            self._conn.execute(
                """
                UPDATE raw_events
                SET source = ?, external_ref = ?, deep_link = ?, content_hash = ?, payload_json = ?, ingested_at = ?
                WHERE id = ?
                """,
                (source_str, external_ref, deep_link, content_hash, payload_json, now, eid),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM raw_events WHERE id = ?", (eid,)).fetchone()
            return _row_to_raw_event(row), True

    def get_raw_event(self, event_id: str) -> RawEventRecord | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM raw_events WHERE id = ?", (event_id,)).fetchone()
            return _row_to_raw_event(row) if row is not None else None

    # --- Workstreams ---

    def upsert_workstream(
        self,
        *,
        workstream_id: str,
        title: str,
        jira_key: str | None = None,
        jira_status: str | None = None,
        repo_path: str | None = None,
        git_branch: str | None = None,
        pr_url: str | None = None,
        pr_status: str | None = None,
        breadcrumb: str | None = None,
        status: str | None = None,
        is_pinned_focus: bool | None = None,
        uncommitted_diff_stat: str | None = None,
        priority_override: str | None = None,
        updated_at: str | None = None,
    ) -> WorkstreamDTO:
        now = updated_at or utc_now_iso()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM workstreams WHERE id = ?",
                (workstream_id,),
            ).fetchone()

            if is_pinned_focus is True:
                self._conn.execute("UPDATE workstreams SET is_pinned_focus = 0")

            if existing is None:
                pinned_int = 1 if is_pinned_focus else 0
                status_val = status or "active"
                self._conn.execute(
                    """
                    INSERT INTO workstreams(
                        id, title, jira_key, jira_status, repo_path, git_branch, pr_url, pr_status,
                        breadcrumb, status, is_pinned_focus, uncommitted_diff_stat, priority_override, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        workstream_id,
                        title,
                        jira_key,
                        jira_status,
                        repo_path,
                        git_branch,
                        pr_url,
                        pr_status,
                        breadcrumb,
                        status_val,
                        pinned_int,
                        uncommitted_diff_stat,
                        priority_override,
                        now,
                    ),
                )
            else:
                pinned_int = (
                    existing["is_pinned_focus"]
                    if is_pinned_focus is None
                    else (1 if is_pinned_focus else 0)
                )
                self._conn.execute(
                    """
                    UPDATE workstreams
                    SET title = ?,
                        jira_key = COALESCE(?, jira_key),
                        jira_status = COALESCE(?, jira_status),
                        repo_path = COALESCE(?, repo_path),
                        git_branch = COALESCE(?, git_branch),
                        pr_url = COALESCE(?, pr_url),
                        pr_status = COALESCE(?, pr_status),
                        breadcrumb = COALESCE(?, breadcrumb),
                        status = COALESCE(?, status),
                        is_pinned_focus = ?,
                        uncommitted_diff_stat = COALESCE(?, uncommitted_diff_stat),
                        priority_override = COALESCE(?, priority_override),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        title,
                        jira_key,
                        jira_status,
                        repo_path,
                        git_branch,
                        pr_url,
                        pr_status,
                        breadcrumb,
                        status,
                        pinned_int,
                        uncommitted_diff_stat,
                        priority_override,
                        now,
                        workstream_id,
                    ),
                )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM workstreams WHERE id = ?",
                (workstream_id,),
            ).fetchone()
            return _row_to_workstream(row)

    def get_workstream(self, workstream_id: str) -> WorkstreamDTO | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM workstreams WHERE id = ?",
                (workstream_id,),
            ).fetchone()
            return _row_to_workstream(row) if row is not None else None

    def list_workstreams(self, *, include_resolved: bool = False) -> list[WorkstreamDTO]:
        with self._lock:
            if include_resolved:
                rows = self._conn.execute(
                    "SELECT * FROM workstreams ORDER BY is_pinned_focus DESC, updated_at DESC"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM workstreams WHERE status != 'resolved' "
                    "ORDER BY is_pinned_focus DESC, updated_at DESC"
                ).fetchall()
            return [_row_to_workstream(row) for row in rows]

    def resolve_workstream(
        self,
        workstream_id: str,
        *,
        resolved_at: str | None = None,
        ledger_summary: str | None = None,
    ) -> WorkstreamDTO | None:
        now = resolved_at or utc_now_iso()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM workstreams WHERE id = ?",
                (workstream_id,),
            ).fetchone()
            if existing is None:
                return None

            ws = _row_to_workstream(existing)
            self._conn.execute(
                """
                UPDATE workstreams
                SET status = 'resolved',
                    is_pinned_focus = 0,
                    resolved_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (now, now, workstream_id),
            )
            self._conn.execute(
                """
                UPDATE attention_items
                SET status = ?, resolved_at = ?, snoozed_until = NULL
                WHERE workstream_id = ?
                  AND status NOT IN (?, ?)
                """,
                (
                    ItemStatus.resolved.value,
                    now,
                    workstream_id,
                    ItemStatus.resolved.value,
                    ItemStatus.muted.value,
                ),
            )

            summary = ledger_summary or f"Completed workstream: {ws.title}"
            summary_prefix = summary.split(":", 1)[0].strip() if ":" in summary else summary
            existing_ledger = self.list_shadow_ledger(limit=200)
            is_auto = summary.startswith("Auto-resolved")
            is_dup = any(
                entry.summary == summary
                or (
                    ws.pr_url
                    and entry.deep_link == ws.pr_url
                    and (
                        entry.summary.startswith(summary_prefix)
                        or (is_auto and entry.summary.startswith("Merged PR"))
                    )
                )
                for entry in existing_ledger
            )
            if not is_dup:
                source = (
                    EventSource.jira
                    if ws.jira_key
                    else (EventSource.github if ws.pr_url else EventSource.manual)
                )
                category = (
                    ItemCategory.PLANNED_TICKET if ws.jira_key else ItemCategory.PR_ACTION
                )
                self._conn.execute(
                    """
                    INSERT INTO shadow_ledger(item_id, source, category, summary, deep_link, completed_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (None, source.value, category.value, summary, ws.pr_url, now),
                )

            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM workstreams WHERE id = ?",
                (workstream_id,),
            ).fetchone()
            return _row_to_workstream(row)

    def archive_workstream(self, workstream_id: str) -> None:
        """Mark a catch-all workstream resolved without creating a Shadow Ledger entry."""
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                UPDATE workstreams
                SET status = 'resolved',
                    is_pinned_focus = 0,
                    resolved_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (now, now, workstream_id),
            )
            self._conn.commit()

    def reopen_workstream(self, workstream_id: str) -> WorkstreamDTO | None:
        now = utc_now_iso()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM workstreams WHERE id = ?",
                (workstream_id,),
            ).fetchone()
            if existing is None:
                return None

            self._conn.execute(
                """
                UPDATE workstreams
                SET status = 'active',
                    resolved_at = NULL,
                    updated_at = ?
                WHERE id = ?
                """,
                (now, workstream_id),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM workstreams WHERE id = ?",
                (workstream_id,),
            ).fetchone()
            return _row_to_workstream(row)

    def pin_workstream(self, workstream_id: str, pinned: bool = True) -> WorkstreamDTO | None:
        now = utc_now_iso()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM workstreams WHERE id = ?",
                (workstream_id,),
            ).fetchone()
            if existing is None:
                return None

            if pinned:
                self._conn.execute("UPDATE workstreams SET is_pinned_focus = 0")
            self._conn.execute(
                "UPDATE workstreams SET is_pinned_focus = ?, updated_at = ? WHERE id = ?",
                (1 if pinned else 0, now, workstream_id),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM workstreams WHERE id = ?",
                (workstream_id,),
            ).fetchone()
            return _row_to_workstream(row)

    def update_workstream(
        self,
        workstream_id: str,
        *,
        title: str | None = _UNSET,
        jira_key: str | None = _UNSET,
        jira_status: str | None = _UNSET,
        repo_path: str | None = _UNSET,
        git_branch: str | None = _UNSET,
        pr_url: str | None = _UNSET,
        pr_status: str | None = _UNSET,
        breadcrumb: str | None = _UNSET,
        uncommitted_diff_stat: str | None = _UNSET,
        priority_override: str | None = _UNSET,
        updated_at: str | None = None,
    ) -> WorkstreamDTO | None:
        fields: dict[str, Any] = {}
        for name, val in (
            ("title", title),
            ("jira_key", jira_key),
            ("jira_status", jira_status),
            ("repo_path", repo_path),
            ("git_branch", git_branch),
            ("pr_url", pr_url),
            ("pr_status", pr_status),
            ("breadcrumb", breadcrumb),
            ("uncommitted_diff_stat", uncommitted_diff_stat),
            ("priority_override", priority_override),
        ):
            if val is not _UNSET:
                fields[name] = val

        now = updated_at or utc_now_iso()
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM workstreams WHERE id = ?",
                (workstream_id,),
            ).fetchone()
            if existing is None:
                return None

            fields["updated_at"] = now
            assignments = ", ".join(f"{col} = ?" for col in fields)
            params = [*fields.values(), workstream_id]
            self._conn.execute(f"UPDATE workstreams SET {assignments} WHERE id = ?", params)
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM workstreams WHERE id = ?",
                (workstream_id,),
            ).fetchone()
            return _row_to_workstream(row)

    # --- Attention Items ---

    def upsert_attention_item(
        self,
        *,
        item_id: str,
        raw_event_id: str,
        status: ItemStatus | str,
        category: ItemCategory | str,
        effort_bucket: EffortBucket | str,
        imperative_summary: str,
        urgency: int = 0,
        workstream_id: str | None = None,
        llm_reason: str | None = None,
        sender: str | None = None,
        channel_or_context: str | None = None,
        is_priority_person: bool = False,
        priority_score: float = 0.0,
        score_breakdown: ScoreBreakdown | dict[str, Any] | None = None,
        snoozed_until: str | None = None,
        created_at: str | None = None,
        resolved_at: str | None = None,
    ) -> AttentionItemDTO:
        now = utc_now_iso()
        created = created_at or now
        status_str = _str_enum_value(status)
        category_str = _str_enum_value(category)
        effort_str = _str_enum_value(effort_bucket)

        if isinstance(score_breakdown, ScoreBreakdown):
            breakdown_json = score_breakdown.model_dump_json()
        elif isinstance(score_breakdown, dict):
            breakdown_json = json.dumps(score_breakdown)
        else:
            breakdown_json = ScoreBreakdown().model_dump_json()

        with self._lock:
            existing = self._conn.execute(
                "SELECT id FROM attention_items WHERE id = ?",
                (item_id,),
            ).fetchone()

            if existing is None:
                self._conn.execute(
                    """
                    INSERT INTO attention_items(
                        id, raw_event_id, workstream_id, status, category, effort_bucket,
                        urgency, imperative_summary, llm_reason, sender, channel_or_context,
                        is_priority_person, priority_score, score_breakdown_json,
                        snoozed_until, created_at, resolved_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item_id,
                        raw_event_id,
                        workstream_id,
                        status_str,
                        category_str,
                        effort_str,
                        int(urgency),
                        imperative_summary,
                        llm_reason,
                        sender,
                        channel_or_context,
                        1 if is_priority_person else 0,
                        float(priority_score),
                        breakdown_json,
                        snoozed_until,
                        created,
                        resolved_at,
                    ),
                )
            else:
                self._conn.execute(
                    """
                    UPDATE attention_items
                    SET raw_event_id = ?,
                        workstream_id = ?,
                        status = ?,
                        category = ?,
                        effort_bucket = ?,
                        urgency = ?,
                        imperative_summary = ?,
                        llm_reason = ?,
                        sender = ?,
                        channel_or_context = ?,
                        is_priority_person = ?,
                        priority_score = ?,
                        score_breakdown_json = ?,
                        snoozed_until = ?,
                        resolved_at = ?
                    WHERE id = ?
                    """,
                    (
                        raw_event_id,
                        workstream_id,
                        status_str,
                        category_str,
                        effort_str,
                        int(urgency),
                        imperative_summary,
                        llm_reason,
                        sender,
                        channel_or_context,
                        1 if is_priority_person else 0,
                        float(priority_score),
                        breakdown_json,
                        snoozed_until,
                        resolved_at,
                        item_id,
                    ),
                )
            self._conn.commit()
            row = self._conn.execute(
                f"{_ATTENTION_ITEM_SELECT} WHERE a.id = ?",
                (item_id,),
            ).fetchone()
            return _row_to_attention_item(row)

    def get_attention_item(self, item_id: str) -> AttentionItemDTO | None:
        with self._lock:
            row = self._conn.execute(
                f"{_ATTENTION_ITEM_SELECT} WHERE a.id = ?",
                (item_id,),
            ).fetchone()
            return _row_to_attention_item(row) if row is not None else None

    def get_attention_item_by_raw_event(self, raw_event_id: str) -> AttentionItemDTO | None:
        with self._lock:
            row = self._conn.execute(
                f"{_ATTENTION_ITEM_SELECT} WHERE a.raw_event_id = ? ORDER BY a.created_at DESC LIMIT 1",
                (raw_event_id,),
            ).fetchone()
            return _row_to_attention_item(row) if row is not None else None

    def list_attention_items(
        self,
        statuses: Sequence[ItemStatus | str] | None = None,
    ) -> list[AttentionItemDTO]:
        with self._lock:
            if statuses:
                status_values = [_str_enum_value(s) for s in statuses]
                placeholders = ", ".join("?" for _ in status_values)
                rows = self._conn.execute(
                    f"{_ATTENTION_ITEM_SELECT} WHERE a.status IN ({placeholders}) "
                    "ORDER BY a.priority_score DESC, a.created_at ASC",
                    status_values,
                ).fetchall()
            else:
                rows = self._conn.execute(
                    f"{_ATTENTION_ITEM_SELECT} ORDER BY a.priority_score DESC, a.created_at ASC"
                ).fetchall()
            return [_row_to_attention_item(row) for row in rows]

    def update_item_score(
        self,
        item_id: str,
        score: float,
        breakdown: ScoreBreakdown | dict[str, Any],
    ) -> None:
        breakdown_json = (
            breakdown.model_dump_json()
            if isinstance(breakdown, ScoreBreakdown)
            else json.dumps(breakdown)
        )
        with self._lock:
            self._conn.execute(
                "UPDATE attention_items SET priority_score = ?, score_breakdown_json = ? WHERE id = ?",
                (float(score), breakdown_json, item_id),
            )
            self._conn.commit()

    def update_item_status(
        self,
        item_id: str,
        status: ItemStatus | str,
        *,
        snoozed_until: str | None = _UNSET,
        resolved_at: str | None = _UNSET,
        category: ItemCategory | str | None = None,
        llm_reason: str | None = _UNSET,
    ) -> AttentionItemDTO | None:
        status_str = _str_enum_value(status)
        fields: dict[str, Any] = {"status": status_str}

        if snoozed_until is _UNSET:
            if status_str != ItemStatus.snoozed.value:
                fields["snoozed_until"] = None
        else:
            fields["snoozed_until"] = snoozed_until

        if resolved_at is _UNSET:
            if status_str == ItemStatus.resolved.value:
                fields["resolved_at"] = utc_now_iso()
            else:
                fields["resolved_at"] = None
        else:
            fields["resolved_at"] = resolved_at

        if category is not None:
            fields["category"] = _str_enum_value(category)

        if llm_reason is not _UNSET:
            fields["llm_reason"] = llm_reason

        with self._lock:
            assignments = ", ".join(f"{col} = ?" for col in fields)
            params = [*fields.values(), item_id]
            cur = self._conn.execute(
                f"UPDATE attention_items SET {assignments} WHERE id = ?",
                params,
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute(
                f"{_ATTENTION_ITEM_SELECT} WHERE a.id = ?",
                (item_id,),
            ).fetchone()
            return _row_to_attention_item(row) if row is not None else None

    def link_item_workstream(
        self,
        item_id: str,
        workstream_id: str | None,
    ) -> AttentionItemDTO | None:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE attention_items SET workstream_id = ? WHERE id = ?",
                (workstream_id, item_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute(
                f"{_ATTENTION_ITEM_SELECT} WHERE a.id = ?",
                (item_id,),
            ).fetchone()
            return _row_to_attention_item(row) if row is not None else None

    def update_item_priority_override(
        self,
        item_id: str,
        priority_override: str | None,
    ) -> AttentionItemDTO | None:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE attention_items SET priority_override = ? WHERE id = ?",
                (priority_override, item_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute(
                f"{_ATTENTION_ITEM_SELECT} WHERE a.id = ?",
                (item_id,),
            ).fetchone()
            return _row_to_attention_item(row) if row is not None else None

    def get_item_topic_match_hash(self, item_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT topic_match_hash FROM attention_items WHERE id = ?",
                (item_id,),
            ).fetchone()
            return row["topic_match_hash"] if row is not None else None

    def update_item_topic_match(
        self,
        item_id: str,
        *,
        workstream_id: str | None,
        topic_match_hash: str,
        update_workstream: bool = False,
    ) -> AttentionItemDTO | None:
        with self._lock:
            if update_workstream:
                cur = self._conn.execute(
                    "UPDATE attention_items SET workstream_id = ?, topic_match_hash = ? WHERE id = ?",
                    (workstream_id, topic_match_hash, item_id),
                )
            else:
                cur = self._conn.execute(
                    "UPDATE attention_items SET topic_match_hash = ? WHERE id = ?",
                    (topic_match_hash, item_id),
                )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute(
                f"{_ATTENTION_ITEM_SELECT} WHERE a.id = ?",
                (item_id,),
            ).fetchone()
            return _row_to_attention_item(row) if row is not None else None

    # --- Claude Sessions ---

    def upsert_claude_session(
        self,
        *,
        session_id: str,
        cwd: str,
        state: ClaudeSessionState | str,
        workstream_id: str | None = None,
        git_branch: str | None = None,
        last_summary: str | None = None,
        diff_stat: str | None = None,
        terminal_target: str | None = None,
        updated_at: str | None = None,
    ) -> ClaudeSessionDTO:
        state_str = _str_enum_value(state)
        now = updated_at or utc_now_iso()
        with self._lock:
            existing = self._conn.execute(
                "SELECT session_id FROM claude_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()

            if existing is None:
                self._conn.execute(
                    """
                    INSERT INTO claude_sessions(
                        session_id, workstream_id, cwd, git_branch, state,
                        last_summary, diff_stat, terminal_target, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        workstream_id,
                        cwd,
                        git_branch,
                        state_str,
                        last_summary,
                        diff_stat,
                        terminal_target,
                        now,
                    ),
                )
            else:
                self._conn.execute(
                    """
                    UPDATE claude_sessions
                    SET workstream_id = COALESCE(?, workstream_id),
                        cwd = ?,
                        git_branch = COALESCE(?, git_branch),
                        state = ?,
                        last_summary = COALESCE(?, last_summary),
                        diff_stat = COALESCE(?, diff_stat),
                        terminal_target = COALESCE(?, terminal_target),
                        updated_at = ?
                    WHERE session_id = ?
                    """,
                    (
                        workstream_id,
                        cwd,
                        git_branch,
                        state_str,
                        last_summary,
                        diff_stat,
                        terminal_target,
                        now,
                        session_id,
                    ),
                )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM claude_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            return _row_to_claude_session(row)

    def get_claude_session(
        self,
        session_id: str,
        *,
        include_dismissed: bool = False,
    ) -> ClaudeSessionDTO | None:
        with self._lock:
            if include_dismissed:
                row = self._conn.execute(
                    "SELECT * FROM claude_sessions WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT * FROM claude_sessions WHERE session_id = ? AND dismissed_at IS NULL",
                    (session_id,),
                ).fetchone()
            return _row_to_claude_session(row) if row is not None else None

    def is_claude_session_dismissed(self, session_id: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM claude_sessions WHERE session_id = ? AND dismissed_at IS NOT NULL",
                (session_id,),
            ).fetchone()
            return row is not None

    def get_claude_session_topic_match_hash(self, session_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT topic_match_hash FROM claude_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            return row["topic_match_hash"] if row is not None else None

    def update_claude_session_topic_match(
        self,
        session_id: str,
        *,
        workstream_id: str | None,
        topic_match_hash: str,
        topic_match_reason: str | None = None,
        update_workstream: bool = False,
    ) -> ClaudeSessionDTO | None:
        with self._lock:
            if update_workstream:
                cur = self._conn.execute(
                    """
                    UPDATE claude_sessions
                    SET workstream_id = ?, topic_match_hash = ?, topic_match_reason = ?
                    WHERE session_id = ?
                    """,
                    (workstream_id, topic_match_hash, topic_match_reason, session_id),
                )
            else:
                cur = self._conn.execute(
                    """
                    UPDATE claude_sessions
                    SET topic_match_hash = ?, topic_match_reason = ?
                    WHERE session_id = ?
                    """,
                    (topic_match_hash, topic_match_reason, session_id),
                )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute(
                "SELECT * FROM claude_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            return _row_to_claude_session(row) if row is not None else None

    def list_claude_sessions(self, *, include_dismissed: bool = False) -> list[ClaudeSessionDTO]:
        with self._lock:
            if include_dismissed:
                rows = self._conn.execute(
                    "SELECT * FROM claude_sessions ORDER BY updated_at DESC"
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM claude_sessions WHERE dismissed_at IS NULL ORDER BY updated_at DESC"
                ).fetchall()
            return [_row_to_claude_session(row) for row in rows]

    def list_claude_sessions_with_match_info(self) -> list[dict[str, Any]]:
        """Return Claude session rows including cached topic_match_hash and topic_match_reason."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM claude_sessions WHERE dismissed_at IS NULL ORDER BY updated_at DESC"
            ).fetchall()
            result: list[dict[str, Any]] = []
            for row in rows:
                dto = _row_to_claude_session(row)
                keys = row.keys()
                result.append(
                    {
                        "session": dto,
                        "topic_match_hash": (
                            row["topic_match_hash"] if "topic_match_hash" in keys else None
                        ),
                        "topic_match_reason": (
                            row["topic_match_reason"] if "topic_match_reason" in keys else None
                        ),
                    }
                )
            return result

    def unlink_sessions_from_workstream(self, workstream_id: str) -> int:
        """Clear workstream_id on Claude sessions pointing to a workstream being archived."""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE claude_sessions SET workstream_id = NULL WHERE workstream_id = ?",
                (workstream_id,),
            )
            self._conn.commit()
            return cur.rowcount

    def clear_claude_session_topic_match(self, session_id: str) -> None:
        """Unlink a Claude session and clear its cached topic match metadata."""
        with self._lock:
            self._conn.execute(
                """
                UPDATE claude_sessions
                SET workstream_id = NULL, topic_match_hash = NULL, topic_match_reason = NULL
                WHERE session_id = ?
                """,
                (session_id,),
            )
            self._conn.commit()

    def complete_claude_session(
        self,
        session_id: str,
        *,
        completed_at: str | None = None,
    ) -> ClaudeSessionDTO | None:
        """Mark a Claude session IDLE and resolve any linked open AGENT_BLOCKED items."""
        now = completed_at or utc_now_iso()
        with self._lock:
            existing = self._conn.execute(
                "SELECT session_id FROM claude_sessions WHERE session_id = ? AND dismissed_at IS NULL",
                (session_id,),
            ).fetchone()
            if existing is None:
                return None
            self._conn.execute(
                "UPDATE claude_sessions SET state = ?, updated_at = ? WHERE session_id = ?",
                (ClaudeSessionState.IDLE.value, now, session_id),
            )
            self.resolve_agent_blocked_for_session(session_id)
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM claude_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            return _row_to_claude_session(row) if row is not None else None

    def dismiss_claude_session(
        self,
        session_id: str,
        *,
        dismissed_at: str | None = None,
    ) -> bool:
        """Soft-dismiss a Claude session so scanners and hooks do not resurrect it."""
        now = dismissed_at or utc_now_iso()
        with self._lock:
            existing = self._conn.execute(
                "SELECT session_id FROM claude_sessions WHERE session_id = ? AND dismissed_at IS NULL",
                (session_id,),
            ).fetchone()
            if existing is None:
                return False
            self._conn.execute(
                """
                UPDATE claude_sessions
                SET state = ?, workstream_id = NULL, dismissed_at = ?, updated_at = ?
                WHERE session_id = ?
                """,
                (ClaudeSessionState.IDLE.value, now, now, session_id),
            )
            self.resolve_agent_blocked_for_session(session_id)
            self._conn.commit()
            return True

    def resolve_agent_blocked_for_session(self, session_id: str) -> int:
        """Resolve open AGENT_BLOCKED attention items tied to a Claude session."""
        now = utc_now_iso()
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE attention_items
                SET status = ?, resolved_at = ?, snoozed_until = NULL
                WHERE category = ?
                  AND status NOT IN (?, ?)
                  AND raw_event_id IN (
                      SELECT id FROM raw_events
                      WHERE source = ?
                        AND (external_ref = ? OR external_ref LIKE ?)
                  )
                """,
                (
                    ItemStatus.resolved.value,
                    now,
                    ItemCategory.AGENT_BLOCKED.value,
                    ItemStatus.resolved.value,
                    ItemStatus.muted.value,
                    EventSource.claude.value,
                    session_id,
                    f"{session_id}:%",
                ),
            )
            self._conn.commit()
            return cur.rowcount

    # --- Shadow Ledger ---

    def add_shadow_ledger_entry(
        self,
        *,
        source: EventSource | str,
        category: ItemCategory | str,
        summary: str,
        item_id: str | None = None,
        deep_link: str | None = None,
        completed_at: str | None = None,
    ) -> ShadowLedgerEntryDTO:
        source_str = _str_enum_value(source)
        category_str = _str_enum_value(category)
        now = completed_at or utc_now_iso()
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO shadow_ledger(item_id, source, category, summary, deep_link, completed_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (item_id, source_str, category_str, summary, deep_link, now),
            )
            entry_id = cur.lastrowid
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM shadow_ledger WHERE id = ?",
                (entry_id,),
            ).fetchone()
            return _row_to_shadow_ledger(row)

    def list_shadow_ledger(self, limit: int = 200) -> list[ShadowLedgerEntryDTO]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM shadow_ledger ORDER BY completed_at DESC, id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [_row_to_shadow_ledger(row) for row in rows]

    # --- Feedback Rules ---

    def add_feedback_rule(
        self,
        *,
        source: EventSource | str,
        pattern_summary: str,
        original_category: ItemCategory | str,
        corrected_category: ItemCategory | str,
        item_id: str | None = None,
        note: str | None = None,
        rule_id: str | None = None,
        created_at: str | None = None,
    ) -> FeedbackRuleDTO:
        rid = rule_id or f"rule-{uuid.uuid4().hex[:12]}"
        source_str = _str_enum_value(source)
        orig_str = _str_enum_value(original_category)
        corr_str = _str_enum_value(corrected_category)
        now = created_at or utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO feedback_rules(
                    id, item_id, source, pattern_summary, original_category,
                    corrected_category, note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (rid, item_id, source_str, pattern_summary, orig_str, corr_str, note, now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM feedback_rules WHERE id = ?",
                (rid,),
            ).fetchone()
            return _row_to_feedback_rule(row)

    def list_feedback_rules(self) -> list[FeedbackRuleDTO]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM feedback_rules ORDER BY created_at DESC"
            ).fetchall()
            return [_row_to_feedback_rule(row) for row in rows]

    def delete_feedback_rule(self, rule_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM feedback_rules WHERE id = ?", (rule_id,))
            self._conn.commit()
            return cur.rowcount > 0

    # --- Precheck Results ---

    def create_precheck_result(
        self,
        *,
        item_id: str,
        status: PrecheckStatus | str = PrecheckStatus.pending,
        repo_path: str | None = None,
        draft_answer: str | None = None,
        references: Sequence[PrecheckReference | dict[str, Any]] | None = None,
        error: str | None = None,
        precheck_id: str | None = None,
        created_at: str | None = None,
        completed_at: str | None = None,
    ) -> PrecheckResult:
        pid = precheck_id or f"precheck-{uuid.uuid4().hex[:12]}"
        status_str = _str_enum_value(status)
        now = created_at or utc_now_iso()
        refs_serialized = [
            ref.model_dump() if isinstance(ref, PrecheckReference) else dict(ref)
            for ref in (references or [])
        ]
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO precheck_results(
                    id, item_id, status, repo_path, draft_answer,
                    references_json, error, created_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    item_id,
                    status_str,
                    repo_path,
                    draft_answer,
                    json.dumps(refs_serialized, ensure_ascii=False),
                    error,
                    now,
                    completed_at,
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM precheck_results WHERE id = ?",
                (pid,),
            ).fetchone()
            return _row_to_precheck(row)

    def update_precheck_result(
        self,
        precheck_id: str,
        *,
        status: PrecheckStatus | str | None = None,
        repo_path: str | None = _UNSET,
        draft_answer: str | None = _UNSET,
        references: Sequence[PrecheckReference | dict[str, Any]] | None = _UNSET,
        error: str | None = _UNSET,
        completed_at: str | None = _UNSET,
    ) -> PrecheckResult | None:
        fields: dict[str, Any] = {}
        if status is not None:
            fields["status"] = _str_enum_value(status)
        if repo_path is not _UNSET:
            fields["repo_path"] = repo_path
        if draft_answer is not _UNSET:
            fields["draft_answer"] = draft_answer
        if references is not _UNSET:
            refs_serialized = [
                ref.model_dump() if isinstance(ref, PrecheckReference) else dict(ref)
                for ref in (references or [])
            ]
            fields["references_json"] = json.dumps(refs_serialized, ensure_ascii=False)
        if error is not _UNSET:
            fields["error"] = error
        if completed_at is not _UNSET:
            fields["completed_at"] = completed_at

        if not fields:
            with self._lock:
                row = self._conn.execute(
                    "SELECT * FROM precheck_results WHERE id = ?",
                    (precheck_id,),
                ).fetchone()
                return _row_to_precheck(row) if row is not None else None

        with self._lock:
            assignments = ", ".join(f"{col} = ?" for col in fields)
            params = [*fields.values(), precheck_id]
            cur = self._conn.execute(
                f"UPDATE precheck_results SET {assignments} WHERE id = ?",
                params,
            )
            self._conn.commit()
            if cur.rowcount == 0:
                return None
            row = self._conn.execute(
                "SELECT * FROM precheck_results WHERE id = ?",
                (precheck_id,),
            ).fetchone()
            return _row_to_precheck(row) if row is not None else None

    def get_latest_precheck_for_item(self, item_id: str) -> PrecheckResult | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM precheck_results WHERE item_id = ? "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (item_id,),
            ).fetchone()
            return _row_to_precheck(row) if row is not None else None

    def list_latest_prechecks(self) -> dict[str, PrecheckResult]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT p.*
                FROM precheck_results p
                INNER JOIN (
                    SELECT item_id, MAX(rowid) AS max_rowid
                    FROM precheck_results
                    GROUP BY item_id
                ) latest ON latest.max_rowid = p.rowid
                """
            ).fetchall()
            return {row["item_id"]: _row_to_precheck(row) for row in rows}

    # --- App State ---

    def get_app_state(self, key: str, default: str | None = None) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM app_state WHERE key = ?",
                (key,),
            ).fetchone()
            return row["value"] if row is not None else default

    def set_app_state(self, key: str, value: str) -> None:
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO app_state(key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, now),
            )
            self._conn.commit()

    # --- Full-Text Search ---

    def search_fts(self, query: str, limit: int = 30) -> dict[str, list[dict[str, Any]]]:
        """Search attention items and shadow ledger entries via FTS5."""
        fts_query = sanitize_fts_query(query)
        if not fts_query:
            return {"items": [], "ledger": []}

        with self._lock:
            try:
                item_rows = self._conn.execute(
                    f"""
                    {_ATTENTION_ITEM_SELECT}
                    INNER JOIN attention_items_fts fts ON fts.item_id = a.id
                    WHERE attention_items_fts MATCH ?
                    ORDER BY bm25(attention_items_fts), a.priority_score DESC
                    LIMIT ?
                    """,
                    (fts_query, int(limit)),
                ).fetchall()
                ledger_rows = self._conn.execute(
                    """
                    SELECT s.*
                    FROM shadow_ledger s
                    INNER JOIN shadow_ledger_fts fts ON fts.ledger_id = CAST(s.id AS TEXT)
                    WHERE shadow_ledger_fts MATCH ?
                    ORDER BY bm25(shadow_ledger_fts), s.completed_at DESC
                    LIMIT ?
                    """,
                    (fts_query, int(limit)),
                ).fetchall()
            except sqlite3.OperationalError:
                return {"items": [], "ledger": []}

        return {
            "items": [_row_to_attention_item(row).model_dump() for row in item_rows],
            "ledger": [_row_to_shadow_ledger(row).model_dump() for row in ledger_rows],
        }

    def recompute_priority_people(self, matcher: Callable[[str | None], bool]) -> int:
        """Recompute is_priority_person for all stored attention items."""
        updated = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, sender, is_priority_person FROM attention_items"
            ).fetchall()
            for row in rows:
                should_be_priority = 1 if matcher(row["sender"]) else 0
                if int(row["is_priority_person"] or 0) != should_be_priority:
                    self._conn.execute(
                        "UPDATE attention_items SET is_priority_person = ? WHERE id = ?",
                        (should_be_priority, row["id"]),
                    )
                    updated += 1
            if updated:
                self._conn.commit()
        return updated

    # --- Maintenance ---

    def clear_all_data(self) -> None:
        """Delete all rows from application and FTS5 tables."""
        with self._lock:
            self._conn.execute("DELETE FROM precheck_results")
            self._conn.execute("DELETE FROM feedback_rules")
            self._conn.execute("DELETE FROM shadow_ledger")
            self._conn.execute("DELETE FROM attention_items")
            self._conn.execute("DELETE FROM claude_sessions")
            self._conn.execute("DELETE FROM raw_events")
            self._conn.execute("DELETE FROM workstreams")
            self._conn.execute("DELETE FROM app_state")
            seq_exists = self._conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_sequence'"
            ).fetchone()
            if seq_exists is not None:
                self._conn.execute("DELETE FROM sqlite_sequence WHERE name = 'shadow_ledger'")
            self._conn.commit()
