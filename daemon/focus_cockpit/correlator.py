"""Deterministic-first Workstream correlator and staleness detector."""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from focus_cockpit.config import LocalRepo, ProfileConfig
from focus_cockpit.db import Database
from focus_cockpit.models import (
    AttentionItemDTO,
    ClaudeSessionDTO,
    ClaudeSessionState,
    EventSource,
    ItemCategory,
    ItemStatus,
    WorkstreamDTO,
)

_JIRA_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9]+-\d+)\b")

_IGNORED_JIRA_PREFIXES = frozenset(
    {
        "UTF",
        "SHA",
        "HTTP",
        "HTTPS",
        "TLS",
        "SSL",
        "JDK",
        "JRE",
        "ISO",
        "AES",
        "RSA",
        "MD",
        "HTML",
        "CSS",
        "BASE",
        "ECMA",
        "IPV",
        "RFC",
        "MIME",
        "UNICODE",
        "ASCII",
        "ARM",
        "AMD",
        "X86",
        "WIN",
        "MPEG",
    }
)


def parse_iso_utc(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a timezone-aware UTC datetime."""
    if not value:
        return None
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _normalize_path(path: str | None) -> str | None:
    if not path:
        return None
    return os.path.normpath(os.path.expanduser(path.strip()))


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "default"


def _extract_all_jira_keys(text: str | None) -> list[str]:
    if not text:
        return []
    keys: list[str] = []
    seen: set[str] = set()
    for match in _JIRA_KEY_RE.finditer(text):
        key = match.group(1).upper()
        prefix = key.split("-", 1)[0]
        if prefix in _IGNORED_JIRA_PREFIXES or key in seen:
            continue
        seen.add(key)
        keys.append(key)
    return keys


def _extract_jira_key(text: str | None) -> str | None:
    keys = _extract_all_jira_keys(text)
    return keys[0] if keys else None


def _contains_token(haystack_lower: str, term: str) -> bool:
    cleaned = term.strip().lower()
    if not cleaned:
        return False
    pattern = re.compile(rf"(?<![a-z0-9]){re.escape(cleaned)}(?![a-z0-9])")
    return bool(pattern.search(haystack_lower))


_PR_URL_ID_RE = re.compile(
    r"https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/(\d+)"
)


def _find_workstream_by_pr_url(
    workstreams: list[WorkstreamDTO],
    pr_url: str,
) -> WorkstreamDTO | None:
    target = pr_url.strip().rstrip("/").lower()
    if not target:
        return None
    for ws in workstreams:
        if ws.pr_url and ws.pr_url.strip().rstrip("/").lower() == target:
            return ws
    return None


def _pr_workstream_id(pr_url: str) -> str | None:
    match = _PR_URL_ID_RE.search(pr_url)
    if not match:
        return None
    repo = match.group(2).lower()
    number = match.group(3)
    return f"ws:pr:{repo}-{number}"


def _find_workstream_by_jira(workstreams: list[WorkstreamDTO], jira_key: str) -> WorkstreamDTO | None:
    target = jira_key.upper()
    for ws in workstreams:
        if ws.jira_key and ws.jira_key.upper() == target:
            return ws
    return None


def _find_workstream_by_repo_path(
    workstreams: list[WorkstreamDTO],
    norm_repo_path: str,
) -> WorkstreamDTO | None:
    for ws in workstreams:
        ws_norm = _normalize_path(ws.repo_path)
        if not ws_norm:
            continue
        if ws_norm == norm_repo_path or norm_repo_path.startswith(ws_norm + os.sep):
            return ws
    return None


def _find_workstream_by_term(
    workstreams: list[WorkstreamDTO],
    term: str,
) -> WorkstreamDTO | None:
    for ws in workstreams:
        ws_repo_name = Path(ws.repo_path).name if ws.repo_path else ""
        if ws_repo_name and _contains_token(ws_repo_name.lower(), term):
            return ws
        if _contains_token(ws.title.lower(), term):
            return ws
        if _contains_token(ws.id.lower(), term):
            return ws
    return None


def _match_local_repo(
    profile: ProfileConfig,
    norm_repo_path: str | None,
    haystack_lower: str,
) -> LocalRepo | None:
    if norm_repo_path:
        for repo in profile.local_repos:
            repo_norm = _normalize_path(repo.path)
            if repo_norm and (
                repo_norm == norm_repo_path or norm_repo_path.startswith(repo_norm + os.sep)
            ):
                return repo

    for repo in profile.local_repos:
        if _contains_token(haystack_lower, repo.name):
            return repo
        if repo.service and _contains_token(haystack_lower, repo.service):
            return repo
    return None


def _match_owned_service(profile: ProfileConfig, haystack_lower: str) -> str | None:
    for service in profile.owned_services:
        if _contains_token(haystack_lower, service):
            return service
    return None


def _upsert_jira_workstream(
    db: Database,
    workstreams: list[WorkstreamDTO],
    jira_key: str,
    *,
    jira_status: str | None = None,
    repo_path: str | None,
    git_branch: str | None,
    pr_url: str | None,
    title_hint: str | None,
    pr_status: str | None,
    uncommitted_diff_stat: str | None,
) -> str:
    existing = _find_workstream_by_jira(workstreams, jira_key)
    ws_id = existing.id if existing is not None else f"ws:jira:{jira_key.upper()}"
    if existing is not None:
        title = existing.title
        if (
            existing.title.strip().upper() == jira_key.upper()
            and title_hint
            and title_hint.strip()
        ):
            clean_hint = title_hint.strip()
            title = clean_hint if jira_key in clean_hint else f"{jira_key}: {clean_hint}"
    elif title_hint and title_hint.strip():
        clean_hint = title_hint.strip()
        title = clean_hint if jira_key in clean_hint else f"{jira_key}: {clean_hint}"
    else:
        title = jira_key

    saved = db.upsert_workstream(
        workstream_id=ws_id,
        title=title[:120],
        jira_key=jira_key.upper(),
        jira_status=jira_status,
        repo_path=repo_path,
        git_branch=git_branch,
        pr_url=pr_url,
        pr_status=pr_status,
        uncommitted_diff_stat=uncommitted_diff_stat,
    )
    return saved.id


def correlate_workstream(
    db: Database,
    profile: ProfileConfig,
    *,
    text: str,
    extra_text: str | None = None,
    repo_path: str | None = None,
    git_branch: str | None = None,
    pr_url: str | None = None,
    jira_key_hint: str | None = None,
    jira_status: str | None = None,
    title_hint: str | None = None,
    pr_status: str | None = None,
    uncommitted_diff_stat: str | None = None,
    allow_fuzzy_service_match: bool = True,
    prefer_active_hint: bool = False,
) -> str | None:
    """Link an event or session to a Workstream using deterministic-first matching."""
    workstreams = db.list_workstreams(include_resolved=True)
    active_by_jira = {
        ws.jira_key.upper(): ws
        for ws in workstreams
        if ws.jira_key and ws.status != "resolved"
    }
    active_by_id = {
        ws.id: ws
        for ws in workstreams
        if ws.status != "resolved"
    }
    norm_repo_path = _normalize_path(repo_path)

    # Step 1: Exact Jira key regex in branch, PR URL, repo path, text, and optional replies (extra_text).
    branch_pr_keys: list[str] = []
    for candidate in (git_branch, pr_url, repo_path):
        for key in _extract_all_jira_keys(candidate):
            if key not in branch_pr_keys:
                branch_pr_keys.append(key)
    text_keys = _extract_all_jira_keys(text)
    reply_keys = _extract_all_jira_keys(extra_text)

    jira_key: str | None = None
    # Prefer branch/PR/repo keys matching an existing active workstream first.
    for key in branch_pr_keys:
        if key in active_by_jira:
            jira_key = key
            break

    # Otherwise prefer the last (most recent) key in text/replies matching an active workstream.
    if jira_key is None:
        ordered_msg_keys: list[str] = []
        for key in (*text_keys, *reply_keys):
            if key in ordered_msg_keys:
                ordered_msg_keys.remove(key)
            ordered_msg_keys.append(key)
        for key in reversed(ordered_msg_keys):
            if key in active_by_jira:
                jira_key = key
                break

    # If caller prefers an LLM-provided active workstream hint over spawning a new
    # phantom workstream from a historical ticket key (e.g. PROJ-101 -> PROJ-204).
    if jira_key is None and prefer_active_hint and jira_key_hint:
        hint_raw = jira_key_hint.strip()
        if hint_raw in active_by_id:
            return active_by_id[hint_raw].id
        hint_key = _extract_jira_key(hint_raw.upper())
        if hint_key and hint_key in active_by_jira:
            return active_by_jira[hint_key].id

    # Fall back to first key from primary sources (branch/PR/repo/text).
    if jira_key is None:
        if branch_pr_keys:
            jira_key = branch_pr_keys[0]
        elif text_keys:
            jira_key = text_keys[0]
        elif reply_keys:
            for key in reversed(reply_keys):
                existing = _find_workstream_by_jira(workstreams, key)
                if existing is not None:
                    return existing.id

    if jira_key:
        return _upsert_jira_workstream(
            db,
            workstreams,
            jira_key,
            jira_status=jira_status,
            repo_path=norm_repo_path,
            git_branch=git_branch,
            pr_url=pr_url,
            title_hint=title_hint,
            pr_status=pr_status,
            uncommitted_diff_stat=uncommitted_diff_stat,
        )

    # Step 1.5: PR-scoped workstream when a PR URL is present without a Jira key.
    if pr_url:
        existing_by_pr = _find_workstream_by_pr_url(workstreams, pr_url)
        if existing_by_pr is not None:
            saved = db.upsert_workstream(
                workstream_id=existing_by_pr.id,
                title=existing_by_pr.title,
                jira_status=jira_status,
                repo_path=norm_repo_path,
                git_branch=git_branch,
                pr_url=pr_url,
                pr_status=pr_status,
                uncommitted_diff_stat=uncommitted_diff_stat,
            )
            return saved.id

        pr_ws_id = _pr_workstream_id(pr_url)
        if pr_ws_id is not None:
            title = (title_hint or f"PR {pr_url}").strip()
            saved = db.upsert_workstream(
                workstream_id=pr_ws_id,
                title=title[:120],
                jira_status=jira_status,
                repo_path=norm_repo_path,
                git_branch=git_branch,
                pr_url=pr_url,
                pr_status=pr_status,
                uncommitted_diff_stat=uncommitted_diff_stat,
            )
            return saved.id

    # Step 1.6: Transitive Slack archive URL correlation.
    from focus_cockpit.ingest.slack import extract_slack_archive_refs

    combined_for_refs = f"{text or ''}\n{extra_text or ''}"
    for ref in extract_slack_archive_refs(combined_for_refs):
        ref_event_id = f"slack:{ref['channel_id']}:{ref['thread_ts']}"
        ref_item = db.get_attention_item_by_raw_event(ref_event_id)
        if ref_item is not None and ref_item.workstream_id:
            return ref_item.workstream_id
        ref_raw = db.get_raw_event(ref_event_id)
        if ref_raw is not None:
            ref_texts: list[str] = [str(ref_raw.payload.get("text") or "")]
            for rep in ref_raw.payload.get("replies") or ref_raw.payload.get("thread_replies") or []:
                if isinstance(rep, dict):
                    ref_texts.append(str(rep.get("text") or ""))
            ref_keys: list[str] = []
            for key in _extract_all_jira_keys("\n".join(ref_texts)):
                if key in ref_keys:
                    ref_keys.remove(key)
                ref_keys.append(key)
            for key in reversed(ref_keys):
                ws_match = active_by_jira.get(key)
                if ws_match is not None:
                    return ws_match.id

    if not allow_fuzzy_service_match:
        return None

    # Step 2: Repo path / owned service match against existing workstreams & profile.
    haystack_lower = " ".join(filter(None, [repo_path, git_branch, pr_url, text])).lower()

    if norm_repo_path:
        existing_by_path = _find_workstream_by_repo_path(workstreams, norm_repo_path)
        if existing_by_path is not None:
            saved = db.upsert_workstream(
                workstream_id=existing_by_path.id,
                title=existing_by_path.title,
                jira_status=jira_status,
                repo_path=norm_repo_path,
                git_branch=git_branch,
                pr_url=pr_url,
                pr_status=pr_status,
                uncommitted_diff_stat=uncommitted_diff_stat,
            )
            return saved.id

    matched_repo = _match_local_repo(profile, norm_repo_path, haystack_lower)
    if matched_repo is not None:
        matched_repo_norm = _normalize_path(matched_repo.path)
        existing = (
            _find_workstream_by_repo_path(workstreams, matched_repo_norm)
            if matched_repo_norm
            else None
        )
        if existing is None:
            existing = _find_workstream_by_term(workstreams, matched_repo.name)
        if existing is None and matched_repo.service:
            existing = _find_workstream_by_term(workstreams, matched_repo.service)

        ws_id = existing.id if existing is not None else f"ws:repo:{_slugify(matched_repo.name)}"
        title = existing.title if existing is not None else (title_hint or matched_repo.service or matched_repo.name)
        saved = db.upsert_workstream(
            workstream_id=ws_id,
            title=title[:120],
            jira_status=jira_status,
            repo_path=norm_repo_path or matched_repo_norm,
            git_branch=git_branch,
            pr_url=pr_url,
            pr_status=pr_status,
            uncommitted_diff_stat=uncommitted_diff_stat,
        )
        return saved.id

    matched_service = _match_owned_service(profile, haystack_lower)
    if matched_service is not None:
        existing = _find_workstream_by_term(workstreams, matched_service)
        ws_id = existing.id if existing is not None else f"ws:service:{_slugify(matched_service)}"
        title = existing.title if existing is not None else (title_hint or matched_service)
        saved = db.upsert_workstream(
            workstream_id=ws_id,
            title=title[:120],
            jira_status=jira_status,
            repo_path=norm_repo_path,
            git_branch=git_branch,
            pr_url=pr_url,
            pr_status=pr_status,
            uncommitted_diff_stat=uncommitted_diff_stat,
        )
        return saved.id

    # Step 3: Fallback to LLM-provided Jira key hint.
    if jira_key_hint:
        hint_key = _extract_jira_key(jira_key_hint.strip().upper())
        if hint_key:
            return _upsert_jira_workstream(
                db,
                workstreams,
                hint_key,
                jira_status=jira_status,
                repo_path=norm_repo_path,
                git_branch=git_branch,
                pr_url=pr_url,
                title_hint=title_hint,
                pr_status=pr_status,
                uncommitted_diff_stat=uncommitted_diff_stat,
            )

    return None


def compute_is_stale(
    workstream: WorkstreamDTO,
    sessions: list[ClaudeSessionDTO],
    now: datetime | None = None,
    stale_hours: float = 3.0,
) -> bool:
    """Return True if a workstream is older than stale_hours and has uncommitted diff or idle session."""
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)

    ws_updated = parse_iso_utc(workstream.updated_at)
    if ws_updated is None:
        return False

    ws_age_hours = (current - ws_updated).total_seconds() / 3600.0
    if ws_age_hours <= stale_hours:
        return False

    if bool((workstream.uncommitted_diff_stat or "").strip()):
        return True

    for session in sessions:
        if session.workstream_id != workstream.id:
            continue
        if session.state != ClaudeSessionState.IDLE:
            continue
        if bool((session.diff_stat or "").strip()):
            return True
        session_updated = parse_iso_utc(session.updated_at)
        if session_updated is not None:
            session_age_hours = (current - session_updated).total_seconds() / 3600.0
            if session_age_hours > stale_hours:
                return True

    return False


_ACTIVE_DEV_JIRA_STATUSES = frozenset(
    {
        "to do",
        "todo",
        "open",
        "in progress",
        "in development",
        "development",
        "reopened",
        "code review",
        "in review",
        "pr review",
        "blocked",
        "selected for development",
        "backlog",
        "sprint candidate",
        "sprint candidates",
        "triage",
    }
)

_CLOSED_JIRA_STATUSES = frozenset({"done", "closed", "resolved", "cancelled", "canceled"})

_MOVED_FURTHER_JIRA_STATUSES = frozenset(
    {
        "done",
        "closed",
        "resolved",
        "cancelled",
        "canceled",
        "deployed",
        "deploying",
        "released",
        "verified",
        "verification",
        "uat",
        "staging",
        "qa",
        "in qa",
        "in testing",
        "testing",
        "testing dev",
        "testing qa",
        "testing stage",
        "testing staging",
        "ready to deploy",
        "ready for deploy",
        "ready for deployment",
        "ready for release",
        "ready for qa",
        "ready for testing",
        "ready to test",
    }
)

_MOVED_FURTHER_PREFIXES = (
    "testing ",
    "ready to deploy",
    "ready for deploy",
    "ready for release",
    "ready for qa",
    "ready for test",
    "ready to test",
    "in qa",
    "in testing",
    "deploy",
    "release",
)


def is_jira_status_closed(jira_status: str | None) -> bool:
    """Return True when Jira status represents a closed/done terminal state."""
    return (jira_status or "").strip().lower() in _CLOSED_JIRA_STATUSES


def is_jira_status_moved_further(jira_status: str | None) -> bool:
    """Return True when Jira status moved past dev/code review into QA, deploy, or done."""
    normalized = (jira_status or "").strip().lower()
    if not normalized or normalized in _ACTIVE_DEV_JIRA_STATUSES:
        return False
    if normalized in _MOVED_FURTHER_JIRA_STATUSES:
        return True
    return any(normalized.startswith(prefix) for prefix in _MOVED_FURTHER_PREFIXES)


def has_user_followup_note(
    workstream: WorkstreamDTO,
    open_items: Sequence[AttentionItemDTO],
) -> bool:
    """Return True if the user left a breadcrumb or open manual note on the workstream."""
    if bool((workstream.breadcrumb or "").strip()):
        return True
    return any(
        item.source == EventSource.manual
        and item.status not in {ItemStatus.resolved, ItemStatus.muted}
        for item in open_items
    )


def auto_resolve_completed_workstreams(db: Database) -> list[str]:
    """Auto-resolve completed workstreams (unless user left follow-up notes) and clear stale orphan items on already-resolved ones."""
    all_workstreams = db.list_workstreams(include_resolved=True)
    if not all_workstreams:
        return []

    all_items = db.list_attention_items()
    all_sessions = db.list_claude_sessions()
    resolved_ids: list[str] = []

    # First: resolve stale non-manual, non-incident items orphaned on already-resolved workstreams.
    for ws in all_workstreams:
        if ws.status != "resolved":
            continue
        ws_pr_merged = (ws.pr_status or "").strip().lower() == "merged"
        for it in all_items:
            if it.workstream_id != ws.id:
                continue
            if it.status in {ItemStatus.resolved, ItemStatus.muted}:
                continue
            if it.source == EventSource.manual or it.category in {
                ItemCategory.PROD_INCIDENT,
                ItemCategory.AGENT_BLOCKED,
            }:
                continue
            if ws.resolved_at and (it.created_at <= ws.resolved_at or ws_pr_merged):
                db.update_item_status(
                    it.id,
                    ItemStatus.resolved,
                    resolved_at=ws.resolved_at,
                    llm_reason=f"Parent workstream {ws.jira_key or ws.id} is already resolved.",
                )

    active_workstreams = [ws for ws in all_workstreams if ws.status != "resolved"]
    for ws in active_workstreams:
        ws_open_items = [
            it
            for it in all_items
            if it.workstream_id == ws.id
            and it.status not in {ItemStatus.resolved, ItemStatus.muted}
        ]
        ws_sessions = [s for s in all_sessions if s.workstream_id == ws.id]

        if has_user_followup_note(ws, ws_open_items):
            continue

        if any(
            it.status == ItemStatus.active
            and it.category in {ItemCategory.PROD_INCIDENT, ItemCategory.AGENT_BLOCKED}
            for it in ws_open_items
        ):
            continue

        if any(
            s.state in {ClaudeSessionState.WAITING_APPROVAL, ClaudeSessionState.WAITING_INPUT}
            for s in ws_sessions
        ):
            continue

        pr_low = (ws.pr_status or "").strip().lower()
        pr_merged = pr_low == "merged"
        pr_open_or_failing = pr_low in {
            "open",
            "pending",
            "changes_requested",
            "ci_failing",
        } or any(tok in pr_low for tok in ("fail", "changes", "conflict"))
        moved_further = is_jira_status_moved_further(ws.jira_status)
        jira_closed = is_jira_status_closed(ws.jira_status)
        pr_merged_done = pr_merged and (
            moved_further or (ws.jira_status is None and len(ws_open_items) == 0)
        )

        if pr_merged_done or (jira_closed and not pr_open_or_failing):
            if pr_merged and ws.jira_status:
                summary = f"Auto-resolved (PR merged, Jira {ws.jira_status}): {ws.title}"
            elif pr_merged:
                summary = f"Auto-resolved (PR merged): {ws.title}"
            else:
                summary = f"Auto-resolved (Jira {ws.jira_status or 'Done'}): {ws.title}"
            db.resolve_workstream(ws.id, ledger_summary=summary)
            resolved_ids.append(ws.id)

    return resolved_ids


def cleanup_muted_only_repo_workstreams(db: Database) -> list[str]:
    """Archive empty muted-only workstreams and resolved teammate PR-review-only workstreams."""
    active_workstreams = db.list_workstreams(include_resolved=False)
    if not active_workstreams:
        return []

    all_items = db.list_attention_items()
    all_sessions = db.list_claude_sessions()
    archived_ids: list[str] = []

    for ws in active_workstreams:
        if ws.jira_status is not None or (ws.breadcrumb or "").strip() or ws.is_pinned_focus:
            continue

        ws_items = [it for it in all_items if it.workstream_id == ws.id]
        ws_sessions = [s for s in all_sessions if s.workstream_id == ws.id]
        has_open_item = any(
            it.status not in {ItemStatus.resolved, ItemStatus.muted}
            for it in ws_items
        )
        has_active_session = any(s.state != ClaudeSessionState.IDLE for s in ws_sessions)
        if has_open_item or has_active_session:
            continue

        has_muted_or_resolved_item = any(
            it.status in {ItemStatus.muted, ItemStatus.resolved} for it in ws_items
        )
        has_muted_item = any(it.status == ItemStatus.muted for it in ws_items)
        has_resolved_pr_review = any(
            it.status == ItemStatus.resolved
            and it.category == ItemCategory.PR_REVIEW_REQUEST
            for it in ws_items
        )
        has_direct_gh_or_jira = any(
            it.source in {EventSource.github, EventSource.jira}
            for it in ws_items
        )

        is_catchall = ws.id.startswith("ws:repo:") or ws.id.startswith("ws:service:")
        has_open_pr = bool(ws.pr_url) and (ws.pr_status or "").strip().lower() not in {
            "merged",
            "closed",
        }
        if not has_open_pr and (
            has_muted_item
            or (is_catchall and ws.jira_key is None and has_muted_or_resolved_item)
            or len(ws_items) == 0
        ):
            if len(ws_items) == 0 and ws_sessions:
                db.unlink_sessions_from_workstream(ws.id)
            db.archive_workstream(ws.id)
            archived_ids.append(ws.id)
        elif has_open_pr and has_resolved_pr_review and not has_direct_gh_or_jira:
            db.archive_workstream(ws.id)
            archived_ids.append(ws.id)

    return archived_ids
