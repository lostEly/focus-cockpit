"""Section 5.4 priority ranking engine and FOCUS/TRIAGE mode transitions."""

from __future__ import annotations

import math
from datetime import UTC, datetime

from focus_cockpit.correlator import parse_iso_utc
from focus_cockpit.db import Database
from focus_cockpit.models import (
    AttentionItemDTO,
    ClaudeSessionDTO,
    ClaudeSessionState,
    EffortBucket,
    ItemCategory,
    ItemStatus,
    OperatingMode,
    ScoreBreakdown,
    WorkstreamDTO,
    WorkstreamPriorityTier,
)

BASE_WEIGHTS: dict[ItemCategory, float] = {
    ItemCategory.PROD_INCIDENT: 100.0,
    ItemCategory.AGENT_BLOCKED: 90.0,
    ItemCategory.PR_ACTION: 65.0,
    ItemCategory.DIRECT_ASK: 55.0,
    ItemCategory.TEAM_ASK_UNCLAIMED: 45.0,
    ItemCategory.PR_REVIEW_REQUEST: 40.0,
    ItemCategory.PLANNED_TICKET: 30.0,
    ItemCategory.FYI_MUTED: 0.0,
}

PRIORITY_DIRECT_ASK_WEIGHT = 75.0
URGENCY_MULTIPLIER = 15.0
AGING_CAP = 25.0
AGING_HORIZON_MINUTES = 240.0
WORKSTREAM_AFFINITY_BONUS = 35.0
FOCUS_HOLD_PENALTY = -60.0
TRIAGE_QUICK_WIN_BONUS = 30.0

HOLDABLE_CATEGORIES = frozenset(
    {
        ItemCategory.DIRECT_ASK,
        ItemCategory.TEAM_ASK_UNCLAIMED,
        ItemCategory.PR_REVIEW_REQUEST,
    }
)

QUICK_WIN_EFFORTS = frozenset(
    {
        EffortBucket.MICRO_2M,
        EffortBucket.SHORT_15M,
    }
)


def _is_focus_match(item: AttentionItemDTO, pinned_focus_id: str | None) -> bool:
    return bool(pinned_focus_id and item.workstream_id and item.workstream_id == pinned_focus_id)


def _should_hold_in_focus(item: AttentionItemDTO, pinned_focus_id: str | None) -> bool:
    return (
        not _is_focus_match(item, pinned_focus_id)
        and item.category in HOLDABLE_CATEGORIES
        and item.urgency < 2
    )


def compute_score(
    item: AttentionItemDTO,
    mode: OperatingMode,
    pinned_focus_id: str | None = None,
    now: datetime | None = None,
) -> tuple[float, ScoreBreakdown]:
    """Compute the Section 5.4 priority score and component breakdown for an item."""
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)

    if item.category == ItemCategory.DIRECT_ASK and item.is_priority_person:
        base = PRIORITY_DIRECT_ASK_WEIGHT
    else:
        base = BASE_WEIGHTS.get(item.category, 0.0)

    clamped_urgency = max(0, min(3, int(item.urgency)))
    urgency_pts = URGENCY_MULTIPLIER * clamped_urgency

    created_dt = parse_iso_utc(item.created_at)
    wait_minutes = (current - created_dt).total_seconds() / 60.0 if created_dt is not None else 0.0
    aging = min(
        AGING_CAP,
        AGING_CAP * math.log1p(max(0.0, wait_minutes)) / math.log1p(AGING_HORIZON_MINUTES),
    )

    affinity = WORKSTREAM_AFFINITY_BONUS if _is_focus_match(item, pinned_focus_id) else 0.0

    mode_mod = 0.0
    if mode == OperatingMode.FOCUS and _should_hold_in_focus(item, pinned_focus_id):
        mode_mod = FOCUS_HOLD_PENALTY
    elif mode == OperatingMode.TRIAGE and item.effort_bucket in QUICK_WIN_EFFORTS:
        mode_mod = TRIAGE_QUICK_WIN_BONUS

    total = base + urgency_pts + aging + affinity + mode_mod
    breakdown = ScoreBreakdown(
        base=base,
        urgency=urgency_pts,
        aging=aging,
        affinity=affinity,
        mode=mode_mod,
        total=total,
    )
    return total, breakdown


def rank_all(
    db: Database,
    mode: OperatingMode | None = None,
    now: datetime | None = None,
) -> list[AttentionItemDTO]:
    """Wake expired snoozes, apply FOCUS/TRIAGE transitions, persist scores, and return sorted active items."""
    current = now if now is not None else datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)

    if mode is None:
        raw_mode = db.get_app_state("operating_mode", OperatingMode.FOCUS.value)
        try:
            active_mode = OperatingMode(raw_mode)
        except ValueError:
            active_mode = OperatingMode.FOCUS
    else:
        active_mode = mode

    workstreams = db.list_workstreams()
    pinned_focus_id = next((ws.id for ws in workstreams if ws.is_pinned_focus), None)

    items = db.list_attention_items()
    for item in items:
        if item.status == ItemStatus.snoozed and item.snoozed_until:
            wake_at = parse_iso_utc(item.snoozed_until)
            if wake_at is not None and wake_at <= current:
                updated = db.update_item_status(item.id, ItemStatus.active, snoozed_until=None)
                if updated is not None:
                    item = updated

        if active_mode == OperatingMode.FOCUS:
            if item.status == ItemStatus.active and _should_hold_in_focus(item, pinned_focus_id):
                updated = db.update_item_status(item.id, ItemStatus.held)
                if updated is not None:
                    item = updated
            elif item.status == ItemStatus.held and not _should_hold_in_focus(item, pinned_focus_id):
                updated = db.update_item_status(item.id, ItemStatus.active)
                if updated is not None:
                    item = updated
        elif active_mode == OperatingMode.TRIAGE:
            if item.status == ItemStatus.held:
                updated = db.update_item_status(item.id, ItemStatus.active)
                if updated is not None:
                    item = updated

        score, breakdown = compute_score(item, active_mode, pinned_focus_id, current)
        db.update_item_score(item.id, score, breakdown)

    active_items = db.list_attention_items(statuses=[ItemStatus.active])
    active_items.sort(key=lambda it: (-it.priority_score, it.created_at))
    return active_items


_CODE_REVIEW_STATUSES = frozenset(
    {"code review", "in review", "pr review", "review"}
)
_IN_PROGRESS_STATUSES = frozenset(
    {"in progress", "in development", "development", "reopened", "blocked"}
)
_TODO_STATUSES = frozenset(
    {
        "to do",
        "todo",
        "open",
        "selected for development",
        "ready for dev",
        "ready for development",
        "backlog",
        "triage",
        "sprint candidate",
        "sprint candidates",
    }
)


def compute_workstream_priority(
    ws: WorkstreamDTO,
    items: list[AttentionItemDTO],
    sessions: list[ClaudeSessionDTO],
) -> tuple[float, WorkstreamPriorityTier]:
    """Compute priority score and semantic tier (Code Review / In Progress > To Do, with manual override)."""
    active_items = [it for it in items if it.status == ItemStatus.active]
    max_item_score = max((it.priority_score for it in active_items), default=0.0)
    max_urgency = max((it.urgency for it in active_items), default=0)
    has_incident = any(it.category == ItemCategory.PROD_INCIDENT for it in active_items)
    has_blocked_agent = any(
        s.state in {ClaudeSessionState.WAITING_APPROVAL, ClaudeSessionState.WAITING_INPUT}
        for s in sessions
    ) or any(
        it.category == ItemCategory.AGENT_BLOCKED and not it.raw_event_id.endswith(":ready")
        for it in active_items
    )
    has_ready_agent = any(s.state == ClaudeSessionState.READY for s in sessions) or any(
        it.category == ItemCategory.AGENT_BLOCKED and it.raw_event_id.endswith(":ready")
        for it in active_items
    )
    pr_low = (ws.pr_status or "").strip().lower()
    has_pr_error = any(tok in pr_low for tok in ("fail", "error", "changes", "conflict"))
    has_pr_action = any(it.category == ItemCategory.PR_ACTION for it in active_items)
    has_open_pr = pr_low in {"open", "pending", "approved"} or (
        bool(ws.pr_url) and pr_low not in {"merged", "closed"}
    )
    has_priority_person = any(it.is_priority_person for it in active_items)

    jira_low = (ws.jira_status or "").strip().lower()
    is_code_review = jira_low in _CODE_REVIEW_STATUSES
    is_in_progress = jira_low in _IN_PROGRESS_STATUSES
    is_todo = jira_low in _TODO_STATUSES

    tier: WorkstreamPriorityTier
    if has_incident or has_blocked_agent or has_pr_error or max_urgency >= 3:
        tier = "critical"
    elif (
        ws.is_pinned_focus
        or is_code_review
        or is_in_progress
        or has_pr_action
        or has_open_pr
        or has_ready_agent
        or has_priority_person
        or ws.is_stale
        or (not is_todo and (max_urgency >= 2 or max_item_score >= 100.0))
    ):
        tier = "high"
    elif (
        bool(active_items)
        or is_todo
        or any(s.state == ClaudeSessionState.RUNNING for s in sessions)
    ):
        tier = "normal"
    else:
        tier = "low"

    if ws.priority_override in {"critical", "high", "normal", "low"}:
        tier = ws.priority_override

    tier_base = {
        "critical": 300.0,
        "high": 200.0,
        "normal": 100.0,
        "low": 0.0,
    }[tier]
    stage_bonus = (
        30.0
        if is_code_review
        else (22.0 if is_in_progress else (0.0 if is_todo else 10.0))
    )
    open_pr_bonus = 15.0 if has_open_pr else 0.0
    override_bonus = 20.0 if ws.priority_override in {"critical", "high"} else 0.0
    score = (
        tier_base
        + stage_bonus
        + open_pr_bonus
        + override_bonus
        + (40.0 if ws.is_pinned_focus else 0.0)
        + (25.0 if has_incident else 0.0)
        + (20.0 if has_blocked_agent else 0.0)
        + (15.0 if has_pr_error else 0.0)
        + (10.0 if ws.is_stale else 0.0)
        + min(max_item_score, 150.0) * 0.25
    )
    return round(score, 2), tier
