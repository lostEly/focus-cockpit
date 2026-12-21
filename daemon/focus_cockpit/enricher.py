"""Local LLM enrichment with Qwen3 parsing and deterministic fallback classifier."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from focus_cockpit.config import ProfileConfig
from focus_cockpit.llm import chat_json
from focus_cockpit.correlator import (
    _extract_all_jira_keys,
    auto_resolve_completed_workstreams,
    cleanup_muted_only_repo_workstreams,
    correlate_workstream,
    parse_iso_utc,
)
from focus_cockpit.db import Database, utc_now_iso
from focus_cockpit.ingest.github import (
    extract_github_pr_refs,
    fetch_github_pr_metadata,
    is_pr_review_satisfied,
)
from focus_cockpit.models import (
    AttentionItemDTO,
    EffortBucket,
    EnrichmentResult,
    EventSource,
    FeedbackRuleDTO,
    ItemCategory,
    ItemStatus,
    RawEventRecord,
)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_UNCLOSED_THINK_RE = re.compile(r"<think>.*$", re.IGNORECASE | re.DOTALL)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.IGNORECASE | re.DOTALL)

_CLAIM_PHRASES = (
    "taking it",
    "taking this",
    "looking into it",
    "looking into this",
    "i got this",
    "got this",
    "got it",
    "i'll take",
    "ill take",
    "i will take",
    "i'll look",
    "i will look",
    "answered",
    "on it",
    "handling it",
    "handling this",
    "i'm checking",
    "im checking",
    "i can check",
    "i've got",
    "ive got",
    "resolved",
    "fixed it",
    "already fixed",
    "claimed",
)

_SHADOW_TASK_PHRASES = (
    "can you",
    "could you",
    "would you",
    "please",
    "check",
    "verify",
    "confirm",
    "review",
    "explain",
    "take a look",
    "approve",
    "investigate",
    "debug",
    "help me",
)

_QUICK_VERBS = ("confirm", "check", "verify", "approve", "ack", "quick", "explain")
_DEEP_VERBS = ("investigate", "debug", "refactor", "design", "spec", "migrate", "postmortem")

_URGENT_KEYWORDS = (
    "prod",
    "production",
    "outage",
    "urgent",
    "asap",
    "blocker",
    "blocking",
    "p0",
    "p1",
    "sev0",
    "sev1",
    "down",
    "incident",
    "critical",
)

_BULK_EMAIL_MARKERS = (
    "unsubscribe",
    "newsletter",
    "noreply",
    "no-reply",
    "do-not-reply",
    "donotreply",
    "digest",
    "automated",
    "auto-generated",
    "mailing list",
    "bulk",
    "promotions",
    "updates@",
    "notifications@",
)


def is_priority_person(sender: str | None, profile: ProfileConfig) -> bool:
    """Case-insensitive match of sender against profile.priority_people."""
    if not sender or not profile.priority_people:
        return False
    sender_lower = sender.strip().lower()
    if not sender_lower:
        return False

    for person in profile.priority_people:
        target = person.strip().lower()
        if not target:
            continue
        if sender_lower == target:
            return True
        pattern = re.compile(rf"(?<![a-z0-9]){re.escape(target)}(?![a-z0-9])")
        if pattern.search(sender_lower):
            return True
    return False


@dataclass(frozen=True)
class TopicMatchResult:
    """Result of matching a Claude session or Slack message against active topics via LLM."""

    workstream_id: str | None
    confidence: str
    reason: str
    succeeded: bool


TOPIC_MATCH_VERSION = "v2"

_GENERIC_TOPIC_STOPWORDS = frozenset(
    {
        "issue", "review", "ticket", "tickets", "update", "updates", "create",
        "creation", "account", "accounts", "user", "users", "check", "checks",
        "status", "error", "errors", "data", "work", "options", "access",
        "prod", "stage", "dev", "service", "services", "system", "backend",
        "frontend", "client", "test", "tests", "file", "files", "merge",
        "merging", "script", "code", "branch", "repo", "payment",
        "investigate", "clean", "cleanup", "fix", "fixed",
        "bug", "task", "change", "changes", "need", "needs", "guidance",
        "help", "question", "message", "thread", "session", "claude", "slack",
        "jira", "github", "sentry", "email", "request", "requests", "response",
        "across", "environment", "environments", "setting", "controls",
        "between", "shared", "different", "other", "current", "active", "past",
        "some", "more", "only", "with", "from", "that", "this", "have", "been",
        "will", "should", "could", "would", "after", "before", "into", "about",
        "when", "where", "what", "which", "there", "their", "them", "they",
        "your", "our", "just", "also", "then", "than", "over", "under",
        "using", "based", "caused", "created", "failed", "failing", "pending",
        "waiting", "ready", "done", "open", "closed", "today", "tomorrow",
        "yesterday", "please", "thanks", "hello", "team",
        "order", "logs", "format", "single", "name", "names", "value", "values",
        "table", "rows", "private", "privately", "confirm", "analysis",
        "impact", "improvement", "legacy", "prevent", "keep", "reset", "lower",
        "score", "sign", "send", "sent", "running", "restart", "loss",
        "corruption", "failure", "migration", "migrate", "approve",
        "implement", "follow", "completion", "lock", "info", "found",
        "each", "both", "cover", "steps", "step", "setup", "instance",
        "possibly", "relevant", "instead", "plain", "cases", "existing",
        "result", "agents", "scale", "affected", "separately", "exist",
        "within", "same", "currently", "considering", "separate", "protect",
        "rate", "limits", "load", "switching", "context", "advice", "urgent",
        "immediate", "resolving", "summary", "subject", "topic", "topics",
        "sum", "old", "new", "main", "master",
        "develop", "head",
    }
)

_DOMAIN_TOKEN_RE = re.compile(r"[a-z0-9_]+", re.IGNORECASE)


def _extract_domain_tokens(
    text: str | None,
    extra_stopwords: Sequence[str] = (),
) -> set[str]:
    """Extract distinctive lowercase domain tokens, splitting _ and - while keeping snake_case keys."""
    if not text:
        return set()
    stopwords = (
        _GENERIC_TOPIC_STOPWORDS | {w.strip().lower() for w in extra_stopwords if w.strip()}
        if extra_stopwords
        else _GENERIC_TOPIC_STOPWORDS
    )
    raw = text.lower()
    tokens: set[str] = set()
    for chunk in _DOMAIN_TOKEN_RE.findall(raw):
        parts = [chunk]
        if "_" in chunk:
            parts.extend(chunk.split("_"))
        for part in parts:
            if len(part) < 3:
                continue
            if part in stopwords:
                continue
            if part.isdigit() and part not in {"422", "500", "502", "503"}:
                continue
            tokens.add(part)
    return tokens


def _topic_text(topic: dict[str, Any]) -> str:
    parts = [str(topic.get("title") or "")]
    for item in topic.get("recent_items") or []:
        parts.append(str(item))
    return " ".join(parts)


def _has_domain_overlap(
    subject_text: str,
    topic: dict[str, Any],
    extra_stopwords: Sequence[str] = (),
) -> bool:
    subject_tokens = _extract_domain_tokens(subject_text, extra_stopwords)
    if not subject_tokens:
        return False
    topic_tokens = _extract_domain_tokens(_topic_text(topic), extra_stopwords)
    return bool(subject_tokens & topic_tokens)


def _has_conflicting_ticket_key(
    text: str | None,
    active_jira_keys: set[str],
) -> str | None:
    keys = _extract_all_jira_keys(text)
    if not keys:
        return None
    if any(k in active_jira_keys for k in keys):
        return None
    return keys[0]


def _lookup_claude_transcript_title(
    session_id: str,
    projects_dir: str | Path | None = None,
) -> str | None:
    from focus_cockpit.ingest.claude import _extract_transcript_title

    base_dir = Path(projects_dir).expanduser() if projects_dir else (Path.home() / ".claude" / "projects")
    if not base_dir.is_dir():
        return None
    try:
        matches = list(base_dir.glob(f"*/{session_id}.jsonl"))
    except OSError:
        return None
    for path in matches[:1]:
        title = _extract_transcript_title(str(path))
        if title:
            return title
    return None


def _has_open_pr(ws: Any) -> bool:
    return bool(ws.pr_url) and (ws.pr_status or "").strip().lower() not in {
        "merged",
        "closed",
    }


def _is_real_workstream(ws: Any) -> bool:
    return (
        ws.jira_status is not None
        or _has_open_pr(ws)
        or bool(ws.is_pinned_focus)
        or bool((ws.breadcrumb or "").strip())
    )


def build_active_topics_context(
    db: Database,
    *,
    exclude_workstream_id: str | None = None,
    real_only: bool = False,
    limit: int = 15,
) -> list[dict[str, Any]]:
    """Build compact context summaries for active workstreams / Up Next topics."""
    active_ws = [
        ws
        for ws in db.list_workstreams(include_resolved=False)
        if ws.id != exclude_workstream_id and (not real_only or _is_real_workstream(ws))
    ]
    if not active_ws:
        return []

    open_items = db.list_attention_items(
        statuses=[ItemStatus.active, ItemStatus.held, ItemStatus.waiting_reply, ItemStatus.snoozed]
    )
    items_by_ws: dict[str, list[AttentionItemDTO]] = {}
    for it in open_items:
        if it.workstream_id:
            items_by_ws.setdefault(it.workstream_id, []).append(it)

    topics: list[dict[str, Any]] = []
    for ws in active_ws[:limit]:
        ws_items = items_by_ws.get(ws.id, [])
        topics.append(
            {
                "id": ws.id,
                "jira_key": ws.jira_key,
                "title": ws.title,
                "jira_status": ws.jira_status,
                "repo": Path(ws.repo_path).name if ws.repo_path else None,
                "git_branch": ws.git_branch,
                "recent_items": [it.imperative_summary[:120] for it in ws_items[:3]],
            }
        )
    return topics


def compute_topic_match_hash(
    subject_parts: Sequence[str | None],
    candidate_topics: Sequence[dict[str, Any]],
) -> str:
    """Compute a cache key combining subject content and candidate active topics."""
    normalized_parts = [" ".join((p or "").split()) for p in subject_parts]
    normalized_topics = sorted(
        (str(t.get("id") or ""), str(t.get("title") or ""))
        for t in candidate_topics
    )
    blob = json.dumps(
        {
            "version": TOPIC_MATCH_VERSION,
            "subject": normalized_parts,
            "topics": normalized_topics,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def build_system_prompt(
    profile: ProfileConfig,
    feedback_rules: Sequence[FeedbackRuleDTO],
    active_topics: Sequence[dict[str, Any]] = (),
) -> str:
    """Build the system prompt grounding the local LLM in the user's context and overrides."""
    handles = profile.user_handles
    handles_lines = [
        f"- Slack ID: {handles.slack_id or 'unset'}",
        f"- Slack display: {handles.slack_display or 'unset'}",
        f"- GitHub login: {handles.github_login or 'unset'}",
        f"- Jira user: {handles.jira_user or 'unset'}",
        f"- Email: {handles.email or 'unset'}",
    ]
    feedback_section = ""
    if feedback_rules:
        rendered = []
        for rule in list(feedback_rules)[:20]:
            note_part = f" ({rule.note})" if rule.note else ""
            rendered.append(
                f"- [{rule.source.value}] \"{rule.pattern_summary}\": "
                f"{rule.original_category.value} -> {rule.corrected_category.value}{note_part}"
            )
        feedback_section = (
            "Recent user feedback overrides (few-shot rules — follow these closely):\n"
            + "\n".join(rendered)
            + "\n\n"
        )

    topics_section = ""
    if active_topics:
        topic_lines = []
        for topic in active_topics[:15]:
            tid = topic.get("id") or ""
            jkey = topic.get("jira_key") or "none"
            title = topic.get("title") or ""
            status = topic.get("jira_status") or "active"
            ctx_parts = []
            if topic.get("repo"):
                ctx_parts.append(f"repo={topic['repo']}")
            if topic.get("recent_items"):
                ctx_parts.append("items=" + "; ".join(topic["recent_items"][:2]))
            ctx_suffix = f" ({', '.join(ctx_parts)})" if ctx_parts else ""
            topic_lines.append(f"- id={tid} | key={jkey} | {title} [{status}]{ctx_suffix}")
        topics_section = (
            "Current active workstreams / Up Next topics:\n"
            + "\n".join(topic_lines)
            + "\n\n"
        )

    return (
        "You are Focus Cockpit's local triage classifier for a software engineer.\n"
        "Analyze the incoming event and respond ONLY with a single JSON object matching this schema:\n"
        "{\n"
        '  "requires_my_action": boolean,\n'
        '  "category": "AGENT_BLOCKED" | "PROD_INCIDENT" | "DIRECT_ASK" | "TEAM_ASK_UNCLAIMED" | "PR_ACTION" | "PR_REVIEW_REQUEST" | "PLANNED_TICKET" | "FYI_MUTED",\n'
        '  "effort_bucket": "MICRO_2M" | "SHORT_15M" | "DEEP_30M_PLUS",\n'
        '  "urgency": 0 | 1 | 2 | 3,\n'
        '  "claimed_or_answered_by_other": boolean,\n'
        '  "resolved_by_me": boolean,\n'
        '  "workstream_key_hint": string | null,\n'
        '  "imperative_summary": string,\n'
        '  "mute_or_rank_reason": string\n'
        "}\n\n"
        "User handles:\n"
        + "\n".join(handles_lines)
        + "\n\n"
        f"Owned services: {', '.join(profile.owned_services) or 'none'}\n"
        f"Knowledge domains: {', '.join(profile.knowledge_domains) or 'none'}\n"
        f"Team tags: {', '.join(profile.team_tags) or 'none'}\n"
        f"Priority people: {', '.join(profile.priority_people) or 'none'}\n\n"
        f"{topics_section}"
        f"{feedback_section}"
        "Source-specific rules:\n"
        "- For workstream_key_hint: if the event semantically belongs to one of the active workstreams above (even if the message mentions a different older/fixed ticket key or no ticket key at all), set workstream_key_hint to that active workstream's jira_key or id; otherwise set it to null or a newly referenced key.\n"
        "- source == \"jira\": Open Jira tickets assigned to the user are ALWAYS PLANNED_TICKET (requires_my_action=true, resolved_by_me=false, claimed_or_answered_by_other=false). Only mute (FYI_MUTED, requires_my_action=false) if status is Done, Closed, Cancelled, or Resolved. NEVER classify a Jira ticket as PROD_INCIDENT or PR_REVIEW_REQUEST. Labels like spec_testing_not_required do NOT mean muted.\n"
        "- source == \"github\": Open review_request events are PR_REVIEW_REQUEST (requires_my_action=true, resolved_by_me=false). Open authored PRs needing fixes/review are PR_ACTION (requires_my_action=true, resolved_by_me=false).\n"
        f"- source == \"slack\": Messages may be in any language; ALWAYS write imperative_summary in concise {profile.filters.summary_language} starting with a verb (<= 80 chars). Mute routine automated bot posts (Jira bot, Google Calendar, Assist closed tickets) and casual shoutouts/thank-yous (FYI_MUTED, requires_my_action=false). PROD_INCIDENT is ONLY for live production outages, PagerDuty incidents, or Sentry spikes — never for PR reviews, backlog tasks, or thank-you messages. If the parent message was sent by the user themselves with no newer reply from others, set requires_my_action=false, resolved_by_me=false, category=FYI_MUTED.\n"
        "- For Slack messages mentioning any of the user's Team tags (e.g., @backend-team) with an unanswered ask, classify as TEAM_ASK_UNCLAIMED (requires_my_action=true); once a teammate claims or answers it, mute with claimed_or_answered_by_other=true.\n"
        "- If a teammate claimed or answered a Slack thread ask, set claimed_or_answered_by_other=true, requires_my_action=false, category=FYI_MUTED.\n"
        "- If the user sent the final reply resolving a Slack thread, set resolved_by_me=true, requires_my_action=false, category=FYI_MUTED.\n"
        "- Never mention feedback overrides in mute_or_rank_reason unless an override rule above explicitly matched.\n"
        "- Return JSON only with no markdown fences or commentary."
    )


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """Strip Qwen3 <think> blocks and markdown fences, then parse the JSON object."""
    cleaned = _THINK_BLOCK_RE.sub("", raw_text)
    cleaned = _UNCLOSED_THINK_RE.sub("", cleaned).strip()

    fence_match = _CODE_FENCE_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        parsed = json.loads(cleaned[start : end + 1])
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _truncate(text: str, limit: int = 100) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1].rstrip() + "…"


def _extract_text(payload: dict[str, Any]) -> str:
    for key in ("text", "message_tail", "message", "summary", "title", "body", "description", "subject"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _extract_sender(payload: dict[str, Any]) -> str | None:
    for key in ("sender", "author", "user", "from", "actor"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, dict):
            for subkey in ("name", "display_name", "login", "email", "id"):
                sub = val.get(subkey)
                if isinstance(sub, str) and sub.strip():
                    return sub.strip()
    return None


def _extract_channel_or_context(payload: dict[str, Any]) -> str | None:
    for key in ("channel_or_context", "channel", "channel_name", "repo", "repository", "project", "service"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _has_user_reply(payload: dict[str, Any], profile: ProfileConfig) -> bool:
    replies = payload.get("replies")
    if not isinstance(replies, list):
        return False
    for entry in replies:
        if not isinstance(entry, dict):
            continue
        author = entry.get("user") or entry.get("author") or entry.get("user_id")
        if _is_current_user(str(author) if author is not None else None, entry, profile):
            return True
    return False


def _extract_replies_text(payload: dict[str, Any]) -> str:
    replies = payload.get("replies") or payload.get("thread_replies") or []
    if not isinstance(replies, list):
        return ""
    parts: list[str] = []
    for entry in replies:
        if isinstance(entry, dict):
            t = str(entry.get("text") or "").strip()
            if t:
                parts.append(t)
    return "\n".join(parts)


def _references_active_workstream(db: Database, text: str, replies_text: str) -> bool:
    """Return True if text or replies mention an active workstream's Jira key or a Slack ref linked to one."""
    active_ws = db.list_workstreams(include_resolved=False)
    if not active_ws:
        return False
    active_jira_keys = {ws.jira_key.upper() for ws in active_ws if ws.jira_key}
    active_ws_ids = {ws.id for ws in active_ws}

    combined = f"{text or ''}\n{replies_text or ''}"
    for key in _extract_all_jira_keys(combined):
        if key in active_jira_keys:
            return True

    from focus_cockpit.ingest.slack import extract_slack_archive_refs

    for ref in extract_slack_archive_refs(combined):
        ref_event_id = f"slack:{ref['channel_id']}:{ref['thread_ts']}"
        ref_item = db.get_attention_item_by_raw_event(ref_event_id)
        if ref_item is not None and ref_item.workstream_id in active_ws_ids:
            return True
        ref_raw = db.get_raw_event(ref_event_id)
        if ref_raw is not None:
            ref_combined = f"{_extract_text(ref_raw.payload)}\n{_extract_replies_text(ref_raw.payload)}"
            for key in _extract_all_jira_keys(ref_combined):
                if key in active_jira_keys:
                    return True
    return False


def _has_other_reply(payload: dict[str, Any], profile: ProfileConfig) -> bool:
    replies = payload.get("replies")
    if not isinstance(replies, list):
        return False
    for entry in replies:
        if not isinstance(entry, dict):
            continue
        author = entry.get("user") or entry.get("author") or entry.get("user_id")
        if not _is_current_user(str(author) if author is not None else None, entry, profile):
            return True
    return False


def _is_self_authored_slack_waiting(payload: dict[str, Any], profile: ProfileConfig) -> bool:
    sender = _extract_sender(payload)
    parent_author = sender or str(payload.get("user_id") or "")
    if not _is_current_user(parent_author, payload, profile):
        return False
    return not _has_other_reply(payload, profile)


_CLOSED_JIRA_STATUSES = {"done", "closed", "cancelled", "canceled", "resolved"}
_BACKLOG_JIRA_STATUSES = {
    "backlog",
    "sprint candidate",
    "sprint candidates",
    "candidate",
    "icebox",
    "triage",
}


_URL_STRIP_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_INCIDENT_SIGNAL_RE = re.compile(
    r"\b(?:pagerduty|sentry|alert|outage|incident|regression|sev[0-2]|p0|p1|500|502|503|timeout|deadlock|down)\b",
    re.IGNORECASE,
)


def _has_incident_signal(text: str) -> bool:
    """Check for real incident keywords after stripping URLs so Slack `/p179...` links never match `p1`."""
    cleaned = _URL_STRIP_RE.sub(" ", text or "")
    return bool(_INCIDENT_SIGNAL_RE.search(cleaned))

_COMPLETED_REACTION_NAMES = frozenset(
    {
        "white_check_mark",
        "heavy_check_mark",
        "ballot_box_with_check",
        "check",
        "checked",
        "approved",
        "lgtm",
        "done",
    }
)
_COMPLETED_MARK_CHARS = (
    "✅",
    "☑️",
    "✔️",
    ":white_check_mark:",
    ":heavy_check_mark:",
)
_INLINE_REACTIONS_LINE_RE = re.compile(r"Reactions?:\s*(.+)$", re.MULTILINE | re.IGNORECASE)
_INLINE_REACTION_TOKEN_RE = re.compile(r":?([a-z0-9_+-]+):?(?:\s*\(\d+\))?", re.IGNORECASE)


def _reactions_contain_completed(raw_reactions: Any) -> bool:
    if not isinstance(raw_reactions, list):
        return False
    for entry in raw_reactions:
        name = ""
        if isinstance(entry, str):
            name = entry.strip().strip(":").lower()
        elif isinstance(entry, dict):
            name = str(entry.get("name") or "").strip().strip(":").lower()
        if name in _COMPLETED_REACTION_NAMES:
            return True
    return False


def _text_contains_completed_mark(text: str) -> bool:
    if not text:
        return False
    if any(marker in text for marker in _COMPLETED_MARK_CHARS):
        return True
    for line_match in _INLINE_REACTIONS_LINE_RE.finditer(text):
        for token in line_match.group(1).split(","):
            m = _INLINE_REACTION_TOKEN_RE.search(token.strip())
            if m and m.group(1).strip().lower() in _COMPLETED_REACTION_NAMES:
                return True
    return False


def _has_completed_mark(payload: dict[str, Any]) -> bool:
    """Return True if parent message or thread reply carries a completed/checkmark reaction."""
    if _reactions_contain_completed(payload.get("reactions")):
        return True
    if _text_contains_completed_mark(_extract_text(payload)):
        return True
    for reply in payload.get("replies") or payload.get("thread_replies") or []:
        if not isinstance(reply, dict):
            continue
        if _reactions_contain_completed(reply.get("reactions")):
            return True
        if _text_contains_completed_mark(str(reply.get("text") or "")):
            return True
    return False


def _apply_source_guardrails(
    event: RawEventRecord,
    result: EnrichmentResult,
    profile: ProfileConfig,
    feedback_rules: Sequence[FeedbackRuleDTO] = (),
) -> EnrichmentResult:
    """Enforce deterministic structural invariants over LLM outputs per source."""
    payload = event.payload
    reason = result.mute_or_rank_reason or ""
    if not feedback_rules and "feedback" in reason.lower():
        reason = ""

    if event.source == EventSource.jira:
        status_lower = str(payload.get("status") or "").strip().lower()
        jira_key = str(payload.get("key") or payload.get("jira_key") or "").strip() or None
        is_closed = status_lower in _CLOSED_JIRA_STATUSES
        is_backlog = profile.jira.current_sprint_only and status_lower in _BACKLOG_JIRA_STATUSES
        if is_backlog:
            return result.model_copy(
                update={
                    "requires_my_action": False,
                    "category": ItemCategory.FYI_MUTED,
                    "resolved_by_me": False,
                    "claimed_or_answered_by_other": False,
                    "workstream_key_hint": jira_key or result.workstream_key_hint,
                    "mute_or_rank_reason": "Backlog / sprint candidate — not in active sprint.",
                }
            )
        if not is_closed:
            labels_lower = [str(lbl).lower() for lbl in (payload.get("labels") or [])]
            is_incident = any("incident" in lbl or "outage" in lbl for lbl in labels_lower)
            category = result.category
            if not is_incident and category in {
                ItemCategory.FYI_MUTED,
                ItemCategory.PR_REVIEW_REQUEST,
                ItemCategory.PROD_INCIDENT,
            }:
                category = ItemCategory.PLANNED_TICKET
            priority_str = str(payload.get("priority") or "").lower()
            urgency = result.urgency
            if not payload.get("is_blocker") and priority_str in {"low", "lowest", "medium", ""}:
                urgency = min(urgency, 1)
            return result.model_copy(
                update={
                    "requires_my_action": True,
                    "category": category,
                    "urgency": urgency,
                    "effort_bucket": (
                        EffortBucket.DEEP_30M_PLUS
                        if category == ItemCategory.PLANNED_TICKET and result.effort_bucket == EffortBucket.MICRO_2M
                        else result.effort_bucket
                    ),
                    "resolved_by_me": False,
                    "claimed_or_answered_by_other": False,
                    "workstream_key_hint": jira_key or result.workstream_key_hint,
                    "mute_or_rank_reason": (
                        f"Open assigned Jira ticket ({payload.get('status') or 'open'})."
                        if (not reason or "blocker" in reason.lower() and not payload.get("is_blocker"))
                        else reason
                    ),
                }
            )
        return result.model_copy(
            update={
                "requires_my_action": False,
                "category": ItemCategory.FYI_MUTED,
                "resolved_by_me": False,
                "claimed_or_answered_by_other": False,
                "workstream_key_hint": jira_key or result.workstream_key_hint,
                "mute_or_rank_reason": reason or f"Jira ticket is {payload.get('status')}.",
            }
        )

    if event.source == EventSource.github:
        kind = str(payload.get("kind") or "").lower()
        reason_field = str(payload.get("reason") or "").lower()
        state_lower = str(payload.get("state") or "open").lower()
        is_open = state_lower not in {"closed", "merged"}
        if is_open and (kind == "review_request" or reason_field == "review_requested"):
            return result.model_copy(
                update={
                    "requires_my_action": True,
                    "category": ItemCategory.PR_REVIEW_REQUEST,
                    "resolved_by_me": False,
                    "claimed_or_answered_by_other": False,
                    "mute_or_rank_reason": reason or "Open GitHub PR review request.",
                }
            )
        if is_open and kind == "authored_pr":
            failing = bool(payload.get("failing_checks")) or str(payload.get("ci_status") or "").lower() in {"failure", "error"}
            changes_req = str(payload.get("review_decision") or "").upper() == "CHANGES_REQUESTED"
            unresolved = int(payload.get("unresolved_threads") or 0) > 0
            if failing or changes_req or unresolved:
                return result.model_copy(
                    update={
                        "requires_my_action": True,
                        "category": ItemCategory.PR_ACTION,
                        "resolved_by_me": False,
                        "claimed_or_answered_by_other": False,
                        "mute_or_rank_reason": reason or "Open authored PR requires action.",
                    }
                )
        if result.resolved_by_me:
            return result.model_copy(update={"resolved_by_me": False, "mute_or_rank_reason": reason})

    if event.source == EventSource.slack:
        slack_text = _extract_text(payload)
        pr_refs = extract_github_pr_refs(slack_text)
        sender = _extract_sender(payload)
        is_self_author = _is_current_user(
            sender or str(payload.get("user_id") or ""), payload, profile
        )
        if _is_self_authored_slack_waiting(payload, profile):
            return result.model_copy(
                update={
                    "requires_my_action": False,
                    "resolved_by_me": False,
                    "category": ItemCategory.FYI_MUTED,
                    "mute_or_rank_reason": "Sent by you; waiting on others' reply.",
                }
            )
        if _is_user_reply_resolved(payload, profile):
            return result.model_copy(
                update={
                    "requires_my_action": False,
                    "resolved_by_me": True,
                    "category": ItemCategory.FYI_MUTED,
                    "urgency": 0,
                    "mute_or_rank_reason": "Resolved: you sent the final reply in this thread.",
                }
            )
        if (
            not _is_self_authored_slack_waiting(payload, profile)
            and _is_last_reply_by_current_user(payload, profile)
            and _is_last_reply_question(payload)
        ):
            return result.model_copy(
                update={
                    "requires_my_action": False,
                    "resolved_by_me": False,
                    "category": ItemCategory.FYI_MUTED,
                    "urgency": 0,
                    "mute_or_rank_reason": "Waiting on reply to your follow-up question.",
                }
            )
        if pr_refs and not is_self_author:
            if _has_completed_mark(payload):
                return result.model_copy(
                    update={
                        "requires_my_action": False,
                        "resolved_by_me": True,
                        "category": ItemCategory.PR_REVIEW_REQUEST,
                        "urgency": 0,
                        "mute_or_rank_reason": "PR review request marked completed (✅) on Slack.",
                    }
                )
            if result.category == ItemCategory.PROD_INCIDENT:
                return result.model_copy(
                    update={
                        "requires_my_action": True,
                        "category": ItemCategory.PR_REVIEW_REQUEST,
                        "urgency": min(result.urgency, 2),
                        "mute_or_rank_reason": "PR review request linking a Sentry issue.",
                    }
                )
        if result.category == ItemCategory.PROD_INCIDENT:
            haystack = " ".join(
                [
                    slack_text,
                    sender or "",
                    _extract_channel_or_context(payload) or "",
                ]
            )
            if not _has_incident_signal(haystack):
                normalized_cat = ItemCategory.DIRECT_ASK if result.requires_my_action else ItemCategory.FYI_MUTED
                return result.model_copy(
                    update={
                        "category": normalized_cat,
                        "urgency": min(result.urgency, 1),
                        "mute_or_rank_reason": reason or "Non-incident Slack message.",
                    }
                )
        if reason != result.mute_or_rank_reason:
            return result.model_copy(update={"mute_or_rank_reason": reason})

    return result


def _is_current_user(author: str | None, entry: dict[str, Any] | None, profile: ProfileConfig) -> bool:
    if entry and (entry.get("is_me") is True or entry.get("is_self") is True):
        return True
    handles = profile.user_handles
    candidates = [
        handles.slack_id,
        handles.slack_display,
        handles.github_login,
        handles.jira_user,
        handles.email,
    ]
    if isinstance(entry, dict) and entry.get("user_id"):
        uid_lower = str(entry.get("user_id")).strip().lower()
        if uid_lower and any(c.strip().lower() == uid_lower for c in candidates if c.strip()):
            return True
    if not author:
        return False
    author_lower = author.strip().lower()
    for candidate in candidates:
        cand = candidate.strip().lower()
        if cand and (author_lower == cand or cand in author_lower):
            return True
    return False


def _is_last_reply_by_current_user(payload: dict[str, Any], profile: ProfileConfig) -> bool:
    replies = payload.get("replies") or payload.get("thread_replies") or []
    if not isinstance(replies, list) or not replies:
        return False
    last_entry = replies[-1]
    if not isinstance(last_entry, dict):
        return False
    last_author = str(
        last_entry.get("user")
        or last_entry.get("sender")
        or last_entry.get("author")
        or last_entry.get("user_id")
        or ""
    )
    return _is_current_user(last_author, last_entry, profile)


def _is_last_reply_question(payload: dict[str, Any]) -> bool:
    replies = payload.get("replies") or payload.get("thread_replies") or []
    if not isinstance(replies, list) or not replies:
        return False
    last_entry = replies[-1]
    if not isinstance(last_entry, dict):
        return False
    return str(last_entry.get("text") or "").strip().endswith("?")


def _is_user_reply_resolved(payload: dict[str, Any], profile: ProfileConfig) -> bool:
    return (
        not _is_self_authored_slack_waiting(payload, profile)
        and _is_last_reply_by_current_user(payload, profile)
        and not _is_last_reply_question(payload)
    )


def _has_urgent_keyword(text_lower: str) -> bool:
    return any(
        re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", text_lower)
        for kw in _URGENT_KEYWORDS
    )


def _matches_team_tag(text: str, team_tags: Sequence[str]) -> bool:
    """Match configured team tags against plain @tag, Slack subteam syntax, or token-bounded bare handle."""
    if not text or not team_tags:
        return False
    text_lower = text.lower()
    for raw_tag in team_tags:
        bare = raw_tag.strip().lstrip("@").lower()
        if not bare:
            continue
        if f"@{bare}" in text_lower:
            return True
        if f"|@{bare}>" in text_lower or f"|{bare}>" in text_lower:
            return True
        if re.search(rf"(?<![a-z0-9_-]){re.escape(bare)}(?![a-z0-9_-])", text_lower):
            return True
    return False


def _infer_slack_effort(text_lower: str) -> EffortBucket:
    if any(verb in text_lower for verb in _DEEP_VERBS):
        return EffortBucket.DEEP_30M_PLUS
    if len(text_lower) < 180 and any(verb in text_lower for verb in _QUICK_VERBS):
        return EffortBucket.MICRO_2M
    return EffortBucket.SHORT_15M


def _apply_feedback_rules(
    result: EnrichmentResult,
    event: RawEventRecord,
    feedback_rules: Sequence[FeedbackRuleDTO],
) -> EnrichmentResult:
    if not feedback_rules:
        return result

    payload = event.payload
    haystack = " ".join(
        filter(
            None,
            [
                _extract_text(payload),
                _extract_sender(payload),
                _extract_channel_or_context(payload),
                result.imperative_summary,
            ],
        )
    ).lower()

    for rule in feedback_rules:
        if rule.source != event.source:
            continue
        pattern = rule.pattern_summary.strip().lower()
        if len(pattern) < 3:
            continue
        if pattern in haystack:
            requires_action = rule.corrected_category != ItemCategory.FYI_MUTED
            reason = (
                f"Feedback override applied ({rule.pattern_summary} -> {rule.corrected_category.value})"
            )
            return result.model_copy(
                update={
                    "category": rule.corrected_category,
                    "requires_my_action": requires_action,
                    "mute_or_rank_reason": (
                        f"{result.mute_or_rank_reason} | {reason}".strip(" |")
                        if result.mute_or_rank_reason
                        else reason
                    ),
                }
            )
    return result


def classify_deterministic(
    event: RawEventRecord,
    profile: ProfileConfig,
    feedback_rules: Sequence[FeedbackRuleDTO] = (),
) -> EnrichmentResult:
    """Deterministic fallback classifier for all supported Focus Cockpit sources."""
    payload = event.payload
    source = event.source
    text = _extract_text(payload)
    text_lower = text.lower()
    sender = _extract_sender(payload)
    priority = is_priority_person(sender, profile)

    result: EnrichmentResult

    if source == EventSource.claude:
        raw_state = str(payload.get("state") or payload.get("event") or "").upper()
        if raw_state in {"WAITING_APPROVAL", "WAITING_INPUT", "NOTIFICATION", "PERMISSION_REQUEST"}:
            tool = payload.get("tool_name")
            if tool:
                summary = f"Unblock Claude ({tool}): {_truncate(text or 'approval needed', 70)}"
            else:
                summary = f"Unblock Claude: {_truncate(text or 'waiting for input', 75)}"
            result = EnrichmentResult(
                requires_my_action=True,
                category=ItemCategory.AGENT_BLOCKED,
                effort_bucket=EffortBucket.MICRO_2M,
                urgency=2,
                imperative_summary=_truncate(summary),
                mute_or_rank_reason=f"Claude session state is {raw_state}.",
            )
        elif raw_state == "READY" or str(payload.get("event") or "").strip().lower() == "stop":
            repo = str(payload.get("repo_name") or "").strip()
            detail = text or str(payload.get("diff_stat") or "") or "finished work"
            summary = f"Check Claude ({repo}): {detail}" if repo else f"Check Claude: {detail}"
            result = EnrichmentResult(
                requires_my_action=True,
                category=ItemCategory.AGENT_BLOCKED,
                effort_bucket=EffortBucket.MICRO_2M,
                urgency=2,
                imperative_summary=_truncate(summary),
                mute_or_rank_reason="Claude finished work — ready to review.",
            )
        else:
            result = EnrichmentResult(
                requires_my_action=False,
                category=ItemCategory.FYI_MUTED,
                effort_bucket=EffortBucket.MICRO_2M,
                urgency=0,
                imperative_summary=_truncate(text or f"Claude session {raw_state.lower() or 'update'}"),
                mute_or_rank_reason=f"Claude session is {raw_state or 'non-blocking'}.",
            )

    elif source == EventSource.sentry:
        spike_delta = float(
            payload.get("spike_delta")
            or payload.get("delta_pct")
            or payload.get("delta")
            or 0
        )
        level = str(payload.get("level") or payload.get("severity") or "").lower()
        is_regression = bool(payload.get("is_regression"))
        count = int(payload.get("event_count") or payload.get("count") or 0)
        high_spike = (
            spike_delta >= 200
            or level in {"fatal", "critical", "p0", "sev0", "sev1"}
            or is_regression
            or count >= 1000
        )
        urgency = 3 if high_spike else 2
        title = str(payload.get("title") or text or "Production error spike")
        result = EnrichmentResult(
            requires_my_action=True,
            category=ItemCategory.PROD_INCIDENT,
            effort_bucket=EffortBucket.SHORT_15M if not high_spike else EffortBucket.DEEP_30M_PLUS,
            urgency=urgency,
            imperative_summary=_truncate(f"Triage Sentry: {title}"),
            mute_or_rank_reason=f"Sentry incident (spike_delta={spike_delta:g}, level={level or 'error'}).",
        )

    elif source == EventSource.github:
        reason = str(payload.get("reason") or payload.get("event_type") or "").lower()
        pr_state = str(payload.get("pr_status") or payload.get("state") or "").lower()
        ci_status = str(payload.get("ci_status") or payload.get("conclusion") or "").lower()
        review_decision = str(payload.get("review_decision") or "").lower()
        is_author = bool(payload.get("is_author")) or payload.get("role") == "author"
        is_review_request = (
            bool(payload.get("is_review_request"))
            or "review_requested" in reason
            or reason == "review"
        )
        pr_title = str(payload.get("title") or text or "Pull request")

        additions = int(payload.get("additions") or 0)
        deletions = int(payload.get("deletions") or 0)
        diff_lines = int(payload.get("diff_lines") or payload.get("changed_lines") or (additions + deletions))

        if (pr_state in {"merged", "closed"} and not is_author) or review_decision == "approved" and not is_author:
            result = EnrichmentResult(
                requires_my_action=False,
                category=ItemCategory.FYI_MUTED,
                effort_bucket=EffortBucket.MICRO_2M,
                urgency=0,
                imperative_summary=_truncate(f"FYI PR {pr_state or review_decision}: {pr_title}"),
                mute_or_rank_reason=f"PR is {pr_state or review_decision}.",
            )
        elif (
            (is_author and (ci_status in {"failure", "failed", "error"} or review_decision == "changes_requested" or pr_state in {"changes_requested", "failing"}))
            or ci_status in {"failure", "failed", "error"}
            or review_decision == "changes_requested"
            or reason in {"ci_activity", "changes_requested", "author"}
        ):
            result = EnrichmentResult(
                requires_my_action=True,
                category=ItemCategory.PR_ACTION,
                effort_bucket=EffortBucket.SHORT_15M,
                urgency=2,
                imperative_summary=_truncate(f"Fix PR: {pr_title}"),
                mute_or_rank_reason="Authored PR requires action (failing CI or changes requested).",
            )
        elif is_review_request or reason in {"", "review_requested", "review"} or diff_lines > 0:
            if diff_lines < 150:
                effort = EffortBucket.MICRO_2M
            elif diff_lines < 500:
                effort = EffortBucket.SHORT_15M
            else:
                effort = EffortBucket.DEEP_30M_PLUS
            urgency = 2 if (priority or _has_urgent_keyword(text_lower)) else 1
            result = EnrichmentResult(
                requires_my_action=True,
                category=ItemCategory.PR_REVIEW_REQUEST,
                effort_bucket=effort,
                urgency=urgency,
                imperative_summary=_truncate(f"Review PR: {pr_title}"),
                mute_or_rank_reason=f"PR review request ({diff_lines} changed lines).",
            )
        else:
            result = EnrichmentResult(
                requires_my_action=False,
                category=ItemCategory.FYI_MUTED,
                effort_bucket=EffortBucket.MICRO_2M,
                urgency=0,
                imperative_summary=_truncate(pr_title),
                mute_or_rank_reason="Non-actionable GitHub notification.",
            )

    elif source == EventSource.slack:
        replies = payload.get("replies") or payload.get("thread_replies") or []
        if not isinstance(replies, list):
            replies = []

        explicit_resolved = bool(payload.get("resolved_by_me"))
        explicit_claimed = bool(payload.get("claimed_or_answered_by_other"))

        resolved_by_me = explicit_resolved
        claimed_by_other = explicit_claimed
        defuse_reason = ""

        if replies and not resolved_by_me:
            last_entry = replies[-1]
            if isinstance(last_entry, dict):
                last_author = str(last_entry.get("user") or last_entry.get("sender") or last_entry.get("author") or "")
                if _is_current_user(last_author, last_entry, profile):
                    resolved_by_me = True
                    defuse_reason = "Resolved: you sent the final reply in this thread."

        if replies and not resolved_by_me and not claimed_by_other:
            for entry in replies:
                if isinstance(entry, dict):
                    replier = str(entry.get("user") or entry.get("sender") or entry.get("author") or "teammate")
                    reply_text = str(entry.get("text") or "").strip()
                    if _is_current_user(replier, entry, profile):
                        continue
                else:
                    replier = "teammate"
                    reply_text = str(entry).strip()
                reply_lower = reply_text.lower()
                if any(phrase in reply_lower for phrase in _CLAIM_PHRASES):
                    claimed_by_other = True
                    defuse_reason = f"Defused: {replier} replied \"{_truncate(reply_text, 60)}\""
                    break

        pr_refs = extract_github_pr_refs(text)
        is_self_author = _is_current_user(
            sender or str(payload.get("user_id") or ""), payload, profile
        )
        if _is_self_authored_slack_waiting(payload, profile):
            result = EnrichmentResult(
                requires_my_action=False,
                category=ItemCategory.FYI_MUTED,
                effort_bucket=EffortBucket.MICRO_2M,
                urgency=0,
                resolved_by_me=False,
                imperative_summary=_truncate(f"Awaiting reply: {text or 'Slack message'}"),
                mute_or_rank_reason="Sent by you; waiting on others' reply.",
            )
        elif pr_refs and not is_self_author and _has_completed_mark(payload):
            result = EnrichmentResult(
                requires_my_action=False,
                category=ItemCategory.PR_REVIEW_REQUEST,
                effort_bucket=EffortBucket.MICRO_2M,
                urgency=0,
                resolved_by_me=True,
                imperative_summary=_truncate(f"Approved PR: {text}"),
                mute_or_rank_reason="PR review request marked completed (✅) on Slack.",
            )
        elif resolved_by_me:
            result = EnrichmentResult(
                requires_my_action=False,
                category=ItemCategory.FYI_MUTED,
                effort_bucket=EffortBucket.MICRO_2M,
                urgency=0,
                resolved_by_me=True,
                imperative_summary=_truncate(f"Replied: {text or 'Slack thread'}"),
                mute_or_rank_reason=defuse_reason or "Resolved by your reply.",
            )
        elif claimed_by_other:
            result = EnrichmentResult(
                requires_my_action=False,
                category=ItemCategory.FYI_MUTED,
                effort_bucket=EffortBucket.MICRO_2M,
                urgency=0,
                claimed_or_answered_by_other=True,
                imperative_summary=_truncate(f"Claimed: {text or 'Slack thread'}"),
                mute_or_rank_reason=defuse_reason or "Claimed or answered by another teammate.",
            )
        else:
            slack_id = profile.user_handles.slack_id.strip().lower()
            slack_display = profile.user_handles.slack_display.strip().lower()
            is_dm = bool(payload.get("is_dm"))
            is_direct_mention = (
                bool(payload.get("is_direct_mention"))
                or (bool(slack_id) and f"<@{slack_id}>" in text_lower)
                or (bool(slack_display) and f"@{slack_display}" in text_lower)
            )
            has_team_tag = _matches_team_tag(text, profile.team_tags)
            has_shadow_verb = any(phrase in text_lower for phrase in _SHADOW_TASK_PHRASES)
            is_question = "?" in text
            urgent = _has_urgent_keyword(text_lower)
            effort = _infer_slack_effort(text_lower)

            if pr_refs and not is_self_author:
                urgency = 2 if (priority or urgent) else 1
                result = EnrichmentResult(
                    requires_my_action=True,
                    category=ItemCategory.PR_REVIEW_REQUEST,
                    effort_bucket=EffortBucket.SHORT_15M,
                    urgency=urgency,
                    imperative_summary=_truncate(f"Review PR: {text}"),
                    mute_or_rank_reason="PR review request shared in Slack.",
                )
            elif is_dm or is_direct_mention or (priority and (has_shadow_verb or is_question)):
                urgency = 2 if (priority or urgent) else 1
                result = EnrichmentResult(
                    requires_my_action=True,
                    category=ItemCategory.DIRECT_ASK,
                    effort_bucket=effort,
                    urgency=urgency,
                    imperative_summary=_truncate(f"Reply to {sender}: {text}" if sender else text),
                    mute_or_rank_reason="Direct Slack ask requiring your reply.",
                )
            elif has_team_tag:
                urgency = 2 if urgent else 1
                result = EnrichmentResult(
                    requires_my_action=True,
                    category=ItemCategory.TEAM_ASK_UNCLAIMED,
                    effort_bucket=effort,
                    urgency=urgency,
                    imperative_summary=_truncate(f"Check team ask: {text}"),
                    mute_or_rank_reason="Unclaimed @team Slack ask.",
                )
            elif has_shadow_verb or is_question:
                urgency = 2 if (priority or urgent) else 1
                result = EnrichmentResult(
                    requires_my_action=True,
                    category=ItemCategory.DIRECT_ASK,
                    effort_bucket=effort,
                    urgency=urgency,
                    imperative_summary=_truncate(f"Handle ask: {text}"),
                    mute_or_rank_reason="Message contains an action request or question.",
                )
            else:
                result = EnrichmentResult(
                    requires_my_action=False,
                    category=ItemCategory.FYI_MUTED,
                    effort_bucket=EffortBucket.MICRO_2M,
                    urgency=0,
                    imperative_summary=_truncate(text or "Slack update"),
                    mute_or_rank_reason="No direct ask or team mention detected.",
                )

    elif source == EventSource.jira:
        jira_priority = str(payload.get("priority") or "").lower()
        is_blocker = bool(payload.get("is_blocker")) or jira_priority in {
            "blocker",
            "highest",
            "critical",
            "p0",
        }
        mentioned = bool(payload.get("mentioned")) or (
            bool(profile.user_handles.jira_user)
            and profile.user_handles.jira_user.lower() in text_lower
        )
        key = str(payload.get("jira_key") or payload.get("key") or "").strip() or None
        urgency = 3 if (jira_priority in {"blocker", "p0"} and mentioned) else (
            2 if (is_blocker or mentioned or priority) else 1
        )
        summary = f"Work on {key}: {text}" if (key and key not in text) else (text or f"Work on {key or 'ticket'}")
        result = EnrichmentResult(
            requires_my_action=True,
            category=ItemCategory.PLANNED_TICKET,
            effort_bucket=EffortBucket.DEEP_30M_PLUS if not mentioned else EffortBucket.SHORT_15M,
            urgency=urgency,
            workstream_key_hint=key,
            imperative_summary=_truncate(summary),
            mute_or_rank_reason="Jira ticket assigned or mentioned.",
        )

    elif source == EventSource.gmail:
        combined_lower = f"{sender or ''} {text}".lower()
        is_bulk = bool(payload.get("is_bulk") or payload.get("is_automated")) or any(
            marker in combined_lower for marker in _BULK_EMAIL_MARKERS
        )
        if is_bulk:
            result = EnrichmentResult(
                requires_my_action=False,
                category=ItemCategory.FYI_MUTED,
                effort_bucket=EffortBucket.MICRO_2M,
                urgency=0,
                imperative_summary=_truncate(f"FYI email: {text or sender or 'newsletter'}"),
                mute_or_rank_reason="Automated or bulk email/newsletter.",
            )
        else:
            urgency = 2 if (priority or _has_urgent_keyword(combined_lower)) else 1
            result = EnrichmentResult(
                requires_my_action=True,
                category=ItemCategory.DIRECT_ASK,
                effort_bucket=EffortBucket.SHORT_15M,
                urgency=urgency,
                imperative_summary=_truncate(f"Reply email: {text or sender or 'message'}"),
                mute_or_rank_reason="Direct email requiring response.",
            )

    else:  # manual
        raw_cat = payload.get("category")
        try:
            category = ItemCategory(raw_cat) if raw_cat else ItemCategory.DIRECT_ASK
        except ValueError:
            category = ItemCategory.DIRECT_ASK
        raw_effort = payload.get("effort_bucket")
        try:
            effort = EffortBucket(raw_effort) if raw_effort else EffortBucket.SHORT_15M
        except ValueError:
            effort = EffortBucket.SHORT_15M
        raw_urgency = payload.get("urgency")
        if isinstance(raw_urgency, int) and 0 <= raw_urgency <= 3:
            urgency = raw_urgency
        else:
            urgency = 2 if _has_urgent_keyword(text_lower) else 1
        result = EnrichmentResult(
            requires_my_action=(category != ItemCategory.FYI_MUTED),
            category=category,
            effort_bucket=effort,
            urgency=urgency,
            imperative_summary=_truncate(text or "Manual task"),
            mute_or_rank_reason="Manual quick capture.",
        )

    return _apply_feedback_rules(result, event, feedback_rules)


class Enricher:
    """Enriches raw events using a local LLM with deterministic fallback."""

    def __init__(self, db: Database, profile: ProfileConfig) -> None:
        self.db = db
        self.profile = profile

    async def enrich_event(
        self,
        event: RawEventRecord,
        existing_item: AttentionItemDTO | None = None,
    ) -> EnrichmentResult:
        """Call local LLM (ollama or openai_compatible) and fall back deterministically on failure."""
        feedback_rules = self.db.list_feedback_rules()
        if event.source == EventSource.claude:
            return classify_deterministic(event, self.profile, feedback_rules)
        active_topics = build_active_topics_context(self.db)
        system_prompt = build_system_prompt(
            self.profile,
            feedback_rules,
            active_topics=active_topics,
        )

        del existing_item
        user_content: dict[str, Any] = {
            "source": event.source.value,
            "external_ref": event.external_ref,
            "payload": event.payload,
        }
        if active_topics:
            user_content["active_topics"] = active_topics

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_content, ensure_ascii=False)},
        ]

        raw_content = await chat_json(self.profile.llm, messages)
        if raw_content is None:
            return classify_deterministic(event, self.profile, feedback_rules)

        parsed = _extract_json_object(raw_content)
        if parsed is None:
            return classify_deterministic(event, self.profile, feedback_rules)

        try:
            parsed_result = EnrichmentResult.model_validate(parsed)
        except ValueError:
            return classify_deterministic(event, self.profile, feedback_rules)
        return _apply_source_guardrails(event, parsed_result, self.profile, feedback_rules)

    async def process_raw_event(
        self,
        event: RawEventRecord,
        changed: bool,
    ) -> AttentionItemDTO | None:
        """Process a raw event, skipping LLM re-enrichment when unchanged and already stored."""
        existing = self.db.get_attention_item_by_raw_event(event.id)
        if not changed and existing is not None:
            return existing

        result = await self.enrich_event(event, existing_item=existing)
        payload = event.payload
        text = _extract_text(payload)
        sender = _extract_sender(payload)
        channel_or_context = _extract_channel_or_context(payload)
        priority = is_priority_person(sender, self.profile)

        jira_key_from_payload = str(payload.get("key") or payload.get("jira_key") or "").strip() or None
        jira_status = (
            str(payload.get("status") or "").strip() or None
            if event.source == EventSource.jira
            else None
        )
        git_branch = payload.get("git_branch") or payload.get("branch")
        pr_status = payload.get("pr_status")
        if not pr_status and event.source == EventSource.github:
            state_low = str(payload.get("state") or "").strip().lower()
            ci_low = str(payload.get("ci_status") or "").strip().lower()
            rev_up = str(payload.get("review_decision") or "").strip().upper()
            if state_low == "merged":
                pr_status = "MERGED"
            elif payload.get("failing_checks") or ci_low in {"failure", "error"}:
                pr_status = "CI_FAILING"
            elif rev_up == "CHANGES_REQUESTED":
                pr_status = "CHANGES_REQUESTED"
            elif state_low == "open":
                pr_status = "OPEN"

        # Enrich Slack messages referencing GitHub PRs via `gh pr view` CLI.
        pr_refs = extract_github_pr_refs(text) if event.source == EventSource.slack else []
        replies_text = _extract_replies_text(payload) if event.source == EventSource.slack else ""
        slack_is_self_author = event.source == EventSource.slack and _is_current_user(
            sender or str(payload.get("user_id") or ""), payload, self.profile
        )
        slack_is_self_waiting = (
            event.source == EventSource.slack
            and _is_self_authored_slack_waiting(payload, self.profile)
        )
        slack_pr_url: str | None = None
        slack_pr_branch: str | None = None
        slack_pr_jira_key: str | None = None
        slack_pr_title: str | None = None
        slack_pr_status: str | None = None
        pr_resolved_via_cli = False
        pr_cli_reason: str | None = None
        if pr_refs:
            pr_metas: list[dict[str, Any]] = []
            for ref in pr_refs[:5]:
                meta = await fetch_github_pr_metadata(
                    ref["owner"],
                    ref["repo"],
                    ref["number"],
                    github_login=self.profile.user_handles.github_login,
                    bot_reviewers=self.profile.github.bot_reviewers,
                    host=self.profile.github.host,
                )
                if meta is not None:
                    pr_metas.append(meta)

            is_self_author = _is_current_user(
                sender or str(payload.get("user_id") or ""), payload, self.profile
            )
            if pr_metas:
                all_closed_or_merged = all(
                    m.get("is_closed_or_merged") for m in pr_metas
                )
                not_author = not is_self_author and all(
                    not m.get("is_author") for m in pr_metas
                )
                if all_closed_or_merged:
                    pr_resolved_via_cli = True
                    pr_cli_reason = "All linked PRs are merged or closed on GitHub."
                elif not_author and all(
                    is_pr_review_satisfied(m) for m in pr_metas
                ):
                    pr_resolved_via_cli = True
                    pr_cli_reason = (
                        "PR already approved by you on GitHub."
                        if any(m.get("approved_by_me") for m in pr_metas)
                        else "PR already approved/merged on GitHub."
                    )
                primary_meta = next(
                    (m for m in pr_metas if not is_pr_review_satisfied(m)),
                    pr_metas[0],
                )
                slack_pr_url = primary_meta["url"]
                slack_pr_branch = primary_meta.get("branch")
                slack_pr_jira_key = primary_meta.get("jira_key")
                slack_pr_title = primary_meta.get("title") or None
                slack_pr_status = primary_meta.get("review_decision") or primary_meta.get("state")
                if not is_self_author and not pr_resolved_via_cli:
                    updates: dict[str, Any] = {}
                    if result.category == ItemCategory.PROD_INCIDENT:
                        updates["category"] = ItemCategory.PR_REVIEW_REQUEST
                    if slack_pr_title:
                        summ_low = result.imperative_summary.lower()
                        num_token = f"#{primary_meta['number']}"
                        key_low = (slack_pr_jira_key or "").lower()
                        if num_token not in summ_low and (not key_low or key_low not in summ_low):
                            updates["imperative_summary"] = _truncate(
                                f"Review PR #{primary_meta['number']}: {slack_pr_title}"
                            )
                    if updates:
                        result = result.model_copy(update=updates)
            else:
                slack_pr_url = pr_refs[0]["url"]

        item_id = existing.id if existing is not None else f"item:{event.id}"
        llm_reason = result.mute_or_rank_reason or None
        snoozed_until: str | None = None
        resolved_at: str | None = None
        should_record_ledger = False

        waiting_keywords = [kw.strip().lower() for kw in self.profile.filters.waiting_keywords if kw.strip()]
        text_lower = text.lower()
        is_self_waiting = (
            slack_is_self_waiting
            and (
                bool(payload.get("is_dm"))
                or "?" in text
                or any(kw in text_lower for kw in waiting_keywords)
            )
        )
        is_followup_waiting = (
            event.source == EventSource.slack
            and not slack_is_self_waiting
            and _is_last_reply_by_current_user(payload, self.profile)
            and _is_last_reply_question(payload)
        )
        slack_pr_completed_mark = (
            event.source == EventSource.slack
            and bool(pr_refs)
            and not slack_is_self_waiting
            and _has_completed_mark(payload)
        )
        allow_resolved_by_me = (
            event.source in {EventSource.slack, EventSource.gmail}
            and (
                _has_user_reply(payload, self.profile)
                or slack_pr_completed_mark
                or pr_resolved_via_cli
                or (existing is not None and existing.status == ItemStatus.active)
            )
        )

        if existing is not None and existing.status == ItemStatus.resolved and not (
            event.source == EventSource.claude and changed and result.requires_my_action
        ):
            status = ItemStatus.resolved
            resolved_at = existing.resolved_at or utc_now_iso()
            llm_reason = existing.llm_reason or llm_reason
        elif is_self_waiting or is_followup_waiting:
            status = ItemStatus.waiting_reply
            llm_reason = llm_reason or (
                "Waiting on reply to your follow-up question."
                if is_followup_waiting
                else "Sent by you; waiting on others' reply."
            )
        elif pr_resolved_via_cli:
            status = ItemStatus.resolved
            resolved_at = utc_now_iso()
            should_record_ledger = True
            llm_reason = pr_cli_reason
        elif result.resolved_by_me and allow_resolved_by_me:
            status = ItemStatus.resolved
            resolved_at = utc_now_iso()
            should_record_ledger = (
                _has_user_reply(payload, self.profile)
                or slack_pr_completed_mark
                or (existing is not None and existing.category != ItemCategory.FYI_MUTED)
            )
            llm_reason = llm_reason or "Resolved by your reply."
        elif result.claimed_or_answered_by_other:
            status = ItemStatus.muted
            llm_reason = llm_reason or "Defused: claimed or answered by another teammate."
        elif not result.requires_my_action:
            status = ItemStatus.muted
        elif existing is not None and existing.status in {ItemStatus.snoozed, ItemStatus.waiting_reply}:
            status = existing.status
            snoozed_until = existing.snoozed_until
        else:
            status = ItemStatus.active

        # Prevent muted Slack/Gmail noise from spawning catch-all repo workstreams,
        # while still linking Slack threads that reference an active workstream.
        slack_refs_active_ws = (
            event.source == EventSource.slack
            and status == ItemStatus.muted
            and _references_active_workstream(self.db, text, replies_text)
        )
        should_correlate = (
            status != ItemStatus.muted
            or event.source in {EventSource.jira, EventSource.github}
            or slack_refs_active_ws
        )
        workstream_id: str | None = None
        if should_correlate:
            corr_parts = [
                slack_pr_jira_key or "",
                jira_key_from_payload or "",
                text,
            ]
            corr_text = " ".join(part for part in corr_parts if part).strip()
            candidate_ws_id = correlate_workstream(
                self.db,
                self.profile,
                text=corr_text,
                extra_text=replies_text or None,
                repo_path=payload.get("repo_path") or payload.get("cwd"),
                git_branch=slack_pr_branch or git_branch,
                pr_url=slack_pr_url or payload.get("pr_url") or (event.deep_link if event.source == EventSource.github else None),
                jira_key_hint=slack_pr_jira_key or jira_key_from_payload or result.workstream_key_hint,
                jira_status=jira_status,
                title_hint=slack_pr_title or payload.get("title") or payload.get("summary") or result.imperative_summary,
                pr_status=slack_pr_status or pr_status,
                uncommitted_diff_stat=payload.get("uncommitted_diff_stat") or payload.get("diff_stat"),
                prefer_active_hint=(event.source in {EventSource.slack, EventSource.gmail}),
            )
            if status == ItemStatus.muted and slack_refs_active_ws and candidate_ws_id is not None:
                linked_ws = self.db.get_workstream(candidate_ws_id)
                if linked_ws is not None and linked_ws.status != "resolved":
                    workstream_id = candidate_ws_id
            else:
                workstream_id = candidate_ws_id
        if workstream_id is None:
            workstream_id = payload.get("workstream_id") or (existing.workstream_id if existing else None)

        # Keep self-authored Slack threads with teammate replies visible on active workstreams.
        if (
            event.source == EventSource.slack
            and slack_is_self_author
            and _has_other_reply(payload, self.profile)
            and status == ItemStatus.muted
            and not result.resolved_by_me
            and workstream_id is not None
        ):
            linked_ws = self.db.get_workstream(workstream_id)
            if linked_ws is not None and linked_ws.status != "resolved":
                status = ItemStatus.waiting_reply
                llm_reason = llm_reason or "Your thread with teammate replies on active workstream."

        saved = self.db.upsert_attention_item(
            item_id=item_id,
            raw_event_id=event.id,
            workstream_id=workstream_id,
            status=status,
            category=result.category,
            effort_bucket=result.effort_bucket,
            urgency=result.urgency,
            imperative_summary=result.imperative_summary,
            llm_reason=llm_reason,
            sender=sender,
            channel_or_context=channel_or_context,
            is_priority_person=priority,
            snoozed_until=snoozed_until,
            resolved_at=resolved_at,
        )

        if should_record_ledger:
            existing_ledger = self.db.list_shadow_ledger(limit=500)
            already_logged = any(entry.item_id == saved.id for entry in existing_ledger)
            if not already_logged:
                self.db.add_shadow_ledger_entry(
                    item_id=saved.id,
                    source=saved.source,
                    category=saved.category,
                    summary=saved.imperative_summary,
                    deep_link=saved.deep_link,
                    completed_at=resolved_at,
                )

        if event.source in {EventSource.github, EventSource.jira}:
            auto_resolve_completed_workstreams(self.db)

        return saved

    async def match_topic_with_llm(
        self,
        *,
        subject_type: str,
        subject: dict[str, Any],
        candidate_topics: Sequence[dict[str, Any]],
    ) -> TopicMatchResult:
        """Use the configured local LLM to match a Claude session or Slack message to an active topic."""
        if not candidate_topics:
            return TopicMatchResult(
                workstream_id=None,
                confidence="low",
                reason="No active topics.",
                succeeded=True,
            )

        topic_by_id: dict[str, str] = {}
        topic_by_jira: dict[str, str] = {}
        topic_dict_by_id: dict[str, dict[str, Any]] = {}
        rendered_topics: list[str] = []
        for topic in candidate_topics:
            tid = str(topic.get("id") or "").strip()
            if not tid:
                continue
            topic_by_id[tid] = tid
            topic_dict_by_id[tid] = topic
            jkey = str(topic.get("jira_key") or "").strip()
            if jkey:
                topic_by_jira[jkey.upper()] = tid
            summary_bits = [f"id={tid}"]
            if jkey:
                summary_bits.append(f"jira_key={jkey}")
            summary_bits.append(f"title={topic.get('title') or ''}")
            if topic.get("jira_status"):
                summary_bits.append(f"status={topic['jira_status']}")
            if topic.get("repo"):
                summary_bits.append(f"repo={topic['repo']}")
            if topic.get("git_branch"):
                summary_bits.append(f"branch={topic['git_branch']}")
            if topic.get("recent_items"):
                summary_bits.append("items=" + " | ".join(topic["recent_items"][:3]))
            rendered_topics.append("- " + "; ".join(summary_bits))

        system_prompt = (
            "You strictly decide whether engineering activity (a Claude coding session or a Slack thread) "
            "belongs to one of the CURRENT active tickets/topics.\n"
            "Most inputs are NOT related — default to workstream_id=null.\n"
            "Respond ONLY with a single JSON object:\n"
            "{\n"
            '  "workstream_id": string | null,\n'
            '  "confidence": "high" | "medium" | "low",\n'
            '  "evidence": string,\n'
            '  "reason": string\n'
            "}\n\n"
            "Rules:\n"
            "- Only return a workstream_id when the subject explicitly works on the SAME bug, feature, or investigation.\n"
            "- Do NOT copy or paraphrase candidate topic titles into reason unless the subject itself mentions those exact concepts.\n"
            "- Quote exact matching words from the subject in 'evidence'.\n"
            "- A Slack thread mentioning an older/fixed bug can belong to a CURRENT active ticket investigating the same issue.\n"
            "- If the subject is about a different ticket, generic debugging/ELK/Sentry lookup, or unrelated work, return workstream_id=null, confidence='low', evidence='', reason='Not related'.\n"
            "- Only use an exact workstream_id from the candidate list below. Return JSON only."
        )
        user_payload = {
            "subject_type": subject_type,
            "subject": subject,
            "candidate_topics": rendered_topics,
        }
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ]

        raw_content = await chat_json(self.profile.llm, messages)
        if raw_content is None:
            return TopicMatchResult(None, "low", "LLM unavailable", succeeded=False)

        parsed = _extract_json_object(raw_content)
        if parsed is None:
            return TopicMatchResult(None, "low", "Unparseable LLM JSON", succeeded=False)

        raw_ws_id = parsed.get("workstream_id")
        confidence = str(parsed.get("confidence") or "low").strip().lower()
        reason = _truncate(str(parsed.get("reason") or ""), limit=160)

        resolved_ws_id: str | None = None
        if isinstance(raw_ws_id, str) and raw_ws_id.strip():
            candidate = raw_ws_id.strip()
            if candidate in topic_by_id:
                resolved_ws_id = topic_by_id[candidate]
            elif candidate.upper() in topic_by_jira:
                resolved_ws_id = topic_by_jira[candidate.upper()]

        if resolved_ws_id is None or confidence != "high":
            return TopicMatchResult(
                workstream_id=None,
                confidence=confidence or "low",
                reason=reason or "Not related.",
                succeeded=True,
            )

        subject_text = " ".join(str(v) for v in subject.values() if v)
        matched_topic = topic_dict_by_id.get(resolved_ws_id)
        if matched_topic is not None and not _has_domain_overlap(
            subject_text, matched_topic, self.profile.filters.extra_stopwords
        ):
            return TopicMatchResult(
                workstream_id=None,
                confidence="low",
                reason="Rejected: no shared domain terms.",
                succeeded=True,
            )

        return TopicMatchResult(
            workstream_id=resolved_ws_id,
            confidence=confidence,
            reason=reason or "Matched active topic.",
            succeeded=True,
        )


def _session_subject_text(sess: Any, transcript_title: str | None = None) -> str:
    return " ".join(
        filter(
            None,
            [
                transcript_title,
                sess.last_summary,
                sess.cwd,
            ],
        )
    )


def repair_stale_topic_links(
    db: Database,
    profile: ProfileConfig | None = None,
) -> int:
    """Unlink bad/hallucinated Claude session links and archive empty phantom workstreams."""
    all_ws = {ws.id: ws for ws in db.list_workstreams(include_resolved=True)}
    active_items = db.list_attention_items(
        statuses=[ItemStatus.active, ItemStatus.held, ItemStatus.waiting_reply, ItemStatus.snoozed]
    )
    items_by_ws: dict[str, list[AttentionItemDTO]] = {}
    open_claude_items: list[AttentionItemDTO] = []
    for it in active_items:
        if it.workstream_id:
            items_by_ws.setdefault(it.workstream_id, []).append(it)
        if it.source == EventSource.claude:
            open_claude_items.append(it)

    unlinked_count = 0
    for entry in db.list_claude_sessions_with_match_info():
        sess = entry["session"]
        reason = entry["topic_match_reason"]
        ws_id = sess.workstream_id
        if not ws_id:
            continue

        ws = all_ws.get(ws_id)
        should_unlink = False

        if ws is None or ws.status == "resolved" or not _is_real_workstream(ws):
            should_unlink = True
        else:
            ws_jira_set = {ws.jira_key.upper()} if ws.jira_key else set()
            topic_dict = {
                "title": ws.title,
                "recent_items": [it.imperative_summary for it in items_by_ws.get(ws.id, [])[:3]],
            }
            transcript_title = _lookup_claude_transcript_title(
                sess.session_id,
                projects_dir=profile.claude.projects_dir if profile is not None else None,
            )
            subj_text = _session_subject_text(sess, transcript_title)

            if _has_conflicting_ticket_key(sess.last_summary, ws_jira_set):
                should_unlink = True
            elif reason and not _has_domain_overlap(subj_text, topic_dict):
                should_unlink = True
            elif (
                _has_conflicting_ticket_key(sess.git_branch, ws_jira_set)
                and not _has_domain_overlap(subj_text, topic_dict)
            ):
                should_unlink = True

        if should_unlink:
            db.clear_claude_session_topic_match(sess.session_id)
            prefix = f"claude:{sess.session_id}:"
            for it in open_claude_items:
                if it.raw_event_id.startswith(prefix) and it.workstream_id == ws_id:
                    db.link_item_workstream(it.id, None)
            unlinked_count += 1

    archived = cleanup_muted_only_repo_workstreams(db)
    return unlinked_count + len(archived)


async def reconcile_claude_session_topics(
    db: Database,
    profile: ProfileConfig,
    enricher: Enricher,
    *,
    session_ids: Sequence[str] | None = None,
    max_sessions: int = 5,
    max_age_hours: float = 6.0,
) -> int:
    """Match recent unlinked Claude sessions against active topics via local LLM with strict guards & caching."""
    _ = profile
    candidate_topics = build_active_topics_context(db, real_only=True)
    if not candidate_topics:
        return 0

    active_ws_ids = {t["id"] for t in candidate_topics}
    active_jira_keys = {
        str(t["jira_key"]).upper() for t in candidate_topics if t.get("jira_key")
    }
    now_utc = datetime.now(UTC)
    target_ids = set(session_ids) if session_ids is not None else None

    eligible = []
    for sess in db.list_claude_sessions():
        if target_ids is not None and sess.session_id not in target_ids:
            continue
        if sess.workstream_id and sess.workstream_id in active_ws_ids:
            continue
        if not (sess.last_summary or sess.cwd):
            continue
        if target_ids is None:
            updated_dt = parse_iso_utc(sess.updated_at)
            if updated_dt is not None:
                age_hours = (now_utc - updated_dt).total_seconds() / 3600.0
                if age_hours > max_age_hours:
                    continue
        eligible.append(sess)

    if not eligible:
        return 0

    open_claude_items = [
        it
        for it in db.list_attention_items(
            statuses=[ItemStatus.active, ItemStatus.held, ItemStatus.waiting_reply, ItemStatus.snoozed]
        )
        if it.source == EventSource.claude
    ]

    llm_calls = 0
    changed_count = 0
    for sess in eligible:
        if llm_calls >= max_sessions:
            break
        transcript_title = _lookup_claude_transcript_title(
            sess.session_id,
            projects_dir=profile.claude.projects_dir,
        )
        match_hash = compute_topic_match_hash(
            [sess.session_id, sess.cwd, sess.git_branch, transcript_title, sess.last_summary],
            candidate_topics,
        )
        if db.get_claude_session_topic_match_hash(sess.session_id) == match_hash:
            continue

        # Deterministic guard 1: conflicting ticket key in session title/summary.
        conflict_summary = _has_conflicting_ticket_key(
            f"{transcript_title or ''} {sess.last_summary or ''}",
            active_jira_keys,
        )
        if conflict_summary:
            db.update_claude_session_topic_match(
                sess.session_id,
                workstream_id=None,
                topic_match_hash=match_hash,
                topic_match_reason=f"References non-active ticket {conflict_summary}.",
                update_workstream=False,
            )
            continue

        subj_text = _session_subject_text(sess, transcript_title)
        overlapping_topics = [
            t
            for t in candidate_topics
            if _has_domain_overlap(subj_text, t, profile.filters.extra_stopwords)
        ]

        # Deterministic guard 2: conflicting branch key with zero domain overlap.
        conflict_branch = _has_conflicting_ticket_key(sess.git_branch, active_jira_keys)
        if conflict_branch and not overlapping_topics:
            db.update_claude_session_topic_match(
                sess.session_id,
                workstream_id=None,
                topic_match_hash=match_hash,
                topic_match_reason=f"Branch references non-active ticket {conflict_branch}.",
                update_workstream=False,
            )
            continue

        # Deterministic guard 3: require at least one shared domain token before invoking LLM.
        if not overlapping_topics:
            db.update_claude_session_topic_match(
                sess.session_id,
                workstream_id=None,
                topic_match_hash=match_hash,
                topic_match_reason="No domain overlap with active topics.",
                update_workstream=False,
            )
            continue

        llm_calls += 1
        effective_summary = (
            f"{transcript_title} — {sess.last_summary}"
            if transcript_title and sess.last_summary and transcript_title.lower() not in sess.last_summary.lower()
            else (transcript_title or sess.last_summary)
        )
        res = await enricher.match_topic_with_llm(
            subject_type="claude_session",
            subject={
                "repo": sess.repo_name,
                "cwd": sess.cwd,
                "git_branch": sess.git_branch,
                "summary": effective_summary,
                "diff_stat": sess.diff_stat,
            },
            candidate_topics=overlapping_topics,
        )
        if not res.succeeded:
            continue

        db.update_claude_session_topic_match(
            sess.session_id,
            workstream_id=res.workstream_id,
            topic_match_hash=match_hash,
            topic_match_reason=res.reason,
            update_workstream=res.workstream_id is not None,
        )
        if res.workstream_id is not None:
            prefix = f"claude:{sess.session_id}:"
            for it in open_claude_items:
                if it.raw_event_id.startswith(prefix):
                    db.link_item_workstream(it.id, res.workstream_id)
            changed_count += 1

    return changed_count


async def reconcile_slack_topics_with_llm(
    db: Database,
    profile: ProfileConfig,
    enricher: Enricher,
    *,
    max_items: int = 10,
) -> int:
    """Re-match open unlinked or phantom-linked Slack items against active real topics via local LLM."""
    _ = profile
    real_topics = build_active_topics_context(db, real_only=True)
    if not real_topics:
        return 0

    ws_by_id = {ws.id: ws for ws in db.list_workstreams(include_resolved=False)}
    open_items = db.list_attention_items(
        statuses=[ItemStatus.active, ItemStatus.held, ItemStatus.waiting_reply]
    )

    llm_calls = 0
    changed_count = 0
    for item in open_items:
        if llm_calls >= max_items:
            break
        if item.source != EventSource.slack:
            continue
        current_ws = ws_by_id.get(item.workstream_id) if item.workstream_id else None
        is_phantom = current_ws is not None and not _is_real_workstream(current_ws)
        if item.workstream_id is not None and not is_phantom:
            continue

        candidate_topics = [t for t in real_topics if t["id"] != item.workstream_id]
        if not candidate_topics:
            continue

        raw = db.get_raw_event(item.raw_event_id)
        if raw is None:
            continue
        text = _extract_text(raw.payload)
        replies_excerpt = _extract_replies_text(raw.payload)
        match_hash = compute_topic_match_hash(
            [item.id, item.imperative_summary, text[:600], replies_excerpt[:400]],
            candidate_topics,
        )
        if db.get_item_topic_match_hash(item.id) == match_hash:
            continue

        llm_calls += 1
        res = await enricher.match_topic_with_llm(
            subject_type="slack_message",
            subject={
                "channel": item.channel_or_context,
                "sender": item.sender,
                "summary": item.imperative_summary,
                "text": text[:1000],
                "replies": replies_excerpt[:600],
            },
            candidate_topics=candidate_topics,
        )
        if not res.succeeded:
            continue

        db.update_item_topic_match(
            item.id,
            workstream_id=res.workstream_id,
            topic_match_hash=match_hash,
            update_workstream=res.workstream_id is not None,
        )
        if res.workstream_id is not None:
            changed_count += 1

    if changed_count > 0:
        cleanup_muted_only_repo_workstreams(db)

    return changed_count


async def reconcile_slack_pr_items(db: Database, profile: ProfileConfig) -> int:
    """Reconcile open Slack PR items via completed marks and `gh pr view` CLI, fix false incidents, and clean up noise workstreams."""
    open_items = db.list_attention_items(
        statuses=[ItemStatus.active, ItemStatus.held, ItemStatus.snoozed, ItemStatus.waiting_reply]
    )
    updated_count = 0
    now = utc_now_iso()

    for item in open_items:
        if item.source != EventSource.slack:
            continue
        raw = db.get_raw_event(item.raw_event_id)
        if raw is None:
            continue
        payload = raw.payload
        text = _extract_text(payload)
        sender = _extract_sender(payload)
        is_self_author = _is_current_user(
            sender or str(payload.get("user_id") or ""), payload, profile
        )
        pr_refs = extract_github_pr_refs(text)

        # Pass 0: Auto-resolve open Slack items where the user sent the final reply (or move follow-up questions to waiting_reply).
        if item.status in {ItemStatus.active, ItemStatus.held, ItemStatus.snoozed}:
            if _is_user_reply_resolved(payload, profile):
                db.update_item_status(
                    item.id,
                    ItemStatus.resolved,
                    resolved_at=now,
                    llm_reason="Resolved: you sent the final reply in this thread.",
                )
                existing_ledger = db.list_shadow_ledger(limit=500)
                if not any(entry.item_id == item.id for entry in existing_ledger):
                    db.add_shadow_ledger_entry(
                        item_id=item.id,
                        source=item.source,
                        category=item.category,
                        summary=item.imperative_summary,
                        deep_link=item.deep_link,
                        completed_at=now,
                    )
                updated_count += 1
                continue
            if (
                not _is_self_authored_slack_waiting(payload, profile)
                and _is_last_reply_by_current_user(payload, profile)
                and _is_last_reply_question(payload)
            ):
                db.update_item_status(
                    item.id,
                    ItemStatus.waiting_reply,
                    llm_reason="Waiting on reply to your follow-up question.",
                )
                updated_count += 1
                continue

        # Pass A: Reclassify legacy non-incident Slack items mislabeled as PROD_INCIDENT.
        if not pr_refs and item.category == ItemCategory.PROD_INCIDENT:
            haystack = " ".join([text, sender or "", item.channel_or_context or ""])
            if not _has_incident_signal(haystack):
                new_cat = (
                    ItemCategory.TEAM_ASK_UNCLAIMED
                    if _matches_team_tag(text, profile.team_tags)
                    else ItemCategory.DIRECT_ASK
                )
                db.upsert_attention_item(
                    item_id=item.id,
                    raw_event_id=item.raw_event_id,
                    workstream_id=item.workstream_id,
                    status=item.status,
                    category=new_cat,
                    effort_bucket=item.effort_bucket,
                    urgency=min(item.urgency, 1),
                    imperative_summary=item.imperative_summary,
                    llm_reason="Reclassified non-incident Slack message.",
                    sender=item.sender,
                    channel_or_context=item.channel_or_context,
                    is_priority_person=item.is_priority_person,
                    snoozed_until=item.snoozed_until,
                    resolved_at=item.resolved_at,
                )
                updated_count += 1
            continue

        if not pr_refs:
            continue

        # Pass B: Reconcile Slack PR threads (including self-authored merged PR posts).
        resolved_reason: str | None = None
        if not is_self_author and _has_completed_mark(payload):
            resolved_reason = "PR review request marked completed (✅) on Slack."
        else:
            pr_metas: list[dict[str, Any]] = []
            for ref in pr_refs[:5]:
                meta = await fetch_github_pr_metadata(
                    ref["owner"],
                    ref["repo"],
                    ref["number"],
                    github_login=profile.user_handles.github_login,
                    bot_reviewers=profile.github.bot_reviewers,
                    host=profile.github.host,
                )
                if meta is not None:
                    pr_metas.append(meta)

            if pr_metas:
                all_closed_or_merged = all(
                    m.get("is_closed_or_merged") for m in pr_metas
                )
                not_author = not is_self_author and all(
                    not m.get("is_author") for m in pr_metas
                )
                if all_closed_or_merged:
                    resolved_reason = "All linked PRs are merged or closed on GitHub."
                elif not_author and all(is_pr_review_satisfied(m) for m in pr_metas):
                    resolved_reason = (
                        "PR already approved by you on GitHub."
                        if any(m.get("approved_by_me") for m in pr_metas)
                        else "PR already approved/merged on GitHub."
                    )
                elif not is_self_author:
                    primary = next(
                        (m for m in pr_metas if not is_pr_review_satisfied(m)),
                        pr_metas[0],
                    )
                    jira_key = primary.get("jira_key")
                    corr_text = f"{jira_key} {text}".strip() if jira_key else text
                    new_ws_id = correlate_workstream(
                        db,
                        profile,
                        text=corr_text,
                        git_branch=primary.get("branch"),
                        pr_url=primary["url"],
                        jira_key_hint=jira_key,
                        title_hint=primary.get("title") or item.imperative_summary,
                        pr_status=primary.get("review_decision") or primary.get("state"),
                    )
                    new_summary = item.imperative_summary
                    if primary.get("title"):
                        summ_low = new_summary.lower()
                        num_token = f"#{primary['number']}"
                        key_low = (jira_key or "").lower()
                        if num_token not in summ_low and (not key_low or key_low not in summ_low):
                            new_summary = _truncate(f"Review PR #{primary['number']}: {primary['title']}")
                    if (
                        item.category == ItemCategory.PROD_INCIDENT
                        or new_summary != item.imperative_summary
                        or (new_ws_id and new_ws_id != item.workstream_id)
                    ):
                        db.upsert_attention_item(
                            item_id=item.id,
                            raw_event_id=item.raw_event_id,
                            workstream_id=new_ws_id or item.workstream_id,
                            status=item.status,
                            category=ItemCategory.PR_REVIEW_REQUEST,
                            effort_bucket=item.effort_bucket,
                            urgency=item.urgency,
                            imperative_summary=new_summary,
                            llm_reason="PR review request synced from GitHub.",
                            sender=item.sender,
                            channel_or_context=item.channel_or_context,
                            is_priority_person=item.is_priority_person,
                            snoozed_until=item.snoozed_until,
                            resolved_at=item.resolved_at,
                        )
                        updated_count += 1
            elif is_self_author and _has_completed_mark(payload) and _has_user_reply(payload, profile):
                resolved_reason = "Self-authored PR thread marked completed (✅) on Slack."

        if resolved_reason:
            resolved_cat = (
                ItemCategory.PR_ACTION if is_self_author else ItemCategory.PR_REVIEW_REQUEST
            )
            db.update_item_status(
                item.id,
                ItemStatus.resolved,
                resolved_at=now,
                category=resolved_cat,
                llm_reason=resolved_reason,
            )
            existing_ledger = db.list_shadow_ledger(limit=500)
            if not any(entry.item_id == item.id for entry in existing_ledger):
                db.add_shadow_ledger_entry(
                    item_id=item.id,
                    source=item.source,
                    category=resolved_cat,
                    summary=item.imperative_summary,
                    deep_link=item.deep_link,
                    completed_at=now,
                )
            updated_count += 1

    # Pass C: Link unlinked Slack items via reply Jira keys or transitive Slack archive refs.
    unlinked_candidates = db.list_attention_items(
        statuses=[
            ItemStatus.active,
            ItemStatus.held,
            ItemStatus.snoozed,
            ItemStatus.waiting_reply,
            ItemStatus.muted,
        ]
    )
    active_ws_ids = {ws.id for ws in db.list_workstreams(include_resolved=False)}
    for item in unlinked_candidates:
        if item.source != EventSource.slack or item.workstream_id is not None:
            continue
        raw = db.get_raw_event(item.raw_event_id)
        if raw is None:
            continue
        payload = raw.payload
        text = _extract_text(payload)
        replies_text = _extract_replies_text(payload)
        if item.status == ItemStatus.muted and not _references_active_workstream(db, text, replies_text):
            continue
        new_ws_id = correlate_workstream(
            db,
            profile,
            text=text,
            extra_text=replies_text or None,
            allow_fuzzy_service_match=False,
        )
        if not new_ws_id:
            continue
        if item.status == ItemStatus.muted and new_ws_id not in active_ws_ids:
            continue
        sender = _extract_sender(payload)
        is_self_author = _is_current_user(
            sender or str(payload.get("user_id") or ""), payload, profile
        )
        new_status = item.status
        new_reason = item.llm_reason
        if (
            item.status == ItemStatus.muted
            and is_self_author
            and _has_other_reply(payload, profile)
            and new_ws_id in active_ws_ids
        ):
            new_status = ItemStatus.waiting_reply
            new_reason = new_reason or "Your thread with teammate replies on active workstream."
        db.upsert_attention_item(
            item_id=item.id,
            raw_event_id=item.raw_event_id,
            workstream_id=new_ws_id,
            status=new_status,
            category=item.category,
            effort_bucket=item.effort_bucket,
            urgency=item.urgency,
            imperative_summary=item.imperative_summary,
            llm_reason=new_reason,
            sender=item.sender,
            channel_or_context=item.channel_or_context,
            is_priority_person=item.is_priority_person,
            snoozed_until=item.snoozed_until,
            resolved_at=item.resolved_at,
        )
        updated_count += 1

    auto_resolve_completed_workstreams(db)
    cleanup_muted_only_repo_workstreams(db)
    return updated_count
