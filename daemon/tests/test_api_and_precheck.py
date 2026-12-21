"""Integration tests for FastAPI routes, WebSocket broadcasts, demo seed, and precheck runner."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from focus_cockpit.api.app import create_app
from focus_cockpit.config import LocalRepo, ProfileConfig
from focus_cockpit.models import ItemCategory, ItemStatus, PrecheckStatus
from focus_cockpit.precheck import PrecheckRunner


def _make_client(tmp_path: Path, profile: ProfileConfig | None = None) -> TestClient:
    app = create_app(
        db_path=tmp_path / "test_cockpit.db",
        profile=profile or ProfileConfig(),
        start_background_tasks=False,
    )
    return TestClient(app)


def _offline_post(*_args, **_kwargs):
    raise httpx.ConnectError("Ollama offline in test")


def test_health_seed_state_and_mode_toggle(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        seeded = client.post("/api/demo/seed")
        assert seeded.status_code == 200
        snap = seeded.json()

        assert snap["operating_mode"] == "FOCUS"
        assert snap["active_focus"] is not None
        assert snap["active_focus"]["jira_key"] == "PAY-412"
        assert len(snap["workstreams"]) == 3
        assert len(snap["claude_sessions"]) == 3
        assert snap["counts"]["held"] > 0
        assert snap["counts"]["muted"] == 2
        assert snap["counts"]["waiting_reply"] == 1
        assert snap["counts"]["blocked_agents"] == 1
        assert snap["counts"]["urgent_alerts"] >= 1
        assert len(snap["shadow_ledger"]) == 3

        # SETTLE-89 is updated 5h ago with uncommitted diff => stale
        settle = next(ws for ws in snap["workstreams"] if ws["jira_key"] == "SETTLE-89")
        assert settle["is_stale"] is True

        # Idempotent re-seed does not duplicate ledger entries
        seeded_again = client.post("/api/demo/seed")
        assert seeded_again.status_code == 200
        assert len(seeded_again.json()["shadow_ledger"]) == 3

        # GET /api/state matches
        state_resp = client.get("/api/state")
        assert state_resp.status_code == 200
        assert state_resp.json()["counts"]["active"] == snap["counts"]["active"]

        # Switch to TRIAGE => held items drop to 0
        triage = client.post("/api/mode", json={"mode": "TRIAGE"})
        assert triage.status_code == 200
        triage_snap = triage.json()
        assert triage_snap["operating_mode"] == "TRIAGE"
        assert triage_snap["counts"]["held"] == 0
        assert triage_snap["counts"]["active"] == snap["counts"]["active"] + snap["counts"]["held"]

        # Switch back to FOCUS => held items return
        focus = client.post("/api/mode", json={"mode": "FOCUS"})
        assert focus.status_code == 200
        assert focus.json()["counts"]["held"] == snap["counts"]["held"]


def test_claude_ingest_blocks_and_stop_resolves(tmp_path: Path) -> None:
    with patch("httpx.AsyncClient.post", side_effect=_offline_post):
        with _make_client(tmp_path) as client:
            resp = client.post(
                "/api/ingest/claude",
                json={
                    "session_id": "sess-test-1",
                    "cwd": "/tmp/payment-gateway",
                    "git_branch": "feature/PAY-999-timeout",
                    "event": "Notification",
                    "message_tail": "Need permission approval to run ./gradlew check",
                    "tool_name": "Bash",
                },
            )
            assert resp.status_code == 200
            snap = resp.json()
            assert snap["counts"]["blocked_agents"] == 1
            blocked = [
                it for it in snap["up_next"] if it["category"] == ItemCategory.AGENT_BLOCKED.value
            ]
            assert len(blocked) == 1

            stop_resp = client.post(
                "/api/ingest/claude",
                json={
                    "session_id": "sess-test-1",
                    "cwd": "/tmp/payment-gateway",
                    "event": "Stop",
                    "message_tail": "Finished checks",
                },
            )
            assert stop_resp.status_code == 200
            stop_snap = stop_resp.json()
            assert stop_snap["counts"]["blocked_agents"] == 1
            remaining_waiting = [
                it
                for it in stop_snap["up_next"]
                if it["raw_event_id"] == blocked[0]["raw_event_id"]
            ]
            assert remaining_waiting == []
            ready_items = [
                it
                for it in stop_snap["up_next"]
                if it["category"] == ItemCategory.AGENT_BLOCKED.value
                and it["raw_event_id"].endswith(":ready")
            ]
            assert len(ready_items) == 1

            end_resp = client.post(
                "/api/ingest/claude",
                json={
                    "session_id": "sess-test-1",
                    "cwd": "/tmp/payment-gateway",
                    "event": "SessionEnd",
                },
            )
            assert end_resp.status_code == 200
            end_snap = end_resp.json()
            assert end_snap["counts"]["blocked_agents"] == 0
            remaining_blocked = [
                it
                for it in end_snap["up_next"]
                if it["category"] == ItemCategory.AGENT_BLOCKED.value
            ]
            assert remaining_blocked == []


def test_manual_ingest_item_actions_feedback_and_search(tmp_path: Path) -> None:
    with patch("httpx.AsyncClient.post", side_effect=_offline_post):
        with _make_client(tmp_path) as client:
            client.post("/api/demo/seed")

            # Manual ingest
            manual = client.post(
                "/api/ingest/manual",
                json={
                    "text": "Verify Kafka consumer rebalance timeout with SRE",
                    "effort_bucket": "MICRO_2M",
                    "urgency": 2,
                },
            )
            assert manual.status_code == 200
            manual_item = next(
                it
                for it in manual.json()["up_next"]
                if "rebalance timeout" in it["imperative_summary"].lower()
            )
            item_id = manual_item["id"]

            # Search FTS5 for Kafka
            search_resp = client.get("/api/search", params={"q": "Kafka"})
            assert search_resp.status_code == 200
            search_data = search_resp.json()
            assert "items" in search_data and "ledger" in search_data
            assert len(search_data["items"]) >= 1
            assert len(search_data["ledger"]) >= 1

            # Snooze item
            snoozed = client.post(f"/api/items/{item_id}/snooze", json={"preset": "2h"})
            assert snoozed.status_code == 200
            assert any(it["id"] == item_id for it in snoozed.json()["snoozed_items"])

            # Waiting reply
            waiting = client.post(f"/api/items/{item_id}/waiting")
            assert waiting.status_code == 200
            assert any(it["id"] == item_id for it in waiting.json()["waiting_reply_items"])

            # Reopen
            reopened = client.post(f"/api/items/{item_id}/reopen")
            assert reopened.status_code == 200
            assert any(it["id"] == item_id for it in reopened.json()["up_next"])

            # Pin focus creates/links workstream when item has none
            pinned = client.post(f"/api/items/{item_id}/pin-focus")
            assert pinned.status_code == 200
            active_focus = pinned.json()["active_focus"]
            assert active_focus is not None
            assert "rebalance timeout" in active_focus["title"].lower()

            # Patch workstream breadcrumb
            patched = client.patch(
                f"/api/workstreams/{active_focus['id']}",
                json={"breadcrumb": "waiting on staging benchmark"},
            )
            assert patched.status_code == 200
            assert patched.json()["active_focus"]["breadcrumb"] == "waiting on staging benchmark"

            # Resolve -> shadow_ledger
            ledger_before = len(patched.json()["shadow_ledger"])
            resolved = client.post(f"/api/items/{item_id}/resolve")
            assert resolved.status_code == 200
            assert len(resolved.json()["shadow_ledger"]) == ledger_before + 1
            assert all(it["id"] != item_id for it in resolved.json()["up_next"])

            # Not-noise promotes muted item & records feedback rule
            muted_item = resolved.json()["muted_items"][0]
            promoted = client.post(
                f"/api/items/{muted_item['id']}/not-noise",
                json={"note": "Actually needed my review"},
            )
            assert promoted.status_code == 200
            rules = promoted.json()["feedback_rules"]
            assert len(rules) == 1
            rule_id = rules[0]["id"]
            assert promoted.json()["muted_items"] != resolved.json()["muted_items"]
            assert any(
                it["id"] == muted_item["id"]
                for it in promoted.json()["up_next"] + promoted.json()["held_items"]
            )

            # Delete feedback rule (primary route + /api/feedback alias)
            deleted = client.delete(f"/api/feedback-rules/{rule_id}")
            assert deleted.status_code == 200
            assert deleted.json()["feedback_rules"] == []

            # Re-add and verify /api/feedback/{id} alias too
            client.post("/api/items/item:demo:gmail-deploy-digest/not-noise")
            alias_rule_id = client.get("/api/state").json()["feedback_rules"][0]["id"]
            deleted_alias = client.delete(f"/api/feedback/{alias_rule_id}")
            assert deleted_alias.status_code == 200
            assert deleted_alias.json()["feedback_rules"] == []

            # Reset demo clears everything
            reset = client.post("/api/demo/reset")
            assert reset.status_code == 200
            assert reset.json()["workstreams"] == []
            assert reset.json()["up_next"] == []
            assert reset.json()["shadow_ledger"] == []


def test_websocket_initial_snapshot_and_live_mode_update(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        client.post("/api/demo/seed")
        with client.websocket_connect("/ws/state") as ws:
            initial = ws.receive_json()
            assert initial["type"] == "state_update"
            assert initial["data"]["operating_mode"] == "FOCUS"
            assert initial["data"]["counts"]["held"] > 0

            resp = client.post("/api/mode", json={"mode": "TRIAGE"})
            assert resp.status_code == 200

            update = ws.receive_json()
            assert update["type"] == "state_update"
            assert update["data"]["operating_mode"] == "TRIAGE"
            assert update["data"]["counts"]["held"] == 0


@pytest.mark.asyncio
async def test_precheck_runner_pending_to_completed(tmp_path: Path) -> None:
    repo_dir = tmp_path / "payment-gateway"
    repo_dir.mkdir()
    profile = ProfileConfig(
        local_repos=[LocalRepo(name="payment-gateway", path=str(repo_dir), service="payment-gateway")]
    )
    app = create_app(
        db_path=tmp_path / "precheck.db",
        profile=profile,
        start_background_tasks=False,
    )
    db = app.state.db
    try:
        from focus_cockpit.api.demo import seed_demo_data

        seed_demo_data(db, profile, clear=True)
        db.update_workstream("ws:jira:PAY-412", repo_path=str(repo_dir))
        item_id = "item:demo:slack-olga-kafka-ttl"

        updates: list[str] = []

        class _FakeProc:
            returncode = 0

            async def communicate(self):
                payload = {
                    "result": json.dumps(
                        {
                            "draft_answer": "Kafka DLQ retention is 7 days (retention.ms=604800000).",
                            "references": [
                                {
                                    "file": "src/main/resources/application-prod.yml",
                                    "line": 42,
                                    "note": "DLQ topic retention config",
                                }
                            ],
                        }
                    )
                }
                return json.dumps(payload).encode("utf-8"), b""

            def kill(self):
                pass

            async def wait(self):
                return 0

        async def _fake_exec(*_args, **_kwargs):
            return _FakeProc()

        async def _on_update():
            latest = db.get_latest_precheck_for_item(item_id)
            if latest is not None:
                updates.append(latest.status.value)

        runner = PrecheckRunner(db, profile, on_update=_on_update)
        with (
            patch("focus_cockpit.precheck.shutil.which", return_value="/usr/local/bin/claude"),
            patch("focus_cockpit.precheck.asyncio.create_subprocess_exec", side_effect=_fake_exec),
        ):
            started = await runner.start_precheck(item_id)
            assert started.status == PrecheckStatus.pending
            await asyncio.gather(*list(runner._tasks))

        final = db.get_latest_precheck_for_item(item_id)
        assert final is not None
        assert final.status == PrecheckStatus.completed
        assert "7 days" in (final.draft_answer or "")
        assert len(final.references) == 1
        assert final.references[0].file == "src/main/resources/application-prod.yml"
        assert final.references[0].line == 42
        assert PrecheckStatus.pending.value in updates
        assert PrecheckStatus.completed.value in updates

        # Verify state snapshot attaches precheck to the item
        from focus_cockpit.api.app import build_state_snapshot

        snap = build_state_snapshot(db, profile)
        item = next(it for it in snap.up_next if it.id == item_id)
        assert item.precheck is not None
        assert item.precheck.status == PrecheckStatus.completed
        assert item.status == ItemStatus.active
    finally:
        db.close()


def test_priority_people_endpoint_persists_and_reranks(tmp_path: Path) -> None:
    profile_file = tmp_path / "profile.yaml"
    profile = ProfileConfig(
        user_handles={"slack_id": "U07ME", "slack_display": "Alex Dev"},
        priority_people=[],
    )
    app = create_app(
        db_path=tmp_path / "priority.db",
        profile=profile,
        profile_path=profile_file,
        start_background_tasks=False,
    )
    with TestClient(app) as client:
        client.post("/api/demo/seed")
        # Olga is a sender in demo data with a DIRECT_ASK item
        before = client.get("/api/state").json()
        olga_before = next(
            it for it in before["up_next"] if it["id"] == "item:demo:slack-olga-kafka-ttl"
        )
        assert olga_before["is_priority_person"] is False
        assert "@Olga" in before["suggested_people"]
        assert "Jira" not in before["suggested_people"]

        # Promote @Olga to priority_people (with duplicate & whitespace to test dedup)
        resp = client.put(
            "/api/profile/priority-people",
            json={"priority_people": ["  @Olga  ", "@olga", ""]},
        )
        assert resp.status_code == 200
        after = resp.json()
        assert after["priority_people"] == ["@Olga"]
        assert "@Olga" not in after["suggested_people"]
        olga_after = next(
            it for it in after["up_next"] if it["id"] == "item:demo:slack-olga-kafka-ttl"
        )
        assert olga_after["is_priority_person"] is True
        assert olga_after["priority_score"] == pytest.approx(olga_before["priority_score"] + 20.0, abs=0.5)

        # Persisted to temp profile.yaml
        assert profile_file.exists()
        assert "@Olga" in profile_file.read_text(encoding="utf-8")

        # GET endpoint returns the same lists
        get_resp = client.get("/api/profile/priority-people")
        assert get_resp.status_code == 200
        assert get_resp.json()["priority_people"] == ["@Olga"]


def test_resolve_workstream_endpoint_moves_to_ledger(tmp_path: Path) -> None:
    app = create_app(
        db_path=tmp_path / "resolve_ws.db",
        profile=ProfileConfig(),
        profile_path=tmp_path / "profile.yaml",
        start_background_tasks=False,
    )
    with TestClient(app) as client:
        client.post("/api/demo/seed")
        before = client.get("/api/state").json()
        ws_id = "ws:jira:PAY-412"
        assert any(ws["id"] == ws_id for ws in before["workstreams"])

        resp = client.post(f"/api/workstreams/{ws_id}/resolve")
        assert resp.status_code == 200
        after = resp.json()
        assert not any(ws["id"] == ws_id for ws in after["workstreams"])
        assert any("Completed workstream" in entry["summary"] for entry in after["shadow_ledger"])

        missing = client.post("/api/workstreams/ws:does-not-exist/resolve")
        assert missing.status_code == 404

        reopen = client.post(f"/api/workstreams/{ws_id}/reopen")
        assert reopen.status_code == 200
        assert any(ws["id"] == ws_id for ws in reopen.json()["workstreams"])

        # Manual priority override persists via PATCH /api/workstreams/{id}
        boost = client.patch(
            f"/api/workstreams/{ws_id}",
            json={"priority_override": "critical"},
        )
        assert boost.status_code == 200
        boosted_ws = next(ws for ws in boost.json()["workstreams"] if ws["id"] == ws_id)
        assert boosted_ws["priority_override"] == "critical"
        assert boosted_ws["priority_tier"] == "critical"


def test_patch_item_priority_override(tmp_path: Path) -> None:
    app = create_app(
        db_path=tmp_path / "item_priority.db",
        profile=ProfileConfig(),
        profile_path=tmp_path / "profile.yaml",
        start_background_tasks=False,
    )
    with TestClient(app) as client:
        client.post("/api/demo/seed")
        initial = client.get("/api/state").json()
        assert initial["up_next"]
        item_id = initial["up_next"][0]["id"]

        set_high = client.patch(
            f"/api/items/{item_id}",
            json={"priority_override": "high"},
        )
        assert set_high.status_code == 200
        high_item = next(it for it in set_high.json()["up_next"] if it["id"] == item_id)
        assert high_item["priority_override"] == "high"

        set_low = client.patch(
            f"/api/items/{item_id}",
            json={"priority_override": "low"},
        )
        assert set_low.status_code == 200
        low_item = next(it for it in set_low.json()["up_next"] if it["id"] == item_id)
        assert low_item["priority_override"] == "low"

        # Verify persistence across subsequent GET /api/state
        persisted = client.get("/api/state").json()
        persisted_item = next(it for it in persisted["up_next"] if it["id"] == item_id)
        assert persisted_item["priority_override"] == "low"

        # Clear override with null
        cleared = client.patch(
            f"/api/items/{item_id}",
            json={"priority_override": None},
        )
        assert cleared.status_code == 200
        cleared_item = next(it for it in cleared.json()["up_next"] if it["id"] == item_id)
        assert cleared_item["priority_override"] is None

        missing = client.patch(
            "/api/items/item:does-not-exist",
            json={"priority_override": "critical"},
        )
        assert missing.status_code == 404


def test_claude_stop_creates_ready_item_resolve_sets_idle_and_reactivates(tmp_path: Path) -> None:
    app = create_app(
        db_path=tmp_path / "claude_stop.db",
        profile=ProfileConfig(),
        profile_path=tmp_path / "profile.yaml",
        start_background_tasks=False,
    )
    with TestClient(app) as client:
        # 1. Start session running
        client.post(
            "/api/ingest/claude",
            json={
                "session_id": "sess-ready-1",
                "cwd": "/Users/dev/billing",
                "git_branch": "dev",
                "event": "UserPromptSubmit",
                "message_tail": "Check gateway registration",
            },
        )

        # 2. Stop hook -> READY + active "Check Claude..." attention item + blocked_agents == 1
        stop_resp = client.post(
            "/api/ingest/claude",
            json={
                "session_id": "sess-ready-1",
                "cwd": "/Users/dev/billing",
                "git_branch": "dev",
                "event": "Stop",
                "message_tail": "Finished checking gateway registration",
            },
        )
        assert stop_resp.status_code == 200
        snap = stop_resp.json()
        sess = next(s for s in snap["claude_sessions"] if s["session_id"] == "sess-ready-1")
        assert sess["state"] == "READY"
        assert snap["counts"]["blocked_agents"] == 1
        ready_item = next(it for it in snap["up_next"] if it["source"] == "claude")
        assert ready_item["imperative_summary"].startswith("Check Claude")
        assert ready_item["raw_event_id"].endswith(":ready")

        # 3. Resolving the :ready item transitions session to IDLE
        resolve_resp = client.post(f"/api/items/{ready_item['id']}/resolve")
        assert resolve_resp.status_code == 200
        after_resolve = resolve_resp.json()
        sess_idle = next(
            s for s in after_resolve["claude_sessions"] if s["session_id"] == "sess-ready-1"
        )
        assert sess_idle["state"] == "IDLE"
        assert after_resolve["counts"]["blocked_agents"] == 0

        # 4. Subsequent Stop on a new turn re-activates the item and sets READY again
        stop_resp_2 = client.post(
            "/api/ingest/claude",
            json={
                "session_id": "sess-ready-1",
                "cwd": "/Users/dev/billing",
                "git_branch": "dev",
                "event": "Stop",
                "message_tail": "Second pass finished",
            },
        )
        assert stop_resp_2.status_code == 200
        snap_2 = stop_resp_2.json()
        sess_ready_2 = next(s for s in snap_2["claude_sessions"] if s["session_id"] == "sess-ready-1")
        assert sess_ready_2["state"] == "READY"
        assert snap_2["counts"]["blocked_agents"] == 1
        ready_item_2 = next(it for it in snap_2["up_next"] if it["id"] == ready_item["id"])
        assert ready_item_2["status"] == "active"
        assert "Second pass finished" in ready_item_2["imperative_summary"]


def test_open_claude_session_desktop_and_cli_and_jump_item_id(tmp_path: Path) -> None:
    import subprocess as sp

    from focus_cockpit.deep_link import (
        find_claude_desktop_session_id,
        open_claude_session,
        validate_deep_link,
    )

    assert validate_deep_link("claude://claude.ai/code/local_11111111-2222-3333-4444-555555555555")

    # Prepare mock Claude Desktop claude-code-sessions layout
    support_dir = tmp_path / "Claude"
    acct_dir = support_dir / "claude-code-sessions" / "org-1" / "user-1"
    acct_dir.mkdir(parents=True)

    direct_cli_id = "11111111-2222-3333-4444-555555555555"
    (acct_dir / f"local_{direct_cli_id}.json").write_text(
        json.dumps({"sessionId": f"local_{direct_cli_id}", "cliSessionId": direct_cli_id}),
        encoding="utf-8",
    )

    remapped_cli_id = "63ec916e-610c-40f2-b2ed-d14e7ac1cfed"
    remapped_desktop_id = "local_b749e8d7-e29b-4aa3-8d6f-74e7e050a72b"
    (acct_dir / f"{remapped_desktop_id}.json").write_text(
        json.dumps({"sessionId": remapped_desktop_id, "cliSessionId": remapped_cli_id}),
        encoding="utf-8",
    )

    assert find_claude_desktop_session_id(direct_cli_id, support_dir) == f"local_{direct_cli_id}"
    assert find_claude_desktop_session_id(remapped_cli_id, support_dir) == remapped_desktop_id
    assert find_claude_desktop_session_id("nonexistent-session", support_dir) is None

    # Rejects unsafe session_id
    rejected = open_claude_session("bad;rm -rf /", claude_support_dir=support_dir)
    assert rejected["ok"] is False
    assert rejected["action"] == "reject_session_id"

    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append(list(cmd))
        return sp.CompletedProcess(cmd, 0, stdout="", stderr="")

    with patch("focus_cockpit.deep_link.subprocess.run", side_effect=fake_run):
        # 1. Default opens Terminal with `claude --resume` for the exact session
        cli_res = open_claude_session(
            remapped_cli_id,
            cwd="/Users/dev/auth",
            claude_support_dir=support_dir,
        )
        assert cli_res["ok"] is True
        assert cli_res["action"] == "open_claude_cli"
        assert calls[-1][0] == "osascript"
        assert f"claude --resume {remapped_cli_id}" in calls[-1][2]
        assert "cd /Users/dev/auth" in calls[-1][2]

        # 2. prefer_desktop=True activates Claude Desktop cleanly
        desktop_res = open_claude_session(
            remapped_cli_id,
            cwd="/Users/dev/auth",
            prefer_desktop=True,
            claude_support_dir=support_dir,
        )
        assert desktop_res["ok"] is True
        assert desktop_res["action"] == "focus_claude_desktop"
        assert calls[-1] == ["osascript", "-e", 'tell application "Claude" to activate']

        # 3. tmux terminal_target selects the tmux pane
        tmux_res = open_claude_session(
            remapped_cli_id,
            cwd="/Users/dev/auth",
            terminal_target="tmux:%4",
            claude_support_dir=support_dir,
        )
        assert tmux_res["ok"] is True
        assert tmux_res["action"] == "tmux_focus"
        assert calls[-1] == ["tmux", "select-pane", "-t", "%4"]

    # 4. POST /api/jump with item_id for a Claude :ready item resolves session_id & cwd
    app = create_app(
        db_path=tmp_path / "jump_claude.db",
        profile=ProfileConfig(),
        profile_path=tmp_path / "profile.yaml",
        start_background_tasks=False,
    )
    with TestClient(app) as client:
        stop_resp = client.post(
            "/api/ingest/claude",
            json={
                "session_id": direct_cli_id,
                "cwd": "/Users/dev/auth",
                "event": "Stop",
                "message_tail": "Done checking Webhook",
            },
        )
        assert stop_resp.status_code == 200
        ready_item = next(
            it for it in stop_resp.json()["up_next"] if it["source"] == "claude"
        )

        with patch(
            "focus_cockpit.api.app.open_deep_link",
            return_value={"ok": True, "action": "open_claude_cli"},
        ) as mock_open:
            jump_resp = client.post(
                "/api/jump",
                json={"item_id": ready_item["id"]},
            )
            assert jump_resp.status_code == 200
            mock_open.assert_called_once()
            kwargs = mock_open.call_args.kwargs
            assert kwargs["session_id"] == direct_cli_id
            assert kwargs["cwd"] == "/Users/dev/auth"
            assert kwargs["prefer_cli"] is True
            assert kwargs["prefer_desktop"] is False

        with patch(
            "focus_cockpit.api.app.open_deep_link",
            return_value={"ok": True, "action": "focus_claude_desktop"},
        ) as mock_open_desktop:
            jump_desktop_resp = client.post(
                "/api/jump",
                json={"item_id": ready_item["id"], "prefer_desktop": True},
            )
            assert jump_desktop_resp.status_code == 200
            mock_open_desktop.assert_called_once()
            desktop_kwargs = mock_open_desktop.call_args.kwargs
            assert desktop_kwargs["session_id"] == direct_cli_id
            assert desktop_kwargs["prefer_desktop"] is True


def test_complete_dismiss_session_and_resolve_waiting_claude_item(tmp_path: Path) -> None:
    app = create_app(
        db_path=tmp_path / "session_actions.db",
        profile=ProfileConfig(),
        profile_path=tmp_path / "profile.yaml",
        start_background_tasks=False,
    )
    with TestClient(app) as client:
        # 1. Complete WAITING_INPUT session -> IDLE, resolves linked item, writes shadow ledger
        r1 = client.post(
            "/api/ingest/claude",
            json={
                "session_id": "sess-wait-complete",
                "cwd": "/Users/dev/auth",
                "git_branch": "dev",
                "event": "Notification",
                "message_tail": "Should I proceed with the schema check?",
            },
        )
        assert r1.status_code == 200
        assert r1.json()["counts"]["blocked_agents"] == 1
        assert any(
            it["raw_event_id"] == "claude:sess-wait-complete:waiting"
            for it in r1.json()["up_next"]
        )

        comp = client.post("/api/sessions/sess-wait-complete/complete")
        assert comp.status_code == 200
        comp_snap = comp.json()
        sess = next(
            s for s in comp_snap["claude_sessions"] if s["session_id"] == "sess-wait-complete"
        )
        assert sess["state"] == "IDLE"
        assert comp_snap["counts"]["blocked_agents"] == 0
        assert all(
            it["raw_event_id"] != "claude:sess-wait-complete:waiting"
            for it in comp_snap["up_next"]
        )
        assert any(
            "Completed Claude session" in entry["summary"]
            for entry in comp_snap["shadow_ledger"]
        )
        assert client.post("/api/sessions/sess-missing/complete").status_code == 404

        # 2. Delete (dismiss) session -> removed from claude_sessions & workstreams, no ledger entry
        db = app.state.db
        db.upsert_workstream(
            workstream_id="ws:jira:PAY-1094",
            title="PAY-1094 Webhook collisions",
            jira_key="PAY-1094",
        )
        client.post(
            "/api/ingest/claude",
            json={
                "session_id": "sess-wait-dismiss",
                "cwd": "/Users/dev/auth",
                "git_branch": "PAY-1094-check",
                "event": "Notification",
                "message_tail": "Irrelevant question about old branch?",
            },
        )
        ledger_before = len(client.get("/api/state").json()["shadow_ledger"])

        rem = client.delete("/api/sessions/sess-wait-dismiss")
        assert rem.status_code == 200
        rem_snap = rem.json()
        assert all(
            s["session_id"] != "sess-wait-dismiss"
            for s in rem_snap["claude_sessions"]
        )
        ws = next(w for w in rem_snap["workstreams"] if w["id"] == "ws:jira:PAY-1094")
        assert all(s["session_id"] != "sess-wait-dismiss" for s in ws["sessions"])
        assert rem_snap["counts"]["blocked_agents"] == 0
        assert all(
            it["raw_event_id"] != "claude:sess-wait-dismiss:waiting"
            for it in rem_snap["up_next"]
        )
        assert len(rem_snap["shadow_ledger"]) == ledger_before
        assert client.delete("/api/sessions/sess-wait-dismiss").status_code == 404

        # 3. Resolving a Claude :waiting attention item also transitions session to IDLE
        r3 = client.post(
            "/api/ingest/claude",
            json={
                "session_id": "sess-wait-item-resolve",
                "cwd": "/Users/dev/auth",
                "git_branch": "dev",
                "event": "Notification",
                "message_tail": "Wait for user answer?",
            },
        )
        assert r3.status_code == 200
        waiting_item = next(
            it
            for it in r3.json()["up_next"]
            if it["raw_event_id"] == "claude:sess-wait-item-resolve:waiting"
        )
        resolved = client.post(f"/api/items/{waiting_item['id']}/resolve")
        assert resolved.status_code == 200
        resolved_snap = resolved.json()
        sess_idle = next(
            s
            for s in resolved_snap["claude_sessions"]
            if s["session_id"] == "sess-wait-item-resolve"
        )
        assert sess_idle["state"] == "IDLE"
        assert resolved_snap["counts"]["blocked_agents"] == 0
