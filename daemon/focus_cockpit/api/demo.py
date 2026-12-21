"""Idempotent realistic demo dataset for a senior Java backend engineer."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

from focus_cockpit.config import ProfileConfig
from focus_cockpit.db import Database
from focus_cockpit.models import (
    ClaudeSessionState,
    EffortBucket,
    EventSource,
    ItemCategory,
    ItemStatus,
    OperatingMode,
)
from focus_cockpit.ranker import rank_all


def _iso_ago(*, minutes: int = 0, hours: int = 0) -> str:
    dt = datetime.now(UTC) - timedelta(hours=hours, minutes=minutes)
    return dt.isoformat().replace("+00:00", "Z")


def _hash_payload(tag: str) -> str:
    return hashlib.sha256(f"focus-cockpit-demo:{tag}".encode("utf-8")).hexdigest()


def seed_demo_data(
    db: Database,
    profile: ProfileConfig | None = None,
    *,
    clear: bool = False,
) -> dict[str, int]:
    """Idempotently seed realistic senior Java developer demo data and rank it."""
    _ = profile  # Reserved for future handle personalization.

    if clear:
        db.clear_all_data()

    # 1. Workstreams (3)
    ws_pay_id = "ws:jira:PAY-412"
    ws_settle_id = "ws:jira:SETTLE-89"
    ws_ref_id = "ws:jira:REF-204"

    db.upsert_workstream(
        workstream_id=ws_pay_id,
        title="Kafka Retry Policy & WireMock Fix",
        jira_key="PAY-412",
        repo_path="/Users/dev/repos/payment-gateway",
        git_branch="feature/PAY-412-kafka-retry",
        pr_url="https://github.com/acme/payment-gateway/pull/318",
        pr_status="CHANGES_REQUESTED",
        breadcrumb="fixing WireMock retry test for DLQ backoff",
        is_pinned_focus=True,
        updated_at=_iso_ago(minutes=15),
    )

    db.upsert_workstream(
        workstream_id=ws_settle_id,
        title="Legacy Settlement Batch Reconciliation",
        jira_key="SETTLE-89",
        repo_path="/Users/dev/repos/settlement-worker",
        git_branch="fix/SETTLE-89-rounding",
        pr_url="https://github.com/acme/settlement-worker/pull/104",
        pr_status="PENDING",
        breadcrumb="awaiting finance rounding edge-case confirmation",
        is_pinned_focus=False,
        uncommitted_diff_stat="3 files changed, 84 insertions(+), 19 deletions(-)",
        updated_at=_iso_ago(hours=5),
    )

    db.upsert_workstream(
        workstream_id=ws_ref_id,
        title="Refund Idempotency Guard",
        jira_key="REF-204",
        repo_path="/Users/dev/repos/refund-service",
        git_branch="feat/REF-204-idempotency",
        pr_url="https://github.com/acme/refund-service/pull/77",
        pr_status="CI_FAILING",
        breadcrumb="investigating Testcontainers Postgres deadlock",
        is_pinned_focus=False,
        updated_at=_iso_ago(minutes=40),
    )

    # 2. Claude Sessions (3)
    db.upsert_claude_session(
        session_id="sess-pay-412",
        workstream_id=ws_pay_id,
        cwd="/Users/dev/repos/payment-gateway",
        git_branch="feature/PAY-412-kafka-retry",
        state=ClaudeSessionState.WAITING_APPROVAL,
        last_summary=(
            "Ready to run ./gradlew test --tests KafkaRetryPolicyTest "
            "after updating RetryTemplate backoff."
        ),
        diff_stat="+42/-11",
        terminal_target="iterm2",
        updated_at=_iso_ago(minutes=3),
    )

    db.upsert_claude_session(
        session_id="sess-ref-204",
        workstream_id=ws_ref_id,
        cwd="/Users/dev/repos/refund-service",
        git_branch="feat/REF-204-idempotency",
        state=ClaudeSessionState.RUNNING,
        last_summary=(
            "Profiling Postgres deadlock in RefundRepositoryIT via Testcontainers logs..."
        ),
        diff_stat="+19/-4",
        terminal_target="iterm2",
        updated_at=_iso_ago(minutes=1),
    )

    db.upsert_claude_session(
        session_id="sess-settle-89",
        workstream_id=ws_settle_id,
        cwd="/Users/dev/repos/settlement-worker",
        git_branch="fix/SETTLE-89-rounding",
        state=ClaudeSessionState.IDLE,
        last_summary="Added BigDecimal HALF_EVEN test cases; uncommitted changes waiting.",
        diff_stat="+84/-19",
        terminal_target="vscode",
        updated_at=_iso_ago(hours=4, minutes=30),
    )

    # 3. Raw Events + Attention Items (covering every category & status)
    def _seed_item(
        *,
        slug: str,
        source: EventSource,
        external_ref: str,
        deep_link: str | None,
        payload: dict,
        workstream_id: str | None,
        status: ItemStatus,
        category: ItemCategory,
        effort_bucket: EffortBucket,
        urgency: int,
        imperative_summary: str,
        llm_reason: str | None,
        sender: str | None,
        channel_or_context: str | None,
        is_priority_person: bool = False,
        created_at: str,
    ) -> str:
        raw, _ = db.upsert_raw_event(
            event_id=f"raw:demo:{slug}",
            source=source,
            external_ref=external_ref,
            deep_link=deep_link,
            payload=payload,
            content_hash=_hash_payload(slug),
            ingested_at=created_at,
        )
        item_id = f"item:demo:{slug}"
        db.upsert_attention_item(
            item_id=item_id,
            raw_event_id=raw.id,
            workstream_id=workstream_id,
            status=status,
            category=category,
            effort_bucket=effort_bucket,
            urgency=urgency,
            imperative_summary=imperative_summary,
            llm_reason=llm_reason,
            sender=sender,
            channel_or_context=channel_or_context,
            is_priority_person=is_priority_person,
            created_at=created_at,
        )
        return item_id

    # Active: AGENT_BLOCKED (linked to sess-pay-412:waiting for Stop resolution)
    _seed_item(
        slug="claude-pay-412",
        source=EventSource.claude,
        external_ref="sess-pay-412:waiting",
        deep_link=None,
        payload={
            "session_id": "sess-pay-412",
            "cwd": "/Users/dev/repos/payment-gateway",
            "git_branch": "feature/PAY-412-kafka-retry",
            "state": "WAITING_APPROVAL",
            "tool_name": "Bash",
            "message_tail": (
                "Approve ./gradlew test --tests KafkaRetryPolicyTest after updating RetryTemplate backoff."
            ),
        },
        workstream_id=ws_pay_id,
        status=ItemStatus.active,
        category=ItemCategory.AGENT_BLOCKED,
        effort_bucket=EffortBucket.MICRO_2M,
        urgency=2,
        imperative_summary="Approve Gradle retry test run in payment-gateway",
        llm_reason="Claude Code session sess-pay-412 is blocked waiting for tool approval.",
        sender="Claude Code",
        channel_or_context="payment-gateway",
        created_at=_iso_ago(minutes=3),
    )

    # Active: PROD_INCIDENT (Sentry spike)
    _seed_item(
        slug="sentry-refund-deadlock",
        source=EventSource.sentry,
        external_ref="SENTRY-REF-901",
        deep_link="https://sentry.io/organizations/acme/issues/901/",
        payload={
            "service": "refund-service",
            "title": "PSQLException: deadlock detected in RefundRepository.lockPending",
            "spike_delta": 148,
            "level": "error",
            "text": "+148 events in 10m on refund-service",
        },
        workstream_id=ws_ref_id,
        status=ItemStatus.active,
        category=ItemCategory.PROD_INCIDENT,
        effort_bucket=EffortBucket.SHORT_15M,
        urgency=3,
        imperative_summary="Triage Sentry spike: refund-service (+148 events in 10m)",
        llm_reason="Production error spike on owned service refund-service.",
        sender="Sentry",
        channel_or_context="refund-service",
        created_at=_iso_ago(minutes=10),
    )

    # Active: PR_ACTION (own failing PR REF-204 #77)
    _seed_item(
        slug="gh-pr-77",
        source=EventSource.github,
        external_ref="acme/refund-service#77",
        deep_link="https://github.com/acme/refund-service/pull/77",
        payload={
            "repo": "acme/refund-service",
            "title": "REF-204: Add idempotency key guard to RefundService",
            "is_author": True,
            "ci_status": "failure",
            "review_decision": "changes_requested",
            "text": "CI failing on RefundRepositoryIT + 1 unresolved review thread",
        },
        workstream_id=ws_ref_id,
        status=ItemStatus.active,
        category=ItemCategory.PR_ACTION,
        effort_bucket=EffortBucket.SHORT_15M,
        urgency=1,
        imperative_summary="Fix failing CI & review thread on REF-204 PR #77",
        llm_reason="Authored PR has failing CI check and unresolved review comment.",
        sender="GitHub Actions",
        channel_or_context="acme/refund-service#77",
        created_at=_iso_ago(minutes=35),
    )

    # Active in FOCUS: DIRECT_ASK linked to pinned workstream PAY-412
    _seed_item(
        slug="slack-olga-kafka-ttl",
        source=EventSource.slack,
        external_ref="C_PAYMENTS:1734641000.000100",
        deep_link="https://acme.slack.com/archives/C_PAYMENTS/p1734641000000100",
        payload={
            "sender": "@Olga",
            "channel": "#payments-dev",
            "is_direct_mention": True,
            "text": "Hey, can you confirm the Kafka prod TTL for the payment retry DLQ topic?",
        },
        workstream_id=ws_pay_id,
        status=ItemStatus.active,
        category=ItemCategory.DIRECT_ASK,
        effort_bucket=EffortBucket.MICRO_2M,
        urgency=1,
        imperative_summary="Confirm Kafka prod TTL for @Olga",
        llm_reason="Direct ask matched to pinned focus workstream PAY-412.",
        sender="@Olga",
        channel_or_context="#payments-dev",
        created_at=_iso_ago(minutes=18),
    )

    # Held in FOCUS / rises in TRIAGE: DIRECT_ASK from priority person (@Marcus)
    _seed_item(
        slug="slack-marcus-rollback",
        source=EventSource.slack,
        external_ref="C_ARCH:1734640500.000200",
        deep_link="https://acme.slack.com/archives/C_ARCH/p1734640500000200",
        payload={
            "sender": "@Marcus",
            "channel": "#architecture",
            "is_direct_mention": True,
            "text": "Before tomorrow's release, can you verify the settlement rollback window?",
        },
        workstream_id=None,
        status=ItemStatus.active,
        category=ItemCategory.DIRECT_ASK,
        effort_bucket=EffortBucket.SHORT_15M,
        urgency=1,
        imperative_summary="Verify settlement rollback window before release",
        llm_reason="Priority person ask (@Marcus, Tech Lead) held while focused on PAY-412.",
        sender="@Marcus",
        channel_or_context="#architecture",
        is_priority_person=True,
        created_at=_iso_ago(minutes=28),
    )

    # Held in FOCUS: TEAM_ASK_UNCLAIMED
    _seed_item(
        slug="slack-hikaricp-pool",
        source=EventSource.slack,
        external_ref="C_PLATFORM:1734639800.000300",
        deep_link="https://acme.slack.com/archives/C_PLATFORM/p1734639800000300",
        payload={
            "sender": "@Elena",
            "channel": "#platform-support",
            "text": "@java-backend can someone confirm HikariCP pool size in staging?",
        },
        workstream_id=None,
        status=ItemStatus.active,
        category=ItemCategory.TEAM_ASK_UNCLAIMED,
        effort_bucket=EffortBucket.MICRO_2M,
        urgency=0,
        imperative_summary="Confirm HikariCP pool size in staging",
        llm_reason="Unclaimed @java-backend ask with no teammate reply yet.",
        sender="@Elena",
        channel_or_context="#platform-support",
        created_at=_iso_ago(minutes=45),
    )

    # Held in FOCUS: PR_REVIEW_REQUEST
    _seed_item(
        slug="gh-review-412",
        source=EventSource.github,
        external_ref="acme/ledger-api#412",
        deep_link="https://github.com/acme/ledger-api/pull/412",
        payload={
            "repo": "acme/ledger-api",
            "title": "Guard duplicate webhook delivery with unique index",
            "is_review_request": True,
            "additions": 38,
            "deletions": 12,
        },
        workstream_id=None,
        status=ItemStatus.active,
        category=ItemCategory.PR_REVIEW_REQUEST,
        effort_bucket=EffortBucket.MICRO_2M,
        urgency=0,
        imperative_summary="Review PR #412 (+38/-12): guard duplicate webhook delivery",
        llm_reason="Small review request (+38/-12); held outside active focus.",
        sender="@Viktor",
        channel_or_context="acme/ledger-api#412",
        created_at=_iso_ago(minutes=52),
    )

    # Active: PLANNED_TICKET (Jira PAY-412 subtask)
    _seed_item(
        slug="jira-pay-412-subtask",
        source=EventSource.jira,
        external_ref="PAY-412-subtask-backoff",
        deep_link="https://acme.atlassian.net/browse/PAY-412",
        payload={
            "jira_key": "PAY-412",
            "title": "Add jitter backoff and WireMock DLQ retry integration tests",
            "priority": "High",
            "text": "PAY-412 subtask: add jitter backoff and WireMock DLQ retry tests",
        },
        workstream_id=ws_pay_id,
        status=ItemStatus.active,
        category=ItemCategory.PLANNED_TICKET,
        effort_bucket=EffortBucket.DEEP_30M_PLUS,
        urgency=1,
        imperative_summary="Finish PAY-412 DLQ jitter backoff & WireMock tests",
        llm_reason="Assigned Jira subtask linked to active focus workstream PAY-412.",
        sender="Jira",
        channel_or_context="PAY-412",
        created_at=_iso_ago(hours=2),
    )

    # Muted Noise #1: claimed by teammate
    _seed_item(
        slug="slack-muted-dmitry",
        source=EventSource.slack,
        external_ref="C_JAVA:1734638000.000400",
        deep_link="https://acme.slack.com/archives/C_JAVA/p1734638000000400",
        payload={
            "sender": "@Anna",
            "channel": "#java-backend",
            "text": "@java-backend who can check Spring Boot 3.4 actuator health probe timeout?",
            "replies": [{"user": "@Dmitry", "text": "taking it"}],
        },
        workstream_id=None,
        status=ItemStatus.muted,
        category=ItemCategory.FYI_MUTED,
        effort_bucket=EffortBucket.MICRO_2M,
        urgency=0,
        imperative_summary="Check actuator health probe timeout",
        llm_reason="Muted: @java-backend — @Dmitry replied 'taking it'",
        sender="@Anna",
        channel_or_context="#java-backend",
        created_at=_iso_ago(hours=1, minutes=20),
    )

    # Muted Noise #2: automated deploy digest email
    _seed_item(
        slug="gmail-deploy-digest",
        source=EventSource.gmail,
        external_ref="msg-demo-digest-01",
        deep_link="https://mail.google.com/mail/u/0/#inbox/msg-demo-digest-01",
        payload={
            "sender": "deploys@noreply.acme.io",
            "subject": "Weekly Deploy Digest & Release Newsletter",
            "is_bulk": True,
            "body": "Automated weekly summary of staging and production deployments. Unsubscribe.",
        },
        workstream_id=None,
        status=ItemStatus.muted,
        category=ItemCategory.FYI_MUTED,
        effort_bucket=EffortBucket.MICRO_2M,
        urgency=0,
        imperative_summary="Weekly Deploy Digest & Release Newsletter",
        llm_reason="Muted: automated newsletter / deploy digest email.",
        sender="deploys@noreply.acme.io",
        channel_or_context="Inbox",
        created_at=_iso_ago(hours=3, minutes=10),
    )

    # Waiting Reply (1)
    _seed_item(
        slug="slack-waiting-finance",
        source=EventSource.slack,
        external_ref="C_SETTLE:1734625000.000500",
        deep_link="https://acme.slack.com/archives/C_SETTLE/p1734625000000500",
        payload={
            "sender": "@Finance",
            "channel": "#settlement-ops",
            "text": "Confirm whether BigDecimal HALF_EVEN applies to cross-currency FX fees.",
        },
        workstream_id=ws_settle_id,
        status=ItemStatus.waiting_reply,
        category=ItemCategory.DIRECT_ASK,
        effort_bucket=EffortBucket.MICRO_2M,
        urgency=1,
        imperative_summary="Await Finance rounding confirmation for SETTLE-89",
        llm_reason="Parked in Waiting Reply until Finance responds on HALF_EVEN edge case.",
        sender="@Finance",
        channel_or_context="#settlement-ops",
        created_at=_iso_ago(hours=4, minutes=45),
    )

    # 4. Shadow Ledger completed entries (3) — idempotent check on summary+source
    existing_ledger = {(entry.source, entry.summary) for entry in db.list_shadow_ledger(limit=200)}
    demo_ledger = [
        (
            EventSource.slack,
            ItemCategory.DIRECT_ASK,
            "Verified Kafka consumer lag offset policy for @Sergey in #payments-dev",
            "https://acme.slack.com/archives/C_PAYMENTS/p1734630000000111",
            _iso_ago(hours=1, minutes=40),
        ),
        (
            EventSource.github,
            ItemCategory.PR_REVIEW_REQUEST,
            "Reviewed PR #309 (+54/-18): retry backoff jitter in webhook-dispatcher",
            "https://github.com/acme/webhook-dispatcher/pull/309",
            _iso_ago(hours=2, minutes=15),
        ),
        (
            EventSource.sentry,
            ItemCategory.PROD_INCIDENT,
            "Checked transient Redis timeout spike on payment-gateway (self-recovered)",
            "https://sentry.io/organizations/acme/issues/884/",
            _iso_ago(hours=3, minutes=5),
        ),
    ]
    for source, category, summary, deep_link, completed_at in demo_ledger:
        if (source, summary) not in existing_ledger:
            db.add_shadow_ledger_entry(
                source=source,
                category=category,
                summary=summary,
                deep_link=deep_link,
                completed_at=completed_at,
            )

    # 5. Default app state
    if clear or not db.get_app_state("operating_mode"):
        db.set_app_state("operating_mode", OperatingMode.FOCUS.value)
    if clear or not db.get_app_state("focus_started_at"):
        db.set_app_state("focus_started_at", _iso_ago(minutes=22))

    # 6. Rank everything so priority scores and FOCUS holds are accurate
    rank_all(db)

    return {
        "workstreams": len(db.list_workstreams()),
        "sessions": len(db.list_claude_sessions()),
        "items": len(db.list_attention_items()),
        "ledger": len(db.list_shadow_ledger(limit=200)),
    }
