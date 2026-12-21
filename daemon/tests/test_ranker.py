"""Tests for Section 5.4 priority ranking formula and FOCUS/TRIAGE transitions."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from focus_cockpit.db import Database
from focus_cockpit.models import (
    AttentionItemDTO,
    EffortBucket,
    EventSource,
    ItemCategory,
    ItemStatus,
    OperatingMode,
)
from focus_cockpit.ranker import compute_score, rank_all

NOW = datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _make_item(
    *,
    item_id: str = "item-1",
    category: ItemCategory = ItemCategory.DIRECT_ASK,
    effort: EffortBucket = EffortBucket.SHORT_15M,
    urgency: int = 0,
    is_priority_person: bool = False,
    workstream_id: str | None = None,
    status: ItemStatus = ItemStatus.active,
    created_at: datetime = NOW,
    snoozed_until: str | None = None,
) -> AttentionItemDTO:
    return AttentionItemDTO(
        id=item_id,
        raw_event_id=f"raw:{item_id}",
        source=EventSource.slack,
        workstream_id=workstream_id,
        status=status,
        category=category,
        effort_bucket=effort,
        urgency=urgency,
        imperative_summary=f"Summary for {item_id}",
        is_priority_person=is_priority_person,
        created_at=_iso(created_at),
        snoozed_until=snoozed_until,
    )


def _insert_item(db: Database, item: AttentionItemDTO) -> AttentionItemDTO:
    db.upsert_raw_event(
        event_id=item.raw_event_id,
        source=item.source,
        external_ref=item.id,
        payload={"text": item.imperative_summary},
        content_hash=f"hash-{item.id}",
        ingested_at=item.created_at,
    )
    return db.upsert_attention_item(
        item_id=item.id,
        raw_event_id=item.raw_event_id,
        workstream_id=item.workstream_id,
        status=item.status,
        category=item.category,
        effort_bucket=item.effort_bucket,
        urgency=item.urgency,
        imperative_summary=item.imperative_summary,
        is_priority_person=item.is_priority_person,
        created_at=item.created_at,
        snoozed_until=item.snoozed_until,
    )


@pytest.mark.parametrize(
    ("category", "is_priority", "expected_base"),
    [
        (ItemCategory.PROD_INCIDENT, False, 100.0),
        (ItemCategory.AGENT_BLOCKED, False, 90.0),
        (ItemCategory.DIRECT_ASK, True, 75.0),
        (ItemCategory.PR_ACTION, False, 65.0),
        (ItemCategory.DIRECT_ASK, False, 55.0),
        (ItemCategory.TEAM_ASK_UNCLAIMED, False, 45.0),
        (ItemCategory.PR_REVIEW_REQUEST, False, 40.0),
        (ItemCategory.PLANNED_TICKET, False, 30.0),
        (ItemCategory.FYI_MUTED, False, 0.0),
    ],
)
def test_base_weights_and_priority_person_boost(
    category: ItemCategory,
    is_priority: bool,
    expected_base: float,
) -> None:
    # Use urgency=2 so FOCUS mode does not apply hold penalty when inspecting raw base weights.
    item = _make_item(category=category, is_priority_person=is_priority, urgency=2)
    total, breakdown = compute_score(item, OperatingMode.FOCUS, pinned_focus_id=None, now=NOW)
    assert breakdown.base == pytest.approx(expected_base)
    assert breakdown.urgency == pytest.approx(30.0)
    assert breakdown.aging == pytest.approx(0.0)
    assert breakdown.affinity == pytest.approx(0.0)
    assert breakdown.mode == pytest.approx(0.0)
    assert total == pytest.approx(expected_base + 30.0)


@pytest.mark.parametrize(
    ("wait_minutes", "expected_aging"),
    [
        (0, 0.0),
        (60, 25.0 * math.log1p(60.0) / math.log1p(240.0)),
        (240, 25.0),
        (1000, 25.0),
    ],
)
def test_aging_curve_and_cap(wait_minutes: int, expected_aging: float) -> None:
    item = _make_item(
        category=ItemCategory.PLANNED_TICKET,
        created_at=NOW - timedelta(minutes=wait_minutes),
    )
    total, breakdown = compute_score(item, OperatingMode.FOCUS, now=NOW)
    assert breakdown.aging == pytest.approx(expected_aging, abs=1e-6)
    assert breakdown.aging <= 25.0
    assert total == pytest.approx(30.0 + expected_aging, abs=1e-6)


def test_workstream_affinity_bonus_and_focus_exemption() -> None:
    item = _make_item(
        category=ItemCategory.DIRECT_ASK,
        urgency=1,
        workstream_id="ws-focus",
    )
    total, breakdown = compute_score(
        item,
        OperatingMode.FOCUS,
        pinned_focus_id="ws-focus",
        now=NOW,
    )
    assert breakdown.affinity == pytest.approx(35.0)
    assert breakdown.mode == pytest.approx(0.0)
    assert total == pytest.approx(55.0 + 15.0 + 35.0)


def test_focus_mode_holds_unrelated_low_urgency_asks_only(tmp_path: Path) -> None:
    db = Database(tmp_path / "cockpit.db")
    try:
        db.upsert_workstream(workstream_id="ws-focus", title="Auth", is_pinned_focus=True)
        db.upsert_workstream(workstream_id="ws-other", title="Billing", is_pinned_focus=False)

        hold_direct = _insert_item(
            db,
            _make_item(item_id="d-low", category=ItemCategory.DIRECT_ASK, urgency=1, workstream_id="ws-other"),
        )
        hold_team = _insert_item(
            db,
            _make_item(item_id="t-low", category=ItemCategory.TEAM_ASK_UNCLAIMED, urgency=0),
        )
        hold_review = _insert_item(
            db,
            _make_item(item_id="r-low", category=ItemCategory.PR_REVIEW_REQUEST, urgency=1),
        )
        keep_focus = _insert_item(
            db,
            _make_item(item_id="d-focus", category=ItemCategory.DIRECT_ASK, urgency=1, workstream_id="ws-focus"),
        )
        keep_urgent = _insert_item(
            db,
            _make_item(item_id="d-urg", category=ItemCategory.DIRECT_ASK, urgency=2, workstream_id="ws-other"),
        )
        keep_incident = _insert_item(
            db,
            _make_item(item_id="inc", category=ItemCategory.PROD_INCIDENT, urgency=2),
        )
        keep_ticket = _insert_item(
            db,
            _make_item(item_id="jira", category=ItemCategory.PLANNED_TICKET, urgency=0),
        )

        active = rank_all(db, mode=OperatingMode.FOCUS, now=NOW)
        active_ids = [it.id for it in active]
        assert active_ids == [keep_incident.id, keep_focus.id, keep_urgent.id, keep_ticket.id]

        for held_item in (hold_direct, hold_team, hold_review):
            saved = db.get_attention_item(held_item.id)
            assert saved is not None
            assert saved.status == ItemStatus.held
            assert saved.score_breakdown.mode == pytest.approx(-60.0)

        saved_focus = db.get_attention_item(keep_focus.id)
        assert saved_focus is not None
        assert saved_focus.status == ItemStatus.active
        assert saved_focus.score_breakdown.affinity == pytest.approx(35.0)
        assert saved_focus.priority_score == pytest.approx(55.0 + 15.0 + 35.0)
    finally:
        db.close()


def test_triage_mode_unholds_and_boosts_quick_wins(tmp_path: Path) -> None:
    db = Database(tmp_path / "cockpit.db")
    try:
        micro = _insert_item(
            db,
            _make_item(
                item_id="micro",
                category=ItemCategory.PR_REVIEW_REQUEST,
                effort=EffortBucket.MICRO_2M,
                urgency=1,
                status=ItemStatus.held,
            ),
        )
        short = _insert_item(
            db,
            _make_item(
                item_id="short",
                category=ItemCategory.TEAM_ASK_UNCLAIMED,
                effort=EffortBucket.SHORT_15M,
                urgency=0,
                status=ItemStatus.held,
            ),
        )
        deep = _insert_item(
            db,
            _make_item(
                item_id="deep",
                category=ItemCategory.DIRECT_ASK,
                effort=EffortBucket.DEEP_30M_PLUS,
                urgency=0,
                status=ItemStatus.active,
            ),
        )

        active = rank_all(db, mode=OperatingMode.TRIAGE, now=NOW)
        active_map = {it.id: it for it in active}
        assert set(active_map) == {micro.id, short.id, deep.id}

        assert active_map[micro.id].status == ItemStatus.active
        assert active_map[micro.id].score_breakdown.mode == pytest.approx(30.0)
        assert active_map[micro.id].priority_score == pytest.approx(40.0 + 15.0 + 30.0)

        assert active_map[short.id].score_breakdown.mode == pytest.approx(30.0)
        assert active_map[short.id].priority_score == pytest.approx(45.0 + 30.0)

        assert active_map[deep.id].score_breakdown.mode == pytest.approx(0.0)
        assert active_map[deep.id].priority_score == pytest.approx(55.0)

        # Sorting: micro (85) > short (75) > deep (55)
        assert [it.id for it in active] == [micro.id, short.id, deep.id]
    finally:
        db.close()


def test_snooze_wakeup_and_score_persistence_and_tie_break(tmp_path: Path) -> None:
    db = Database(tmp_path / "cockpit.db")
    try:
        db.set_app_state("operating_mode", OperatingMode.TRIAGE.value)

        expired = _insert_item(
            db,
            _make_item(
                item_id="snoozed-expired",
                category=ItemCategory.PLANNED_TICKET,
                effort=EffortBucket.DEEP_30M_PLUS,
                urgency=1,
                status=ItemStatus.snoozed,
                created_at=NOW - timedelta(minutes=10),
                snoozed_until=_iso(NOW - timedelta(minutes=1)),
            ),
        )
        still_snoozed = _insert_item(
            db,
            _make_item(
                item_id="snoozed-future",
                category=ItemCategory.PLANNED_TICKET,
                effort=EffortBucket.DEEP_30M_PLUS,
                urgency=1,
                status=ItemStatus.snoozed,
                created_at=NOW - timedelta(minutes=10),
                snoozed_until=_iso(NOW + timedelta(minutes=30)),
            ),
        )
        older_tie = _insert_item(
            db,
            _make_item(
                item_id="tie-older",
                category=ItemCategory.PLANNED_TICKET,
                effort=EffortBucket.DEEP_30M_PLUS,
                urgency=0,
                created_at=NOW,
            ),
        )
        newer_tie = _insert_item(
            db,
            _make_item(
                item_id="tie-newer",
                category=ItemCategory.PLANNED_TICKET,
                effort=EffortBucket.DEEP_30M_PLUS,
                urgency=0,
                created_at=NOW,
            ),
        )

        # Ensure exact tie by giving distinct IDs with identical created_at.
        active = rank_all(db, mode=None, now=NOW)
        assert expired.id in [it.id for it in active]
        assert still_snoozed.id not in [it.id for it in active]

        saved_expired = db.get_attention_item(expired.id)
        assert saved_expired is not None
        assert saved_expired.status == ItemStatus.active
        assert saved_expired.snoozed_until is None
        assert saved_expired.priority_score > 0.0

        saved_future = db.get_attention_item(still_snoozed.id)
        assert saved_future is not None
        assert saved_future.status == ItemStatus.snoozed

        assert db.get_attention_item(older_tie.id).priority_score == pytest.approx(30.0)
        assert db.get_attention_item(newer_tie.id).priority_score == pytest.approx(30.0)
    finally:
        db.close()


def test_workstream_priority_stage_defaults_and_override() -> None:
    from focus_cockpit.models import WorkstreamDTO
    from focus_cockpit.ranker import compute_workstream_priority

    now_iso = _iso(NOW)
    ticket_item = _make_item(
        item_id="jira-1",
        category=ItemCategory.PLANNED_TICKET,
        effort=EffortBucket.DEEP_30M_PLUS,
        urgency=2,
    )
    ws_review = WorkstreamDTO(
        id="ws-review",
        title="Code review item",
        jira_key="PAY-1",
        jira_status="Code Review",
        updated_at=now_iso,
    )
    ws_progress = WorkstreamDTO(
        id="ws-progress",
        title="In progress item",
        jira_key="PAY-2",
        jira_status="In Progress",
        updated_at=now_iso,
    )
    ws_todo = WorkstreamDTO(
        id="ws-todo",
        title="To do item",
        jira_key="PAY-3",
        jira_status="To Do",
        updated_at=now_iso,
    )

    score_rev, tier_rev = compute_workstream_priority(ws_review, [ticket_item], [])
    score_prog, tier_prog = compute_workstream_priority(ws_progress, [ticket_item], [])
    score_todo, tier_todo = compute_workstream_priority(ws_todo, [ticket_item], [])

    assert tier_rev == "high"
    assert tier_prog == "high"
    assert tier_todo == "normal"
    assert score_rev > score_prog > score_todo

    ws_todo_boosted = ws_todo.model_copy(update={"priority_override": "critical"})
    score_boost, tier_boost = compute_workstream_priority(ws_todo_boosted, [ticket_item], [])
    assert tier_boost == "critical"
    assert score_boost > score_rev

    ws_rev_demoted = ws_review.model_copy(update={"priority_override": "low"})
    _, tier_demoted = compute_workstream_priority(ws_rev_demoted, [ticket_item], [])
    assert tier_demoted == "low"
