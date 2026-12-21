"""Tests for Workstream correlator, staleness detection, LLM enrichment, and deterministic fallback."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from focus_cockpit.config import LLMConfig, LocalRepo, ProfileConfig, UserHandles
from focus_cockpit.correlator import compute_is_stale, correlate_workstream
from focus_cockpit.db import Database
from focus_cockpit.enricher import (
    Enricher,
    build_system_prompt,
    classify_deterministic,
    is_priority_person,
)
from focus_cockpit.models import (
    ClaudeSessionDTO,
    ClaudeSessionState,
    EffortBucket,
    EventSource,
    ItemCategory,
    ItemStatus,
    RawEventRecord,
)


def _profile() -> ProfileConfig:
    return ProfileConfig(
        user_handles=UserHandles(
            slack_id="U123ME",
            slack_display="alex",
            github_login="alexd",
            jira_user="alex",
            email="alex@example.com",
        ),
        owned_services=["billing-api", "auth-service"],
        local_repos=[
            LocalRepo(name="billing", path="/Users/dev/repos/billing", service="billing-api"),
            LocalRepo(name="auth", path="/Users/dev/repos/auth", service="auth-service"),
        ],
        knowledge_domains=["payments", "oauth"],
        team_tags=["@payments-team", "@platform"],
        priority_people=["Alice CEO", "bob@example.com"],
        llm=LLMConfig(
            provider="ollama",
            base_url="http://127.0.0.1:11434",
            model="qwen3:8b",
            timeout_seconds=5.0,
            temperature=0.1,
        ),
    )


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


# --- Correlator tests ---


def test_correlate_jira_regex_and_ignores_false_positives(tmp_path: Path) -> None:
    db = Database(tmp_path / "cockpit.db")
    profile = _profile()
    try:
        # False positives must NOT create a Jira workstream.
        ws_fp = correlate_workstream(
            db,
            profile,
            text="Check UTF-8 encoding, SHA-256 hash, HTTP-2 framing, TLS-1 handshake, JDK-21 upgrade.",
        )
        assert ws_fp is None
        assert db.list_workstreams() == []

        # Valid Jira key in git_branch takes priority.
        ws_id = correlate_workstream(
            db,
            profile,
            text="Fixing UTF-8 issue in parser",
            git_branch="feat/PAY-402-webhook-retry",
            title_hint="Webhook retry",
        )
        assert ws_id is not None
        ws = db.get_workstream(ws_id)
        assert ws is not None
        assert ws.jira_key == "PAY-402"
        assert "PAY-402" in ws.title

        # Subsequent event mentioning PAY-402 in text links to the same workstream.
        ws_id_2 = correlate_workstream(
            db,
            profile,
            text="Quick question about PAY-402 rollout",
        )
        assert ws_id_2 == ws_id
    finally:
        db.close()


def test_correlate_repo_service_and_llm_hint_fallback(tmp_path: Path) -> None:
    db = Database(tmp_path / "cockpit.db")
    profile = _profile()
    try:
        # Step 2: Match local_repo by path.
        ws_repo_id = correlate_workstream(
            db,
            profile,
            text="Working on retry loop",
            repo_path="/Users/dev/repos/billing",
            git_branch="main",
        )
        assert ws_repo_id is not None
        ws_repo = db.get_workstream(ws_repo_id)
        assert ws_repo is not None
        assert ws_repo.repo_path == "/Users/dev/repos/billing"

        # Step 2: Match owned_service in text links to existing repo workstream.
        ws_svc_id = correlate_workstream(
            db,
            profile,
            text="Alert firing in billing-api checkout",
        )
        assert ws_svc_id == ws_repo_id

        # Step 3: Fallback to LLM jira_key_hint when no regex or repo/service matches.
        ws_hint_id = correlate_workstream(
            db,
            profile,
            text="Can you check the rollout status?",
            jira_key_hint="CORE-99",
            title_hint="Core rollout",
        )
        assert ws_hint_id is not None
        ws_hint = db.get_workstream(ws_hint_id)
        assert ws_hint is not None
        assert ws_hint.jira_key == "CORE-99"
    finally:
        db.close()


def test_compute_is_stale_thresholds(tmp_path: Path) -> None:
    db = Database(tmp_path / "cockpit.db")
    now = datetime(2026, 12, 19, 15, 0, 0, tzinfo=UTC)
    try:
        old_ts = _iso(now - timedelta(hours=4))
        fresh_ts = _iso(now - timedelta(hours=1))

        ws_fresh = db.upsert_workstream(
            workstream_id="ws-fresh",
            title="Fresh",
            uncommitted_diff_stat="2 files changed",
            updated_at=fresh_ts,
        )
        assert compute_is_stale(ws_fresh, [], now=now) is False

        ws_old_dirty = db.upsert_workstream(
            workstream_id="ws-dirty",
            title="Dirty",
            uncommitted_diff_stat="3 files changed",
            updated_at=old_ts,
        )
        assert compute_is_stale(ws_old_dirty, [], now=now) is True

        ws_old_clean = db.upsert_workstream(
            workstream_id="ws-clean",
            title="Clean",
            updated_at=old_ts,
        )
        assert compute_is_stale(ws_old_clean, [], now=now) is False

        idle_old_session = ClaudeSessionDTO(
            session_id="s1",
            workstream_id=ws_old_clean.id,
            cwd="/repo",
            state=ClaudeSessionState.IDLE,
            updated_at=old_ts,
        )
        assert compute_is_stale(ws_old_clean, [idle_old_session], now=now) is True

        idle_diff_session = ClaudeSessionDTO(
            session_id="s2",
            workstream_id=ws_old_clean.id,
            cwd="/repo",
            state=ClaudeSessionState.IDLE,
            diff_stat="1 file changed",
            updated_at=fresh_ts,
        )
        assert compute_is_stale(ws_old_clean, [idle_diff_session], now=now) is True

        running_session = ClaudeSessionDTO(
            session_id="s3",
            workstream_id=ws_old_clean.id,
            cwd="/repo",
            state=ClaudeSessionState.RUNNING,
            diff_stat="1 file changed",
            updated_at=old_ts,
        )
        assert compute_is_stale(ws_old_clean, [running_session], now=now) is False
    finally:
        db.close()


# --- Enricher helpers & deterministic fallback tests ---


def test_is_priority_person_and_system_prompt(tmp_path: Path) -> None:
    db = Database(tmp_path / "cockpit.db")
    profile = _profile()
    try:
        assert is_priority_person("alice ceo", profile) is True
        assert is_priority_person("Bob <bob@example.com>", profile) is True
        assert is_priority_person("random-person", profile) is False
        assert is_priority_person(None, profile) is False

        rule = db.add_feedback_rule(
            source=EventSource.slack,
            pattern_summary="deploy bot",
            original_category=ItemCategory.DIRECT_ASK,
            corrected_category=ItemCategory.FYI_MUTED,
            note="Ignore routine deploy announcements",
        )
        prompt = build_system_prompt(profile, [rule])
        assert "U123ME" in prompt
        assert "billing-api" in prompt
        assert "payments" in prompt
        assert "@payments-team" in prompt
        assert "Alice CEO" in prompt
        assert "deploy bot" in prompt
    finally:
        db.close()


def test_deterministic_classifier_across_sources() -> None:
    profile = _profile()

    # Claude waiting approval
    claude_ev = RawEventRecord(
        id="claude:s1",
        source=EventSource.claude,
        external_ref="s1",
        content_hash="h1",
        payload={"state": "WAITING_APPROVAL", "tool_name": "Bash", "message_tail": "Run pytest?"},
        ingested_at=_iso(datetime.now(UTC)),
    )
    res_claude = classify_deterministic(claude_ev, profile)
    assert res_claude.category == ItemCategory.AGENT_BLOCKED
    assert res_claude.urgency == 2
    assert res_claude.effort_bucket == EffortBucket.MICRO_2M

    # Sentry spike
    sentry_ev = RawEventRecord(
        id="sentry:e1",
        source=EventSource.sentry,
        external_ref="e1",
        content_hash="h2",
        payload={"title": "Checkout 500s", "spike_delta": 350, "level": "error"},
        ingested_at=_iso(datetime.now(UTC)),
    )
    res_sentry = classify_deterministic(sentry_ev, profile)
    assert res_sentry.category == ItemCategory.PROD_INCIDENT
    assert res_sentry.urgency == 3

    # GitHub review request effort bucketing
    gh_small = RawEventRecord(
        id="github:pr1",
        source=EventSource.github,
        external_ref="pr1",
        content_hash="h3",
        payload={"title": "Fix typo", "reason": "review_requested", "diff_lines": 80},
        ingested_at=_iso(datetime.now(UTC)),
    )
    gh_med = gh_small.model_copy(
        update={"id": "github:pr2", "payload": {"title": "Refactor retry", "reason": "review_requested", "diff_lines": 320}}
    )
    gh_large = gh_small.model_copy(
        update={"id": "github:pr3", "payload": {"title": "Big migration", "reason": "review_requested", "diff_lines": 850}}
    )
    assert classify_deterministic(gh_small, profile).effort_bucket == EffortBucket.MICRO_2M
    assert classify_deterministic(gh_med, profile).effort_bucket == EffortBucket.SHORT_15M
    assert classify_deterministic(gh_large, profile).effort_bucket == EffortBucket.DEEP_30M_PLUS

    # GitHub authored failing CI
    gh_fail = gh_small.model_copy(
        update={"id": "github:pr4", "payload": {"title": "Auth PR", "is_author": True, "ci_status": "failure"}}
    )
    assert classify_deterministic(gh_fail, profile).category == ItemCategory.PR_ACTION

    # Gmail newsletter vs direct email
    gmail_news = RawEventRecord(
        id="gmail:1",
        source=EventSource.gmail,
        external_ref="1",
        content_hash="h4",
        payload={"sender": "digest@noreply.example.com", "subject": "Weekly digest", "body": "Click to unsubscribe"},
        ingested_at=_iso(datetime.now(UTC)),
    )
    assert classify_deterministic(gmail_news, profile).category == ItemCategory.FYI_MUTED

    # Manual task respecting explicit urgency hint
    manual_ev = RawEventRecord(
        id="manual:1",
        source=EventSource.manual,
        external_ref="1",
        content_hash="h5",
        payload={"text": "Prepare Q1 notes", "urgency": 3, "category": "PLANNED_TICKET"},
        ingested_at=_iso(datetime.now(UTC)),
    )
    res_manual = classify_deterministic(manual_ev, profile)
    assert res_manual.category == ItemCategory.PLANNED_TICKET
    assert res_manual.urgency == 3


# --- Ollama mocking, Qwen3 <think> stripping, Slack transitions, changed=False ---


async def test_ollama_enrichment_strips_qwen3_think_tags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = Database(tmp_path / "cockpit.db")
    profile = _profile()
    enricher = Enricher(db, profile)
    captured: dict[str, Any] = {}

    qwen_content = (
        "<think>\nLet me analyze if this needs the user's action...\n</think>\n"
        "```json\n"
        + json.dumps(
            {
                "requires_my_action": True,
                "category": "DIRECT_ASK",
                "effort_bucket": "MICRO_2M",
                "urgency": 2,
                "claimed_or_answered_by_other": False,
                "resolved_by_me": False,
                "workstream_key_hint": "AUTH-77",
                "imperative_summary": "Confirm OAuth token TTL",
                "mute_or_rank_reason": "Direct question about owned service.",
            }
        )
        + "\n```"
    )

    class FakeAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> FakeAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def post(self, url: str, json: dict[str, Any]) -> httpx.Response:
            captured["url"] = url
            captured["body"] = json
            return httpx.Response(
                200,
                json={"message": {"role": "assistant", "content": qwen_content}},
                request=httpx.Request("POST", url),
            )

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)

    try:
        ev, changed = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C1:100.1",
            payload={"sender": "Alice CEO", "channel": "#auth", "text": "Can you confirm OAuth TTL?"},
            content_hash="hash-1",
            deep_link="slack://channel?team=T1&id=C1",
        )
        item = await enricher.process_raw_event(ev, changed=changed)
        assert item is not None
        assert captured["url"] == "http://127.0.0.1:11434/api/chat"
        assert captured["body"]["format"] == "json"
        assert captured["body"]["stream"] is False
        assert item.category == ItemCategory.DIRECT_ASK
        assert item.effort_bucket == EffortBucket.MICRO_2M
        assert item.urgency == 2
        assert item.is_priority_person is True
        assert item.workstream_id is not None
        ws = db.get_workstream(item.workstream_id)
        assert ws is not None and ws.jira_key == "AUTH-77"
    finally:
        db.close()


async def test_slack_auto_defuse_and_auto_resolve_and_skip_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = Database(tmp_path / "cockpit.db")
    profile = _profile()
    enricher = Enricher(db, profile)
    call_count = 0

    class FailingAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> FailingAsyncClient:
            return self

        async def __aexit__(self, *args: Any) -> None:
            return None

        async def post(self, url: str, json: dict[str, Any]) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            raise httpx.ConnectError("Ollama unreachable")

    monkeypatch.setattr(httpx, "AsyncClient", FailingAsyncClient)

    try:
        # 1. Unclaimed @team ask starts active.
        ev_team, changed1 = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C2:200.1",
            payload={
                "sender": "carol",
                "channel": "#payments",
                "text": "@payments-team can someone check failed webhook?",
                "replies": [],
            },
            content_hash="v1",
        )
        item_team = await enricher.process_raw_event(ev_team, changed=changed1)
        assert item_team is not None
        assert item_team.status == ItemStatus.active
        assert item_team.category == ItemCategory.TEAM_ASK_UNCLAIMED
        assert call_count == 1

        # Unchanged event skips re-enrichment!
        ev_same, changed_same = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C2:200.1",
            payload={
                "sender": "carol",
                "channel": "#payments",
                "text": "@payments-team can someone check failed webhook?",
                "replies": [],
            },
            content_hash="v1",
        )
        assert changed_same is False
        skipped = await enricher.process_raw_event(ev_same, changed=False)
        assert skipped is not None and skipped.id == item_team.id
        assert call_count == 1

        # 2. Teammate replies "taking it" -> auto-defused (muted) with explanation.
        ev_claimed, changed2 = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C2:200.1",
            payload={
                "sender": "carol",
                "channel": "#payments",
                "text": "@payments-team can someone check failed webhook?",
                "replies": [{"user": "dave", "text": "I'm taking it, looking into it now."}],
            },
            content_hash="v2",
        )
        item_claimed = await enricher.process_raw_event(ev_claimed, changed=changed2)
        assert item_claimed is not None
        assert item_claimed.status == ItemStatus.muted
        assert item_claimed.llm_reason is not None
        assert "dave" in item_claimed.llm_reason.lower()
        assert call_count == 2

        # 3. Direct ask where user sends final reply -> auto-resolved + shadow_ledger once.
        ev_direct, changed3 = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C3:300.1",
            payload={
                "sender": "eve",
                "channel": "#eng",
                "text": "<@U123ME> please verify the cache TTL",
                "replies": [{"user": "U123ME", "text": "OAuthed, it is 300s."}],
            },
            content_hash="r1",
        )
        item_resolved = await enricher.process_raw_event(ev_direct, changed=changed3)
        assert item_resolved is not None
        assert item_resolved.status == ItemStatus.resolved
        assert item_resolved.resolved_at is not None

        ledger = db.list_shadow_ledger()
        assert len(ledger) == 1
        assert ledger[0].item_id == item_resolved.id

        # 4. Already-resolved item must NOT be overridden to muted even if another reply arrives claiming it.
        ev_later, changed4 = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C3:300.1",
            payload={
                "sender": "eve",
                "channel": "#eng",
                "text": "<@U123ME> please verify the cache TTL",
                "replies": [
                    {"user": "U123ME", "text": "OAuthed, it is 300s."},
                    {"user": "frank", "text": "got it, thanks"},
                ],
            },
            content_hash="r2",
        )
        item_still_resolved = await enricher.process_raw_event(ev_later, changed=changed4)
        assert item_still_resolved is not None
        assert item_still_resolved.status == ItemStatus.resolved
        assert len(db.list_shadow_ledger()) == 1
    finally:
        db.close()


@pytest.mark.asyncio
async def test_prompt_and_source_guardrails_fixes(tmp_path: Path) -> None:
    from unittest.mock import AsyncMock, patch

    profile = _profile()

    # Fix 1: Empty feedback_rules omits the feedback overrides section entirely
    prompt_empty = build_system_prompt(profile, [])
    assert "Recent user feedback overrides" not in prompt_empty
    assert 'source == "jira"' in prompt_empty
    assert 'source == "github"' in prompt_empty
    assert "any language" in prompt_empty

    db = Database(tmp_path / "guardrails.db")
    try:
        enricher = Enricher(db, profile)

        # Fix 2 & 4 & 5: LLM tries to mute open Jira ticket as FYI_MUTED + resolved_by_me + hallucinated feedback
        async def fake_jira_llm(url, **_kwargs):
            content = json.dumps(
                {
                    "requires_my_action": False,
                    "category": "FYI_MUTED",
                    "effort_bucket": "MICRO_2M",
                    "urgency": 1,
                    "claimed_or_answered_by_other": False,
                    "resolved_by_me": True,
                    "workstream_key_hint": None,
                    "imperative_summary": "Review spec_testing_not_required label",
                    "mute_or_rank_reason": "Muted per recent Jira feedback override",
                }
            )
            return httpx.Response(200, json={"message": {"content": content}}, request=httpx.Request("POST", url))

        jira_ev, _ = db.upsert_raw_event(
            source=EventSource.jira,
            external_ref="PAY-887",
            deep_link="https://acme.atlassian.net/browse/PAY-887",
            content_hash="j1",
            payload={
                "key": "PAY-887",
                "summary": "Migrate RemoteAdminSetAccountKycAttemptsRequestHandler to Temporal",
                "status": "Open",
                "priority": "Medium",
                "labels": ["spec_testing_not_required"],
            },
        )
        with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=fake_jira_llm)):
            jira_item = await enricher.process_raw_event(jira_ev, changed=True)

        assert jira_item is not None
        assert jira_item.status == ItemStatus.active
        assert jira_item.category == ItemCategory.PLANNED_TICKET
        assert jira_item.workstream_id == "ws:jira:PAY-887"
        assert "feedback" not in (jira_item.llm_reason or "").lower()
        assert db.list_shadow_ledger() == []

        # Fix 2: LLM tries to mute open GitHub PR review_request
        async def fake_gh_llm(url, **_kwargs):
            content = json.dumps(
                {
                    "requires_my_action": False,
                    "category": "PR_REVIEW_REQUEST",
                    "effort_bucket": "SHORT_15M",
                    "urgency": 1,
                    "claimed_or_answered_by_other": False,
                    "resolved_by_me": False,
                    "workstream_key_hint": "PAY-385",
                    "imperative_summary": "Review PR PAY-385",
                    "mute_or_rank_reason": "GitHub pull request review",
                }
            )
            return httpx.Response(200, json={"message": {"content": content}}, request=httpx.Request("POST", url))

        gh_ev, _ = db.upsert_raw_event(
            source=EventSource.github,
            external_ref="acme/billing#401",
            deep_link="https://github.com/acme/billing/pull/401",
            content_hash="g1",
            payload={
                "kind": "review_request",
                "repo": "acme/billing",
                "number": 401,
                "title": "PAY-385 Keep REQUIRE_MFA_CHECK",
                "state": "open",
            },
        )
        with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=fake_gh_llm)):
            gh_item = await enricher.process_raw_event(gh_ev, changed=True)

        assert gh_item is not None
        assert gh_item.status == ItemStatus.active
        assert gh_item.category == ItemCategory.PR_REVIEW_REQUEST

        # Fix 3: Self-authored Slack DM -> waiting_reply (never DIRECT_ASK to self)
        self_ev, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="D123:999.1",
            deep_link="https://slack.example/D123/999",
            content_hash="s1",
            payload={
                "channel_id": "D123",
                "channel_name": "DM",
                "user": "U123ME",
                "user_id": "U123ME",
                "is_dm": True,
                "text": "hey, need help with this thread",
                "replies": [],
            },
        )
        self_det = classify_deterministic(self_ev, profile)
        assert self_det.requires_my_action is False
        assert self_det.category == ItemCategory.FYI_MUTED
        with patch("httpx.AsyncClient.post", side_effect=httpx.ConnectError("offline")):
            self_item = await enricher.process_raw_event(self_ev, changed=True)
        assert self_item is not None
        assert self_item.status == ItemStatus.waiting_reply
        assert "U123ME" not in self_item.imperative_summary
    finally:
        db.close()


def test_auto_resolve_completed_workstreams_respects_followup_notes(tmp_path: Path) -> None:
    from focus_cockpit.correlator import (
        auto_resolve_completed_workstreams,
        is_jira_status_moved_further,
    )

    assert is_jira_status_moved_further("Testing DEV") is True
    assert is_jira_status_moved_further("Ready to Deploy") is True
    assert is_jira_status_moved_further("Deployed") is True
    assert is_jira_status_moved_further("In QA") is True
    assert is_jira_status_moved_further("Done") is True

    assert is_jira_status_moved_further("To Do") is False
    assert is_jira_status_moved_further("In Progress") is False
    assert is_jira_status_moved_further("Code Review") is False
    assert is_jira_status_moved_further(None) is False

    db = Database(tmp_path / "autoresolve.db")
    try:
        # 1. PR merged + Jira Ready to Deploy + NO note -> auto-resolved
        ws_done = db.upsert_workstream(
            workstream_id="ws:jira:PAY-101",
            title="PAY-101 Done task",
            jira_key="PAY-101",
            jira_status="Ready to Deploy",
            pr_url="https://github.com/acme/orders/pull/101",
            pr_status="MERGED",
        )
        raw1, _ = db.upsert_raw_event(
            source=EventSource.jira,
            external_ref="PAY-101",
            content_hash="h1",
            payload={"key": "PAY-101", "status": "Ready to Deploy"},
        )
        db.upsert_attention_item(
            item_id="item:jira:PAY-101",
            raw_event_id=raw1.id,
            workstream_id=ws_done.id,
            status=ItemStatus.active,
            category=ItemCategory.PLANNED_TICKET,
            effort_bucket=EffortBucket.DEEP_30M_PLUS,
            imperative_summary="Ship PAY-101",
        )

        # 2. PR merged + Jira Ready to Deploy + breadcrumb note -> stays active
        db.upsert_workstream(
            workstream_id="ws:jira:PAY-102",
            title="PAY-102 Post-deploy check",
            jira_key="PAY-102",
            jira_status="Ready to Deploy",
            pr_url="https://github.com/acme/orders/pull/102",
            pr_status="MERGED",
            breadcrumb="Run migration backfill after deploy",
        )

        # 3. PR merged + Jira Deployed + linked open manual note -> stays active
        ws_manual = db.upsert_workstream(
            workstream_id="ws:jira:PAY-103",
            title="PAY-103 Manual follow-up",
            jira_key="PAY-103",
            jira_status="Deployed",
            pr_url="https://github.com/acme/orders/pull/103",
            pr_status="MERGED",
        )
        raw_m, _ = db.upsert_raw_event(
            source=EventSource.manual,
            external_ref="manual-103",
            content_hash="hm",
            payload={"text": "Verify metrics after prod rollout"},
        )
        db.upsert_attention_item(
            item_id="item:manual:103",
            raw_event_id=raw_m.id,
            workstream_id=ws_manual.id,
            status=ItemStatus.active,
            category=ItemCategory.DIRECT_ASK,
            effort_bucket=EffortBucket.SHORT_15M,
            imperative_summary="Verify metrics after prod rollout",
        )

        # 4. PR open + Jira Code Review -> stays active
        db.upsert_workstream(
            workstream_id="ws:jira:PAY-104",
            title="PAY-104 Active review",
            jira_key="PAY-104",
            jira_status="Code Review",
            pr_url="https://github.com/acme/orders/pull/104",
            pr_status="OPEN",
        )

        resolved = auto_resolve_completed_workstreams(db)
        assert resolved == ["ws:jira:PAY-101"]

        active_ids = {ws.id for ws in db.list_workstreams(include_resolved=False)}
        assert active_ids == {"ws:jira:PAY-102", "ws:jira:PAY-103", "ws:jira:PAY-104"}

        item_done = db.get_attention_item("item:jira:PAY-101")
        assert item_done is not None
        assert item_done.status == ItemStatus.resolved

        ledger = db.list_shadow_ledger(limit=10)
        assert len(ledger) == 1
        assert "Auto-resolved" in ledger[0].summary
        assert "Ready to Deploy" in ledger[0].summary
    finally:
        db.close()


def test_team_tag_matching() -> None:
    profile = ProfileConfig(
        user_handles=UserHandles(slack_id="U07ME", slack_display="Alex"),
        team_tags=["@backend-team"],
    )

    for text in (
        "@backend-team can someone check the payment webhook?",
        "<!subteam^S12345|@backend-team> please check retry logic?",
        "<!subteam^S12345|backend-team> who owns this endpoint?",
    ):
        ev = RawEventRecord(
            id="slack:t1",
            source=EventSource.slack,
            external_ref="C1:1",
            content_hash="h",
            ingested_at="2026-12-20T00:00:00Z",
            payload={"user": "U999", "text": text, "replies": []},
        )
        res = classify_deterministic(ev, profile)
        assert res.requires_my_action is True
        assert res.category == ItemCategory.TEAM_ASK_UNCLAIMED

    # Claimed by teammate -> muted
    claimed_ev = RawEventRecord(
        id="slack:t2",
        source=EventSource.slack,
        external_ref="C1:2",
        content_hash="h2",
        ingested_at="2026-12-20T00:00:00Z",
        payload={
            "user": "U999",
            "text": "<!subteam^S12345|@backend-team> can someone check this?",
            "replies": [{"user": "U888", "text": "taking it"}],
        },
    )
    claimed_res = classify_deterministic(claimed_ev, profile)
    assert claimed_res.requires_my_action is False
    assert claimed_res.claimed_or_answered_by_other is True
    assert claimed_res.category == ItemCategory.FYI_MUTED


async def test_slack_pr_review_completed_mark_and_cli_enrichment(tmp_path: Path) -> None:
    from unittest.mock import AsyncMock, patch

    from focus_cockpit.correlator import cleanup_muted_only_repo_workstreams
    from focus_cockpit.enricher import reconcile_slack_pr_items

    profile = ProfileConfig(
        user_handles=UserHandles(
            slack_id="U07ME",
            slack_display="Alex Dev",
            github_login="alex-dev",
        ),
        owned_services=["billing"],
    )

    # 1. Completed checkmark reaction on Slack PR review request -> auto-resolved
    ev_checked = RawEventRecord(
        id="slack:pr-checked",
        source=EventSource.slack,
        external_ref="C1:100",
        content_hash="hc",
        ingested_at="2026-12-20T00:00:00Z",
        payload={
            "user": "Jordan Lee",
            "user_id": "U888",
            "text": "Please review https://github.com/acme/billing/pull/436",
            "reactions": ["white_check_mark"],
            "replies": [],
        },
    )
    res_checked = classify_deterministic(ev_checked, profile)
    assert res_checked.requires_my_action is False
    assert res_checked.resolved_by_me is True
    assert res_checked.category == ItemCategory.PR_REVIEW_REQUEST

    # 2. Slack PR review linking Sentry issue + gh pr view metadata (unapproved vs approved)
    db = Database(tmp_path / "slack_pr_enrich.db")
    try:
        # Legacy muted-only catch-all repo workstream (from #sentry-status digest)
        ws_noise = db.upsert_workstream(
            workstream_id="ws:repo:billing",
            title="S3 regression in billing-frontend Memcached timeout",
            repo_path="/Users/dev/billing",
        )
        raw_noise, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C_SENTRY:1",
            content_hash="hn",
            payload={"channel_name": "sentry-status", "text": "S3 regression in billing-frontend"},
        )
        db.upsert_attention_item(
            item_id="item:noise:1",
            raw_event_id=raw_noise.id,
            workstream_id=ws_noise.id,
            status=ItemStatus.muted,
            category=ItemCategory.PROD_INCIDENT,
            effort_bucket=EffortBucket.SHORT_15M,
            imperative_summary="S3 regression in billing-frontend",
        )

        # Open Slack PR review item wrongly tagged as PROD_INCIDENT on ws:repo:billing
        raw_pr, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C_PR:436",
            deep_link="https://slack.example/C_PR/436",
            content_hash="hp",
            payload={
                "user": "Jordan Lee",
                "user_id": "U888",
                "text": "https://github.com/acme/billing/pull/436 Fix sentry https://acme.sentry.io/issues/1000200300/",
                "replies": [],
            },
        )
        db.upsert_attention_item(
            item_id="item:slack:pr436",
            raw_event_id=raw_pr.id,
            workstream_id=ws_noise.id,
            status=ItemStatus.active,
            category=ItemCategory.PROD_INCIDENT,
            effort_bucket=EffortBucket.SHORT_15M,
            imperative_summary="Fix sentry in prod",
        )

        unapproved_meta = {
            "owner": "acme",
            "repo": "billing",
            "number": 436,
            "url": "https://github.com/acme/billing/pull/436",
            "title": "PAY-1084 Concurrent insert aborted tx fix",
            "branch": "PAY-1084-blacklist-concurrent-insert",
            "state": "OPEN",
            "review_decision": None,
            "author_login": "jordan",
            "is_author": False,
            "approved_by_me": False,
            "is_closed_or_merged": False,
            "jira_key": "PAY-1084",
        }
        with patch(
            "focus_cockpit.enricher.fetch_github_pr_metadata",
            new=AsyncMock(return_value=unapproved_meta),
        ):
            await reconcile_slack_pr_items(db, profile)

        # PR item moved to ws:jira:PAY-1084 with PR URL & branch and reclassified to PR_REVIEW_REQUEST
        item_after = db.get_attention_item("item:slack:pr436")
        assert item_after is not None
        assert item_after.status == ItemStatus.active
        assert item_after.category == ItemCategory.PR_REVIEW_REQUEST
        assert item_after.workstream_id == "ws:jira:PAY-1084"

        ws_onb = db.get_workstream("ws:jira:PAY-1084")
        assert ws_onb is not None
        assert ws_onb.pr_url == "https://github.com/acme/billing/pull/436"
        assert ws_onb.git_branch == "PAY-1084-blacklist-concurrent-insert"

        # Muted-only ws:repo:billing was archived cleanly
        active_ws_ids = {ws.id for ws in db.list_workstreams(include_resolved=False)}
        assert "ws:repo:billing" not in active_ws_ids
        assert "ws:jira:PAY-1084" in active_ws_ids

        # Now user approves PR on GitHub -> reconcile auto-resolves item into Shadow Ledger
        approved_meta = {**unapproved_meta, "approved_by_me": True}
        with patch(
            "focus_cockpit.enricher.fetch_github_pr_metadata",
            new=AsyncMock(return_value=approved_meta),
        ):
            await reconcile_slack_pr_items(db, profile)

        item_resolved = db.get_attention_item("item:slack:pr436")
        assert item_resolved is not None
        assert item_resolved.status == ItemStatus.resolved
        ledger = db.list_shadow_ledger(limit=10)
        assert any(entry.item_id == "item:slack:pr436" for entry in ledger)
        assert cleanup_muted_only_repo_workstreams(db) == []
    finally:
        db.close()


async def test_live_reconciliation_edge_cases(tmp_path: Path) -> None:
    from unittest.mock import AsyncMock, patch

    from focus_cockpit.enricher import reconcile_slack_pr_items

    profile = ProfileConfig(
        user_handles=UserHandles(
            slack_id="U07ME",
            slack_display="Alex Dev",
            github_login="alex-dev",
        ),
        team_tags=["@backend-team"],
    )
    db = Database(tmp_path / "edge_reconcile.db")
    try:
        # 1. Multi-PR review thread (2 merged + 1 open approved by teammate, not requested for me)
        ws_1083 = db.upsert_workstream(
            workstream_id="ws:jira:PAY-1083",
            title="PAY-1083 Currency Policies",
            jira_key="PAY-1083",
            pr_url="https://github.com/acme/admin-console/pull/1164",
            pr_status="OPEN",
        )
        raw_1083, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C1:1083",
            content_hash="h1083",
            payload={
                "user": "Riley Chen",
                "user_id": "U900",
                "text": (
                    "please review "
                    "https://github.com/acme/commons/pull/773 "
                    "https://github.com/acme/orders/pull/861 "
                    "https://github.com/acme/admin-console/pull/1164"
                ),
            },
        )
        db.upsert_attention_item(
            item_id="item:slack:1083",
            raw_event_id=raw_1083.id,
            workstream_id=ws_1083.id,
            status=ItemStatus.active,
            category=ItemCategory.DIRECT_ASK,
            effort_bucket=EffortBucket.SHORT_15M,
            imperative_summary="Review PR linked in Slack thread for instruction update.",
        )

        # 2. Self-authored merged PR post on catch-all ws:repo:orders
        ws_orders = db.upsert_workstream(
            workstream_id="ws:repo:orders",
            title="Review PR linked in Slack thread for instruction update.",
            repo_path="/Users/dev/orders",
        )
        raw_837, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C1:837",
            content_hash="h837",
            payload={
                "user": "Alex Dev",
                "user_id": "U07ME",
                "reactions": ["white_check_mark"],
                "text": "https://github.com/acme/orders/pull/837",
            },
        )
        db.upsert_attention_item(
            item_id="item:slack:837",
            raw_event_id=raw_837.id,
            workstream_id=ws_orders.id,
            status=ItemStatus.active,
            category=ItemCategory.DIRECT_ASK,
            effort_bucket=EffortBucket.SHORT_15M,
            imperative_summary="Investigate payment processing failure in production",
        )

        # 3. Merged-PR workstream with jira_status=None and 0 open items -> auto-resolves
        db.upsert_workstream(
            workstream_id="ws:jira:PAY-1067",
            title="PAY-1067 Webhook token",
            jira_key="PAY-1067",
            pr_url="https://github.com/acme/orders/pull/836",
            pr_status="MERGED",
        )

        # 4. Merged-PR workstream with jira_status=None BUT breadcrumb note -> stays active
        db.upsert_workstream(
            workstream_id="ws:jira:PAY-1099",
            title="PAY-1099 Post-deploy verify",
            jira_key="PAY-1099",
            pr_url="https://github.com/acme/orders/pull/999",
            pr_status="MERGED",
            breadcrumb="Verify cron job after deploy",
        )

        # 5. Muted-only ws:jira:CMS-4820 -> archived
        ws_cms = db.upsert_workstream(
            workstream_id="ws:jira:CMS-4820",
            title="CMS-4820: Shoutouts",
            jira_key="CMS-4820",
        )
        raw_cms, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C_PARTY:1",
            content_hash="hcms",
            payload={"text": "Extra mile shoutouts"},
        )
        db.upsert_attention_item(
            item_id="item:slack:cms",
            raw_event_id=raw_cms.id,
            workstream_id=ws_cms.id,
            status=ItemStatus.muted,
            category=ItemCategory.FYI_MUTED,
            effort_bucket=EffortBucket.MICRO_2M,
            imperative_summary="Shoutouts",
        )

        # 6. Orphan active Slack item on already-resolved ws:jira:PAY-1014
        db.upsert_workstream(
            workstream_id="ws:jira:PAY-1014",
            title="PAY-1014 Soft KYC",
            jira_key="PAY-1014",
            pr_status="MERGED",
            jira_status="Ready to Deploy",
        )
        db.resolve_workstream("ws:jira:PAY-1014", resolved_at="2026-12-20T12:00:00Z")
        raw_1014, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C1:1014",
            content_hash="h1014",
            payload={"user": "Vitalii", "text": "PAY-1014 check this"},
        )
        db.upsert_attention_item(
            item_id="item:slack:1014",
            raw_event_id=raw_1014.id,
            workstream_id="ws:jira:PAY-1014",
            status=ItemStatus.active,
            category=ItemCategory.DIRECT_ASK,
            effort_bucket=EffortBucket.SHORT_15M,
            imperative_summary="Update AUTH service for PAY-1014",
            created_at="2026-12-19T12:00:00Z",
        )

        # 7. False PROD_INCIDENT Slack item without incident keywords
        raw_false_inc, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C_CB:1",
            content_hash="hcb",
            payload={
                "user": "Teodor",
                "text": (
                    "The remaining part of the BE implementation was handed over. "
                    "Still waiting on completing request "
                    "<https://acme.slack.com/archives/C01PAYMNTS1/p1796044314221969?thread_ts=1793775295.049169>"
                ),
            },
        )
        db.upsert_attention_item(
            item_id="item:slack:cb",
            raw_event_id=raw_false_inc.id,
            workstream_id=None,
            status=ItemStatus.active,
            category=ItemCategory.PROD_INCIDENT,
            effort_bucket=EffortBucket.SHORT_15M,
            urgency=2,
            imperative_summary="Follow up on chargeback representation request",
        )

        meta_map = {
            ("acme", "commons", 773): {
                "owner": "acme",
                "repo": "commons",
                "number": 773,
                "url": "https://github.com/acme/commons/pull/773",
                "title": "PAY-1083 Audit type",
                "branch": "PAY-1083",
                "state": "MERGED",
                "review_decision": None,
                "author_login": "riley",
                "is_author": False,
                "approved_by_me": False,
                "approved_by_any": True,
                "requested_for_me": False,
                "is_closed_or_merged": True,
                "jira_key": "PAY-1083",
            },
            ("acme", "orders", 861): {
                "owner": "acme",
                "repo": "orders",
                "number": 861,
                "url": "https://github.com/acme/orders/pull/861",
                "title": "PAY-1083 Backend",
                "branch": "PAY-1083",
                "state": "MERGED",
                "review_decision": None,
                "author_login": "riley",
                "is_author": False,
                "approved_by_me": False,
                "approved_by_any": True,
                "requested_for_me": False,
                "is_closed_or_merged": True,
                "jira_key": "PAY-1083",
            },
            ("acme", "admin-console", 1164): {
                "owner": "acme",
                "repo": "admin-console",
                "number": 1164,
                "url": "https://github.com/acme/admin-console/pull/1164",
                "title": "PAY-1083 Brand app",
                "branch": "PAY-1083",
                "state": "OPEN",
                "review_decision": None,
                "author_login": "riley",
                "is_author": False,
                "approved_by_me": False,
                "approved_by_any": True,
                "requested_for_me": False,
                "is_closed_or_merged": False,
                "jira_key": "PAY-1083",
            },
            ("acme", "orders", 837): {
                "owner": "acme",
                "repo": "orders",
                "number": 837,
                "url": "https://github.com/acme/orders/pull/837",
                "title": "PAY-1068 Email trim",
                "branch": "PAY-1068",
                "state": "MERGED",
                "review_decision": None,
                "author_login": "alex-dev",
                "is_author": True,
                "approved_by_me": False,
                "approved_by_any": True,
                "requested_for_me": False,
                "is_closed_or_merged": True,
                "jira_key": "PAY-1068",
            },
        }

        async def fake_fetch(owner: str, repo: str, number: int, *, github_login: str = "", **_kwargs: Any):
            del github_login
            return meta_map.get((owner, repo, number))

        with patch("focus_cockpit.enricher.fetch_github_pr_metadata", side_effect=fake_fetch):
            await reconcile_slack_pr_items(db, profile)

        assert db.get_attention_item("item:slack:1083").status == ItemStatus.resolved
        assert db.get_attention_item("item:slack:837").status == ItemStatus.resolved
        assert db.get_attention_item("item:slack:1014").status == ItemStatus.resolved

        cb_item = db.get_attention_item("item:slack:cb")
        assert cb_item.category == ItemCategory.DIRECT_ASK
        assert cb_item.urgency == 1

        active_ws_ids = {ws.id for ws in db.list_workstreams(include_resolved=False)}
        assert "ws:jira:PAY-1083" not in active_ws_ids
        assert "ws:repo:orders" not in active_ws_ids
        assert "ws:jira:PAY-1067" not in active_ws_ids
        assert "ws:jira:CMS-4820" not in active_ws_ids
        assert "ws:jira:PAY-1099" in active_ws_ids
    finally:
        db.close()


async def test_slack_reply_jira_key_and_transitive_archive_link_to_active_workstream(
    tmp_path: Path,
) -> None:
    from unittest.mock import AsyncMock, patch

    from focus_cockpit.enricher import reconcile_slack_pr_items

    profile = _profile()
    db = Database(tmp_path / "transitive.db")
    try:
        db.upsert_workstream(
            workstream_id="ws:jira:PAY-1094",
            title="PAY-1094: [BE][Webhook] Investigate duplicate users",
            jira_key="PAY-1094",
            jira_status="To Do",
        )
        # Also simulate historical BIL-6650 as resolved
        db.upsert_workstream(
            workstream_id="ws:jira:BIL-6650",
            title="BIL-6650: Old Webhook external_id issue",
            jira_key="BIL-6650",
            jira_status="Done",
        )
        db.resolve_workstream("ws:jira:BIL-6650")

        enricher = Enricher(db, profile)

        # 1. Parent thread authored by Alex cites BIL-6650; reply 13 cites PAY-1094; reply 14 from Jordan.
        parent_raw, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C01BACKEND1:1797518907.147839",
            deep_link="https://acme.slack.com/archives/C01BACKEND1/p1797518907147839",
            content_hash="hp1094",
            payload={
                "channel_id": "C01BACKEND1",
                "channel_name": "team-backend-internal",
                "user": "U123ME",
                "user_id": "U123ME",
                "text": "Investigating duplicate users related to BIL-6650",
                "replies": [
                    {
                        "ts": "1797520000.000100",
                        "user": "Dana",
                        "user_id": "U555",
                        "text": "Created https://acme.atlassian.net/jira/browse/PAY-1094",
                    },
                    {
                        "ts": "1797520100.000200",
                        "user": "Jordan",
                        "user_id": "U888",
                        "text": "Forgot to mention, ran the script, about 20 percent progress so far",
                    },
                ],
            },
        )

        # Even if LLM classifies as FYI_MUTED, it links to active PAY-1094 and promotes to waiting_reply.
        async def fake_muted_llm(url, **_kwargs):
            content = json.dumps(
                {
                    "requires_my_action": False,
                    "category": "FYI_MUTED",
                    "effort_bucket": "MICRO_2M",
                    "urgency": 0,
                    "claimed_or_answered_by_other": True,
                    "resolved_by_me": False,
                    "workstream_key_hint": None,
                    "imperative_summary": "Track Webhook duplicate user cleanup script",
                    "mute_or_rank_reason": "Teammate running script.",
                }
            )
            return httpx.Response(
                200,
                json={"message": {"content": content}},
                request=httpx.Request("POST", url),
            )

        with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=fake_muted_llm)):
            parent_item = await enricher.process_raw_event(parent_raw, changed=True)

        assert parent_item is not None
        assert parent_item.workstream_id == "ws:jira:PAY-1094"
        assert parent_item.status == ItemStatus.waiting_reply

        # 2. DM links to the parent thread archive URL with no Jira key of its own.
        dm_raw, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="D01DIRECTM1:1797523876.805199",
            deep_link="https://acme.slack.com/archives/D01DIRECTM1/p1797523876805199",
            content_hash="hdm1094",
            payload={
                "channel_id": "D01DIRECTM1",
                "channel_name": "DM",
                "user": "U123ME",
                "user_id": "U123ME",
                "is_dm": True,
                "text": "hey, please take a look <https://acme.slack.com/archives/C01BACKEND1/p1797518907147839>",
                "replies": [],
            },
        )
        with patch("httpx.AsyncClient.post", side_effect=httpx.ConnectError("offline")):
            dm_item = await enricher.process_raw_event(dm_raw, changed=True)

        assert dm_item is not None
        assert dm_item.workstream_id == "ws:jira:PAY-1094"
        assert dm_item.status == ItemStatus.waiting_reply

        # 3. Verify Pass C reconciles pre-existing unlinked muted parent + unlinked waiting_reply DM,
        # and does NOT fuzzy-match "payment service accounts" onto ws:jira:PAY-107.
        db.upsert_workstream(
            workstream_id="ws:jira:PAY-107",
            title="PAY-107: [BE] To migrate payment billing check to temporal",
            jira_key="PAY-107",
            jira_status="Code Review",
        )
        cb_raw, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C01TEAMCH11:1796044237.491489",
            content_hash="hcb_pay",
            payload={
                "channel_id": "C01TEAMCH11",
                "channel_name": "it_support",
                "user": "Someone",
                "text": "Please grant storage.objectViewer role to payment service accounts",
                "replies": [],
            },
        )
        db.upsert_attention_item(
            item_id="item:slack:cb_pay",
            raw_event_id=cb_raw.id,
            workstream_id=None,
            status=ItemStatus.active,
            category=ItemCategory.DIRECT_ASK,
            effort_bucket=EffortBucket.SHORT_15M,
            imperative_summary="Grant storage.objectViewer role to payment service accounts",
        )
        db.upsert_attention_item(
            item_id=parent_item.id,
            raw_event_id=parent_raw.id,
            workstream_id=None,
            status=ItemStatus.muted,
            category=ItemCategory.FYI_MUTED,
            effort_bucket=EffortBucket.MICRO_2M,
            imperative_summary=parent_item.imperative_summary,
        )
        db.upsert_attention_item(
            item_id=dm_item.id,
            raw_event_id=dm_raw.id,
            workstream_id=None,
            status=ItemStatus.waiting_reply,
            category=ItemCategory.FYI_MUTED,
            effort_bucket=EffortBucket.MICRO_2M,
            imperative_summary=dm_item.imperative_summary,
        )

        await reconcile_slack_pr_items(db, profile)

        parent_after = db.get_attention_item(parent_item.id)
        dm_after = db.get_attention_item(dm_item.id)
        cb_after = db.get_attention_item("item:slack:cb_pay")
        assert parent_after is not None
        assert parent_after.workstream_id == "ws:jira:PAY-1094"
        assert parent_after.status == ItemStatus.waiting_reply
        assert dm_after is not None
        assert dm_after.workstream_id == "ws:jira:PAY-1094"
        assert dm_after.status == ItemStatus.waiting_reply
        assert cb_after is not None
        assert cb_after.workstream_id is None
    finally:
        db.close()


async def test_slack_final_user_reply_guardrail_and_reconciliation(tmp_path: Path) -> None:
    from unittest.mock import AsyncMock, patch

    from focus_cockpit.enricher import reconcile_slack_pr_items

    profile = _profile()
    db = Database(tmp_path / "final_reply.db")
    try:
        enricher = Enricher(db, profile)

        # 1. LLM ignores prompt rule and returns active DIRECT_ASK despite user's final reply "now works, thanks".
        ev_thanks, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C01PLATFRM1:1797499621.226669",
            deep_link="https://acme.enterprise.slack.com/archives/C01PLATFRM1/p1797499621226669",
            content_hash="h_thanks",
            payload={
                "channel_id": "C01PLATFRM1",
                "channel_name": "ysi_webhook",
                "user": "Dana Rivera",
                "user_id": "U01DANARIV1",
                "text": "Who can provide access to YSI Webhook?",
                "replies": [
                    {"ts": "1797500437.656099", "user": "Jahn", "user_id": "U01RILEYCH1", "text": "password reset link sent."},
                    {"ts": "1797500502.032879", "user": "Someone", "user_id": "U123ME", "text": "now works, thanks"},
                ],
            },
        )

        async def fake_active_llm(url, **_kwargs):
            content = json.dumps(
                {
                    "requires_my_action": True,
                    "category": "DIRECT_ASK",
                    "effort_bucket": "SHORT_15M",
                    "urgency": 1,
                    "claimed_or_answered_by_other": False,
                    "resolved_by_me": False,
                    "workstream_key_hint": None,
                    "imperative_summary": "Password reset link sent.",
                    "mute_or_rank_reason": "Requires immediate action.",
                }
            )
            return httpx.Response(200, json={"message": {"content": content}}, request=httpx.Request("POST", url))

        with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=fake_active_llm)):
            item_resolved = await enricher.process_raw_event(ev_thanks, changed=True)

        assert item_resolved is not None
        assert item_resolved.status == ItemStatus.resolved
        assert item_resolved.resolved_at is not None
        ledger = db.list_shadow_ledger(limit=10)
        assert any(entry.item_id == item_resolved.id for entry in ledger)

        # 2. Final reply by the user ending with "?" moves thread to waiting_reply instead of resolved.
        ev_question, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C01PLATFRM1:2000000000.000001",
            content_hash="h_question",
            payload={
                "channel_id": "C01PLATFRM1",
                "channel_name": "ysi_webhook",
                "user": "Dana Rivera",
                "user_id": "U01DANARIV1",
                "text": "Can you check this?",
                "replies": [
                    {"ts": "2000000001.000001", "user": "Alex", "user_id": "U123ME", "text": "Which environment is affected?"},
                ],
            },
        )
        with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=fake_active_llm)):
            item_waiting = await enricher.process_raw_event(ev_question, changed=True)

        assert item_waiting is not None
        assert item_waiting.status == ItemStatus.waiting_reply

        # 3. Pre-existing active Slack item whose final reply is by the user gets auto-resolved by reconcile_slack_pr_items.
        ev_stale, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C999:3000000000.000001",
            deep_link="https://acme.enterprise.slack.com/archives/C999/p3000000000000001",
            content_hash="h_stale",
            payload={
                "channel_id": "C999",
                "channel_name": "support",
                "user": "Teammate",
                "user_id": "U999",
                "text": "Reset sent",
                "replies": [
                    {"ts": "3000000001.000001", "user": "Alex", "user_id": "U123ME", "text": "now works, thanks"},
                ],
            },
        )
        db.upsert_attention_item(
            item_id="item:slack:stale_thanks",
            raw_event_id=ev_stale.id,
            workstream_id=None,
            status=ItemStatus.active,
            category=ItemCategory.DIRECT_ASK,
            effort_bucket=EffortBucket.SHORT_15M,
            imperative_summary="Password reset link sent.",
        )

        await reconcile_slack_pr_items(db, profile)

        stale_after = db.get_attention_item("item:slack:stale_thanks")
        assert stale_after is not None
        assert stale_after.status == ItemStatus.resolved
        assert any(entry.item_id == "item:slack:stale_thanks" for entry in db.list_shadow_ledger(limit=10))
    finally:
        db.close()


async def test_llm_topic_matching_prefers_active_hint_and_reconciles_slack_and_claude(
    tmp_path: Path,
) -> None:
    from unittest.mock import AsyncMock, patch

    from focus_cockpit.enricher import (
        reconcile_claude_session_topics,
        reconcile_slack_topics_with_llm,
    )
    from focus_cockpit.models import ClaudeSessionState

    def _ollama_response(content: str, url: str = "http://127.0.0.1:11434/api/chat") -> httpx.Response:
        return httpx.Response(
            200,
            json={"message": {"content": content}},
            request=httpx.Request("POST", url),
        )

    db = Database(tmp_path / "llm_topics.db")
    profile = ProfileConfig(
        user_handles=UserHandles(slack_id="U123ME", slack_display="Alex"),
        llm=LLMConfig(provider="ollama", base_url="http://127.0.0.1:11434", model="lfm2.5:8b"),
    )
    enricher = Enricher(db, profile)

    try:
        db.upsert_workstream(
            workstream_id="ws:jira:PAY-1094",
            title="PAY-1094: [BE][Webhook] Investigate and clean up duplicate users created by external_id mismatch",
            jira_key="PAY-1094",
            jira_status="To Do",
        )
        # 1. Slack message mentions past bug BIL-6650, LLM returns active PAY-1094 hint.
        ev_slack, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C01SERVICX1:1797850849.104489",
            deep_link="https://acme.enterprise.slack.com/archives/C01SERVICX1/p1797850849104489",
            content_hash="h_frd_onb",
            payload={
                "channel_id": "C01SERVICX1",
                "channel_name": "xf-billing-product",
                "user": "Dana Rivera",
                "user_id": "U05K1",
                "text": "Context: A past bug (BIL-6650, now fixed) caused duplicate Webhook users with 422 DuplicateValue.",
            },
        )

        async def fake_enrich_post(*args, **kwargs):
            req_json = kwargs["json"]
            assert "PAY-1094" in req_json["messages"][0]["content"]
            return _ollama_response(
                json.dumps(
                    {
                        "requires_my_action": True,
                        "category": "DIRECT_ASK",
                        "effort_bucket": "DEEP_30M_PLUS",
                        "urgency": 1,
                        "claimed_or_answered_by_other": False,
                        "resolved_by_me": False,
                        "workstream_key_hint": "PAY-1094",
                        "imperative_summary": "Decide Webhook duplicate user external_id format",
                        "mute_or_rank_reason": "Matches active ticket PAY-1094.",
                    }
                )
            )

        with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=fake_enrich_post)):
            saved_slack = await enricher.process_raw_event(ev_slack, changed=True)

        assert saved_slack is not None
        assert saved_slack.workstream_id == "ws:jira:PAY-1094"
        assert db.get_workstream("ws:jira:BIL-6650") is None

        # 2. Existing Slack item stuck on phantom ws:jira:BIL-6650 gets moved to PAY-1094,
        # phantom gets archived, and second run hits topic_match_hash cache.
        db.upsert_workstream(
            workstream_id="ws:jira:BIL-6650",
            title="BIL-6650: Old duplicate bug",
            jira_key="BIL-6650",
            jira_status=None,
        )
        ev_phantom, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C01SERVICX1:1797850999.000001",
            deep_link="https://acme.enterprise.slack.com/archives/C01SERVICX1/p1797850999000001",
            content_hash="h_phantom",
            payload={
                "channel_id": "C01SERVICX1",
                "user": "Dana",
                "text": "BIL-6650 duplicate Webhook 422 users cleanup options",
            },
        )
        db.upsert_attention_item(
            item_id="item:slack:phantom",
            raw_event_id=ev_phantom.id,
            workstream_id="ws:jira:BIL-6650",
            status=ItemStatus.active,
            category=ItemCategory.DIRECT_ASK,
            effort_bucket=EffortBucket.SHORT_15M,
            imperative_summary="Review Webhook duplicate user options",
        )

        slack_calls = 0

        async def fake_slack_match(*args, **kwargs):
            nonlocal slack_calls
            slack_calls += 1
            return _ollama_response(
                json.dumps(
                    {
                        "workstream_id": "PAY-1094",
                        "confidence": "high",
                        "reason": "Both cover Webhook duplicate users and external_id mismatch.",
                    }
                )
            )

        with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=fake_slack_match)):
            moved = await reconcile_slack_topics_with_llm(db, profile, enricher)
            moved_again = await reconcile_slack_topics_with_llm(db, profile, enricher)

        assert moved == 1
        assert moved_again == 0
        assert slack_calls == 1
        assert db.get_attention_item("item:slack:phantom").workstream_id == "ws:jira:PAY-1094"
        assert db.get_workstream("ws:jira:BIL-6650").status == "resolved"

        # 3. Claude session linking: matching session links + syncs open :ready item;
        # unrelated session stays unlinked and is cached.
        db.upsert_claude_session(
            session_id="sess-webhook",
            cwd="/Users/dev/auth/webhook-idempotency-fix",
            git_branch="ONB-1056_old_branch",
            state=ClaudeSessionState.READY,
            last_summary="Shared account IDs in prod Webhook CSV",
        )
        ev_claude, _ = db.upsert_raw_event(
            event_id="claude:sess-webhook:ready",
            source=EventSource.claude,
            external_ref="sess-webhook:ready",
            content_hash="h_claude_ready",
            payload={"session_id": "sess-webhook", "state": "READY"},
        )
        db.upsert_attention_item(
            item_id="item:claude:sess-webhook:ready",
            raw_event_id=ev_claude.id,
            workstream_id=None,
            status=ItemStatus.active,
            category=ItemCategory.AGENT_BLOCKED,
            effort_bucket=EffortBucket.MICRO_2M,
            imperative_summary="Check Claude (webhook-idempotency-fix): Shared account IDs",
        )
        db.upsert_claude_session(
            session_id="sess-unrelated",
            cwd="/Users/dev/billing",
            git_branch="dev",
            state=ClaudeSessionState.IDLE,
            last_summary="AUTH-6580 improvement options",
        )

        claude_calls = 0

        async def fake_claude_match(*args, **kwargs):
            nonlocal claude_calls
            claude_calls += 1
            body = json.loads(kwargs["json"]["messages"][1]["content"])
            summary = body["subject"]["summary"] or ""
            if "Webhook" in summary:
                return _ollama_response(
                    json.dumps(
                        {
                            "workstream_id": "ws:jira:PAY-1094",
                            "confidence": "high",
                            "reason": "Investigates Webhook external_id duplicate users.",
                        }
                    )
                )
            return _ollama_response(
                json.dumps(
                    {
                        "workstream_id": None,
                        "confidence": "low",
                        "reason": "Not related",
                    }
                )
            )

        with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=fake_claude_match)):
            linked = await reconcile_claude_session_topics(db, profile, enricher)
            linked_again = await reconcile_claude_session_topics(db, profile, enricher)

        assert linked == 1
        assert linked_again == 0
        # Only sess-webhook invokes the LLM; sess-unrelated (AUTH-6580) is rejected deterministically.
        assert claude_calls == 1
        assert db.get_claude_session("sess-webhook").workstream_id == "ws:jira:PAY-1094"
        assert db.get_attention_item("item:claude:sess-webhook:ready").workstream_id == "ws:jira:PAY-1094"
        assert db.get_claude_session("sess-unrelated").workstream_id is None
    finally:
        db.close()


async def test_anti_hallucination_guards_phantom_merged_pr_and_repair(
    tmp_path: Path,
) -> None:
    from unittest.mock import AsyncMock, patch

    from focus_cockpit.enricher import (
        reconcile_claude_session_topics,
        reconcile_slack_topics_with_llm,
        repair_stale_topic_links,
    )
    from focus_cockpit.models import ClaudeSessionState

    def _ollama_response(content: str, url: str = "http://127.0.0.1:11434/api/chat") -> httpx.Response:
        return httpx.Response(
            200,
            json={"message": {"content": content}},
            request=httpx.Request("POST", url),
        )

    db = Database(tmp_path / "anti_hallucination.db")
    profile = ProfileConfig(
        user_handles=UserHandles(slack_id="U123ME", slack_display="Alex"),
        llm=LLMConfig(provider="ollama", base_url="http://127.0.0.1:11434", model="lfm2.5:8b"),
    )
    enricher = Enricher(db, profile)

    try:
        db.upsert_workstream(
            workstream_id="ws:jira:PAY-1094",
            title="PAY-1094: [BE][Webhook] Investigate and clean up duplicate users created by external_id mismatch",
            jira_key="PAY-1094",
            jira_status="To Do",
        )
        db.upsert_workstream(
            workstream_id="ws:jira:PAY-107",
            title="PAY-107: [BE] To migrate payment billing check to temporal",
            jira_key="PAY-107",
            jira_status="Code Review",
        )
        # Phantom workstream with MERGED PR and jira_status=None (exact BIL-6650 live bug)
        db.upsert_workstream(
            workstream_id="ws:jira:BIL-6650",
            title="BIL-6650: Need guidance on merging ~261k duplicate Webhook accounts",
            jira_key="BIL-6650",
            jira_status=None,
            pr_url="https://github.com/acme/auth/pull/260",
            pr_status="MERGED",
        )
        ev_frd, _ = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref="C01SERVICX1:1797850849.104489",
            content_hash="h_frd",
            payload={
                "channel_id": "C01SERVICX1",
                "user": "Dana",
                "text": "BIL-6650 duplicate Webhook users 422 external_id mismatch",
            },
        )
        db.upsert_attention_item(
            item_id="item:slack:frd",
            raw_event_id=ev_frd.id,
            workstream_id="ws:jira:BIL-6650",
            status=ItemStatus.active,
            category=ItemCategory.DIRECT_ASK,
            effort_bucket=EffortBucket.DEEP_30M_PLUS,
            imperative_summary="Decide Webhook duplicate user external_id format",
        )

        # Seed bad existing links to be repaired
        db.upsert_claude_session(
            session_id="sess-bad-branch",
            workstream_id="ws:jira:PAY-107",
            cwd="/Users/dev/payment",
            git_branch="PAY-851",
            state=ClaudeSessionState.IDLE,
            last_summary="Account deposit/withdrawal sum",
        )
        db.upsert_claude_session(
            session_id="sess-bad-ticket",
            workstream_id="ws:jira:PAY-1094",
            cwd="/Users/dev/auth",
            git_branch="ONB-1056_webhook_fix",
            state=ClaudeSessionState.IDLE,
            last_summary="PAY-1056 KYC failed Webhook tickets send template group",
        )
        db.update_claude_session_topic_match(
            "sess-bad-ticket",
            workstream_id="ws:jira:PAY-1094",
            topic_match_hash="old-v1",
            topic_match_reason="Hallucinated v1 match",
            update_workstream=True,
        )
        db.upsert_claude_session(
            session_id="sess-bad-generic",
            workstream_id="ws:jira:PAY-1094",
            cwd="/Users/dev/auth",
            git_branch="ONB-1056_webhook_fix",
            state=ClaudeSessionState.IDLE,
            last_summary="Issue review",
        )
        db.update_claude_session_topic_match(
            "sess-bad-generic",
            workstream_id="ws:jira:PAY-1094",
            topic_match_hash="old-v1",
            topic_match_reason="Hallucinated v1 match",
            update_workstream=True,
        )
        db.upsert_claude_session(
            session_id="sess-bad-phantom",
            workstream_id="ws:jira:BIL-6650",
            cwd="/Users/dev/billing",
            git_branch="dev",
            state=ClaudeSessionState.IDLE,
            last_summary="AUTH-6580 improvement options",
        )
        db.upsert_claude_session(
            session_id="sess-good-webhook",
            workstream_id="ws:jira:PAY-1094",
            cwd="/Users/dev/auth/webhook-idempotency-fix",
            git_branch="ONB-1056_webhook_fix",
            state=ClaudeSessionState.IDLE,
            last_summary="shared-account-ids-in-webhook.csv export",
        )
        db.update_claude_session_topic_match(
            "sess-good-webhook",
            workstream_id="ws:jira:PAY-1094",
            topic_match_hash="old-v1",
            topic_match_reason="Valid match",
            update_workstream=True,
        )

        # 1. repair_stale_topic_links unlinks all 4 bad sessions and preserves the valid Webhook session
        repair_stale_topic_links(db)
        assert db.get_claude_session("sess-bad-branch").workstream_id is None
        assert db.get_claude_session("sess-bad-ticket").workstream_id is None
        assert db.get_claude_session("sess-bad-generic").workstream_id is None
        assert db.get_claude_session("sess-bad-phantom").workstream_id is None
        assert db.get_claude_session("sess-good-webhook").workstream_id == "ws:jira:PAY-1094"

        # 2. reconcile_slack_topics_with_llm moves Slack item from phantom MERGED-PR BIL-6650 -> PAY-1094 and archives BIL-6650
        async def fake_slack_high(*args, **kwargs):
            return _ollama_response(
                json.dumps(
                    {
                        "workstream_id": "ws:jira:PAY-1094",
                        "confidence": "high",
                        "evidence": "duplicate Webhook users external_id",
                        "reason": "Same Webhook duplicate user issue.",
                    }
                )
            )

        with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=fake_slack_high)):
            moved = await reconcile_slack_topics_with_llm(db, profile, enricher)

        assert moved == 1
        assert db.get_attention_item("item:slack:frd").workstream_id == "ws:jira:PAY-1094"
        assert db.get_workstream("ws:jira:BIL-6650").status == "resolved"

        # 3. Hallucinating 8B LLM returning high confidence for unrelated sessions is rejected
        for sid, summary, branch in (
            ("s-elk", "YSI ELK access", "dev"),
            ("s-review", "Issue review", "dev"),
            ("s-onb1056", "PAY-1056 KYC failed Webhook tickets", "PAY-1056"),
            ("s-acc6580", "AUTH-6580 improvement options", "dev"),
            ("s-sentry", "Sentry issue BACKEND-4GFJ", "dev"),
        ):
            db.upsert_claude_session(
                session_id=sid,
                cwd="/Users/dev/auth",
                git_branch=branch,
                state=ClaudeSessionState.IDLE,
                last_summary=summary,
            )

        async def always_hallucinate_high(*args, **kwargs):
            return _ollama_response(
                json.dumps(
                    {
                        "workstream_id": "ws:jira:PAY-1094",
                        "confidence": "high",
                        "evidence": "hallucinated",
                        "reason": "Merging duplicate Webhook accounts",
                    }
                )
            )

        with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=always_hallucinate_high)):
            linked = await reconcile_claude_session_topics(
                db,
                profile,
                enricher,
                session_ids=["s-elk", "s-review", "s-onb1056", "s-acc6580", "s-sentry"],
                max_sessions=10,
            )

        assert linked == 0
        for sid in ("s-elk", "s-review", "s-onb1056", "s-acc6580", "s-sentry"):
            assert db.get_claude_session(sid).workstream_id is None

        # 4. Medium confidence match is rejected even when domain overlaps
        db.upsert_claude_session(
            session_id="s-medium",
            cwd="/Users/dev/auth",
            git_branch="dev",
            state=ClaudeSessionState.IDLE,
            last_summary="Webhook duplicate check",
        )

        async def return_medium(*args, **kwargs):
            return _ollama_response(
                json.dumps(
                    {
                        "workstream_id": "ws:jira:PAY-1094",
                        "confidence": "medium",
                        "evidence": "Webhook duplicate",
                        "reason": "Might be related.",
                    }
                )
            )

        with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=return_medium)):
            med_linked = await reconcile_claude_session_topics(
                db,
                profile,
                enricher,
                session_ids=["s-medium"],
                max_sessions=1,
            )

        assert med_linked == 0
        assert db.get_claude_session("s-medium").workstream_id is None
    finally:
        db.close()
