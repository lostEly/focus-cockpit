"""Tests for PagerDuty on-duty resolver, Sentry exact filter, and Jira current-sprint filter."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from focus_cockpit.api.app import create_app
from focus_cockpit.config import JiraConfig, PagerDutyConfig, ProfileConfig, SentryConfig, UserHandles
from focus_cockpit.db import Database
from focus_cockpit.enricher import Enricher
from focus_cockpit.ingest.jira import _build_jql
from focus_cockpit.ingest.pagerduty import (
    ON_DUTY_OVERRIDE_KEY,
    parse_pagerduty_ical,
    parse_pagerduty_oncalls_response,
    resolve_on_duty,
)
from focus_cockpit.ingest.sentry import poll_sentry
from focus_cockpit.models import EffortBucket, EventSource, ItemCategory, ItemStatus


def test_parse_pagerduty_oncalls_response() -> None:
    now = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)
    payload = {
        "oncalls": [
            {
                "start": "2026-12-19T00:00:00Z",
                "end": "2026-12-21T00:00:00Z",
                "schedule": {"summary": "Backend Primary"},
                "user": {"name": "Alex Dev", "email": "alex.dev@example.com"},
            }
        ]
    }
    active = parse_pagerduty_oncalls_response(
        payload, user_email="alex.dev@example.com", now=now
    )
    assert active.on_duty is True
    assert active.schedule_name == "Backend Primary"

    other = parse_pagerduty_oncalls_response(
        payload, user_email="teammate@example.com", now=now
    )
    assert other.on_duty is False

    later = datetime(2026, 12, 25, 10, 0, 0, tzinfo=UTC)
    expired = parse_pagerduty_oncalls_response(
        payload, user_email="alex.dev@example.com", now=later
    )
    assert expired.on_duty is False


def test_parse_pagerduty_ical() -> None:
    ics = (
        "BEGIN:VCALENDAR\r\n"
        "BEGIN:VEVENT\r\n"
        "DTSTART:20261219T080000Z\r\n"
        "DTEND:20261221T080000Z\r\n"
        "SUMMARY:On Call - Alex Dev (Backend)\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )
    inside = datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
    res_in = parse_pagerduty_ical(
        ics, user_email="alex.dev@example.com", display_name="Alex Dev", now=inside
    )
    assert res_in.on_duty is True
    assert "Backend" in (res_in.schedule_name or "")

    outside = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
    res_out = parse_pagerduty_ical(
        ics, user_email="alex.dev@example.com", display_name="Alex Dev", now=outside
    )
    assert res_out.on_duty is False


@pytest.mark.asyncio
async def test_sentry_off_duty_suppression_and_exact_query(tmp_path: Path) -> None:
    db = Database(tmp_path / "sentry.db")
    profile = ProfileConfig(
        user_handles=UserHandles(email="alex@example.com"),
        sentry=SentryConfig(
            project="999001",
            query="is:unresolved service:[payment-*,checkout-api]",
            period="14d",
            sort="date",
            only_when_on_duty=True,
        ),
        pagerduty=PagerDutyConfig(region="eu"),
    )

    calls: list[tuple[str, dict[str, Any]]] = []

    class FakeServer:
        name = "sentry-prod"

    class FakeClient:
        def find_server(self, keywords):
            return FakeServer()

        async def list_tools(self, server):
            return ["mcp-sentry-prod-search-issues"]

        async def call_read_only_tool(self, server, tool_name, arguments):
            calls.append((tool_name, arguments))
            return {
                "issues": [
                    {
                        "id": "BACKEND-99",
                        "project": {"slug": "backend"},
                        "title": "Billing timeout",
                        "level": "error",
                        "count": 7,
                        "permalink": "https://acme.sentry.io/issues/BACKEND-99",
                    }
                ]
            }

    try:
        # Unconfigured PagerDuty -> off duty -> Sentry suppressed (no MCP call!)
        health_off = await poll_sentry(db, profile, FakeClient())
        assert health_off.status.value == "ok"
        assert "off duty" in health_off.detail.lower()
        assert calls == []

        # Manual override ON -> exact projectSlugOrId/query/period/sort passed, issue NOT dropped
        db.set_app_state(ON_DUTY_OVERRIDE_KEY, "on")
        duty = await resolve_on_duty(db, profile)
        assert duty.on_duty is True and duty.source == "manual"

        health_on = await poll_sentry(db, profile, FakeClient())
        assert health_on.status.value == "ok"
        assert len(calls) == 1
        assert calls[0][1]["projectSlugOrId"] == "999001"
        assert calls[0][1]["query"] == "is:unresolved service:[payment-*,checkout-api]"
        assert calls[0][1]["period"] == "14d"
        assert calls[0][1]["sort"] == "date"
        assert db.get_raw_event("sentry:BACKEND-99") is not None
    finally:
        db.close()


@pytest.mark.asyncio
async def test_jira_current_sprint_jql_and_backlog_muting(tmp_path: Path) -> None:
    profile = ProfileConfig(jira=JiraConfig(current_sprint_only=True))
    jql_backfill = _build_jql(profile, None, days=10)
    assert "sprint in openSprints()" in jql_backfill
    jql_live = _build_jql(profile, None, days=None)
    assert "sprint in openSprints()" in jql_live

    db = Database(tmp_path / "jira_sprint.db")
    try:
        enricher = Enricher(db, profile)
        ev, _ = db.upsert_raw_event(
            source=EventSource.jira,
            external_ref="PAY-999",
            deep_link="https://acme.atlassian.net/browse/PAY-999",
            content_hash="b1",
            payload={
                "key": "PAY-999",
                "summary": "Some future candidate",
                "status": "Sprint Candidate",
                "priority": "Medium",
                "labels": [],
            },
        )
        with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=Exception("fallback"))):
            pass
        import httpx

        async def fake_llm(url, **_kwargs):
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": '{"requires_my_action": true, "category": "PLANNED_TICKET", "effort_bucket": "SHORT_15M", "urgency": 1, "claimed_or_answered_by_other": false, "resolved_by_me": false, "workstream_key_hint": "PAY-999", "imperative_summary": "Work on PAY-999", "mute_or_rank_reason": "open"}'
                    }
                },
                request=httpx.Request("POST", url),
            )

        with patch("httpx.AsyncClient.post", new=AsyncMock(side_effect=fake_llm)):
            item = await enricher.process_raw_event(ev, changed=True)

        assert item is not None
        assert item.status == ItemStatus.muted
        assert item.category == ItemCategory.FYI_MUTED
        assert "not in active sprint" in (item.llm_reason or "").lower()
    finally:
        db.close()


def test_on_duty_api_endpoint_mutes_sentry_when_off(tmp_path: Path) -> None:
    profile = ProfileConfig(
        sentry=SentryConfig(only_when_on_duty=True),
        pagerduty=PagerDutyConfig(region="eu"),
    )
    app = create_app(
        db_path=tmp_path / "onduty.db",
        profile=profile,
        profile_path=tmp_path / "profile.yaml",
        start_background_tasks=False,
    )
    db = app.state.db
    with TestClient(app) as client:
        ev, _ = db.upsert_raw_event(
            source=EventSource.sentry,
            external_ref="BACKEND-1",
            deep_link="https://acme.sentry.io/issues/BACKEND-1",
            content_hash="s1",
            payload={"title": "Test error"},
        )
        db.upsert_attention_item(
            item_id="item:sentry:BACKEND-1",
            raw_event_id=ev.id,
            status=ItemStatus.active,
            category=ItemCategory.PROD_INCIDENT,
            effort_bucket=EffortBucket.SHORT_15M,
            imperative_summary="Investigate Backend error",
        )

        # Toggle ON
        on_resp = client.put("/api/profile/on-duty", json={"mode": "on"})
        assert on_resp.status_code == 200
        assert on_resp.json()["on_duty"] is True
        assert on_resp.json()["on_duty_override"] == "on"

        # Toggle OFF -> mutes active Sentry item
        off_resp = client.put("/api/profile/on-duty", json={"mode": "off"})
        assert off_resp.status_code == 200
        assert off_resp.json()["on_duty"] is False
        assert off_resp.json()["on_duty_override"] == "off"
        muted_ids = [it["id"] for it in off_resp.json()["muted_items"]]
        assert "item:sentry:BACKEND-1" in muted_ids
