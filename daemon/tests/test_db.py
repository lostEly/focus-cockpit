"""Tests for Focus Cockpit SQLite persistence layer and config loading."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from focus_cockpit.config import ProfileConfig, load_profile
from focus_cockpit.db import Database, sanitize_fts_query
from focus_cockpit.models import (
    ClaudeSessionState,
    EffortBucket,
    EventSource,
    ItemCategory,
    ItemStatus,
    PrecheckReference,
    PrecheckStatus,
    ScoreBreakdown,
)


@pytest.fixture()
def db(tmp_path: Path):
    database = Database(tmp_path / "cockpit.db")
    yield database
    database.close()


def test_wal_and_foreign_keys_enabled(db: Database) -> None:
    journal = db._conn.execute("PRAGMA journal_mode;").fetchone()[0]
    fk = db._conn.execute("PRAGMA foreign_keys;").fetchone()[0]
    busy = db._conn.execute("PRAGMA busy_timeout;").fetchone()[0]

    assert str(journal).lower() == "wal"
    assert fk == 1
    assert busy >= 5000

    with pytest.raises(sqlite3.IntegrityError):
        db.upsert_attention_item(
            item_id="orphan-item",
            raw_event_id="does-not-exist",
            status=ItemStatus.active,
            category=ItemCategory.DIRECT_ASK,
            effort_bucket=EffortBucket.MICRO_2M,
            imperative_summary="Should fail FK check",
        )


def test_raw_event_upsert_idempotent_and_hash_change(db: Database) -> None:
    rec1, changed1 = db.upsert_raw_event(
        source=EventSource.slack,
        external_ref="C123:170000.001",
        deep_link="slack://channel?team=T1&id=C123&message=170000.001",
        payload={"text": "Can you check Kafka TTL?"},
        content_hash="hash-v1",
        ingested_at="2026-01-01T10:00:00Z",
    )
    assert changed1 is True
    assert rec1.id == "slack:C123:170000.001"
    assert rec1.source == EventSource.slack

    rec2, changed2 = db.upsert_raw_event(
        source=EventSource.slack,
        external_ref="C123:170000.001",
        deep_link="slack://channel?team=T1&id=C123&message=170000.001",
        payload={"text": "Can you check Kafka TTL?"},
        content_hash="hash-v1",
        ingested_at="2026-01-01T10:05:00Z",
    )
    assert changed2 is False
    assert rec2.ingested_at == "2026-01-01T10:00:00Z"

    rec3, changed3 = db.upsert_raw_event(
        source=EventSource.slack,
        external_ref="C123:170000.001",
        deep_link="slack://channel?team=T1&id=C123&message=170000.001",
        payload={"text": "Can you check Kafka TTL?", "replies": ["Taking it"]},
        content_hash="hash-v2",
        ingested_at="2026-01-01T10:06:00Z",
    )
    assert changed3 is True
    assert rec3.content_hash == "hash-v2"
    assert rec3.payload["replies"] == ["Taking it"]
    assert db.get_raw_event(rec1.id) == rec3
    assert db.get_raw_event("missing:id") is None


def test_workstream_crud_and_single_pin(db: Database) -> None:
    ws1 = db.upsert_workstream(
        workstream_id="PAY-101",
        title="Fix WireMock retry test",
        jira_key="PAY-101",
        repo_path="/work/payment-gateway",
        git_branch="fix/pay-101-wiremock",
        breadcrumb="Updating retry assertion",
        is_pinned_focus=True,
    )
    assert ws1.is_pinned_focus is True

    ws2 = db.upsert_workstream(
        workstream_id="PAY-202",
        title="Audit Kafka DLQ replay",
        jira_key="PAY-202",
        is_pinned_focus=False,
    )
    assert ws2.is_pinned_focus is False

    # Pinning ws2 unpins ws1 atomically.
    pinned = db.pin_workstream("PAY-202", True)
    assert pinned is not None and pinned.is_pinned_focus is True
    assert db.get_workstream("PAY-101").is_pinned_focus is False

    # Pinning a non-existent workstream leaves existing pin intact.
    assert db.pin_workstream("NOPE-999", True) is None
    assert db.get_workstream("PAY-202").is_pinned_focus is True

    updated = db.update_workstream(
        "PAY-202",
        breadcrumb="Checked prod offset lag",
        pr_url="https://github.com/org/repo/pull/42",
        pr_status="CI_PASSING",
        uncommitted_diff_stat="2 files changed, 14 insertions(+)",
    )
    assert updated is not None
    assert updated.breadcrumb == "Checked prod offset lag"
    assert updated.pr_status == "CI_PASSING"
    assert updated.uncommitted_diff_stat == "2 files changed, 14 insertions(+)"

    # Unpin works cleanly.
    unpinned = db.pin_workstream("PAY-202", False)
    assert unpinned is not None and unpinned.is_pinned_focus is False

    workstreams = db.list_workstreams()
    assert len(workstreams) == 2


def test_attention_item_crud_scoring_and_status(db: Database) -> None:
    raw, _ = db.upsert_raw_event(
        source=EventSource.slack,
        external_ref="C1:100",
        deep_link="slack://channel?team=T1&id=C1&message=100",
        payload={"text": "Confirm retry TTL"},
        content_hash="h1",
    )
    db.upsert_workstream(workstream_id="PAY-101", title="Retry Refactor")

    item = db.upsert_attention_item(
        item_id="item-1",
        raw_event_id=raw.id,
        workstream_id="PAY-101",
        status=ItemStatus.active,
        category=ItemCategory.DIRECT_ASK,
        effort_bucket=EffortBucket.MICRO_2M,
        urgency=2,
        imperative_summary="Confirm Kafka retry TTL for @Olga",
        llm_reason="Direct verification question in #payments-dev",
        sender="@Olga",
        channel_or_context="#payments-dev",
        is_priority_person=True,
        priority_score=75.0,
        score_breakdown=ScoreBreakdown(base=75, urgency=30, total=105),
    )
    assert item.source == EventSource.slack
    assert item.workstream_title == "Retry Refactor"
    assert item.is_priority_person is True
    assert item.score_breakdown.total == 105

    assert db.get_attention_item_by_raw_event(raw.id).id == "item-1"

    db.update_item_score(
        "item-1",
        140.0,
        ScoreBreakdown(base=75, urgency=30, affinity=35, total=140),
    )
    scored = db.get_attention_item("item-1")
    assert scored.priority_score == 140.0
    assert scored.score_breakdown.affinity == 35.0

    snoozed = db.update_item_status(
        "item-1",
        ItemStatus.snoozed,
        snoozed_until="2026-12-20T09:00:00Z",
    )
    assert snoozed.status == ItemStatus.snoozed
    assert snoozed.snoozed_until == "2026-12-20T09:00:00Z"

    resolved = db.update_item_status("item-1", ItemStatus.resolved)
    assert resolved.status == ItemStatus.resolved
    assert resolved.resolved_at is not None
    assert resolved.snoozed_until is None

    relinked = db.link_item_workstream("item-1", None)
    assert relinked.workstream_id is None
    assert relinked.workstream_title is None

    assert len(db.list_attention_items(statuses=[ItemStatus.resolved])) == 1
    assert len(db.list_attention_items(statuses=[ItemStatus.active])) == 0


def test_claude_session_and_resolve_blocked(db: Database) -> None:
    session = db.upsert_claude_session(
        session_id="sess-abc",
        cwd="/Users/dev/work/refund-service",
        git_branch="fix/refund-idempotency",
        state=ClaudeSessionState.WAITING_APPROVAL,
        last_summary="Ready to run mvn test",
        diff_stat="3 files changed",
        terminal_target="tmux:%1",
    )
    assert session.repo_name == "refund-service"
    assert session.state == ClaudeSessionState.WAITING_APPROVAL

    raw1, _ = db.upsert_raw_event(
        source=EventSource.claude,
        external_ref="sess-abc",
        payload={"event": "Notification"},
        content_hash="c1",
    )
    raw2, _ = db.upsert_raw_event(
        source=EventSource.claude,
        external_ref="sess-abc:turn-2",
        payload={"event": "PreToolUse"},
        content_hash="c2",
    )
    raw_other, _ = db.upsert_raw_event(
        source=EventSource.claude,
        external_ref="sess-xyz",
        payload={"event": "Notification"},
        content_hash="c3",
    )
    for idx, raw in enumerate((raw1, raw2, raw_other), start=1):
        db.upsert_attention_item(
            item_id=f"agent-{idx}",
            raw_event_id=raw.id,
            status=ItemStatus.active,
            category=ItemCategory.AGENT_BLOCKED,
            effort_bucket=EffortBucket.MICRO_2M,
            imperative_summary=f"Approve session {raw.external_ref}",
        )

    resolved_count = db.resolve_agent_blocked_for_session("sess-abc")
    assert resolved_count == 2
    assert db.get_attention_item("agent-1").status == ItemStatus.resolved
    assert db.get_attention_item("agent-2").status == ItemStatus.resolved
    assert db.get_attention_item("agent-3").status == ItemStatus.active
    assert len(db.list_claude_sessions()) == 1
    assert db.get_claude_session("sess-abc").last_summary == "Ready to run mvn test"


def test_shadow_ledger_feedback_rules_prechecks_and_app_state(db: Database) -> None:
    raw, _ = db.upsert_raw_event(
        source=EventSource.slack,
        external_ref="C9:200",
        payload={"text": "Check DLQ lag"},
        content_hash="h9",
    )
    item = db.upsert_attention_item(
        item_id="item-9",
        raw_event_id=raw.id,
        status=ItemStatus.muted,
        category=ItemCategory.FYI_MUTED,
        effort_bucket=EffortBucket.SHORT_15M,
        imperative_summary="Check DLQ lag in prod",
    )

    ledger = db.add_shadow_ledger_entry(
        item_id=item.id,
        source=EventSource.slack,
        category=ItemCategory.DIRECT_ASK,
        summary="Verified DLQ lag is zero",
        deep_link="slack://channel?id=C9",
    )
    assert ledger.id >= 1
    assert len(db.list_shadow_ledger()) == 1

    rule = db.add_feedback_rule(
        item_id=item.id,
        source=EventSource.slack,
        pattern_summary="DLQ lag asks in #payments-ops",
        original_category=ItemCategory.FYI_MUTED,
        corrected_category=ItemCategory.DIRECT_ASK,
        note="Always ask me about DLQ lag",
    )
    assert len(db.list_feedback_rules()) == 1
    assert db.delete_feedback_rule(rule.id) is True
    assert db.delete_feedback_rule(rule.id) is False
    assert db.list_feedback_rules() == []

    p1 = db.create_precheck_result(
        item_id=item.id,
        status=PrecheckStatus.pending,
        repo_path="/work/refund-service",
        created_at="2026-01-01T10:00:00Z",
    )
    p2 = db.create_precheck_result(
        item_id=item.id,
        status=PrecheckStatus.running,
        repo_path="/work/refund-service",
        created_at="2026-01-01T10:01:00Z",
    )
    p2_done = db.update_precheck_result(
        p2.id,
        status=PrecheckStatus.completed,
        draft_answer="DLQ consumer lag is 0; retry policy is 3x backoff.",
        references=[PrecheckReference(file="RetryConfig.java", line=42, note="backoff config")],
        completed_at="2026-01-01T10:01:30Z",
    )
    assert p2_done is not None
    assert p2_done.references[0].file == "RetryConfig.java"
    assert db.get_latest_precheck_for_item(item.id).id == p2.id
    assert db.list_latest_prechecks()[item.id].id == p2.id
    assert p1.id != p2.id

    assert db.get_app_state("operating_mode", "FOCUS") == "FOCUS"
    db.set_app_state("operating_mode", "TRIAGE")
    assert db.get_app_state("operating_mode") == "TRIAGE"


def test_fts5_search_and_tricky_punctuation(db: Database) -> None:
    raw, _ = db.upsert_raw_event(
        source=EventSource.slack,
        external_ref="C5:500",
        payload={"text": "Confirm Kafka prod TTL & DLQ retry"},
        content_hash="h5",
    )
    db.upsert_attention_item(
        item_id="item-fts",
        raw_event_id=raw.id,
        status=ItemStatus.active,
        category=ItemCategory.DIRECT_ASK,
        effort_bucket=EffortBucket.MICRO_2M,
        imperative_summary="Confirm Kafka prod TTL",
        llm_reason="Direct question on retry-policy",
        sender="@Olga",
        channel_or_context="#payments-dev",
    )
    db.add_shadow_ledger_entry(
        source=EventSource.slack,
        category=ItemCategory.DIRECT_ASK,
        summary="Explained Kafka consumer TTL to @Olga",
    )

    res = db.search_fts("kafka ttl")
    assert len(res["items"]) == 1
    assert res["items"][0]["id"] == "item-fts"
    assert len(res["ledger"]) == 1

    # Updating indexed field refreshes FTS5 entry.
    db.upsert_attention_item(
        item_id="item-fts",
        raw_event_id=raw.id,
        status=ItemStatus.active,
        category=ItemCategory.DIRECT_ASK,
        effort_bucket=EffortBucket.MICRO_2M,
        imperative_summary="Verify Settlement reconciliation batch",
        llm_reason="Direct question on retry-policy",
        sender="@Olga",
        channel_or_context="#payments-dev",
    )
    assert db.search_fts("settlement")["items"][0]["id"] == "item-fts"
    assert db.search_fts("kafka")["items"] == []

    # Tricky punctuation and FTS5 operators must not raise.
    for tricky in [
        'NOT OR AND NEAR "unclosed',
        "foo:bar (baz* ^qux) -minus",
        "!!! ??? ...",
        "",
        "   ",
        "kafka; DROP TABLE attention_items;--",
    ]:
        out = db.search_fts(tricky)
        assert isinstance(out["items"], list)
        assert isinstance(out["ledger"], list)

    assert sanitize_fts_query("!!! ...") == ""
    assert sanitize_fts_query('foo:bar "baz"') == '"foo"* AND "bar"* AND "baz"*'


def test_clear_all_data(db: Database) -> None:
    raw, _ = db.upsert_raw_event(
        source=EventSource.manual,
        external_ref="m1",
        payload={"text": "Quick note"},
        content_hash="hm1",
    )
    db.upsert_workstream(workstream_id="WS-1", title="Demo")
    item = db.upsert_attention_item(
        item_id="i-1",
        raw_event_id=raw.id,
        workstream_id="WS-1",
        status=ItemStatus.active,
        category=ItemCategory.DIRECT_ASK,
        effort_bucket=EffortBucket.MICRO_2M,
        imperative_summary="Demo task",
    )
    db.upsert_claude_session(
        session_id="s-1",
        cwd="/tmp/repo",
        state=ClaudeSessionState.IDLE,
    )
    db.add_shadow_ledger_entry(
        item_id=item.id,
        source=EventSource.manual,
        category=ItemCategory.DIRECT_ASK,
        summary="Finished demo task",
    )
    db.add_feedback_rule(
        item_id=item.id,
        source=EventSource.manual,
        pattern_summary="demo",
        original_category=ItemCategory.FYI_MUTED,
        corrected_category=ItemCategory.DIRECT_ASK,
    )
    db.create_precheck_result(item_id=item.id)
    db.set_app_state("operating_mode", "TRIAGE")

    db.clear_all_data()

    assert db.list_workstreams() == []
    assert db.list_attention_items() == []
    assert db.list_claude_sessions() == []
    assert db.list_shadow_ledger() == []
    assert db.list_feedback_rules() == []
    assert db.list_latest_prechecks() == {}
    assert db.get_app_state("operating_mode") is None
    assert db.search_fts("demo") == {"items": [], "ledger": []}


def test_load_profile_defaults_and_partial(tmp_path: Path) -> None:
    missing = load_profile(tmp_path / "does-not-exist.yaml")
    assert isinstance(missing, ProfileConfig)
    assert missing.llm.model == "qwen3:8b"
    assert missing.server.port == 7777

    partial_file = tmp_path / "profile.yaml"
    partial_file.write_text(
        "user_handles:\n  slack_display: alice\nllm:\n  model: qwen3:14b\nowned_services:\n",
        encoding="utf-8",
    )
    partial = load_profile(partial_file)
    assert partial.user_handles.slack_display == "alice"
    assert partial.user_handles.email == ""
    assert partial.llm.model == "qwen3:14b"
    assert partial.llm.provider == "ollama"
    assert partial.owned_services == []

    example_path = Path(__file__).resolve().parents[2] / "config" / "profile.example.yaml"
    example = load_profile(example_path)
    assert "refund-service" in example.owned_services
    assert example.polling.slack_s == 90
    assert example.polling.ranker_s == 10
