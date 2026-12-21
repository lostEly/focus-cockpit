"""Tests for corporate MCP parsers and retrospective backfill runner."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

from focus_cockpit.config import ProfileConfig, UserHandles
from focus_cockpit.db import Database
from focus_cockpit.ingest.backfill import format_backfill_report, run_backfill
from focus_cockpit.ingest.jira import _extract_issue_fields, poll_jira
from focus_cockpit.ingest.mcp_config import extract_records
from focus_cockpit.ingest.slack import parse_slack_markdown_search, parse_slack_markdown_thread
from focus_cockpit.models import EventSource


def test_parse_slack_markdown_search_and_thread() -> None:
    search_md = """# Search Results for:

## Messages (2 results)
### Result 1 of 2
Channel: #team-backend-internal (ID: C01BACKEND1)
From: Sam Taylor <sam.taylor@example.com> (ID: U01SAMTAYL1)
Time: 2026-12-15 16:10:47 IST
Message_ts: 1797343847.506959
Reply count: 3
Permalink: [link](https://acme.enterprise.slack.com/archives/C01BACKEND1/p1797343847506959?thread_ts=1797343847.506959&cid=C01BACKEND1)
Text:
> <@U01ALEXDEV1|Alex Dev> can you check 403 on Webhook?
> <!subteam^S123|@payments-backend>

### Result 2 of 2
Channel: #onb-dev (ID: C0123ABCD)
From: Olga <olga@example.com> (ID: U0999XYZ)
Time: 2026-12-16 10:00:00 IST
Message_ts: 1797400000.100200
Reply count: 0
Permalink: [link](https://acme.enterprise.slack.com/archives/C0123ABCD/p1797400000100200)
Text:
> Quick FYI on PAY-1086 release window
"""
    results = parse_slack_markdown_search(search_md)
    assert len(results) == 2
    assert results[0]["channel_id"] == "C01BACKEND1"
    assert results[0]["channel_name"] == "team-backend-internal"
    assert results[0]["user"] == "Sam Taylor"
    assert results[0]["user_id"] == "U01SAMTAYL1"
    assert results[0]["thread_ts"] == "1797343847.506959"
    assert results[0]["reply_count"] == 3
    assert "403 on Webhook" in results[0]["text"]
    assert results[1]["reply_count"] == 0

    thread_md = """Channel: #team-backend-internal (C01BACKEND1)

=== THREAD PARENT MESSAGE ===
From: Sam Taylor <sam.taylor@example.com> (U01SAMTAYL1)
Time: 2026-12-15 16:10:47 IST
Message TS: 1797343847.506959
> Parent message

=== THREAD REPLIES (2 of 2 replies) ===

--- Reply 1 of 2 ---
From: Jordan Lee <jordan@example.com> (U01JORDANL1)
Time: 2026-12-15 16:12:00 IST
Message TS: 1797343920.111111
> Taking a look at logs now

--- Reply 2 of 2 ---
From: Alex Dev <alex.dev@example.com> (U01ALEXDEV1)
Time: 2026-12-15 16:15:00 IST
Message TS: 1797344100.222222
> Fixed by rotating OAuth client credentials
"""
    replies = parse_slack_markdown_thread(thread_md)
    assert len(replies) == 2
    assert replies[0]["user"] == "Jordan Lee"
    assert replies[1]["user_id"] == "U01ALEXDEV1"


def test_extract_atlassian_rovo_v2_issues() -> None:
    envelope = {
        "data": {
            "nextPageToken": "abc",
            "issues": [
                {
                    "id": "329893",
                    "key": "PAY-47",
                    "fields": {
                        "summary": "[Security] Billing",
                        "status": {"name": "Open"},
                        "priority": {"name": "High"},
                        "labels": ["technical"],
                        "updated": "2026-12-18T11:50+0000",
                        "project": {"key": "ONB", "name": "Payments Core"},
                    },
                }
            ],
        }
    }
    records = extract_records(envelope, keys=("issues",))
    assert len(records) == 1
    info = _extract_issue_fields(records[0], site_url="https://acme.atlassian.net")
    assert info["key"] == "PAY-47"
    assert info["url"] == "https://acme.atlassian.net/browse/PAY-47"
    assert info["project_key"] == "ONB"


async def test_poll_jira_rovo_v2_resolves_cloud_id(tmp_path: Path) -> None:
    db = Database(tmp_path / "jira.db")
    profile = ProfileConfig(user_handles=UserHandles(jira_user="alex@example.com"))

    class FakeServer:
        name = "atlassian-mcp"

    class FakeClient:
        def find_server(self, keywords):
            return FakeServer()

        async def list_tools(self, server):
            return [
                "atlassian-rovo-v2-get-accessible-atlassian-resources",
                "atlassian-rovo-v2-search-jira-issues-using-jql",
            ]

        async def call_read_only_tool(self, server, tool_name, arguments):
            if "accessible" in tool_name:
                return {"data": {"resources": [{"cloudId": "cid-1", "url": "https://acme.atlassian.net"}]}}
            assert arguments["cloudId"] == "cid-1"
            assert "sprint in openSprints()" in arguments["jql"]
            return {
                "data": {
                    "issues": [
                        {
                            "key": "PAY-412",
                            "fields": {
                                "summary": "Migrate billing check",
                                "status": {"name": "Backlog"},
                                "priority": {"name": "Medium"},
                                "labels": [],
                                "updated": "2026-12-18T11:10+0000",
                                "project": {"key": "ONB"},
                            },
                        }
                    ]
                }
            }

    health = await poll_jira(db, profile, FakeClient(), days=10, max_results=5)
    assert health.status.value == "ok"
    assert db.get_app_state("atlassian_cloud_id") == "cid-1"
    ev = db.get_raw_event("jira:PAY-412")
    assert ev is not None
    assert ev.deep_link == "https://acme.atlassian.net/browse/PAY-412"
    db.close()


async def test_run_backfill_github_idempotent_and_report(tmp_path: Path) -> None:
    db = Database(tmp_path / "backfill.db")
    profile = ProfileConfig(
        user_handles=UserHandles(
            slack_id="U01ALEXDEV1",
            slack_display="Alex Dev",
            github_login="alex-dev",
        )
    )

    authored_json = json.dumps(
        [
            {
                "number": 946,
                "title": "PAY-1086 Accept old OAuth JWT secret",
                "url": "https://github.com/acme/payment/pull/946",
                "state": "merged",
                "updatedAt": "2026-12-16T13:01:57Z",
                "repository": {"name": "payment", "nameWithOwner": "acme/payment"},
            },
            {
                "number": 950,
                "title": "PAY-1090 Fix Kafka retry backoff",
                "url": "https://github.com/acme/payment/pull/950",
                "state": "open",
                "updatedAt": "2026-12-19T12:00:00Z",
                "repository": {"name": "payment", "nameWithOwner": "acme/payment"},
            },
        ]
    ).encode("utf-8")

    reviewed_json = json.dumps(
        [
            {
                "number": 55,
                "title": "BIL-12 Tune velocity threshold",
                "url": "https://github.com/acme/billing/pull/55",
                "state": "merged",
                "updatedAt": "2026-12-17T09:00:00Z",
                "repository": {"name": "billing", "nameWithOwner": "acme/billing"},
            }
        ]
    ).encode("utf-8")

    class FakeProc:
        def __init__(self, out: bytes) -> None:
            self.returncode = 0
            self._out = out

        async def communicate(self):
            return self._out, b""

    async def fake_exec(*cmd, **kwargs):
        if "--author=@me" in cmd:
            return FakeProc(authored_json)
        if "--reviewed-by=@me" in cmd:
            return FakeProc(reviewed_json)
        return FakeProc(json.dumps({"data": {"viewer": {"pullRequests": {"nodes": []}}, "reviewRequests": {"nodes": []}}}).encode("utf-8"))

    with patch("focus_cockpit.ingest.backfill.asyncio.create_subprocess_exec", side_effect=fake_exec), \
         patch("focus_cockpit.ingest.github.asyncio.create_subprocess_exec", side_effect=fake_exec), \
         patch("focus_cockpit.enricher.Enricher.enrich_event", new=AsyncMock(side_effect=lambda ev, existing_item=None: __import__("focus_cockpit.enricher", fromlist=["classify_deterministic"]).classify_deterministic(ev, profile))):
        report1 = await run_backfill(db, profile, days=10, sources=("github",))
        report2 = await run_backfill(db, profile, days=10, sources=("github",))

    assert report1["counts"]["shadow_ledger"] == 2
    assert report2["counts"]["shadow_ledger"] == 2  # idempotent
    prefixes = {p["prefix"] for p in report1["discovered"]["jira_prefixes"]}
    assert "PAY" in prefixes
    text = format_backfill_report(report1)
    assert "Focus Cockpit Backfill" in text
    assert "Shadow Ledger" in text
    assert db.get_raw_event("github:acme/payment#950") is not None
    assert db.list_attention_items()[0].source == EventSource.github
    db.close()
