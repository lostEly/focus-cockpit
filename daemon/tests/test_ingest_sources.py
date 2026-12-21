"""Tests for MCP config/guard, external source pollers, and IngestionScheduler."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from focus_cockpit.config import MCPConfig, ProfileConfig, UserHandles
from focus_cockpit.db import Database
from focus_cockpit.ingest.github import parse_github_graphql_response, poll_github
from focus_cockpit.ingest.gmail import is_bulk_or_newsletter, poll_gmail
from focus_cockpit.ingest.jira import poll_jira
from focus_cockpit.ingest.mcp_config import (
    MCPGatewayClient,
    MCPServerSpec,
    ReadOnlyViolationError,
    is_read_only_tool,
    load_mcp_servers,
)
from focus_cockpit.ingest.scheduler import IngestionScheduler
from focus_cockpit.ingest.sentry import poll_sentry
from focus_cockpit.ingest.slack import build_slack_deep_link, poll_slack
from focus_cockpit.models import SourceHealthDTO, SourceHealthStatus


class FakeMCPClient:
    """In-memory mock MCPGatewayClient honoring read-only checks."""

    def __init__(
        self,
        servers: dict[str, MCPServerSpec],
        tools_by_server: dict[str, list[str]],
        responder: Any,
    ) -> None:
        self.servers = servers
        self.tools_by_server = tools_by_server
        self.responder = responder
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def find_server(self, keywords: list[str]) -> MCPServerSpec | None:
        for spec in self.servers.values():
            if any(k.lower() in spec.name.lower() for k in keywords):
                return spec
        return None

    async def list_tools(self, server: MCPServerSpec) -> list[str]:
        return self.tools_by_server.get(server.name, [])

    async def call_read_only_tool(
        self,
        server: MCPServerSpec,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> Any:
        if not is_read_only_tool(tool_name):
            raise ReadOnlyViolationError(tool_name)
        args = arguments or {}
        self.calls.append((server.name, tool_name, args))
        return self.responder(server.name, tool_name, args)


def test_is_read_only_tool_allows_reads_and_blocks_mutations() -> None:
    allowed = [
        "slack_search_messages",
        "slack_get_thread_replies",
        "slack_list_channels",
        "jira_search_issues",
        "get_issue_comments",
        "list_issues",
        "gmail_search_threads",
        "get_settings",
        "get_closed_issues",
        "get_unassigned_tickets",
        "get_pull_request_commits",
        "get_address",
    ]
    for name in allowed:
        assert is_read_only_tool(name) is True, f"Expected allowed: {name}"

    blocked = [
        "",
        "slack_post_message",
        "send_email",
        "sendMessage",
        "jira_create_issue",
        "update_ticket",
        "delete_comment",
        "remove_label",
        "edit_message",
        "write_file",
        "transition_issue",
        "jira_comment",
        "reply_to_thread",
        "replyMessage",
        "assign_issue",
        "close_pr",
        "merge_pull_request",
        "archive_channel",
        "mute_thread",
        "react_to_message",
        "add_reaction",
        "set_status",
        "put_item",
        "patch_issue",
        "modify_labels",
        "mcp__slack__post_message",
    ]
    for name in blocked:
        assert is_read_only_tool(name) is False, f"Expected blocked: {name}"


async def test_mcp_gateway_raises_read_only_violation_before_connecting() -> None:
    spec = MCPServerSpec(name="slack", transport="stdio", command="/nonexistent/binary")
    client = MCPGatewayClient({"slack": spec})
    with pytest.raises(ReadOnlyViolationError):
        await client.call_read_only_tool(spec, "slack_post_message", {"text": "boom"})


def test_load_mcp_servers_merges_configs_and_overrides(tmp_path: Path) -> None:
    cfg1 = tmp_path / "claude.json"
    cfg1.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "slack": {"command": "npx", "args": ["-y", "slack-mcp"]},
                    "sentry": {"type": "sse", "url": "https://mcp.sentry.example/sse"},
                }
            }
        ),
        encoding="utf-8",
    )
    cfg2 = tmp_path / "bad.json"
    cfg2.write_text("{not valid json", encoding="utf-8")

    profile = ProfileConfig(
        mcp=MCPConfig(
            config_paths=[str(cfg1), str(cfg2), str(tmp_path / "missing.json")],
            servers={
                "slack": {
                    "type": "http",
                    "url": "https://slack-mcp.local/mcp",
                    "headers": {"Authorization": "Bearer tok"},
                }
            },
        )
    )
    servers = load_mcp_servers(profile, use_default_paths=False)
    assert set(servers.keys()) == {"slack", "sentry"}
    assert servers["slack"].transport == "http"
    assert servers["slack"].url == "https://slack-mcp.local/mcp"
    assert servers["slack"].headers == {"Authorization": "Bearer tok"}
    assert servers["sentry"].transport == "sse"


def test_build_slack_deep_link() -> None:
    link = build_slack_deep_link("T12345", "C67890", "1734567890.123456")
    assert link == "slack://channel?team=T12345&id=C67890&message=1734567890123456"


async def test_poll_slack_fetches_full_thread_and_updates_hash_on_reply(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    profile = ProfileConfig(
        user_handles=UserHandles(slack_id="U111", slack_display="alex"),
        team_tags=["@payments-team"],
    )
    replies_store = [
        {"ts": "1700000000.000100", "user": "U222", "text": "Can you check refunds?"}
    ]

    def responder(server: str, tool: str, args: dict[str, Any]) -> Any:
        del server
        if tool == "slack_search_messages":
            return {
                "team_id": "T999",
                "matches": [
                    {
                        "channel": {"id": "C123", "name": "payments"},
                        "ts": "1700000000.000100",
                        "thread_ts": "1700000000.000100",
                        "user": "U222",
                        "text": "Can you check refunds?",
                    }
                ],
            }
        if tool == "slack_get_thread_replies":
            return {"messages": list(replies_store)}
        return {}

    spec = MCPServerSpec(name="slack", command="fake")
    client = FakeMCPClient(
        {"slack": spec},
        {"slack": ["slack_search_messages", "slack_get_thread_replies", "slack_post_message"]},
        responder,
    )
    emitted = []

    try:
        health1 = await poll_slack(db, profile, client, emitted.append)
        assert health1.status == SourceHealthStatus.ok
        assert len(emitted) == 1
        assert emitted[0].deep_link == "slack://channel?team=T999&id=C123&message=1700000000000100"
        hash1 = emitted[0].content_hash
        assert any(call[1] == "slack_get_thread_replies" for call in client.calls)

        # New reply arrives -> content_hash changes and re-emits
        replies_store.append({"ts": "1700000005.000200", "user": "U333", "text": "I got this one"})
        health2 = await poll_slack(db, profile, client, emitted.append)
        assert health2.status == SourceHealthStatus.ok
        assert len(emitted) == 2
        assert emitted[1].content_hash != hash1
        assert emitted[1].payload["reply_count"] == 2
    finally:
        db.close()


async def test_slack_markdown_reactions_and_pr_url_thread_fetch(tmp_path: Path) -> None:
    from focus_cockpit.ingest.slack import (
        parse_slack_markdown_search,
        parse_slack_markdown_thread_with_parent,
    )

    search_md = """### Result 1 of 1
Channel: #payments_backend_team (ID: C123)
From: Jordan Lee (ID: U888)
Time: 2026-12-16 13:17:29 IST
Message_TS: 1797419849.309609
Reply count: 0
Permalink: https://acme.enterprise.slack.com/archives/C123/p1797419849309609
Text:
> Please review https://github.com/acme/billing/pull/436
Reactions: white_check_mark (1), eyes (2)
"""
    parsed = parse_slack_markdown_search(search_md)
    assert len(parsed) == 1
    assert parsed[0]["reactions"] == ["white_check_mark", "eyes"]
    assert "Reactions:" not in parsed[0]["text"]

    thread_md = """From: Jordan Lee (ID: U888)
Message_TS: 1797419849.309609
Text:
> Please review https://github.com/acme/billing/pull/436
Reactions: white_check_mark (1)
=== THREAD REPLIES (1) ===
--- Reply 1 of 1 ---
From: Alex Dev (ID: U07ME)
Message_TS: 1797419999.000100
Text:
> LGTM
Reactions: heavy_check_mark (1)
"""
    parent_rx, replies = parse_slack_markdown_thread_with_parent(thread_md)
    assert parent_rx == ["white_check_mark"]
    assert replies[0]["reactions"] == ["heavy_check_mark"]

    db = Database(tmp_path / "slack_pr.db")
    profile = ProfileConfig(user_handles=UserHandles(slack_id="U07ME"))
    thread_calls: list[tuple[str, dict[str, Any]]] = []

    def responder(server: str, tool: str, args: dict[str, Any]) -> Any:
        del server
        if tool == "slack-mcp-slack-search-public-and-private":
            return {"results": search_md}
        if tool == "slack-mcp-slack-read-thread":
            thread_calls.append((tool, args))
            return {"messages": thread_md}
        return {}

    spec = MCPServerSpec(name="slack", command="fake")
    client = FakeMCPClient(
        {"slack": spec},
        {"slack": ["slack-mcp-slack-search-public-and-private", "slack-mcp-slack-read-thread"]},
        responder,
    )
    try:
        health = await poll_slack(db, profile, client)
        assert health.status == SourceHealthStatus.ok
        assert len(thread_calls) == 1
        # 1. Verify parent reactions & thread fetched
        rec = db.get_raw_event("slack:C123:1797419849.309609")
        assert rec is not None
        assert "white_check_mark" in rec.payload["reactions"]
    finally:
        db.close()


def test_extract_slack_archive_refs_and_parse_full_thread() -> None:
    from focus_cockpit.ingest.slack import (
        extract_slack_archive_refs,
        parse_slack_markdown_thread_full,
    )

    sample_text = (
        "Check <https://acme.slack.com/archives/C01BACKEND1/p1797518907147839> "
        "and duplicate https://acme.slack.com/archives/C01BACKEND1/p1797518907147839 "
        "plus threaded https://acme.enterprise.slack.com/archives/C01PAYMNTS1/p1796044314221969?thread_ts=1793775295.049169"
    )
    refs = extract_slack_archive_refs(sample_text)
    assert len(refs) == 2
    assert refs[0]["channel_id"] == "C01BACKEND1"
    assert refs[0]["thread_ts"] == "1797518907.147839"
    assert refs[1]["channel_id"] == "C01PAYMNTS1"
    assert refs[1]["thread_ts"] == "1793775295.049169"

    thread_md = """Channel: #team-backend-internal (C01BACKEND1)
=== THREAD PARENT MESSAGE ===
From: Alex Dev <alex.dev@example.com> (U01ALEXDEV1)
Time: 2026-12-17 10:00:00 UTC
Message TS: 1797518907.147839
Text:
> Duplicate users related to BIL-6650
=== THREAD REPLIES (2) ===
--- Reply 1 of 2 ---
From: Dana Rivera (U01DANARIV1)
Message TS: 1797520000.000100
Text:
> Created https://acme.atlassian.net/jira/browse/PAY-1094
--- Reply 2 of 2 ---
From: Jordan Lee (U888)
Message TS: 1797520100.000200
Text:
> Launched script, 20% done
"""
    parsed = parse_slack_markdown_thread_full(thread_md)
    assert parsed is not None
    assert parsed["channel_id"] == "C01BACKEND1"
    assert parsed["channel_name"] == "team-backend-internal"
    assert parsed["user_id"] == "U01ALEXDEV1"
    assert parsed["ts"] == "1797518907.147839"
    assert parsed["thread_ts"] == "1797518907.147839"
    assert "BIL-6650" in parsed["text"]
    assert len(parsed["replies"]) == 2
    assert "PAY-1094" in parsed["replies"][0]["text"]


async def test_poll_slack_fetches_referenced_thread_and_active_ws_keys(tmp_path: Path) -> None:
    from focus_cockpit.models import EffortBucket, EventSource, ItemCategory, ItemStatus

    db = Database(tmp_path / "slack_refs.db")
    profile = ProfileConfig(user_handles=UserHandles(slack_id="U01ALEXDEV1"))
    db.upsert_workstream(
        workstream_id="ws:jira:PAY-1094",
        title="PAY-1094: Webhook duplicate users",
        jira_key="PAY-1094",
        jira_status="To Do",
    )
    dm_raw, _ = db.upsert_raw_event(
        source=EventSource.slack,
        external_ref="D01DIRECTM1:1797523876.805199",
        content_hash="hdm",
        payload={
            "channel_id": "D01DIRECTM1",
            "user_id": "U01ALEXDEV1",
            "is_dm": True,
            "text": "See <https://acme.slack.com/archives/C01BACKEND1/p1797518907147839>",
            "replies": [],
        },
    )
    db.upsert_attention_item(
        item_id="item:slack:dm",
        raw_event_id=dm_raw.id,
        workstream_id=None,
        status=ItemStatus.waiting_reply,
        category=ItemCategory.FYI_MUTED,
        effort_bucket=EffortBucket.MICRO_2M,
        imperative_summary="Awaiting reply on DM",
    )

    search_queries: list[str] = []
    thread_calls: list[dict[str, Any]] = []
    thread_md = """Channel: #team-backend-internal (C01BACKEND1)
=== THREAD PARENT MESSAGE ===
From: Alex Dev <alex.dev@example.com> (U01ALEXDEV1)
Time: 2026-12-17 10:00:00 UTC
Message TS: 1797518907.147839
Text:
> Duplicate users related to BIL-6650
=== THREAD REPLIES (1) ===
--- Reply 1 of 1 ---
From: Dana Rivera (U01DANARIV1)
Message TS: 1797520000.000100
Text:
> https://acme.atlassian.net/jira/browse/PAY-1094
"""

    def responder(server: str, tool: str, args: dict[str, Any]) -> Any:
        del server
        if tool == "slack-mcp-slack-search-public-and-private":
            search_queries.append(args.get("natural_language_query", ""))
            return {"results": ""}
        if tool == "slack-mcp-slack-read-thread":
            thread_calls.append(args)
            return {"messages": thread_md}
        return {}

    spec = MCPServerSpec(name="slack", command="fake")
    client = FakeMCPClient(
        {"slack": spec},
        {"slack": ["slack-mcp-slack-search-public-and-private", "slack-mcp-slack-read-thread"]},
        responder,
    )
    try:
        health = await poll_slack(db, profile, client)
        assert health.status == SourceHealthStatus.ok
        assert "PAY-1094" in search_queries
        assert len(thread_calls) == 1
        assert thread_calls[0]["channel_id"] == "C01BACKEND1"
        assert thread_calls[0]["message_ts"] == "1797518907.147839"

        parent_ev = db.get_raw_event("slack:C01BACKEND1:1797518907.147839")
        assert parent_ev is not None
        assert parent_ev.payload["channel_name"] == "team-backend-internal"
        assert len(parent_ev.payload["replies"]) == 1
        assert "PAY-1094" in parent_ev.payload["replies"][0]["text"]
    finally:
        db.close()


async def test_poll_slack_upgrades_reply_search_hit_to_full_parent_thread(tmp_path: Path) -> None:
    db = Database(tmp_path / "slack_reply_hit.db")
    profile = ProfileConfig(user_handles=UserHandles(slack_id="U01ALEXDEV1"))
    search_md = """### Result 1 of 1
Channel: #team-backend-internal (ID: C01BACKEND1)
From: Dana Rivera (ID: U01DANARIV1)
Time: 2026-12-17 18:17:39 IST
Message_TS: 1797524259.801749
Reply count: 0
Permalink: https://acme.enterprise.slack.com/archives/C01BACKEND1/p1797524259801749?thread_ts=1797518907.147839&cid=C01BACKEND1
Text:
> <https://acme.atlassian.net/jira/browse/PAY-1094>
"""
    thread_md = """Channel: #team-backend-internal (C01BACKEND1)
=== THREAD PARENT MESSAGE ===
From: Alex Dev <alex.dev@example.com> (U01ALEXDEV1)
Time: 2026-12-17 16:48:27 UTC
Message TS: 1797518907.147839
Text:
> Duplicate users related to BIL-6650
=== THREAD REPLIES (1) ===
--- Reply 1 of 1 ---
From: Dana Rivera (U01DANARIV1)
Message TS: 1797524259.801749
Text:
> <https://acme.atlassian.net/jira/browse/PAY-1094>
"""
    thread_calls: list[dict[str, Any]] = []

    def responder(server: str, tool: str, args: dict[str, Any]) -> Any:
        del server
        if tool == "slack-mcp-slack-search-public-and-private":
            return {"results": search_md}
        if tool == "slack-mcp-slack-read-thread":
            thread_calls.append(args)
            return {"messages": thread_md}
        return {}

    spec = MCPServerSpec(name="slack", command="fake")
    client = FakeMCPClient(
        {"slack": spec},
        {"slack": ["slack-mcp-slack-search-public-and-private", "slack-mcp-slack-read-thread"]},
        responder,
    )
    try:
        health = await poll_slack(db, profile, client)
        assert health.status == SourceHealthStatus.ok
        assert len(thread_calls) == 1
        assert thread_calls[0]["message_ts"] == "1797518907.147839"

        ev = db.get_raw_event("slack:C01BACKEND1:1797518907.147839")
        assert ev is not None
        assert ev.payload["ts"] == "1797518907.147839"
        assert ev.payload["user_id"] == "U01ALEXDEV1"
        assert "BIL-6650" in ev.payload["text"]
        assert len(ev.payload["replies"]) == 1
    finally:
        db.close()


async def test_poll_github_graphql_mocked_subprocess(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    profile = ProfileConfig()
    graphql_payload = {
        "data": {
            "viewer": {
                "login": "alex-dev",
                "pullRequests": {
                    "nodes": [
                        {
                            "number": 42,
                            "title": "Fix refund retry",
                            "url": "https://github.com/acme/refund/pull/42",
                            "updatedAt": "2026-12-19T20:00:00Z",
                            "headRefName": "fix/retry",
                            "reviewDecision": "CHANGES_REQUESTED",
                            "repository": {"nameWithOwner": "acme/refund"},
                            "statusCheckRollup": {
                                "state": "FAILURE",
                                "contexts": {
                                    "nodes": [
                                        {
                                            "__typename": "CheckRun",
                                            "name": "pytest",
                                            "conclusion": "FAILURE",
                                        }
                                    ]
                                },
                            },
                            "reviewThreads": {"nodes": [{"isResolved": False}, {"isResolved": True}]},
                        },
                        {
                            "number": 43,
                            "title": "Green PR",
                            "url": "https://github.com/acme/refund/pull/43",
                            "updatedAt": "2026-12-19T19:00:00Z",
                            "headRefName": "chore/docs",
                            "reviewDecision": "APPROVED",
                            "repository": {"nameWithOwner": "acme/refund"},
                            "statusCheckRollup": {"state": "SUCCESS", "contexts": {"nodes": []}},
                            "reviewThreads": {"nodes": [{"isResolved": True}]},
                        },
                    ]
                },
            },
            "reviewRequests": {
                "nodes": [
                    {
                        "number": 99,
                        "title": "Add circuit breaker",
                        "url": "https://github.com/acme/gateway/pull/99",
                        "updatedAt": "2026-12-19T21:00:00Z",
                        "headRefName": "feat/cb",
                        "additions": 120,
                        "deletions": 15,
                        "changedFiles": 4,
                        "author": {"login": "teammate"},
                        "repository": {"nameWithOwner": "acme/gateway"},
                    }
                ]
            },
        }
    }

    parsed = parse_github_graphql_response(graphql_payload)
    assert len(parsed) == 2

    mock_proc = AsyncMock()
    mock_proc.returncode = 0
    mock_proc.communicate = AsyncMock(
        return_value=(json.dumps(graphql_payload).encode("utf-8"), b"")
    )

    try:
        with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
            health = await poll_github(db, profile)
        assert health.status == SourceHealthStatus.ok
        pr_action = db.get_raw_event("github:pr-action:acme/refund#42")
        assert pr_action is not None
        assert pr_action.payload["failing_checks"] == ["pytest"]
        assert pr_action.payload["unresolved_thread_count"] == 1
        assert db.get_raw_event("github:pr-action:acme/refund#43") is None

        pr_review = db.get_raw_event("github:pr-review:acme/gateway#99")
        assert pr_review is not None
        assert pr_review.payload["additions"] == 120
        assert pr_review.payload["deletions"] == 15
    finally:
        db.close()


async def test_poll_github_merged_prs_updates_existing_and_auto_resolves(tmp_path: Path) -> None:
    db = Database(tmp_path / "gh_merged.db")
    profile = ProfileConfig()
    db.upsert_workstream(
        workstream_id="ws:jira:PAY-500",
        title="PAY-500 Deploy ready",
        jira_key="PAY-500",
        jira_status="Ready to Deploy",
        pr_url="https://github.com/acme/orders/pull/500",
        pr_status="OPEN",
    )
    graphql_payload = {
        "data": {
            "viewer": {
                "login": "alex-dev",
                "pullRequests": {"nodes": []},
                "mergedPullRequests": {
                    "nodes": [
                        {
                            "number": 500,
                            "title": "PAY-500 Ship change",
                            "url": "https://github.com/acme/orders/pull/500",
                            "mergedAt": "2026-12-20T10:00:00Z",
                            "updatedAt": "2026-12-20T10:00:00Z",
                            "headRefName": "feat/PAY-500-ship",
                            "repository": {"nameWithOwner": "acme/orders"},
                        },
                        {
                            "number": 999,
                            "title": "OLD-999 Unmatched historical PR",
                            "url": "https://github.com/acme/orders/pull/999",
                            "mergedAt": "2026-12-10T10:00:00Z",
                            "updatedAt": "2026-12-10T10:00:00Z",
                            "headRefName": "feat/OLD-999",
                            "repository": {"nameWithOwner": "acme/orders"},
                        },
                    ]
                },
            },
            "reviewRequests": {"nodes": []},
        }
    }

    mock_proc = AsyncMock()
    mock_proc.returncode = 0
    mock_proc.communicate = AsyncMock(
        return_value=(json.dumps(graphql_payload).encode("utf-8"), b"")
    )

    try:
        with patch("asyncio.create_subprocess_exec", return_value=mock_proc):
            health = await poll_github(db, profile)
        assert health.status == SourceHealthStatus.ok

        # Existing PAY-500 was updated to MERGED and auto-resolved
        assert db.list_workstreams(include_resolved=False) == []
        all_ws = db.list_workstreams(include_resolved=True)
        assert len(all_ws) == 1
        assert all_ws[0].id == "ws:jira:PAY-500"
        assert all_ws[0].pr_status == "MERGED"
        assert all_ws[0].status == "resolved"
    finally:
        db.close()


async def test_poll_sentry_spike_delta_detection(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    profile = ProfileConfig(owned_services=["refund-service"])
    current_count = {"val": 4}

    def responder(server: str, tool: str, args: dict[str, Any]) -> Any:
        del server, tool, args
        return {
            "issues": [
                {
                    "id": "SENTRY-1",
                    "project": {"slug": "refund-service"},
                    "title": "NullPointerException in RefundHandler",
                    "level": "error",
                    "count": current_count["val"],
                    "permalink": "https://sentry.example/issues/SENTRY-1",
                },
                {
                    "id": "SENTRY-OTHER",
                    "project": {"slug": "marketing-site"},
                    "title": "Ignored service error",
                    "level": "error",
                    "count": 100,
                },
            ]
        }

    spec = MCPServerSpec(name="sentry", command="fake")
    client = FakeMCPClient({"sentry": spec}, {"sentry": ["list_issues"]}, responder)

    try:
        h1 = await poll_sentry(db, profile, client)
        assert h1.status == SourceHealthStatus.ok
        assert db.get_raw_event("sentry:SENTRY-OTHER") is None
        ev1 = db.get_raw_event("sentry:SENTRY-1")
        assert ev1 is not None
        assert ev1.payload["count"] == 4
        assert ev1.payload["is_spike"] is False

        # Count jumps from 4 to 24 -> spike detected, urgency elevated to 3
        current_count["val"] = 24
        await poll_sentry(db, profile, client)
        ev2 = db.get_raw_event("sentry:SENTRY-1")
        assert ev2 is not None
        assert ev2.payload["previous_count"] == 4
        assert ev2.payload["event_delta"] == 20
        assert ev2.payload["is_spike"] is True
        assert ev2.payload["urgency_hint"] == 3
    finally:
        db.close()


async def test_poll_jira_watermark_handling(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    profile = ProfileConfig(user_handles=UserHandles(jira_user="alex@company.com"))
    seen_jql: list[str] = []

    def responder(server: str, tool: str, args: dict[str, Any]) -> Any:
        del server, tool
        seen_jql.append(args.get("jql", ""))
        return {
            "issues": [
                {
                    "key": "PAY-101",
                    "fields": {
                        "summary": "Fix DLQ replay",
                        "status": {"name": "In Progress"},
                        "priority": {"name": "Highest"},
                        "labels": ["blocker"],
                        "updated": "2026-12-19T18:30:00Z",
                    },
                    "url": "https://jira.example/browse/PAY-101",
                    "comments": [
                        {
                            "author": {"displayName": "Lead"},
                            "created": "2026-12-19T18:29:00Z",
                            "body": "cc alex@company.com can we ship today?",
                        }
                    ],
                }
            ]
        }

    spec = MCPServerSpec(name="jira", command="fake")
    client = FakeMCPClient({"jira": spec}, {"jira": ["jira_search_issues"]}, responder)

    try:
        h1 = await poll_jira(db, profile, client)
        assert h1.status == SourceHealthStatus.ok
        assert db.get_app_state("jira_last_watermark") == "2026-12-19T18:30:00Z"
        assert "updated >=" not in seen_jql[0]

        ev = db.get_raw_event("jira:PAY-101")
        assert ev is not None
        assert ev.payload["is_blocker"] is True
        assert len(ev.payload["mention_comments"]) == 1

        # Second poll includes watermark in JQL
        await poll_jira(db, profile, client)
        assert 'updated >= "2026-12-19T18:30:00Z"' in seen_jql[1]
    finally:
        db.close()


def test_gmail_bulk_newsletter_filter() -> None:
    assert (
        is_bulk_or_newsletter(
            {
                "from": "digest@newsletter.example",
                "subject": "Weekly Tech Digest",
                "snippet": "Click here to unsubscribe",
                "headers": {"List-Unsubscribe": "<https://example/unsub>"},
            }
        )
        is True
    )
    assert (
        is_bulk_or_newsletter(
            {
                "from": "noreply@company.example",
                "subject": "Automated summary",
                "snippet": "Daily stats",
            }
        )
        is True
    )
    # Escalations / Sentry / GitHub kept even if noreply or unsubscribe present
    assert (
        is_bulk_or_newsletter(
            {
                "from": "noreply@sentry.io",
                "subject": "[Sentry] payment-gateway SEV1 outage",
                "snippet": "unsubscribe",
                "headers": {"List-Unsubscribe": "<https://sentry.io/unsub>"},
            }
        )
        is False
    )
    assert (
        is_bulk_or_newsletter(
            {
                "from": "notifications@github.com",
                "subject": "Re: [acme/refund] Changes requested on PR #42",
                "snippet": "Please fix retry logic",
            }
        )
        is False
    )
    assert (
        is_bulk_or_newsletter(
            {
                "from": "manager@company.com",
                "subject": "Quick question about settlement",
                "snippet": "Do you have 5 minutes?",
            }
        )
        is False
    )


async def test_poll_gmail_filters_bulk_and_ingests_direct(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    profile = ProfileConfig()

    def responder(server: str, tool: str, args: dict[str, Any]) -> Any:
        del server, tool, args
        return {
            "threads": [
                {
                    "id": "t-news",
                    "from": "news@vendor.com",
                    "subject": "Monthly Newsletter",
                    "snippet": "unsubscribe anytime",
                    "headers": {"List-Unsubscribe": "<mailto:u@vendor.com>"},
                },
                {
                    "id": "t-direct",
                    "from": "alice@company.com",
                    "subject": "Need signoff on refund flow",
                    "snippet": "Can you approve?",
                },
                {
                    "id": "t-sentry",
                    "from": "noreply@sentry.io",
                    "subject": "Alert: spike in refund-service",
                    "snippet": "100 new errors",
                },
            ]
        }

    spec = MCPServerSpec(name="gmail", command="fake")
    client = FakeMCPClient({"gmail": spec}, {"gmail": ["gmail_search_threads"]}, responder)

    try:
        health = await poll_gmail(db, profile, client)
        assert health.status == SourceHealthStatus.ok
        assert db.get_raw_event("gmail:t-news") is None
        assert db.get_raw_event("gmail:t-direct") is not None
        assert db.get_raw_event("gmail:t-sentry") is not None
    finally:
        db.close()


async def test_scheduler_health_reporting_and_error_isolation(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    profile = ProfileConfig()

    async def ok_slack() -> SourceHealthDTO:
        return SourceHealthDTO(name="slack", status=SourceHealthStatus.ok, detail="ok")

    async def failing_sentry() -> SourceHealthDTO:
        raise RuntimeError("Sentry MCP exploded")

    async def ok_claude() -> SourceHealthDTO:
        return SourceHealthDTO(name="claude", status=SourceHealthStatus.ok, detail="0 updated")

    scheduler = IngestionScheduler(
        db,
        profile,
        source_handlers={
            "claude": ok_claude,
            "slack": ok_slack,
            "sentry": failing_sentry,
        },
    )

    try:
        results = await scheduler.trigger_sync(["claude", "slack", "sentry"])
        by_name = {dto.name: dto for dto in results}
        assert by_name["claude"].status == SourceHealthStatus.ok
        assert by_name["slack"].status == SourceHealthStatus.ok
        assert by_name["sentry"].status == SourceHealthStatus.error
        assert "Sentry MCP exploded" in by_name["sentry"].detail

        all_health = scheduler.get_source_health()
        assert [h.name for h in all_health] == [
            "claude",
            "slack",
            "github",
            "sentry",
            "jira",
            "gmail",
        ]
    finally:
        await scheduler.stop()
        db.close()
