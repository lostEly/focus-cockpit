"""Tests for Claude Code hook ingestion, fallback watcher, and hook installer."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from focus_cockpit.db import Database
from focus_cockpit.ingest.claude import (
    map_hook_event_to_state,
    process_claude_hook,
    scan_claude_projects,
)
from focus_cockpit.models import (
    ClaudeIngestRequest,
    ClaudeSessionState,
    EffortBucket,
    EventSource,
    ItemCategory,
    ItemStatus,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALL_SCRIPT = REPO_ROOT / "scripts" / "install_hooks.py"
HOOK_SCRIPT = REPO_ROOT / "scripts" / "claude-hook.sh"


def test_map_hook_event_to_state() -> None:
    assert map_hook_event_to_state("UserPromptSubmit") == ClaudeSessionState.RUNNING
    assert map_hook_event_to_state("PreToolUse", "Bash") == ClaudeSessionState.RUNNING
    assert map_hook_event_to_state("PostToolUse") == ClaudeSessionState.RUNNING
    assert (
        map_hook_event_to_state("Notification", "Claude needs permission to run rm")
        == ClaudeSessionState.WAITING_APPROVAL
    )
    assert (
        map_hook_event_to_state("Notification", "Please confirm deployment")
        == ClaudeSessionState.WAITING_APPROVAL
    )
    assert (
        map_hook_event_to_state("Notification", "Allow file write?")
        == ClaudeSessionState.WAITING_APPROVAL
    )
    assert (
        map_hook_event_to_state("Notification", "Waiting for your answer")
        == ClaudeSessionState.WAITING_INPUT
    )
    assert map_hook_event_to_state("Stop") == ClaudeSessionState.READY
    assert map_hook_event_to_state("SessionEnd") == ClaudeSessionState.IDLE


def test_process_claude_hook_creates_and_resolves_agent_blocked(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    seen_events = []

    try:
        # Start running
        sess, raw = process_claude_hook(
            db,
            ClaudeIngestRequest(
                session_id="sess-1",
                cwd=str(tmp_path),
                git_branch="feat/refund",
                event="UserPromptSubmit",
                message_tail="Fix idempotency bug",
                terminal_target="%1",
            ),
            on_event=seen_events.append,
        )
        assert sess.state == ClaudeSessionState.RUNNING
        assert raw is None
        assert len(seen_events) == 0

        # Blocked waiting approval -> emits raw_event
        sess, raw = process_claude_hook(
            db,
            ClaudeIngestRequest(
                session_id="sess-1",
                cwd=str(tmp_path),
                event="Notification",
                message_tail="Needs permission to execute pytest",
            ),
            on_event=seen_events.append,
        )
        assert sess.state == ClaudeSessionState.WAITING_APPROVAL
        assert raw is not None
        assert raw.source == EventSource.claude
        assert raw.external_ref == "sess-1:waiting"
        assert raw.payload["category_hint"] == "AGENT_BLOCKED"
        assert len(seen_events) == 1

        # Create the corresponding attention item as enricher would
        item = db.upsert_attention_item(
            item_id="item-blocked-1",
            raw_event_id=raw.id,
            status=ItemStatus.active,
            category=ItemCategory.AGENT_BLOCKED,
            effort_bucket=EffortBucket.MICRO_2M,
            imperative_summary="Approve pytest run",
            urgency=3,
        )
        assert item.status == ItemStatus.active

        # Duplicate identical notification does not re-fire on_event
        _, raw_dup = process_claude_hook(
            db,
            ClaudeIngestRequest(
                session_id="sess-1",
                cwd=str(tmp_path),
                event="Notification",
                message_tail="Needs permission to execute pytest",
            ),
            on_event=seen_events.append,
        )
        assert raw_dup is not None
        assert len(seen_events) == 1

        # Stop -> READY, resolves prior :waiting item, and emits :ready event
        sess_ready, raw_stop = process_claude_hook(
            db,
            ClaudeIngestRequest(
                session_id="sess-1",
                cwd=str(tmp_path),
                event="Stop",
                message_tail="Completed edits",
                diff_stat="2 files changed, 14 insertions(+)",
            ),
            on_event=seen_events.append,
        )
        assert sess_ready.state == ClaudeSessionState.READY
        assert sess_ready.diff_stat == "2 files changed, 14 insertions(+)"
        assert raw_stop is not None
        assert raw_stop.external_ref == "sess-1:ready"
        assert raw_stop.payload["state"] == "READY"
        assert len(seen_events) == 2
        resolved = db.get_attention_item("item-blocked-1")
        assert resolved is not None
        assert resolved.status == ItemStatus.resolved

        # Create :ready attention item and verify SessionEnd resolves it to IDLE
        ready_item = db.upsert_attention_item(
            item_id="item-ready-1",
            raw_event_id=raw_stop.id,
            status=ItemStatus.active,
            category=ItemCategory.AGENT_BLOCKED,
            effort_bucket=EffortBucket.MICRO_2M,
            imperative_summary="Check Claude: Completed edits",
            urgency=2,
        )
        assert ready_item.status == ItemStatus.active

        sess_idle, raw_end = process_claude_hook(
            db,
            ClaudeIngestRequest(
                session_id="sess-1",
                cwd=str(tmp_path),
                event="SessionEnd",
            ),
            on_event=seen_events.append,
        )
        assert sess_idle.state == ClaudeSessionState.IDLE
        assert raw_end is None
        resolved_ready = db.get_attention_item("item-ready-1")
        assert resolved_ready is not None
        assert resolved_ready.status == ItemStatus.resolved

        # Next Stop -> READY again, and resuming via UserPromptSubmit clears :ready item
        _, raw_stop_2 = process_claude_hook(
            db,
            ClaudeIngestRequest(
                session_id="sess-1",
                cwd=str(tmp_path),
                event="Stop",
                message_tail="Second turn done",
            ),
            on_event=seen_events.append,
        )
        assert raw_stop_2 is not None
        db.upsert_attention_item(
            item_id="item-ready-1",
            raw_event_id=raw_stop_2.id,
            status=ItemStatus.active,
            category=ItemCategory.AGENT_BLOCKED,
            effort_bucket=EffortBucket.MICRO_2M,
            imperative_summary="Check Claude: Second turn done",
            urgency=2,
        )
        sess_run, _ = process_claude_hook(
            db,
            ClaudeIngestRequest(
                session_id="sess-1",
                cwd=str(tmp_path),
                event="UserPromptSubmit",
                message_tail="Follow up",
            ),
        )
        assert sess_run.state == ClaudeSessionState.RUNNING
        assert db.get_attention_item("item-ready-1").status == ItemStatus.resolved
    finally:
        db.close()


def test_process_claude_hook_running_resolves_prior_blocked(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    try:
        _, raw = process_claude_hook(
            db,
            ClaudeIngestRequest(
                session_id="sess-2",
                cwd=str(tmp_path),
                event="Notification",
                message_tail="Which approach should I use?",
            ),
        )
        assert raw is not None
        db.upsert_attention_item(
            item_id="item-blocked-2",
            raw_event_id=raw.id,
            status=ItemStatus.active,
            category=ItemCategory.AGENT_BLOCKED,
            effort_bucket=EffortBucket.MICRO_2M,
            imperative_summary="Answer agent question",
            urgency=2,
        )

        # User responds -> PreToolUse / UserPromptSubmit resolves blocked item
        sess, _ = process_claude_hook(
            db,
            ClaudeIngestRequest(
                session_id="sess-2",
                cwd=str(tmp_path),
                event="UserPromptSubmit",
                message_tail="Use option A",
            ),
        )
        assert sess.state == ClaudeSessionState.RUNNING
        item = db.get_attention_item("item-blocked-2")
        assert item is not None
        assert item.status == ItemStatus.resolved
    finally:
        db.close()


def test_scan_claude_projects_tail_parsing_and_skip_fresh_hooks(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    projects_dir = tmp_path / "projects" / "my-repo"
    projects_dir.mkdir(parents=True)

    try:
        # 1) Session with assistant question -> WAITING_INPUT
        waiting_file = projects_dir / "sess-wait.jsonl"
        padding = json.dumps({"type": "user", "message": {"content": "x" * 9000}})
        last_line = json.dumps(
            {
                "type": "assistant",
                "cwd": "/work/refund-service",
                "gitBranch": "fix/retry",
                "message": {
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "Should I drop the legacy table?"}],
                },
            }
        )
        waiting_file.write_text(f"{padding}\n{last_line}\n", encoding="utf-8")

        # 2) Session recently updated by hook -> skipped
        fresh_file = projects_dir / "sess-fresh.jsonl"
        fresh_file.write_text(
            json.dumps(
                {
                    "type": "assistant",
                    "cwd": "/work/payment-gateway",
                    "message": {"content": "Old watcher message"},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        db.upsert_claude_session(
            session_id="sess-fresh",
            cwd="/work/payment-gateway",
            state=ClaudeSessionState.RUNNING,
            last_summary="Live hook summary",
            updated_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        )

        # 3) Very old session (> 6h) -> ignored
        old_file = projects_dir / "sess-old.jsonl"
        old_file.write_text(
            json.dumps({"type": "assistant", "cwd": "/work/old", "message": {"content": "done"}})
            + "\n",
            encoding="utf-8",
        )
        old_ts = (datetime.now(UTC) - timedelta(hours=8)).timestamp()
        os.utime(old_file, (old_ts, old_ts))

        updated = scan_claude_projects(db, projects_dir=tmp_path / "projects", stale_hook_seconds=30)
        ids = {s.session_id for s in updated}
        assert ids == {"sess-wait"}

        wait_sess = db.get_claude_session("sess-wait")
        assert wait_sess is not None
        assert wait_sess.cwd == "/work/refund-service"
        assert wait_sess.git_branch == "fix/retry"
        assert wait_sess.state == ClaudeSessionState.WAITING_INPUT
        assert "drop the legacy table" in (wait_sess.last_summary or "")

        fresh_sess = db.get_claude_session("sess-fresh")
        assert fresh_sess is not None
        assert fresh_sess.last_summary == "Live hook summary"
        assert db.get_claude_session("sess-old") is None
    finally:
        db.close()


def test_scan_claude_extracts_custom_title_ignores_cost_state_and_links_jira(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "claude_topic.db")
    try:
        db.upsert_workstream(
            workstream_id="ws:jira:PAY-1056",
            title="PAY-1056 Webhook template group",
            jira_key="PAY-1056",
            repo_path="/Users/dev/auth",
        )
        db.upsert_workstream(
            workstream_id="ws:repo:billing",
            title="Unrelated billing workstream",
            repo_path="/Users/dev/billing",
        )

        proj_auth = tmp_path / "projects" / "auth"
        proj_auth.mkdir(parents=True)
        sess_auth = proj_auth / "sess-pay-1056.jsonl"
        sess_auth.write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "type": "custom-title",
                            "customTitle": "PAY-1056 Webhook group fix",
                            "sessionId": "sess-pay-1056",
                        }
                    ),
                    json.dumps(
                        {
                            "type": "assistant",
                            "cwd": "/Users/dev/auth",
                            "gitBranch": "ONB-1056_webhook_fix",
                            "message": {
                                "role": "assistant",
                                "content": [{"type": "text", "text": "All tests pass."}],
                            },
                        }
                    ),
                    json.dumps(
                        {
                            "type": "last-prompt",
                            "lastPrompt": "Verify template group mapping",
                            "sessionId": "sess-pay-1056",
                        }
                    ),
                    json.dumps(
                        {
                            "type": "cost-state",
                            "sessionId": "sess-pay-1056",
                            "totalCostUSD": 0.42,
                        }
                    ),
                ]
            ),
            encoding="utf-8",
        )

        proj_billing = tmp_path / "projects" / "billing"
        proj_billing.mkdir(parents=True)
        sess_billing = proj_billing / "sess-idle-dev.jsonl"
        sess_billing.write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "type": "custom-title",
                            "customTitle": "Quick dev question",
                            "sessionId": "sess-idle-dev",
                        }
                    ),
                    json.dumps(
                        {
                            "type": "assistant",
                            "cwd": "/Users/dev/billing",
                            "gitBranch": "dev",
                            "message": {
                                "role": "assistant",
                                "content": [{"type": "text", "text": "Done checking."}],
                            },
                        }
                    ),
                    json.dumps({"type": "cost-state", "totalCostUSD": 0.05}),
                ]
            ),
            encoding="utf-8",
        )

        sessions = scan_claude_projects(db, tmp_path / "projects")
        by_id = {s.session_id: s for s in sessions}

        auth = by_id["sess-pay-1056"]
        assert auth.state == ClaudeSessionState.IDLE
        assert auth.last_summary == "PAY-1056 Webhook group fix"
        assert auth.workstream_id == "ws:jira:PAY-1056"

        billing = by_id["sess-idle-dev"]
        assert billing.state == ClaudeSessionState.IDLE
        assert billing.last_summary == "Quick dev question"
        # IDLE session on generic 'dev' branch must NOT attach to unrelated billing workstream
        assert billing.workstream_id is None
    finally:
        db.close()


def test_scan_claude_ignores_stop_hook_metadata_and_promotes_running_to_ready(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "claude_ready.db")
    emitted = []
    try:
        proj = tmp_path / "projects" / "billing"
        proj.mkdir(parents=True)
        sess_file = proj / "sess-finished.jsonl"
        sess_file.write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "type": "custom-title",
                            "customTitle": "AUTH-6580 improvement options",
                            "sessionId": "sess-finished",
                        }
                    ),
                    json.dumps(
                        {
                            "type": "assistant",
                            "cwd": "/Users/dev/billing",
                            "gitBranch": "dev",
                            "message": {
                                "stop_reason": "end_turn",
                                "content": [{"type": "text", "text": "Done checking gateway registration."}],
                            },
                        }
                    ),
                    json.dumps({"type": "mode", "mode": "normal", "sessionId": "sess-finished"}),
                    json.dumps({"type": "pr-link", "prNumber": 233, "sessionId": "sess-finished"}),
                    json.dumps({"type": "system", "subtype": "stop_hook_summary", "sessionId": "sess-finished"}),
                    json.dumps({"type": "progress", "sessionId": "sess-finished"}),
                    json.dumps({"type": "cost-state", "totalCostUSD": 0.12, "sessionId": "sess-finished"}),
                ]
            ),
            encoding="utf-8",
        )

        # Pre-seed as RUNNING with an older timestamp so scan sees the new finished transcript write
        older = (datetime.now(UTC) - timedelta(seconds=60)).isoformat().replace("+00:00", "Z")
        db.upsert_claude_session(
            session_id="sess-finished",
            cwd="/Users/dev/billing",
            git_branch="dev",
            state=ClaudeSessionState.RUNNING,
            last_summary="Running check",
            updated_at=older,
        )

        updated = scan_claude_projects(
            db,
            projects_dir=tmp_path / "projects",
            stale_hook_seconds=30,
            on_event=emitted.append,
        )
        assert len(updated) == 1
        assert updated[0].state == ClaudeSessionState.READY
        assert updated[0].last_summary == "AUTH-6580 improvement options"
        assert len(emitted) == 1
        assert emitted[0].external_ref == "sess-finished:ready"
        assert emitted[0].payload["state"] == "READY"
    finally:
        db.close()


def test_scan_claude_resume_permission_mode_does_not_mark_running(tmp_path: Path) -> None:
    db = Database(tmp_path / "claude_resume.db")
    emitted = []
    try:
        proj = tmp_path / "projects" / "auth"
        proj.mkdir(parents=True)
        now = datetime.now(UTC)
        old_turn_ts = (now - timedelta(minutes=50)).isoformat().replace("+00:00", "Z")
        stale_user_ts = (now - timedelta(hours=1)).isoformat().replace("+00:00", "Z")

        # Case 1: assistant end_turn from 50m ago + permission-mode/cost-state/unknown meta with fresh mtime -> IDLE
        resumed_file = proj / "sess-resumed.jsonl"
        resumed_file.write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "type": "custom-title",
                            "customTitle": "Account id collisions dev vs prod",
                            "sessionId": "sess-resumed",
                        }
                    ),
                    json.dumps(
                        {
                            "type": "assistant",
                            "timestamp": old_turn_ts,
                            "cwd": "/Users/dev/auth",
                            "gitBranch": "dev",
                            "message": {
                                "stop_reason": "end_turn",
                                "content": [{"type": "text", "text": "Investigation complete."}],
                            },
                        }
                    ),
                    json.dumps({"type": "system", "subtype": "stop_hook_summary", "timestamp": old_turn_ts}),
                    json.dumps({"type": "tools-used"}),
                    json.dumps({"type": "mode", "mode": "normal"}),
                    json.dumps({"type": "permission-mode", "permissionMode": "default", "sessionId": "sess-resumed"}),
                    json.dumps({"type": "cost-state", "totalCostUSD": 0.42}),
                    json.dumps({"type": "some-future-meta", "foo": "bar"}),
                ]
            ),
            encoding="utf-8",
        )

        # Case 3: stale user message from 1h ago + permission-mode with fresh mtime -> IDLE
        stale_user_file = proj / "sess-stale-user.jsonl"
        stale_user_file.write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "type": "user",
                            "timestamp": stale_user_ts,
                            "cwd": "/Users/dev/auth",
                            "gitBranch": "dev",
                            "message": {"content": "Old question"},
                        }
                    ),
                    json.dumps({"type": "permission-mode", "permissionMode": "default", "sessionId": "sess-stale-user"}),
                ]
            ),
            encoding="utf-8",
        )

        updated = scan_claude_projects(
            db,
            projects_dir=tmp_path / "projects",
            stale_hook_seconds=30,
            on_event=emitted.append,
        )
        by_id = {s.session_id: s for s in updated}
        assert by_id["sess-resumed"].state == ClaudeSessionState.IDLE
        assert by_id["sess-stale-user"].state == ClaudeSessionState.IDLE
        assert emitted == []

        # Case 2: session stuck in RUNNING with equal updated_at == mtime (60s ago) settles to IDLE with no :ready event
        stuck_dt = now - timedelta(seconds=60)
        os.utime(resumed_file, (stuck_dt.timestamp(), stuck_dt.timestamp()))
        db.upsert_claude_session(
            session_id="sess-resumed",
            cwd="/Users/dev/auth",
            git_branch="dev",
            state=ClaudeSessionState.RUNNING,
            last_summary="Account id collisions dev vs prod",
            updated_at=stuck_dt.isoformat().replace("+00:00", "Z"),
        )
        # Keep stale user file untouched in this pass by backdating it relative to its existing updated_at
        os.utime(stale_user_file, (stuck_dt.timestamp(), stuck_dt.timestamp()))

        settled = scan_claude_projects(
            db,
            projects_dir=tmp_path / "projects",
            stale_hook_seconds=30,
            on_event=emitted.append,
        )
        settled_by_id = {s.session_id: s for s in settled}
        assert settled_by_id["sess-resumed"].state == ClaudeSessionState.IDLE
        assert emitted == []
    finally:
        db.close()


def test_install_hooks_idempotent_backup_dry_run_uninstall(tmp_path: Path) -> None:
    settings_path = tmp_path / "settings.json"
    initial = {
        "model": "claude-sonnet-4",
        "hooks": {
            "Notification": [
                {"hooks": [{"type": "command", "command": "/usr/local/bin/my-notifier"}]}
            ]
        },
    }
    settings_path.write_text(json.dumps(initial, indent=2), encoding="utf-8")

    # Dry run does not modify file or create backup
    dry = subprocess.run(
        [
            sys.executable,
            str(INSTALL_SCRIPT),
            "--settings-path",
            str(settings_path),
            "--hook-script",
            str(HOOK_SCRIPT),
            "--dry-run",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "[dry-run]" in dry.stdout
    assert json.loads(settings_path.read_text(encoding="utf-8")) == initial
    assert list(tmp_path.glob("settings.json.bak.*")) == []

    # First install writes hooks and creates backup
    subprocess.run(
        [
            sys.executable,
            str(INSTALL_SCRIPT),
            "--settings-path",
            str(settings_path),
            "--hook-script",
            str(HOOK_SCRIPT),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    backups = list(tmp_path.glob("settings.json.bak.*"))
    assert len(backups) == 1
    assert json.loads(backups[0].read_text(encoding="utf-8")) == initial

    installed = json.loads(settings_path.read_text(encoding="utf-8"))
    assert installed["model"] == "claude-sonnet-4"
    for event in ("UserPromptSubmit", "Notification", "PreToolUse", "Stop"):
        entries = installed["hooks"][event]
        matching = [
            e
            for e in entries
            if any(h.get("command") == str(HOOK_SCRIPT.resolve()) for h in e.get("hooks", []))
        ]
        assert len(matching) == 1
    # Existing user hook preserved
    assert len(installed["hooks"]["Notification"]) == 2

    # Second install is idempotent (no duplicate entries, no extra backup)
    subprocess.run(
        [
            sys.executable,
            str(INSTALL_SCRIPT),
            "--settings-path",
            str(settings_path),
            "--hook-script",
            str(HOOK_SCRIPT),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert len(list(tmp_path.glob("settings.json.bak.*"))) == 1
    reinstalled = json.loads(settings_path.read_text(encoding="utf-8"))
    assert len(reinstalled["hooks"]["Notification"]) == 2
    assert len(reinstalled["hooks"]["Stop"]) == 1

    # Uninstall removes only Focus Cockpit hooks
    subprocess.run(
        [
            sys.executable,
            str(INSTALL_SCRIPT),
            "--settings-path",
            str(settings_path),
            "--hook-script",
            str(HOOK_SCRIPT),
            "--uninstall",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    after_uninstall = json.loads(settings_path.read_text(encoding="utf-8"))
    assert after_uninstall == initial


def test_complete_and_dismiss_claude_session_resist_scanner_and_hooks(
    tmp_path: Path,
) -> None:
    db = Database(tmp_path / "claude_complete_dismiss.db")
    projects_dir = tmp_path / "projects" / "auth"
    projects_dir.mkdir(parents=True)
    now = datetime.now(UTC)
    old_turn_ts = (now - timedelta(minutes=20)).isoformat().replace("+00:00", "Z")
    newer_turn_ts = (now + timedelta(minutes=1)).isoformat().replace("+00:00", "Z")

    try:
        # 1. Complete WAITING_INPUT session: metadata-only write must NOT resurrect it
        comp_file = projects_dir / "sess-complete.jsonl"
        conv_line = json.dumps(
            {
                "type": "assistant",
                "timestamp": old_turn_ts,
                "cwd": "/Users/dev/auth",
                "gitBranch": "dev",
                "message": {
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "Which option should I pick?"}],
                },
            }
        )
        comp_file.write_text(f"{conv_line}\n", encoding="utf-8")

        scanned = scan_claude_projects(db, projects_dir=tmp_path / "projects", stale_hook_seconds=0)
        assert any(s.session_id == "sess-complete" and s.state == ClaudeSessionState.WAITING_INPUT for s in scanned)

        raw, _ = db.upsert_raw_event(
            source=EventSource.claude,
            external_ref="sess-complete:waiting",
            payload={"session_id": "sess-complete", "state": "WAITING_INPUT"},
            content_hash="hash-comp-1",
        )
        db.upsert_attention_item(
            item_id="item:claude:sess-complete:waiting",
            raw_event_id=raw.id,
            status=ItemStatus.active,
            category=ItemCategory.AGENT_BLOCKED,
            effort_bucket=EffortBucket.MICRO_2M,
            imperative_summary="Answer Claude question",
            urgency=2,
        )

        completed = db.complete_claude_session("sess-complete")
        assert completed is not None
        assert completed.state == ClaudeSessionState.IDLE
        assert db.get_attention_item("item:claude:sess-complete:waiting").status == ItemStatus.resolved

        # Append metadata-only line (cost-state & permission-mode) bumping mtime
        comp_file.write_text(
            "\n".join(
                [
                    conv_line,
                    json.dumps({"type": "permission-mode", "permissionMode": "default"}),
                    json.dumps({"type": "cost-state", "totalCostUSD": 0.99}),
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        future_mtime = (now + timedelta(seconds=10)).timestamp()
        os.utime(comp_file, (future_mtime, future_mtime))

        after_meta = scan_claude_projects(db, projects_dir=tmp_path / "projects", stale_hook_seconds=0)
        assert all(s.session_id != "sess-complete" for s in after_meta)
        assert db.get_claude_session("sess-complete").state == ClaudeSessionState.IDLE

        # New conversation turn with timestamp > completed_at DOES reactivate
        new_conv_line = json.dumps(
            {
                "type": "assistant",
                "timestamp": newer_turn_ts,
                "cwd": "/Users/dev/auth",
                "gitBranch": "dev",
                "message": {
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "Follow-up: deploy now?"}],
                },
            }
        )
        comp_file.write_text(f"{conv_line}\n{new_conv_line}\n", encoding="utf-8")
        newer_mtime = (now + timedelta(minutes=1)).timestamp()
        os.utime(comp_file, (newer_mtime, newer_mtime))
        reactivated = scan_claude_projects(db, projects_dir=tmp_path / "projects", stale_hook_seconds=0)
        assert any(s.session_id == "sess-complete" and s.state == ClaudeSessionState.WAITING_INPUT for s in reactivated)

        # 2. Dismiss session: hidden from list, resolves open items, ignored by scanner & hooks
        dismiss_file = projects_dir / "sess-dismiss.jsonl"
        dismiss_file.write_text(
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": newer_turn_ts,
                    "cwd": "/Users/dev/auth",
                    "gitBranch": "dev",
                    "message": {
                        "stop_reason": "end_turn",
                        "content": [{"type": "text", "text": "Need input here?"}],
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )
        scan_claude_projects(db, projects_dir=tmp_path / "projects", stale_hook_seconds=0)
        raw_dis, _ = db.upsert_raw_event(
            source=EventSource.claude,
            external_ref="sess-dismiss:waiting",
            payload={"session_id": "sess-dismiss", "state": "WAITING_INPUT"},
            content_hash="hash-dis-1",
        )
        db.upsert_attention_item(
            item_id="item:claude:sess-dismiss:waiting",
            raw_event_id=raw_dis.id,
            status=ItemStatus.active,
            category=ItemCategory.AGENT_BLOCKED,
            effort_bucket=EffortBucket.MICRO_2M,
            imperative_summary="Irrelevant agent prompt",
            urgency=2,
        )

        assert db.dismiss_claude_session("sess-dismiss") is True
        assert db.dismiss_claude_session("sess-dismiss") is False
        assert db.is_claude_session_dismissed("sess-dismiss") is True
        assert db.get_claude_session("sess-dismiss") is None
        assert all(s.session_id != "sess-dismiss" for s in db.list_claude_sessions())
        assert db.get_attention_item("item:claude:sess-dismiss:waiting").status == ItemStatus.resolved

        # Scanner ignores dismissed session
        emitted = []
        rescan = scan_claude_projects(
            db,
            projects_dir=tmp_path / "projects",
            stale_hook_seconds=0,
            on_event=emitted.append,
        )
        assert all(s.session_id != "sess-dismiss" for s in rescan)
        assert emitted == []

        # Hook ignores dismissed session and emits nothing
        hook_sess, hook_event = process_claude_hook(
            db,
            ClaudeIngestRequest(
                session_id="sess-dismiss",
                cwd="/Users/dev/auth",
                event="Notification",
                message_tail="Should not resurface?",
            ),
            on_event=emitted.append,
        )
        assert hook_event is None
        assert emitted == []
        assert hook_sess.session_id == "sess-dismiss"
        assert db.get_claude_session("sess-dismiss") is None
    finally:
        db.close()


def test_claude_hook_script_syntax_and_end_to_end_delivery(tmp_path: Path) -> None:
    syntax = subprocess.run(["bash", "-n", str(HOOK_SCRIPT)], capture_output=True, text=True, check=False)
    assert syntax.returncode == 0
    assert syntax.stderr == ""

    if Path("/bin/bash").exists():
        sys_syntax = subprocess.run(
            ["/bin/bash", "-n", str(HOOK_SCRIPT)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert sys_syntax.returncode == 0
        assert sys_syntax.stderr == ""

    received: list[tuple[str, dict]] = []
    event = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            received.append((self.path, json.loads(raw.decode("utf-8"))))
            self.send_response(200)
            self.end_headers()
            event.set()

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        # Case A: FOCUS_COCKPIT_URL explicitly set
        env_a = dict(os.environ)
        env_a["FOCUS_COCKPIT_URL"] = f"http://127.0.0.1:{port}"
        env_a["TMUX_PANE"] = "%42"
        payload_a = {
            "session_id": "hook-sess-a",
            "cwd": str(tmp_path),
            "hook_event_name": "UserPromptSubmit",
            "prompt": "Fix webhook syntax error",
            "transcript_path": str(tmp_path / "t.jsonl"),
        }
        proc_a = subprocess.run(
            [str(HOOK_SCRIPT)],
            input=json.dumps(payload_a),
            text=True,
            capture_output=True,
            env=env_a,
            timeout=5,
            check=False,
        )
        assert proc_a.returncode == 0
        assert proc_a.stderr == ""
        assert event.wait(timeout=3), "Expected hook POST for Case A"
        path_a, body_a = received.pop(0)
        assert path_a == "/api/ingest/claude"
        assert body_a["session_id"] == "hook-sess-a"
        assert body_a["cwd"] == str(tmp_path)
        assert body_a["event"] == "UserPromptSubmit"
        assert body_a["message_tail"] == "Fix webhook syntax error"
        assert body_a["terminal_target"] == "%42"
        assert body_a["transcript_path"] == str(tmp_path / "t.jsonl")

        # Case B: FOCUS_COCKPIT_URL unset, port read from FOCUS_COCKPIT_PROFILE
        event.clear()
        profile_path = tmp_path / "profile.yaml"
        profile_path.write_text(
            f'server:\n  host: "127.0.0.1"\n  port: {port}\n',
            encoding="utf-8",
        )
        env_b = dict(os.environ)
        env_b.pop("FOCUS_COCKPIT_URL", None)
        env_b["FOCUS_COCKPIT_PROFILE"] = str(profile_path)
        payload_b = {
            "session_id": "hook-sess-b",
            "cwd": str(tmp_path),
            "hook_event_name": "Notification",
            "message": "Need approval to proceed",
        }
        proc_b = subprocess.run(
            [str(HOOK_SCRIPT)],
            input=json.dumps(payload_b),
            text=True,
            capture_output=True,
            env=env_b,
            timeout=5,
            check=False,
        )
        assert proc_b.returncode == 0
        assert proc_b.stderr == ""
        assert event.wait(timeout=3), "Expected hook POST for Case B"
        path_b, body_b = received.pop(0)
        assert path_b == "/api/ingest/claude"
        assert body_b["session_id"] == "hook-sess-b"
        assert body_b["event"] == "Notification"
        assert body_b["message_tail"] == "Need approval to proceed"

        # Case C: malformed JSON and empty stdin always exit 0 cleanly
        for bad_input in ("not-json", ""):
            proc_c = subprocess.run(
                [str(HOOK_SCRIPT)],
                input=bad_input,
                text=True,
                capture_output=True,
                env=env_a,
                timeout=5,
                check=False,
            )
            assert proc_c.returncode == 0
            assert proc_c.stderr == ""
    finally:
        server.shutdown()
        server.server_close()
