import "@testing-library/jest-dom/vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { RadarApp } from "../radar/RadarApp";
import { QuickDumpFooter } from "../sidebar/QuickDumpFooter";
import { SidebarApp } from "../sidebar/SidebarApp";
import type {
  AttentionItemDTO,
  ClaudeSessionDTO,
  CockpitActions,
  CockpitCounts,
  CockpitStateSnapshot,
  WorkstreamDTO,
} from "../types/cockpit";

function createMockActions(): CockpitActions {
  return {
    setMode: vi.fn().mockResolvedValue(undefined),
    ingestManual: vi.fn().mockResolvedValue(undefined),
    resolveItem: vi.fn().mockResolvedValue(undefined),
    snoozeItem: vi.fn().mockResolvedValue(undefined),
    markWaitingItem: vi.fn().mockResolvedValue(undefined),
    reopenItem: vi.fn().mockResolvedValue(undefined),
    markNotNoise: vi.fn().mockResolvedValue(undefined),
    pinItemFocus: vi.fn().mockResolvedValue(undefined),
    triggerPrecheck: vi.fn().mockResolvedValue(undefined),
    pinWorkstream: vi.fn().mockResolvedValue(undefined),
    resolveWorkstream: vi.fn().mockResolvedValue(undefined),
    updateWorkstream: vi.fn().mockResolvedValue(undefined),
    updateItem: vi.fn().mockResolvedValue(undefined),
    completeSession: vi.fn().mockResolvedValue(undefined),
    dismissSession: vi.fn().mockResolvedValue(undefined),
    triggerJump: vi.fn().mockResolvedValue(undefined),
    search: vi.fn().mockResolvedValue({ items: [], ledger: [] }),
    deleteFeedbackRule: vi.fn().mockResolvedValue(undefined),
    setPriorityPeople: vi.fn().mockResolvedValue(undefined),
    setOnDutyMode: vi.fn().mockResolvedValue(undefined),
    triggerSync: vi.fn().mockResolvedValue(undefined),
    seedDemo: vi.fn().mockResolvedValue(undefined),
    resetDemo: vi.fn().mockResolvedValue(undefined),
  };
}

function createSnapshotFixture(): CockpitStateSnapshot {
  const nowIso = new Date("2026-12-19T22:00:00Z").toISOString();
  const focusStartedAt = new Date(Date.now() - 12 * 60 * 1000).toISOString();

  const waitingSession: ClaudeSessionDTO = {
    session_id: "sess-1",
    workstream_id: "ws-active",
    cwd: "/repos/focus-cockpit",
    repo_name: "focus-cockpit",
    git_branch: "feat/sidebar-hud",
    state: "WAITING_APPROVAL",
    last_summary: "Awaiting confirmation to run migrations",
    diff_stat: "+42 -8",
    terminal_target: "tmux:0.1",
    updated_at: nowIso,
  };

  const runningSession: ClaudeSessionDTO = {
    session_id: "sess-2",
    workstream_id: "ws-stale",
    cwd: "/repos/api-gateway",
    repo_name: "api-gateway",
    git_branch: "fix/rate-limit",
    state: "RUNNING",
    last_summary: "Running pytest suite",
    diff_stat: "+12 -3",
    terminal_target: "tmux:0.2",
    updated_at: nowIso,
  };

  const upNextItems: AttentionItemDTO[] = [
    {
      id: "item-ask-1",
      raw_event_id: "raw-1",
      source: "slack",
      deep_link: "slack://channel?team=T1&id=C1",
      workstream_id: "ws-active",
      workstream_title: "Ship Focus HUD",
      status: "active",
      category: "DIRECT_ASK",
      effort_bucket: "SHORT_15M",
      urgency: 4,
      imperative_summary: "Answer Maya's question on retry backoff",
      llm_reason: "Direct mention requiring domain knowledge",
      sender: "Maya",
      channel_or_context: "#backend",
      is_priority_person: true,
      priority_score: 88,
      score_breakdown: {
        base: 50,
        urgency: 20,
        aging: 5,
        affinity: 10,
        mode: 3,
        total: 88,
      },
      created_at: nowIso,
    },
    {
      id: "item-pr-1",
      raw_event_id: "raw-2",
      source: "github",
      deep_link: "https://github.com/org/repo/pull/42",
      workstream_id: "ws-active",
      workstream_title: "Ship Focus HUD",
      status: "active",
      category: "PR_ACTION",
      effort_bucket: "MICRO_2M",
      urgency: 3,
      imperative_summary: "Fix failing lint check on PR #42",
      sender: "CI",
      channel_or_context: "focus-cockpit#42",
      is_priority_person: false,
      priority_score: 74,
      created_at: nowIso,
    },
  ];

  const heldItems: AttentionItemDTO[] = [
    {
      id: "item-held-1",
      raw_event_id: "raw-3",
      source: "jira",
      workstream_id: "ws-stale",
      workstream_title: "Rate limiter refactor",
      status: "held",
      category: "PLANNED_TICKET",
      effort_bucket: "DEEP_30M_PLUS",
      urgency: 2,
      imperative_summary: "Split Redis token bucket config",
      sender: "Jira",
      channel_or_context: "INF-204",
      is_priority_person: false,
      priority_score: 40,
      created_at: nowIso,
    },
  ];

  const mutedItems: AttentionItemDTO[] = [
    {
      id: "item-muted-1",
      raw_event_id: "raw-4",
      source: "slack",
      deep_link: "slack://channel?team=T1&id=C2",
      status: "muted",
      category: "FYI_MUTED",
      effort_bucket: "MICRO_2M",
      urgency: 1,
      imperative_summary: "Team lunch moved to 12:30",
      llm_reason: "Casual social announcement in general channel",
      sender: "Alex",
      channel_or_context: "#general",
      is_priority_person: false,
      priority_score: 10,
      created_at: nowIso,
    },
  ];

  const activeWorkstream: WorkstreamDTO = {
    id: "ws-active",
    title: "Ship Focus HUD",
    jira_key: "FC-101",
    repo_path: "/repos/focus-cockpit",
    git_branch: "feat/sidebar-hud",
    pr_url: "https://github.com/org/repo/pull/42",
    pr_status: "Checks passing",
    breadcrumb: "Finish wiring collapsed rail",
    is_pinned_focus: true,
    is_stale: false,
    uncommitted_diff_stat: "+42 -8",
    updated_at: nowIso,
    active_item_count: 2,
    sessions: [waitingSession],
    items: upNextItems,
  };

  const staleWorkstream: WorkstreamDTO = {
    id: "ws-stale",
    title: "Rate limiter refactor",
    jira_key: "INF-204",
    repo_path: "/repos/api-gateway",
    git_branch: "fix/rate-limit",
    breadcrumb: "Check burst window edge case",
    is_pinned_focus: false,
    is_stale: true,
    uncommitted_diff_stat: "+12 -3",
    updated_at: new Date(Date.now() - 4 * 60 * 60 * 1000).toISOString(),
    active_item_count: 1,
    sessions: [runningSession],
    items: heldItems,
  };

  const counts: CockpitCounts = {
    active: upNextItems.length,
    held: heldItems.length,
    muted: mutedItems.length,
    snoozed: 0,
    waiting_reply: 0,
    blocked_agents: 1,
    urgent_alerts: 0,
  };

  return {
    operating_mode: "FOCUS",
    focus_started_at: focusStartedAt,
    active_focus: activeWorkstream,
    claude_sessions: [waitingSession, runningSession],
    up_next: upNextItems,
    held_items: heldItems,
    snoozed_items: [],
    waiting_reply_items: [],
    muted_items: mutedItems,
    workstreams: [activeWorkstream, staleWorkstream],
    shadow_ledger: [
      {
        id: 1,
        item_id: "item-done-1",
        source: "github",
        category: "PR_REVIEW_REQUEST",
        summary: "Reviewed PR #38 auth middleware",
        deep_link: "https://github.com/org/repo/pull/38",
        completed_at: new Date().toISOString(),
      },
    ],
    feedback_rules: [],
    counts,
    source_health: [
      {
        name: "claude",
        status: "ok",
        detail: "2 active hooks",
        last_sync_at: nowIso,
      },
    ],
    server_time: new Date().toISOString(),
  };
}

describe("Focus Cockpit desktop UI", () => {
  it("renders SidebarApp header, pulsing Claude sessions, Up Next queue with effort badges, and Radar pill", () => {
    const baseState = createSnapshotFixture();
    const state: CockpitStateSnapshot = {
      ...baseState,
      claude_sessions: [
        ...baseState.claude_sessions,
        {
          session_id: "sess-idle",
          cwd: "/repos/billing",
          repo_name: "billing",
          git_branch: "dev",
          state: "IDLE",
          last_summary: "Old idle check",
          updated_at: baseState.server_time,
        },
      ],
    };
    const actions = createMockActions();

    render(<SidebarApp state={state} connected={true} actions={actions} embedded />);

    // Active Focus header
    const header = screen.getByRole("banner");
    expect(within(header).getByText("FC-101")).toBeInTheDocument();
    expect(within(header).getByText("Ship Focus HUD")).toBeInTheDocument();
    expect(
      within(header).getByText("Finish wiring collapsed rail"),
    ).toBeInTheDocument();

    // Claude Sessions Strip shows ONLY waiting sessions with topic, ticket, repo, and hides IDLE/RUNNING rows
    const agentsSection = screen.getByRole("region", {
      name: "Claude agent sessions",
    });
    expect(
      within(agentsSection).getByText("Awaiting confirmation to run migrations"),
    ).toBeInTheDocument();
    expect(within(agentsSection).getByText("FC-101")).toBeInTheDocument();
    expect(within(agentsSection).getByText("focus-cockpit")).toBeInTheDocument();
    expect(within(agentsSection).getByText("APPROVE")).toBeInTheDocument();
    expect(within(agentsSection).getByText("1 wait")).toBeInTheDocument();
    expect(within(agentsSection).getByText("1 run")).toBeInTheDocument();
    expect(within(agentsSection).queryByText("billing")).not.toBeInTheDocument();
    expect(within(agentsSection).queryByText("api-gateway")).not.toBeInTheDocument();
    expect(agentsSection.querySelector(".animate-agent-pulse")).not.toBeNull();

    // Up Next Queue items with imperative summary & effort badges
    const queueSection = screen.getByRole("region", {
      name: "Up Next attention queue",
    });
    expect(
      within(queueSection).getByText("Answer Maya's question on retry backoff"),
    ).toBeInTheDocument();
    expect(within(queueSection).getByText("~15m")).toBeInTheDocument();
    expect(
      within(queueSection).getByText("Fix failing lint check on PR #42"),
    ).toBeInTheDocument();
    expect(within(queueSection).getByText("~2m")).toBeInTheDocument();

    // Radar · 1 held · 1 muted pill
    const radarButton = screen.getByRole("button", {
      name: /Radar.*1 held.*1 muted/i,
    });
    expect(radarButton).toBeInTheDocument();
  });

  it("toggles SidebarApp into CollapsedRail showing blocked-agent badge count", () => {
    const state = createSnapshotFixture();
    const actions = createMockActions();

    render(<SidebarApp state={state} connected={true} actions={actions} embedded />);

    fireEvent.click(
      screen.getByRole("button", { name: "Collapse sidebar to rail" }),
    );

    const rail = screen.getByRole("complementary", {
      name: "Collapsed Focus Cockpit rail",
    });
    expect(rail).toBeInTheDocument();

    const blockedBadge = within(rail).getByRole("button", {
      name: "1 blocked agents",
    });
    expect(blockedBadge).toHaveTextContent("1");

    // Re-expand back to full sidebar
    fireEvent.click(within(rail).getByRole("button", { name: "Expand sidebar" }));
    expect(
      screen.getByRole("complementary", { name: "Focus Cockpit sidebar" }),
    ).toBeInTheDocument();
  });

  it("QuickDumpFooter calls actions.ingestManual on Enter and clears the input", async () => {
    const actions = createMockActions();
    const counts: CockpitCounts = {
      active: 1,
      held: 1,
      muted: 1,
      snoozed: 0,
      waiting_reply: 0,
      blocked_agents: 0,
      urgent_alerts: 0,
    };

    render(
      <QuickDumpFooter
        counts={counts}
        onIngestManual={(text) => actions.ingestManual(text)}
      />,
    );

    const input = screen.getByRole("textbox", { name: "Quick dump capture" });
    fireEvent.change(input, { target: { value: "  Rotate staging API key  " } });
    fireEvent.submit(input.closest("form")!);

    await waitFor(() => {
      expect(actions.ingestManual).toHaveBeenCalledTimes(1);
      expect(actions.ingestManual).toHaveBeenCalledWith("Rotate staging API key");
      expect(input).toHaveValue("");
    });
  });

  it("RadarApp renders 4 tabs, shows stale badge, switches cleanly, triggers markNotNoise and triggerPrecheck", async () => {
    const state = createSnapshotFixture();
    const actions = createMockActions();

    render(<RadarApp state={state} connected={true} actions={actions} />);

    const nav = screen.getByRole("navigation", { name: "Radar views" });
    const workstreamsTab = within(nav).getByRole("button", {
      name: /Workstreams/i,
    });
    const inboxTab = within(nav).getByRole("button", {
      name: /Knowledge Inbox/i,
    });
    const mutedTab = within(nav).getByRole("button", { name: /Muted Noise/i });
    const ledgerTab = within(nav).getByRole("button", {
      name: /Shadow Ledger/i,
    });

    expect(workstreamsTab).toHaveAttribute("aria-current", "page");
    expect(inboxTab).toBeInTheDocument();
    expect(mutedTab).toBeInTheDocument();
    expect(ledgerTab).toBeInTheDocument();

    // Workstreams tab shows stale workstream badge
    const board = screen.getByRole("region", { name: "Workstreams board" });
    expect(within(board).getByText("Rate limiter refactor")).toBeInTheDocument();
    expect(within(board).getByText("Stale >3h")).toBeInTheDocument();

    // Switch to Knowledge Inbox and trigger pre-check
    fireEvent.click(inboxTab);
    expect(inboxTab).toHaveAttribute("aria-current", "page");
    const inbox = screen.getByRole("region", {
      name: "Knowledge Keeper Inbox",
    });
    expect(
      within(inbox).getByText("Answer Maya's question on retry backoff"),
    ).toBeInTheDocument();
    fireEvent.click(within(inbox).getByRole("button", { name: "Pre-Check" }));
    await waitFor(() => {
      expect(actions.triggerPrecheck).toHaveBeenCalledWith("item-ask-1");
    });

    // Switch to Muted Noise and trigger Not Noise
    fireEvent.click(mutedTab);
    expect(mutedTab).toHaveAttribute("aria-current", "page");
    const muted = screen.getByRole("region", { name: "Muted Noise Audit" });
    expect(
      within(muted).getByText("Team lunch moved to 12:30"),
    ).toBeInTheDocument();
    fireEvent.click(within(muted).getByRole("button", { name: "Not Noise" }));
    await waitFor(() => {
      expect(actions.markNotNoise).toHaveBeenCalledWith("item-muted-1");
    });

    // Switch to Shadow Ledger
    fireEvent.click(ledgerTab);
    expect(ledgerTab).toHaveAttribute("aria-current", "page");
    const ledger = screen.getByRole("region", { name: "Shadow Work Ledger" });
    expect(
      within(ledger).getByText("Reviewed PR #38 auth middleware"),
    ).toBeInTheDocument();
  });

  it("toggles SidebarApp HUD pin state and opacity class in browser/embedded mode", () => {
    const state = createSnapshotFixture();
    const actions = createMockActions();

    render(<SidebarApp state={state} connected={true} actions={actions} embedded />);

    const aside = screen.getByRole("complementary", {
      name: "Focus Cockpit sidebar",
    });
    const unpinButton = screen.getByRole("button", { name: "Unpin HUD" });

    expect(unpinButton).toHaveAttribute("aria-pressed", "true");
    expect(aside.className).toContain("opacity-100");

    fireEvent.click(unpinButton);

    const pinButton = screen.getByRole("button", { name: "Pin HUD" });
    expect(pinButton).toHaveAttribute("aria-pressed", "false");
    expect(aside.className).toContain("opacity-45");

    fireEvent.click(pinButton);

    expect(screen.getByRole("button", { name: "Unpin HUD" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(aside.className).toContain("opacity-100");
  });

  it("RadarApp Priority People popover lists active/suggested people and calls setPriorityPeople", async () => {
    const state: CockpitStateSnapshot = {
      ...createSnapshotFixture(),
      priority_people: ["Alice"],
      suggested_people: ["Morgan Kim", "Riley Chen"],
    };
    const actions = createMockActions();

    render(<RadarApp state={state} connected={true} actions={actions} />);

    fireEvent.click(screen.getByRole("button", { name: /Priority\s*1/i }));
    const dialog = screen.getByRole("dialog", { name: "Priority people" });

    // Suggested person click promotes them
    fireEvent.click(within(dialog).getByRole("button", { name: /Morgan Kim/i }));
    await waitFor(() => {
      expect(actions.setPriorityPeople).toHaveBeenCalledWith([
        "Alice",
        "Morgan Kim",
      ]);
    });

    // Manual input add
    const input = within(dialog).getByRole("textbox", { name: "Add priority person" });
    fireEvent.change(input, { target: { value: "  @tech-lead  " } });
    fireEvent.submit(input.closest("form")!);
    await waitFor(() => {
      expect(actions.setPriorityPeople).toHaveBeenCalledWith([
        "Alice",
        "@tech-lead",
      ]);
    });

    // Remove existing priority person
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove Alice" }));
    await waitFor(() => {
      expect(actions.setPriorityPeople).toHaveBeenCalledWith([]);
    });
  });

  it("Waiting Reply shows Open button and Radar On Duty toggle calls setOnDutyMode", async () => {
    const nowIso = new Date().toISOString();
    const state: CockpitStateSnapshot = {
      ...createSnapshotFixture(),
      on_duty: false,
      on_duty_override: "auto",
      on_duty_detail: "Off duty (PagerDuty schedule)",
      waiting_reply_items: [
        {
          id: "item-wait-1",
          raw_event_id: "raw-wait-1",
          source: "slack",
          deep_link: "https://acme.enterprise.slack.com/archives/D1/p1",
          status: "waiting_reply",
          category: "FYI_MUTED",
          effort_bucket: "MICRO_2M",
          urgency: 1,
          imperative_summary: "Urgent payment processing issue reported",
          sender: "Alex Dev",
          is_priority_person: false,
          priority_score: 10,
          created_at: nowIso,
        },
      ],
    };
    const actions = createMockActions();

    render(<RadarApp state={state} connected={true} actions={actions} />);

    // Toggle Off Duty -> on
    fireEvent.click(screen.getByRole("button", { name: /Off Duty/i }));
    await waitFor(() => {
      expect(actions.setOnDutyMode).toHaveBeenCalledWith("on");
    });

    // Switch to Knowledge Inbox and confirm Waiting Reply Open button exists
    const nav = screen.getByRole("navigation", { name: "Radar views" });
    fireEvent.click(within(nav).getByRole("button", { name: /Knowledge Inbox/i }));
    expect(
      screen.getByRole("button", { name: "Open Urgent payment processing issue reported" }),
    ).toBeInTheDocument();
  });

  it("SidebarApp workspace variant renders primary nav, Agents, Needs attention, Quick note, and no duplicated Current Focus card", () => {
    const state = createSnapshotFixture();
    const actions = createMockActions();
    const onSelectTab = vi.fn();

    render(
      <SidebarApp
        variant="workspace"
        activeTab="workstreams"
        onSelectTab={onSelectTab}
        state={state}
        connected={true}
        actions={actions}
        embedded
      />,
    );

    const nav = screen.getByRole("navigation", { name: "Primary navigation" });
    expect(within(nav).getByRole("button", { name: /Radar/i })).toBeInTheDocument();
    expect(within(nav).getByRole("button", { name: /Workstreams/i })).toBeInTheDocument();
    expect(within(nav).getByRole("button", { name: /Knowledge Inbox/i })).toBeInTheDocument();
    expect(within(nav).getByRole("button", { name: /Held & Snoozed/i })).toBeInTheDocument();
    expect(within(nav).getByRole("button", { name: /Muted Noise/i })).toBeInTheDocument();
    expect(within(nav).getByRole("button", { name: /Shadow Ledger/i })).toBeInTheDocument();

    // No duplicated Active Focus card
    expect(screen.queryByText("Active focus")).not.toBeInTheDocument();
    expect(screen.queryByText("Finish wiring collapsed rail")).not.toBeInTheDocument();

    // Needs attention appears above Agents in the DOM
    const needsAttention = screen.getByRole("region", {
      name: "Needs attention",
    });
    const agents = screen.getByRole("region", { name: "Agents" });
    expect(
      needsAttention.compareDocumentPosition(agents) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    // Agents section shows ONLY waiting sessions with clear topic & ticket key
    expect(
      within(agents).getByText("Awaiting confirmation to run migrations"),
    ).toBeInTheDocument();
    expect(within(agents).getByText("FC-101")).toBeInTheDocument();
    expect(within(agents).queryByText("api-gateway")).not.toBeInTheDocument();

    expect(
      screen.getByRole("textbox", { name: "Quick dump capture" }),
    ).toBeInTheDocument();

    fireEvent.click(within(nav).getByRole("button", { name: /Held & Snoozed/i }));
    expect(onSelectTab).toHaveBeenCalledWith("held");
  });

  it("WorkstreamsBoard groups by priority, expands top 2 by default, collapses 3rd, and completes workstreams", async () => {
    const base = createSnapshotFixture();
    const lowWorkstream: WorkstreamDTO = {
      id: "ws-low",
      title: "Update runbook docs",
      jira_key: "DOC-12",
      breadcrumb: "Confirm curl example output",
      is_pinned_focus: false,
      is_stale: false,
      priority_tier: "low",
      priority_score: 10,
      updated_at: new Date(Date.now() - 8 * 60 * 60 * 1000).toISOString(),
      active_item_count: 0,
      sessions: [],
      items: [],
    };
    const state: CockpitStateSnapshot = {
      ...base,
      workstreams: [
        {
          ...base.workstreams[0],
          priority_tier: "critical",
          priority_score: 365,
        },
        {
          ...base.workstreams[1],
          priority_tier: "high",
          priority_score: 245,
        },
        lowWorkstream,
      ],
    };
    const actions = createMockActions();

    render(<RadarApp state={state} connected={true} actions={actions} />);

    const board = screen.getByRole("region", { name: "Workstreams board" });

    // Priority section headings render in sorted order
    const headings = within(board).getAllByRole("heading", { level: 3 });
    expect(headings[0]).toHaveTextContent("Urgent");
    expect(
      within(board).getByRole("heading", { name: "High priority" }),
    ).toBeInTheDocument();
    expect(
      within(board).getByRole("heading", { name: "Low priority" }),
    ).toBeInTheDocument();

    // Top 2 workstreams start expanded, with linked agent session inside Related activity
    expect(
      within(board).getByText("Finish wiring collapsed rail"),
    ).toBeInTheDocument();
    expect(
      within(board).getByText("Awaiting confirmation to run migrations"),
    ).toBeInTheDocument();
    expect(within(board).queryByText("Agent")).not.toBeInTheDocument();
    expect(
      within(board).getByText("Check burst window edge case"),
    ).toBeInTheDocument();

    // 3rd workstream starts compressed/collapsed
    expect(
      within(board).queryByText("Confirm curl example output"),
    ).not.toBeInTheDocument();

    // Clicking Increase priority on collapsed 3rd workstream updates priority_override
    fireEvent.click(
      within(board).getByRole("button", {
        name: "Increase priority for Update runbook docs",
      }),
    );
    await waitFor(() => {
      expect(actions.updateWorkstream).toHaveBeenCalledWith("ws-low", {
        priority_override: "normal",
      });
    });

    // Clicking Complete on collapsed 3rd workstream resolves it without expanding
    fireEvent.click(
      within(board).getByRole("button", {
        name: "Complete workstream Update runbook docs",
      }),
    );
    await waitFor(() => {
      expect(actions.resolveWorkstream).toHaveBeenCalledWith("ws-low");
    });
    expect(
      within(board).queryByText("Confirm curl example output"),
    ).not.toBeInTheDocument();

    // Clicking Complete on expanded primary workstream resolves it
    fireEvent.click(
      within(board).getByRole("button", {
        name: "Complete workstream Ship Focus HUD",
      }),
    );
    await waitFor(() => {
      expect(actions.resolveWorkstream).toHaveBeenCalledWith("ws-active");
    });

    // Clicking 3rd workstream card expands it
    fireEvent.click(within(board).getByText("Update runbook docs"));
    expect(
      within(board).getByText("Confirm curl example output"),
    ).toBeInTheDocument();
  });

  it("RadarApp Held & Snoozed tab shows held items and triggers reopenItem", async () => {
    const state = createSnapshotFixture();
    const actions = createMockActions();

    render(<RadarApp state={state} connected={true} actions={actions} />);

    const nav = screen.getByRole("navigation", { name: "Radar views" });
    fireEvent.click(within(nav).getByRole("button", { name: /Held & Snoozed/i }));

    const held = screen.getByRole("region", { name: "Held and snoozed items" });
    expect(
      within(held).getByText("Split Redis token bucket config"),
    ).toBeInTheDocument();

    fireEvent.click(within(held).getByRole("button", { name: "Reopen" }));
    await waitFor(() => {
      expect(actions.reopenItem).toHaveBeenCalledWith("item-held-1");
    });
  });

  it("groups multi-source active items under one topic and hides secondary related items behind an expandable toggle", async () => {
    const nowIso = new Date("2026-12-21T08:00:00Z").toISOString();
    const jiraItem: AttentionItemDTO = {
      id: "item:jira:PAY-1094",
      raw_event_id: "jira:PAY-1094",
      source: "jira",
      deep_link: "https://acme.atlassian.net/browse/PAY-1094",
      workstream_id: "ws:jira:PAY-1094",
      status: "active",
      category: "PLANNED_TICKET",
      effort_bucket: "SHORT_15M",
      urgency: 2,
      imperative_summary: "Investigate duplicate users in Webhook",
      is_priority_person: false,
      priority_score: 115,
      created_at: nowIso,
    };
    const slackItem: AttentionItemDTO = {
      id: "item:slack:PAY-1094",
      raw_event_id: "slack:PAY-1094",
      source: "slack",
      deep_link: "https://slack.example/thread-1",
      workstream_id: "ws:jira:PAY-1094",
      status: "active",
      category: "DIRECT_ASK",
      effort_bucket: "SHORT_15M",
      urgency: 1,
      imperative_summary: "Missing email field in preference update",
      sender: "Alex",
      channel_or_context: "team-backend-internal",
      is_priority_person: false,
      priority_score: 125,
      created_at: nowIso,
    };
    const waitingDm: AttentionItemDTO = {
      id: "item:slack:dm-1094",
      raw_event_id: "slack:dm-1094",
      source: "slack",
      deep_link: "https://slack.example/dm-1",
      workstream_id: "ws:jira:PAY-1094",
      status: "waiting_reply",
      category: "FYI_MUTED",
      effort_bucket: "MICRO_2M",
      urgency: 1,
      imperative_summary: "Follow up on cleanup script restart",
      sender: "Alex",
      channel_or_context: "DM",
      is_priority_person: false,
      priority_score: 60,
      created_at: nowIso,
    };
    const wsOnb1094: WorkstreamDTO = {
      id: "ws:jira:PAY-1094",
      title: "PAY-1094: Webhook duplicate users",
      jira_key: "PAY-1094",
      jira_status: "To Do",
      is_pinned_focus: false,
      is_stale: false,
      priority_tier: "normal",
      priority_score: 125,
      updated_at: nowIso,
      active_item_count: 2,
      sessions: [],
      items: [jiraItem, slackItem, waitingDm],
    };

    const state: CockpitStateSnapshot = {
      ...createSnapshotFixture(),
      up_next: [jiraItem, slackItem],
      waiting_reply_items: [waitingDm],
      held_items: [],
      snoozed_items: [],
      workstreams: [wsOnb1094],
    };
    const actions = createMockActions();

    render(
      <SidebarApp
        variant="workspace"
        activeTab="workstreams"
        onSelectTab={vi.fn()}
        state={state}
        connected={true}
        actions={actions}
        embedded
      />,
    );

    const needsAttention = screen.getByRole("region", {
      name: "Needs attention",
    });

    // Single topic header with redundant leading Jira key stripped
    expect(within(needsAttention).getByText("PAY-1094")).toBeInTheDocument();
    expect(
      within(needsAttention).getByText("Webhook duplicate users"),
    ).toBeInTheDocument();

    // Both active sources visible under the same topic
    expect(
      within(needsAttention).getByText("Investigate duplicate users in Webhook"),
    ).toBeInTheDocument();
    expect(
      within(needsAttention).getByText(
        "Missing email field in preference update",
      ),
    ).toBeInTheDocument();

    // Secondary waiting_reply DM hidden until expanded
    expect(
      within(needsAttention).queryByText("Follow up on cleanup script restart"),
    ).not.toBeInTheDocument();

    const toggle = within(needsAttention).getByRole("button", {
      name: "1 more related",
    });
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(
      within(needsAttention).getByText("Follow up on cleanup script restart"),
    ).toBeInTheDocument();
    expect(within(needsAttention).getByText("Waiting")).toBeInTheDocument();
  });

  it("shows a single active item directly and hides non-active related items under an expandable toggle", () => {
    const nowIso = new Date("2026-12-21T08:00:00Z").toISOString();
    const activeJira: AttentionItemDTO = {
      id: "item:jira:PAY-200",
      raw_event_id: "jira:PAY-200",
      source: "jira",
      workstream_id: "ws:jira:PAY-200",
      status: "active",
      category: "PLANNED_TICKET",
      effort_bucket: "SHORT_15M",
      urgency: 2,
      imperative_summary: "Finalize webhook retry policy",
      is_priority_person: false,
      priority_score: 110,
      created_at: nowIso,
    };
    const heldSlack: AttentionItemDTO = {
      id: "item:slack:PAY-200",
      raw_event_id: "slack:PAY-200",
      source: "slack",
      workstream_id: "ws:jira:PAY-200",
      status: "held",
      category: "DIRECT_ASK",
      effort_bucket: "MICRO_2M",
      urgency: 1,
      imperative_summary: "Confirm backoff cap with SRE",
      sender: "Sam",
      is_priority_person: false,
      priority_score: 40,
      created_at: nowIso,
    };
    const wsOnb200: WorkstreamDTO = {
      id: "ws:jira:PAY-200",
      title: "PAY-200: Webhook retry",
      jira_key: "PAY-200",
      jira_status: "In Progress",
      is_pinned_focus: false,
      is_stale: false,
      priority_tier: "high",
      priority_score: 222,
      updated_at: nowIso,
      active_item_count: 1,
      sessions: [],
      items: [activeJira, heldSlack],
    };

    const state: CockpitStateSnapshot = {
      ...createSnapshotFixture(),
      up_next: [activeJira],
      held_items: [heldSlack],
      waiting_reply_items: [],
      snoozed_items: [],
      workstreams: [wsOnb200],
    };

    render(
      <SidebarApp
        variant="workspace"
        activeTab="workstreams"
        onSelectTab={vi.fn()}
        state={state}
        connected={true}
        actions={createMockActions()}
        embedded
      />,
    );

    const needsAttention = screen.getByRole("region", {
      name: "Needs attention",
    });

    // Single active item rendered directly without a multi-item topic title wrapper
    expect(
      within(needsAttention).getByText("Finalize webhook retry policy"),
    ).toBeInTheDocument();
    expect(
      within(needsAttention).queryByText("Webhook retry"),
    ).not.toBeInTheDocument();
    expect(
      within(needsAttention).queryByText("Confirm backoff cap with SRE"),
    ).not.toBeInTheDocument();

    const toggle = within(needsAttention).getByRole("button", {
      name: "1 related",
    });
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(
      within(needsAttention).getByText("Confirm backoff cap with SRE"),
    ).toBeInTheDocument();
    expect(within(needsAttention).getByText("Held")).toBeInTheDocument();
  });

  it("renders Urgent, High, and Medium items by default in order and collapses Low priority until expanded", () => {
    const nowIso = new Date("2026-12-21T08:00:00Z").toISOString();
    const urgentItem: AttentionItemDTO = {
      id: "item-urg",
      raw_event_id: "raw-urg",
      source: "sentry",
      status: "active",
      category: "PROD_INCIDENT",
      effort_bucket: "SHORT_15M",
      urgency: 3,
      imperative_summary: "Triage checkout 500 spike",
      is_priority_person: false,
      priority_score: 170,
      created_at: nowIso,
    };
    const highItem: AttentionItemDTO = {
      id: "item-high",
      raw_event_id: "raw-high",
      source: "github",
      status: "active",
      category: "PR_ACTION",
      effort_bucket: "SHORT_15M",
      urgency: 2,
      imperative_summary: "Fix failing CI on PR #99",
      is_priority_person: false,
      priority_score: 120,
      created_at: nowIso,
    };
    const mediumItem: AttentionItemDTO = {
      id: "item-med",
      raw_event_id: "raw-med",
      source: "slack",
      status: "active",
      category: "DIRECT_ASK",
      effort_bucket: "MICRO_2M",
      urgency: 1,
      imperative_summary: "Answer question about invoice export",
      is_priority_person: false,
      priority_score: 90,
      created_at: nowIso,
    };
    const lowItem: AttentionItemDTO = {
      id: "item-low",
      raw_event_id: "raw-low",
      source: "jira",
      workstream_id: "ws-low",
      status: "active",
      category: "PLANNED_TICKET",
      effort_bucket: "DEEP_30M_PLUS",
      urgency: 2,
      imperative_summary: "Refactor legacy billing migration",
      is_priority_person: false,
      priority_score: 115,
      created_at: nowIso,
    };
    const wsLow: WorkstreamDTO = {
      id: "ws-low",
      title: "PAY-107: Legacy billing migration",
      jira_key: "PAY-107",
      jira_status: "Code Review",
      priority_override: "low",
      priority_tier: "low",
      priority_score: 50,
      is_pinned_focus: false,
      is_stale: false,
      updated_at: nowIso,
      active_item_count: 1,
      sessions: [],
      items: [lowItem],
    };

    const state: CockpitStateSnapshot = {
      ...createSnapshotFixture(),
      up_next: [lowItem, mediumItem, highItem, urgentItem],
      workstreams: [wsLow],
    };

    render(
      <SidebarApp
        variant="workspace"
        activeTab="workstreams"
        onSelectTab={vi.fn()}
        state={state}
        connected={true}
        actions={createMockActions()}
        embedded
      />,
    );

    const needsAttention = screen.getByRole("region", {
      name: "Needs attention",
    });

    const urgentGroup = within(needsAttention).getByLabelText(
      "Urgent priority items",
    );
    const highGroup = within(needsAttention).getByLabelText(
      "High priority items",
    );
    const mediumGroup = within(needsAttention).getByLabelText(
      "Medium priority items",
    );

    expect(
      urgentGroup.compareDocumentPosition(highGroup) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      highGroup.compareDocumentPosition(mediumGroup) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    expect(
      within(urgentGroup).getByText("Triage checkout 500 spike"),
    ).toBeInTheDocument();
    expect(
      within(highGroup).getByText("Fix failing CI on PR #99"),
    ).toBeInTheDocument();
    expect(
      within(mediumGroup).getByText("Answer question about invoice export"),
    ).toBeInTheDocument();

    // Low priority item is hidden by default behind an expandable toggle
    expect(
      within(needsAttention).queryByText("Refactor legacy billing migration"),
    ).not.toBeInTheDocument();

    const lowToggle = within(needsAttention).getByRole("button", {
      name: /Low priority/i,
    });
    expect(lowToggle).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(lowToggle);
    expect(lowToggle).toHaveAttribute("aria-expanded", "true");
    expect(
      within(needsAttention).getByText("Refactor legacy billing migration"),
    ).toBeInTheDocument();
  });

  it("HUD UpNextQueue collapses Low priority items by default and expands them on click", () => {
    const nowIso = new Date("2026-12-21T08:00:00Z").toISOString();
    const lowItem: AttentionItemDTO = {
      id: "item-low-hud",
      raw_event_id: "raw-low-hud",
      source: "jira",
      workstream_id: "ws-low-hud",
      status: "active",
      category: "PLANNED_TICKET",
      effort_bucket: "DEEP_30M_PLUS",
      urgency: 0,
      imperative_summary: "Low prio backlog cleanup",
      is_priority_person: false,
      priority_score: 30,
      created_at: nowIso,
    };
    const wsLow: WorkstreamDTO = {
      id: "ws-low-hud",
      title: "Cleanup ticket",
      jira_key: "CLN-1",
      priority_override: "low",
      priority_tier: "low",
      priority_score: 10,
      is_pinned_focus: false,
      is_stale: false,
      updated_at: nowIso,
      active_item_count: 1,
      sessions: [],
      items: [lowItem],
    };

    const base = createSnapshotFixture();
    const state: CockpitStateSnapshot = {
      ...base,
      up_next: [...base.up_next, lowItem],
      workstreams: [...base.workstreams, wsLow],
    };

    render(
      <SidebarApp state={state} connected={true} actions={createMockActions()} embedded />,
    );

    const queue = screen.getByRole("region", {
      name: "Up Next attention queue",
    });

    expect(
      within(queue).getByText("Answer Maya's question on retry backoff"),
    ).toBeInTheDocument();
    expect(
      within(queue).queryByText("Low prio backlog cleanup"),
    ).not.toBeInTheDocument();

    const lowToggle = within(queue).getByRole("button", {
      name: /Low priority/i,
    });
    expect(lowToggle).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(lowToggle);
    expect(lowToggle).toHaveAttribute("aria-expanded", "true");
    expect(
      within(queue).getByText("Low prio backlog cleanup"),
    ).toBeInTheDocument();
  });

  it("allows increasing and decreasing priority for workstream topics and standalone items in both sidebars", async () => {
    const nowIso = new Date("2026-12-21T08:00:00Z").toISOString();
    const jiraItem: AttentionItemDTO = {
      id: "item:jira:PAY-1094",
      raw_event_id: "jira:PAY-1094",
      source: "jira",
      workstream_id: "ws:jira:PAY-1094",
      status: "active",
      category: "PLANNED_TICKET",
      effort_bucket: "SHORT_15M",
      urgency: 2,
      imperative_summary: "Investigate duplicate users in Webhook",
      is_priority_person: false,
      priority_score: 115,
      created_at: nowIso,
    };
    const slackItem: AttentionItemDTO = {
      id: "item:slack:PAY-1094",
      raw_event_id: "slack:PAY-1094",
      source: "slack",
      workstream_id: "ws:jira:PAY-1094",
      status: "active",
      category: "DIRECT_ASK",
      effort_bucket: "SHORT_15M",
      urgency: 1,
      imperative_summary: "Missing email field in preference update",
      sender: "Alex",
      is_priority_person: false,
      priority_score: 125,
      created_at: nowIso,
    };
    const wsOnb1094: WorkstreamDTO = {
      id: "ws:jira:PAY-1094",
      title: "PAY-1094: Webhook duplicate users",
      jira_key: "PAY-1094",
      jira_status: "To Do",
      is_pinned_focus: false,
      is_stale: false,
      priority_tier: "normal",
      priority_score: 125,
      updated_at: nowIso,
      active_item_count: 2,
      sessions: [],
      items: [jiraItem, slackItem],
    };
    const standaloneMed: AttentionItemDTO = {
      id: "item-standalone-med",
      raw_event_id: "raw-standalone-med",
      source: "slack",
      status: "active",
      category: "DIRECT_ASK",
      effort_bucket: "MICRO_2M",
      urgency: 1,
      imperative_summary: "Check invoice export query",
      is_priority_person: false,
      priority_score: 80,
      created_at: nowIso,
    };
    const standaloneCrit: AttentionItemDTO = {
      id: "item-standalone-crit",
      raw_event_id: "raw-standalone-crit",
      source: "sentry",
      status: "active",
      category: "PROD_INCIDENT",
      effort_bucket: "SHORT_15M",
      urgency: 3,
      imperative_summary: "Fix auth outage",
      is_priority_person: false,
      priority_score: 170,
      created_at: nowIso,
    };
    const standaloneLow: AttentionItemDTO = {
      id: "item-standalone-low",
      raw_event_id: "raw-standalone-low",
      source: "slack",
      status: "active",
      category: "DIRECT_ASK",
      effort_bucket: "MICRO_2M",
      urgency: 2,
      priority_override: "low",
      imperative_summary: "Optional docs tweak",
      is_priority_person: false,
      priority_score: 90,
      created_at: nowIso,
    };

    const state: CockpitStateSnapshot = {
      ...createSnapshotFixture(),
      up_next: [jiraItem, slackItem, standaloneMed, standaloneCrit, standaloneLow],
      held_items: [],
      snoozed_items: [],
      waiting_reply_items: [],
      workstreams: [wsOnb1094],
    };
    const workspaceActions = createMockActions();

    const { unmount } = render(
      <SidebarApp
        variant="workspace"
        activeTab="workstreams"
        onSelectTab={vi.fn()}
        state={state}
        connected={true}
        actions={workspaceActions}
        embedded
      />,
    );

    const needsAttention = screen.getByRole("region", {
      name: "Needs attention",
    });

    // Multi-source workstream topic priority up/down calls updateWorkstream
    fireEvent.click(
      within(needsAttention).getByRole("button", {
        name: "Increase priority for Webhook duplicate users",
      }),
    );
    await waitFor(() => {
      expect(workspaceActions.updateWorkstream).toHaveBeenCalledWith(
        "ws:jira:PAY-1094",
        { priority_override: "high" },
      );
    });

    fireEvent.click(
      within(needsAttention).getByRole("button", {
        name: "Decrease priority for Webhook duplicate users",
      }),
    );
    await waitFor(() => {
      expect(workspaceActions.updateWorkstream).toHaveBeenCalledWith(
        "ws:jira:PAY-1094",
        { priority_override: "low" },
      );
    });

    // Standalone medium item priority up/down calls updateItem
    fireEvent.click(
      within(needsAttention).getByRole("button", {
        name: "Increase priority for Check invoice export query",
      }),
    );
    await waitFor(() => {
      expect(workspaceActions.updateItem).toHaveBeenCalledWith(
        "item-standalone-med",
        { priority_override: "high" },
      );
    });

    fireEvent.click(
      within(needsAttention).getByRole("button", {
        name: "Decrease priority for Check invoice export query",
      }),
    );
    await waitFor(() => {
      expect(workspaceActions.updateItem).toHaveBeenCalledWith(
        "item-standalone-med",
        { priority_override: "low" },
      );
    });

    // Critical item disables Increase priority
    expect(
      within(needsAttention).getByRole("button", {
        name: "Increase priority for Fix auth outage",
      }),
    ).toBeDisabled();

    // Standalone item with priority_override: "low" is collapsed until expanded, with Decrease disabled
    expect(
      within(needsAttention).queryByText("Optional docs tweak"),
    ).not.toBeInTheDocument();
    fireEvent.click(
      within(needsAttention).getByRole("button", { name: /Low priority/i }),
    );
    expect(
      within(needsAttention).getByText("Optional docs tweak"),
    ).toBeInTheDocument();
    expect(
      within(needsAttention).getByRole("button", {
        name: "Decrease priority for Optional docs tweak",
      }),
    ).toBeDisabled();

    unmount();

    // HUD UpNextQueue also supports Decrease priority for workstream & standalone topics
    const hudActions = createMockActions();
    render(
      <SidebarApp
        state={state}
        connected={true}
        actions={hudActions}
        embedded
      />,
    );

    const queue = screen.getByRole("region", {
      name: "Up Next attention queue",
    });

    fireEvent.click(
      within(queue).getByRole("button", {
        name: "Decrease priority for Webhook duplicate users",
      }),
    );
    await waitFor(() => {
      expect(hudActions.updateWorkstream).toHaveBeenCalledWith(
        "ws:jira:PAY-1094",
        { priority_override: "low" },
      );
    });

    fireEvent.click(
      within(queue).getByRole("button", {
        name: "Decrease priority for Check invoice export query",
      }),
    );
    await waitFor(() => {
      expect(hudActions.updateItem).toHaveBeenCalledWith(
        "item-standalone-med",
        { priority_override: "low" },
      );
    });
  });

  it("shows READY Claude sessions and matching counters in both workspace and HUD sidebars and places :ready items under High", () => {
    const nowIso = new Date("2026-12-21T09:20:00Z").toISOString();
    const readySession: ClaudeSessionDTO = {
      session_id: "sess-ready",
      cwd: "/repos/billing",
      repo_name: "billing",
      git_branch: "dev",
      state: "READY",
      last_summary: "AUTH-6580 improvement options",
      updated_at: nowIso,
    };
    const runningSession: ClaudeSessionDTO = {
      session_id: "sess-running",
      cwd: "/repos/auth",
      repo_name: "auth",
      git_branch: "dev",
      state: "RUNNING",
      last_summary: "Running integration tests",
      updated_at: nowIso,
    };
    const readyItem: AttentionItemDTO = {
      id: "item:claude:sess-ready:ready",
      raw_event_id: "claude:sess-ready:ready",
      source: "claude",
      status: "active",
      category: "AGENT_BLOCKED",
      effort_bucket: "MICRO_2M",
      urgency: 2,
      imperative_summary: "Check Claude (billing): AUTH-6580 improvement options",
      is_priority_person: false,
      priority_score: 120,
      created_at: nowIso,
    };
    const state: CockpitStateSnapshot = {
      ...createSnapshotFixture(),
      claude_sessions: [readySession, runningSession],
      up_next: [readyItem],
      held_items: [],
      snoozed_items: [],
      waiting_reply_items: [],
      workstreams: [],
    };

    const { unmount } = render(
      <SidebarApp
        variant="workspace"
        activeTab="workstreams"
        onSelectTab={vi.fn()}
        state={state}
        connected={true}
        actions={createMockActions()}
        embedded
      />,
    );

    const workspaceAgents = screen.getByRole("region", { name: "Agents" });
    expect(within(workspaceAgents).getByText("1 ready")).toBeInTheDocument();
    expect(within(workspaceAgents).getByText("1 run")).toBeInTheDocument();
    expect(within(workspaceAgents).getByText("Ready")).toBeInTheDocument();
    expect(
      within(workspaceAgents).getByText("AUTH-6580 improvement options"),
    ).toBeInTheDocument();

    const needsAttention = screen.getByRole("region", {
      name: "Needs attention",
    });
    const highGroup = within(needsAttention).getByLabelText(
      "High priority items",
    );
    expect(
      within(highGroup).getByText(
        "Check Claude (billing): AUTH-6580 improvement options",
      ),
    ).toBeInTheDocument();

    unmount();

    render(
      <SidebarApp
        state={state}
        connected={true}
        actions={createMockActions()}
        embedded
      />,
    );

    const hudAgents = screen.getByRole("region", {
      name: "Claude agent sessions",
    });
    expect(within(hudAgents).getByText("1 ready")).toBeInTheDocument();
    expect(within(hudAgents).getByText("1 run")).toBeInTheDocument();
    expect(within(hudAgents).getByText("READY")).toBeInTheDocument();
    expect(
      within(hudAgents).getByText("AUTH-6580 improvement options"),
    ).toBeInTheDocument();
  });

  it("shows attached Claude sessions inside sidebar expandable related items and excludes sessions already active", () => {
    const nowIso = new Date("2026-12-21T10:00:00Z").toISOString();
    const activeReadySession: ClaudeSessionDTO = {
      session_id: "sess-active-ready",
      workstream_id: "ws:jira:PAY-1094",
      cwd: "/repos/auth",
      repo_name: "auth",
      git_branch: "dev",
      state: "READY",
      last_summary: "Active ready session already in queue",
      updated_at: nowIso,
    };
    const historySession: ClaudeSessionDTO = {
      session_id: "sess-history-1",
      workstream_id: "ws:jira:PAY-1094",
      cwd: "/repos/auth/webhook-idempotency-fix",
      repo_name: "webhook-idempotency-fix",
      git_branch: "PAY-1056_old",
      state: "IDLE",
      last_summary: "Shared account IDs CSV export",
      updated_at: nowIso,
    };
    const jiraItem: AttentionItemDTO = {
      id: "item:jira:PAY-1094",
      raw_event_id: "jira:PAY-1094",
      source: "jira",
      workstream_id: "ws:jira:PAY-1094",
      status: "active",
      category: "PLANNED_TICKET",
      effort_bucket: "DEEP_30M_PLUS",
      urgency: 2,
      imperative_summary: "Investigate duplicate Webhook users",
      is_priority_person: false,
      priority_score: 115,
      created_at: nowIso,
    };
    const readyItem: AttentionItemDTO = {
      id: "item:claude:sess-active-ready:ready",
      raw_event_id: "claude:sess-active-ready:ready",
      source: "claude",
      workstream_id: "ws:jira:PAY-1094",
      status: "active",
      category: "AGENT_BLOCKED",
      effort_bucket: "MICRO_2M",
      urgency: 2,
      imperative_summary: "Check Claude (auth): Active ready session",
      is_priority_person: false,
      priority_score: 120,
      created_at: nowIso,
    };
    const ws: WorkstreamDTO = {
      id: "ws:jira:PAY-1094",
      title: "PAY-1094: Webhook duplicate users",
      jira_key: "PAY-1094",
      jira_status: "To Do",
      is_pinned_focus: false,
      is_stale: false,
      priority_tier: "high",
      priority_score: 210,
      updated_at: nowIso,
      active_item_count: 2,
      sessions: [activeReadySession, historySession],
      items: [jiraItem, readyItem],
    };

    const state: CockpitStateSnapshot = {
      ...createSnapshotFixture(),
      claude_sessions: [activeReadySession, historySession],
      up_next: [jiraItem, readyItem],
      held_items: [],
      snoozed_items: [],
      waiting_reply_items: [],
      workstreams: [ws],
    };

    render(
      <SidebarApp
        variant="workspace"
        activeTab="workstreams"
        onSelectTab={vi.fn()}
        state={state}
        connected={true}
        actions={createMockActions()}
        embedded
      />,
    );

    const needsAttention = screen.getByRole("region", {
      name: "Needs attention",
    });
    // Only the historical session is counted under "1 more related" (activeReadySession is excluded)
    const toggle = within(needsAttention).getByRole("button", {
      name: "1 more related",
    });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(
      within(needsAttention).queryByText("Shared account IDs CSV export"),
    ).not.toBeInTheDocument();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(
      within(needsAttention).getByText("Shared account IDs CSV export"),
    ).toBeInTheDocument();
    expect(
      within(needsAttention).getByText("Idle"),
    ).toBeInTheDocument();
    expect(
      within(needsAttention).queryByText("Active ready session already in queue"),
    ).not.toBeInTheDocument();
  });

  it("WorkstreamsBoard hides 3rd+ IDLE session behind an expandable older sessions toggle", () => {
    const nowIso = new Date("2026-12-21T10:00:00Z").toISOString();
    const idleSessions: ClaudeSessionDTO[] = [1, 2, 3].map((n) => ({
      session_id: `sess-idle-${n}`,
      workstream_id: "ws-hist",
      cwd: `/repos/auth`,
      repo_name: "auth",
      git_branch: "dev",
      state: "IDLE",
      last_summary: `Historical session #${n}`,
      updated_at: nowIso,
    }));
    const wsHist: WorkstreamDTO = {
      id: "ws-hist",
      title: "PAY-1094: Webhook duplicate users",
      jira_key: "PAY-1094",
      jira_status: "To Do",
      is_pinned_focus: false,
      is_stale: false,
      priority_tier: "high",
      priority_score: 240,
      updated_at: nowIso,
      active_item_count: 0,
      sessions: idleSessions,
      items: [],
    };
    const state: CockpitStateSnapshot = {
      ...createSnapshotFixture(),
      workstreams: [wsHist],
      claude_sessions: idleSessions,
    };

    render(<RadarApp state={state} connected={true} actions={createMockActions()} />);

    const board = screen.getByRole("region", { name: "Workstreams board" });
    expect(within(board).getByText("Historical session #1")).toBeInTheDocument();
    expect(within(board).getByText("Historical session #2")).toBeInTheDocument();
    expect(
      within(board).queryByText("Historical session #3"),
    ).not.toBeInTheDocument();

    const toggle = within(board).getByRole("button", {
      name: "1 older session",
    });
    expect(toggle).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(toggle);
    expect(within(board).getByText("Historical session #3")).toBeInTheDocument();
  });

  it("sends session_id when clicking a Claude session and prefer_desktop when clicking Focus Claude Desktop", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(
        new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );

    try {
      const nowIso = new Date("2026-12-21T10:00:00Z").toISOString();
      const readySession: ClaudeSessionDTO = {
        session_id: "11111111-2222-3333-4444-555555555555",
        cwd: "/repos/auth",
        repo_name: "auth",
        git_branch: "dev",
        state: "READY",
        last_summary: "Webhook external_id check",
        updated_at: nowIso,
      };
      const state: CockpitStateSnapshot = {
        ...createSnapshotFixture(),
        claude_sessions: [readySession],
        up_next: [],
        workstreams: [],
      };

      render(
        <SidebarApp
          variant="workspace"
          activeTab="workstreams"
          onSelectTab={vi.fn()}
          state={state}
          connected={true}
          actions={createMockActions()}
          embedded
        />,
      );

      const agents = screen.getByRole("region", { name: "Agents" });
      fireEvent.click(
        within(agents).getByRole("button", {
          name: /^Webhook external_id check/i,
        }),
      );

      await waitFor(() => {
        expect(fetchSpy).toHaveBeenCalledWith(
          expect.stringContaining("/api/jump"),
          expect.objectContaining({
            method: "POST",
            body: expect.stringContaining(readySession.session_id),
          }),
        );
      });

      const firstBody = JSON.parse(String(fetchSpy.mock.calls[0][1]?.body));
      expect(firstBody.session_id).toBe(readySession.session_id);
      expect(firstBody.cwd).toBe("/repos/auth");
      expect(firstBody.prefer_desktop).toBeUndefined();

      fireEvent.click(
        within(agents).getByRole("button", {
          name: "Focus Claude Desktop for Webhook external_id check",
        }),
      );

      await waitFor(() => {
        expect(fetchSpy).toHaveBeenCalledTimes(2);
      });

      const secondBody = JSON.parse(String(fetchSpy.mock.calls[1][1]?.body));
      expect(secondBody.session_id).toBe(readySession.session_id);
      expect(secondBody.cwd).toBe("/repos/auth");
      expect(secondBody.prefer_desktop).toBe(true);
    } finally {
      fetchSpy.mockRestore();
    }
  });

  it("triggers completeSession and dismissSession from workspace Agents, HUD ClaudeSessionsStrip, and WorkstreamsBoard", async () => {
    const nowIso = new Date("2026-12-21T11:00:00Z").toISOString();
    const waitingSession: ClaudeSessionDTO = {
      session_id: "sess-ui-wait",
      workstream_id: "ws-ui-1",
      cwd: "/repos/auth",
      repo_name: "auth",
      git_branch: "dev",
      state: "WAITING_INPUT",
      last_summary: "Webhook 422 question",
      updated_at: nowIso,
    };
    const idleSession: ClaudeSessionDTO = {
      session_id: "sess-ui-idle",
      workstream_id: "ws-ui-1",
      cwd: "/repos/auth",
      repo_name: "auth",
      git_branch: "dev",
      state: "IDLE",
      last_summary: "Old unrelated check",
      updated_at: nowIso,
    };
    const ws: WorkstreamDTO = {
      id: "ws-ui-1",
      title: "PAY-1094 Webhook collisions",
      jira_key: "PAY-1094",
      jira_status: "In Progress",
      is_pinned_focus: false,
      is_stale: false,
      priority_tier: "critical",
      priority_score: 340,
      updated_at: nowIso,
      active_item_count: 0,
      sessions: [waitingSession, idleSession],
      items: [],
    };
    const state: CockpitStateSnapshot = {
      ...createSnapshotFixture(),
      claude_sessions: [waitingSession, idleSession],
      up_next: [],
      held_items: [],
      snoozed_items: [],
      waiting_reply_items: [],
      workstreams: [ws],
    };

    // 1. Workspace sidebar Agents
    const wsActions = createMockActions();
    const { unmount: unmountWs } = render(
      <SidebarApp
        variant="workspace"
        activeTab="workstreams"
        onSelectTab={vi.fn()}
        state={state}
        connected={true}
        actions={wsActions}
        embedded
      />,
    );
    const agents = screen.getByRole("region", { name: "Agents" });
    fireEvent.click(
      within(agents).getByRole("button", {
        name: "Complete session Webhook 422 question",
      }),
    );
    await waitFor(() => {
      expect(wsActions.completeSession).toHaveBeenCalledWith("sess-ui-wait");
    });
    fireEvent.click(
      within(agents).getByRole("button", {
        name: "Remove session Webhook 422 question",
      }),
    );
    await waitFor(() => {
      expect(wsActions.dismissSession).toHaveBeenCalledWith("sess-ui-wait");
    });
    unmountWs();

    // 2. HUD ClaudeSessionsStrip
    const hudActions = createMockActions();
    const { unmount: unmountHud } = render(
      <SidebarApp
        state={state}
        connected={true}
        actions={hudActions}
        embedded
      />,
    );
    const hudAgents = screen.getByRole("region", {
      name: "Claude agent sessions",
    });
    fireEvent.click(
      within(hudAgents).getByRole("button", {
        name: "Complete session Webhook 422 question",
      }),
    );
    await waitFor(() => {
      expect(hudActions.completeSession).toHaveBeenCalledWith("sess-ui-wait");
    });
    fireEvent.click(
      within(hudAgents).getByRole("button", {
        name: "Remove session Webhook 422 question",
      }),
    );
    await waitFor(() => {
      expect(hudActions.dismissSession).toHaveBeenCalledWith("sess-ui-wait");
    });
    unmountHud();

    // 3. WorkstreamsBoard (Complete hidden on IDLE row, Remove shown on both)
    const boardActions = createMockActions();
    render(<RadarApp state={state} connected={true} actions={boardActions} />);
    const board = screen.getByRole("region", { name: "Workstreams board" });
    expect(
      within(board).queryByRole("button", {
        name: "Complete session Old unrelated check",
      }),
    ).not.toBeInTheDocument();
    fireEvent.click(
      within(board).getByRole("button", {
        name: "Complete session Webhook 422 question",
      }),
    );
    await waitFor(() => {
      expect(boardActions.completeSession).toHaveBeenCalledWith("sess-ui-wait");
    });
    fireEvent.click(
      within(board).getByRole("button", {
        name: "Remove session Old unrelated check",
      }),
    );
    await waitFor(() => {
      expect(boardActions.dismissSession).toHaveBeenCalledWith("sess-ui-idle");
    });
  });
});
