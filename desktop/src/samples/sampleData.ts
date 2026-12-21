import type { CockpitStateSnapshot } from "../types/cockpit";

function isoAgo(minutes: number, hours = 0): string {
  return new Date(Date.now() - (hours * 60 + minutes) * 60_000).toISOString();
}

export function jiraUrl(key: string): string {
  return `https://acme.atlassian.net/browse/${encodeURIComponent(key)}`;
}

export function prLabelFromUrl(url: string): string {
  const match = /\/pull\/(\d+)/i.exec(url);
  if (match) return `PR #${match[1]}`;
  return "Pull request";
}

export function createSampleSnapshot(): CockpitStateSnapshot {
  const wsPayId = "ws:jira:PAY-412";
  const wsSettleId = "ws:jira:SETTLE-89";
  const wsRefId = "ws:jira:REF-204";

  const sessPay = {
    session_id: "sess-pay-412",
    workstream_id: wsPayId,
    cwd: "/Users/dev/repos/payment-gateway",
    repo_name: "payment-gateway",
    git_branch: "feature/PAY-412-kafka-retry",
    state: "WAITING_APPROVAL" as const,
    last_summary:
      "Ready to run ./gradlew test --tests KafkaRetryPolicyTest after updating RetryTemplate backoff.",
    diff_stat: "+42/-11",
    terminal_target: "iterm2",
    updated_at: isoAgo(3),
  };

  const sessRef = {
    session_id: "sess-ref-204",
    workstream_id: wsRefId,
    cwd: "/Users/dev/repos/refund-service",
    repo_name: "refund-service",
    git_branch: "feat/REF-204-idempotency",
    state: "RUNNING" as const,
    last_summary:
      "Profiling Postgres deadlock in RefundRepositoryIT via Testcontainers logs...",
    diff_stat: "+19/-4",
    terminal_target: "iterm2",
    updated_at: isoAgo(1),
  };

  const sessSettle = {
    session_id: "sess-settle-89",
    workstream_id: wsSettleId,
    cwd: "/Users/dev/repos/settlement-worker",
    repo_name: "settlement-worker",
    git_branch: "fix/SETTLE-89-rounding",
    state: "IDLE" as const,
    last_summary:
      "Added BigDecimal HALF_EVEN test cases; uncommitted changes waiting.",
    diff_stat: "+84/-19",
    terminal_target: "vscode",
    updated_at: isoAgo(30, 4),
  };

  const itemClaudePay = {
    id: "item:demo:claude-pay-412",
    raw_event_id: "raw:demo:claude-pay-412",
    source: "claude" as const,
    deep_link: null,
    workstream_id: wsPayId,
    workstream_title: "Kafka Retry Policy & WireMock Fix",
    status: "active" as const,
    category: "AGENT_BLOCKED" as const,
    effort_bucket: "MICRO_2M" as const,
    urgency: 2,
    imperative_summary: "Approve Gradle retry test run in payment-gateway",
    llm_reason:
      "Claude Code session sess-pay-412 is blocked waiting for tool approval.",
    sender: "Claude Code",
    channel_or_context: "payment-gateway",
    is_priority_person: false,
    priority_score: 96,
    score_breakdown: {
      base: 70,
      urgency: 14,
      aging: 2,
      affinity: 10,
      mode: 0,
      total: 96,
    },
    created_at: isoAgo(3),
  };

  const itemSentryRefund = {
    id: "item:demo:sentry-refund-deadlock",
    raw_event_id: "raw:demo:sentry-refund-deadlock",
    source: "sentry" as const,
    deep_link: "https://sentry.io/organizations/acme/issues/901/",
    workstream_id: wsRefId,
    workstream_title: "Refund Idempotency Guard",
    status: "active" as const,
    category: "PROD_INCIDENT" as const,
    effort_bucket: "SHORT_15M" as const,
    urgency: 3,
    imperative_summary:
      "Triage Sentry spike: refund-service (+148 events in 10m)",
    llm_reason: "Production error spike on owned service refund-service.",
    sender: "Sentry",
    channel_or_context: "refund-service",
    is_priority_person: false,
    priority_score: 92,
    score_breakdown: {
      base: 68,
      urgency: 20,
      aging: 4,
      affinity: 0,
      mode: 0,
      total: 92,
    },
    created_at: isoAgo(10),
  };

  const itemGhPr77 = {
    id: "item:demo:gh-pr-77",
    raw_event_id: "raw:demo:gh-pr-77",
    source: "github" as const,
    deep_link: "https://github.com/acme/refund-service/pull/77",
    workstream_id: wsRefId,
    workstream_title: "Refund Idempotency Guard",
    status: "active" as const,
    category: "PR_ACTION" as const,
    effort_bucket: "SHORT_15M" as const,
    urgency: 1,
    imperative_summary: "Fix failing CI and review thread on REF-204 PR #77",
    llm_reason:
      "Authored PR has failing CI check and unresolved review comment.",
    sender: "GitHub Actions",
    channel_or_context: "acme/refund-service#77",
    is_priority_person: false,
    priority_score: 79,
    score_breakdown: {
      base: 58,
      urgency: 12,
      aging: 9,
      affinity: 0,
      mode: 0,
      total: 79,
    },
    created_at: isoAgo(35),
  };

  const itemSlackOlga = {
    id: "item:demo:slack-olga-kafka-ttl",
    raw_event_id: "raw:demo:slack-olga-kafka-ttl",
    source: "slack" as const,
    deep_link: "https://acme.slack.com/archives/C_PAYMENTS/p1734641000000100",
    workstream_id: wsPayId,
    workstream_title: "Kafka Retry Policy & WireMock Fix",
    status: "active" as const,
    category: "DIRECT_ASK" as const,
    effort_bucket: "MICRO_2M" as const,
    urgency: 1,
    imperative_summary: "Confirm Kafka prod TTL for @Olga",
    llm_reason: "Direct ask matched to pinned focus workstream PAY-412.",
    sender: "@Olga",
    channel_or_context: "#payments-dev",
    is_priority_person: false,
    priority_score: 76,
    score_breakdown: {
      base: 52,
      urgency: 8,
      aging: 6,
      affinity: 10,
      mode: 0,
      total: 76,
    },
    created_at: isoAgo(18),
    precheck: {
      id: "precheck:demo:olga",
      item_id: "item:demo:slack-olga-kafka-ttl",
      status: "completed" as const,
      repo_path: "/Users/dev/repos/payment-gateway",
      draft_answer:
        "Production retry DLQ topic `payments.retry.dlq` keeps messages for 7 days (`retention.ms=604800000`). The short-interval retry topic uses a 24-hour TTL (`retention.ms=86400000`) with exponential jitter backoff capped at 15 minutes.",
      references: [
        {
          file: "src/main/java/com/acme/payments/KafkaRetryConfig.java",
          line: 84,
          note: "RetryTemplate backoff & max interval configuration",
        },
        {
          file: "src/main/resources/application-prod.yml",
          line: 41,
          note: "Topic retention.ms overrides for production cluster",
        },
      ],
      error: null,
      created_at: isoAgo(14),
      completed_at: isoAgo(13),
    },
  };

  const itemJiraPaySubtask = {
    id: "item:demo:jira-pay-412-subtask",
    raw_event_id: "raw:demo:jira-pay-412-subtask",
    source: "jira" as const,
    deep_link: "https://acme.atlassian.net/browse/PAY-412",
    workstream_id: wsPayId,
    workstream_title: "Kafka Retry Policy & WireMock Fix",
    status: "active" as const,
    category: "PLANNED_TICKET" as const,
    effort_bucket: "DEEP_30M_PLUS" as const,
    urgency: 1,
    imperative_summary: "Finish PAY-412 DLQ jitter backoff & WireMock tests",
    llm_reason: "Assigned Jira subtask linked to active focus workstream PAY-412.",
    sender: "Jira",
    channel_or_context: "PAY-412",
    is_priority_person: false,
    priority_score: 71,
    score_breakdown: {
      base: 46,
      urgency: 8,
      aging: 7,
      affinity: 10,
      mode: 0,
      total: 71,
    },
    created_at: isoAgo(0, 2),
  };

  const itemSlackMarcus = {
    id: "item:demo:slack-marcus-rollback",
    raw_event_id: "raw:demo:slack-marcus-rollback",
    source: "slack" as const,
    deep_link: "https://acme.slack.com/archives/C_ARCH/p1734640500000200",
    workstream_id: null,
    workstream_title: null,
    status: "held" as const,
    category: "DIRECT_ASK" as const,
    effort_bucket: "SHORT_15M" as const,
    urgency: 1,
    imperative_summary: "Verify settlement rollback window before release",
    llm_reason:
      "Priority person ask (@Marcus, Tech Lead) held while focused on PAY-412.",
    sender: "@Marcus",
    channel_or_context: "#architecture",
    is_priority_person: true,
    priority_score: 68,
    created_at: isoAgo(28),
  };

  const itemSlackElena = {
    id: "item:demo:slack-hikaricp-pool",
    raw_event_id: "raw:demo:slack-hikaricp-pool",
    source: "slack" as const,
    deep_link: "https://acme.slack.com/archives/C_PLATFORM/p1734639800000300",
    workstream_id: null,
    workstream_title: null,
    status: "held" as const,
    category: "TEAM_ASK_UNCLAIMED" as const,
    effort_bucket: "MICRO_2M" as const,
    urgency: 0,
    imperative_summary: "Confirm HikariCP pool size in staging",
    llm_reason: "Unclaimed @java-backend ask with no teammate reply yet.",
    sender: "@Elena",
    channel_or_context: "#platform-support",
    is_priority_person: false,
    priority_score: 52,
    created_at: isoAgo(45),
  };

  const itemGhReview412 = {
    id: "item:demo:gh-review-412",
    raw_event_id: "raw:demo:gh-review-412",
    source: "github" as const,
    deep_link: "https://github.com/acme/ledger-api/pull/412",
    workstream_id: null,
    workstream_title: null,
    status: "held" as const,
    category: "PR_REVIEW_REQUEST" as const,
    effort_bucket: "MICRO_2M" as const,
    urgency: 0,
    imperative_summary:
      "Review PR #412 (+38/-12): guard duplicate webhook delivery",
    llm_reason: "Small review request (+38/-12); held outside active focus.",
    sender: "@Viktor",
    channel_or_context: "acme/ledger-api#412",
    is_priority_person: false,
    priority_score: 48,
    created_at: isoAgo(52),
  };

  const itemWaitingFinance = {
    id: "item:demo:slack-waiting-finance",
    raw_event_id: "raw:demo:slack-waiting-finance",
    source: "slack" as const,
    deep_link: "https://acme.slack.com/archives/C_SETTLE/p1734625000000500",
    workstream_id: wsSettleId,
    workstream_title: "Legacy Settlement Batch Reconciliation",
    status: "waiting_reply" as const,
    category: "DIRECT_ASK" as const,
    effort_bucket: "MICRO_2M" as const,
    urgency: 1,
    imperative_summary: "Await Finance rounding confirmation for SETTLE-89",
    llm_reason:
      "Parked in Waiting Reply until Finance responds on HALF_EVEN edge case.",
    sender: "@Finance",
    channel_or_context: "#settlement-ops",
    is_priority_person: false,
    priority_score: 44,
    created_at: isoAgo(45, 4),
  };

  const itemMutedDmitry = {
    id: "item:demo:slack-muted-dmitry",
    raw_event_id: "raw:demo:slack-muted-dmitry",
    source: "slack" as const,
    deep_link: "https://acme.slack.com/archives/C_JAVA/p1734638000000400",
    workstream_id: null,
    workstream_title: null,
    status: "muted" as const,
    category: "FYI_MUTED" as const,
    effort_bucket: "MICRO_2M" as const,
    urgency: 0,
    imperative_summary: "Check Spring Boot actuator health probe timeout",
    llm_reason: "Claimed in thread: @Dmitry replied 'taking it'.",
    sender: "@Anna",
    channel_or_context: "#java-backend",
    is_priority_person: false,
    priority_score: 12,
    created_at: isoAgo(20, 1),
  };

  const itemMutedDigest = {
    id: "item:demo:gmail-deploy-digest",
    raw_event_id: "raw:demo:gmail-deploy-digest",
    source: "gmail" as const,
    deep_link: "https://mail.google.com/mail/u/0/#inbox/msg-demo-digest-01",
    workstream_id: null,
    workstream_title: null,
    status: "muted" as const,
    category: "FYI_MUTED" as const,
    effort_bucket: "MICRO_2M" as const,
    urgency: 0,
    imperative_summary: "Weekly Deploy Digest & Release Newsletter",
    llm_reason: "Automated newsletter / bulk deploy digest email.",
    sender: "deploys@noreply.acme.io",
    channel_or_context: "Inbox",
    is_priority_person: false,
    priority_score: 6,
    created_at: isoAgo(10, 3),
  };

  const wsPay = {
    id: wsPayId,
    title: "Kafka Retry Policy & WireMock Fix",
    jira_key: "PAY-412",
    repo_path: "/Users/dev/repos/payment-gateway",
    git_branch: "feature/PAY-412-kafka-retry",
    pr_url: "https://github.com/acme/payment-gateway/pull/318",
    pr_status: "Changes requested",
    breadcrumb: "Fixing WireMock retry test for DLQ backoff",
    is_pinned_focus: true,
    is_stale: false,
    uncommitted_diff_stat: "+42/-11",
    updated_at: isoAgo(15),
    active_item_count: 3,
    sessions: [sessPay],
    items: [itemClaudePay, itemSlackOlga, itemJiraPaySubtask],
  };

  const wsSettle = {
    id: wsSettleId,
    title: "Legacy Settlement Batch Reconciliation",
    jira_key: "SETTLE-89",
    repo_path: "/Users/dev/repos/settlement-worker",
    git_branch: "fix/SETTLE-89-rounding",
    pr_url: "https://github.com/acme/settlement-worker/pull/104",
    pr_status: "Pending",
    breadcrumb: "Awaiting finance rounding edge-case confirmation",
    is_pinned_focus: false,
    is_stale: true,
    uncommitted_diff_stat: "3 files (+84/-19)",
    updated_at: isoAgo(0, 5),
    active_item_count: 1,
    sessions: [sessSettle],
    items: [itemWaitingFinance],
  };

  const wsRef = {
    id: wsRefId,
    title: "Refund Idempotency Guard",
    jira_key: "REF-204",
    repo_path: "/Users/dev/repos/refund-service",
    git_branch: "feat/REF-204-idempotency",
    pr_url: "https://github.com/acme/refund-service/pull/77",
    pr_status: "CI failing",
    breadcrumb: "Investigating Testcontainers Postgres deadlock",
    is_pinned_focus: false,
    is_stale: false,
    uncommitted_diff_stat: "+19/-4",
    updated_at: isoAgo(40),
    active_item_count: 2,
    sessions: [sessRef],
    items: [itemSentryRefund, itemGhPr77],
  };

  const upNext = [
    itemClaudePay,
    itemSentryRefund,
    itemGhPr77,
    itemSlackOlga,
    itemJiraPaySubtask,
  ];
  const heldItems = [itemSlackMarcus, itemSlackElena, itemGhReview412];
  const mutedItems = [itemMutedDmitry, itemMutedDigest];

  return {
    operating_mode: "FOCUS",
    focus_started_at: isoAgo(22),
    active_focus: wsPay,
    claude_sessions: [sessPay, sessRef, sessSettle],
    up_next: upNext,
    held_items: heldItems,
    snoozed_items: [],
    waiting_reply_items: [itemWaitingFinance],
    muted_items: mutedItems,
    workstreams: [wsPay, wsRef, wsSettle],
    shadow_ledger: [
      {
        id: 1,
        item_id: "item:demo:done-1",
        source: "slack",
        category: "DIRECT_ASK",
        summary:
          "Verified Kafka consumer lag offset policy for @Sergey in #payments-dev",
        deep_link: "https://acme.slack.com/archives/C_PAYMENTS/p1734630000000111",
        completed_at: isoAgo(40, 1),
      },
      {
        id: 2,
        item_id: "item:demo:done-2",
        source: "github",
        category: "PR_REVIEW_REQUEST",
        summary:
          "Reviewed PR #309 (+54/-18): retry backoff jitter in webhook-dispatcher",
        deep_link: "https://github.com/acme/webhook-dispatcher/pull/309",
        completed_at: isoAgo(15, 2),
      },
      {
        id: 3,
        item_id: "item:demo:done-3",
        source: "sentry",
        category: "PROD_INCIDENT",
        summary:
          "Checked transient Redis timeout spike on payment-gateway (self-recovered)",
        deep_link: "https://sentry.io/organizations/acme/issues/884/",
        completed_at: isoAgo(5, 3),
      },
    ],
    feedback_rules: [
      {
        id: "rule:demo:1",
        item_id: "item:demo:slack-muted-dmitry",
        source: "slack",
        pattern_summary: "Messages tagged @payments-oncall in #payments-ops",
        original_category: "FYI_MUTED",
        corrected_category: "DIRECT_ASK",
        note: "Always surface on-call escalations even during Focus mode",
        created_at: isoAgo(0, 6),
      },
    ],
    counts: {
      active: upNext.length,
      held: heldItems.length,
      muted: mutedItems.length,
      snoozed: 0,
      waiting_reply: 1,
      blocked_agents: 1,
      urgent_alerts: 1,
    },
    source_health: [
      {
        name: "claude",
        status: "ok",
        detail: "3 active hooks connected",
        last_sync_at: isoAgo(1),
      },
      {
        name: "slack",
        status: "ok",
        detail: "Streaming 4 watched channels",
        last_sync_at: isoAgo(2),
      },
      {
        name: "github",
        status: "ok",
        detail: "Watching acme/* PRs & reviews",
        last_sync_at: isoAgo(4),
      },
      {
        name: "jira",
        status: "ok",
        detail: "Synced PAY, REF, SETTLE boards",
        last_sync_at: isoAgo(8),
      },
      {
        name: "sentry",
        status: "degraded",
        detail: "1 active spike alert on refund-service",
        last_sync_at: isoAgo(2),
      },
      {
        name: "gmail",
        status: "ok",
        detail: "Digest filter active",
        last_sync_at: isoAgo(12),
      },
    ],
    priority_people: ["@Marcus", "@Olga"],
    suggested_people: ["@Elena", "@Viktor", "@Sergey"],
    on_duty: true,
    on_duty_source: "pagerduty",
    on_duty_detail: "Primary on-call rotation until 18:00",
    on_duty_override: "auto",
    server_time: new Date().toISOString(),
  };
}
