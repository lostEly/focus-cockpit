import { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertCircle,
  BellOff,
  BellRing,
  BookOpen,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  Clock,
  Compass,
  Copy,
  CornerDownRight,
  FileCode2,
  FileDiff,
  Flag,
  Focus,
  GitBranch,
  GitPullRequest,
  Hourglass,
  Inbox,
  Layers,
  MoveRight,
  PauseCircle,
  Pencil,
  Pin,
  PinOff,
  RefreshCw,
  RotateCcw,
  ScanSearch,
  Search,
  Terminal,
  Trash2,
  UserRound,
  Users,
  VolumeX,
  X,
} from "lucide-react";
import { formatRelativeAge } from "../../lib/api";
import type {
  AttentionItemDTO,
  ClaudeSessionDTO,
  CockpitActions,
  CockpitStateSnapshot,
  EffortBucket,
  ItemCategory,
  SnoozePreset,
  SourceHealthStatus,
  WorkstreamDTO,
} from "../../types/cockpit";
import { jiraUrl, prLabelFromUrl } from "../sampleData";
import type { SampleThemeConfig } from "../themes";
import {
  buildTerminalHref,
  formatTerminalLabel,
  getSampleSourceLabel,
  HyperlinkText,
  SampleEffortTag,
  SampleModeToggle,
  SampleSnoozeMenu,
  ScoreChip,
  shortSourceContext,
  SourceTag,
  WorkstreamTag,
} from "./SamplePrimitives";

export interface SampleRadarProps {
  state: CockpitStateSnapshot;
  connected: boolean;
  theme: SampleThemeConfig;
  actions: CockpitActions;
  highlightedWorkstreamId?: string | null;
  onSelectWorkstream?: (wsId: string | null) => void;
  onOpenLink: (href: string, label?: string) => void;
}

type RadarTab = "workstreams" | "inbox" | "held" | "muted" | "ledger";
type WorkstreamFilter = "ALL" | "FOCUS" | "ATTENTION" | "STALE";
type InboxFilter = "ALL" | EffortBucket | "HELD";
type LedgerTimeframe = "TODAY" | "WEEK" | "ALL";

const CATEGORY_LABEL: Record<ItemCategory, string> = {
  AGENT_BLOCKED: "Agent unblocked",
  PROD_INCIDENT: "Incident",
  DIRECT_ASK: "Direct ask",
  TEAM_ASK_UNCLAIMED: "Team ask",
  PR_ACTION: "PR action",
  PR_REVIEW_REQUEST: "PR review",
  PLANNED_TICKET: "Planned ticket",
  FYI_MUTED: "FYI muted",
};

const HEALTH_TONE: Record<SourceHealthStatus, "ok" | "warn" | "danger" | "neutral"> = {
  ok: "ok",
  degraded: "warn",
  error: "danger",
  unconfigured: "neutral",
};

function prToneKey(status?: string | null): "danger" | "ok" | "warn" {
  if (!status) return "warn";
  const lower = status.toLowerCase();
  if (
    lower.includes("fail") ||
    lower.includes("error") ||
    lower.includes("changes") ||
    lower.includes("conflict")
  ) {
    return "danger";
  }
  if (
    lower.includes("approv") ||
    lower.includes("merg") ||
    lower.includes("pass") ||
    lower.includes("green")
  ) {
    return "ok";
  }
  return "warn";
}

function workstreamNeedsAttention(ws: WorkstreamDTO): boolean {
  const status = (ws.pr_status ?? "").toLowerCase();
  if (status.includes("fail") || status.includes("changes") || status.includes("error")) {
    return true;
  }
  if (
    ws.sessions.some(
      (s) => s.state === "WAITING_APPROVAL" || s.state === "WAITING_INPUT",
    )
  ) {
    return true;
  }
  return ws.items.some(
    (i) =>
      i.status !== "resolved" &&
      (i.category === "PROD_INCIDENT" || i.category === "AGENT_BLOCKED"),
  );
}

function getWorkstreamTone(
  ws: WorkstreamDTO | undefined,
  activeFocusId?: string | null,
): "focus" | "danger" | "warn" | "neutral" {
  if (!ws) return "neutral";
  if (activeFocusId && ws.id === activeFocusId) return "focus";
  if (ws.is_stale) return "warn";
  const status = (ws.pr_status ?? "").toLowerCase();
  if (status.includes("fail") || status.includes("changes")) return "danger";
  return "neutral";
}

function copyText(text: string): Promise<void> {
  if (navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text);
  }
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  textarea.select();
  document.execCommand("copy");
  document.body.removeChild(textarea);
  return Promise.resolve();
}

function formatLedgerTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export function SampleRadar({
  state,
  connected,
  theme,
  actions,
  highlightedWorkstreamId,
  onSelectWorkstream,
  onOpenLink,
}: SampleRadarProps) {
  const [activeTab, setActiveTab] = useState<RadarTab>("workstreams");
  const [searchQuery, setSearchQuery] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [healthOpen, setHealthOpen] = useState(false);
  const [priorityOpen, setPriorityOpen] = useState(false);
  const [syncing, setSyncing] = useState(false);

  const searchRef = useRef<HTMLDivElement | null>(null);
  const healthRef = useRef<HTMLDivElement | null>(null);
  const priorityRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (highlightedWorkstreamId) {
      setActiveTab("workstreams");
    }
  }, [highlightedWorkstreamId]);

  useEffect(() => {
    const onPointerDown = (e: PointerEvent) => {
      const target = e.target as Node;
      if (searchRef.current && !searchRef.current.contains(target)) {
        setSearchOpen(false);
      }
      if (healthRef.current && !healthRef.current.contains(target)) {
        setHealthOpen(false);
      }
      if (priorityRef.current && !priorityRef.current.contains(target)) {
        setPriorityOpen(false);
      }
    };
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, []);

  const wsById = useMemo(() => {
    const map = new Map<string, WorkstreamDTO>();
    for (const ws of state.workstreams) map.set(ws.id, ws);
    return map;
  }, [state.workstreams]);

  const sessionByWorkstream = useMemo(() => {
    const map = new Map<string, ClaudeSessionDTO>();
    for (const s of state.claude_sessions) {
      if (s.workstream_id && !map.has(s.workstream_id)) {
        map.set(s.workstream_id, s);
      }
    }
    return map;
  }, [state.claude_sessions]);

  const allItems = useMemo(() => {
    const seen = new Set<string>();
    const list: AttentionItemDTO[] = [];
    for (const item of [
      ...state.up_next,
      ...state.held_items,
      ...state.snoozed_items,
      ...state.waiting_reply_items,
      ...state.muted_items,
    ]) {
      if (!seen.has(item.id)) {
        seen.add(item.id);
        list.push(item);
      }
    }
    return list;
  }, [
    state.up_next,
    state.held_items,
    state.snoozed_items,
    state.waiting_reply_items,
    state.muted_items,
  ]);

  const searchMatches = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return { items: [], ledger: [] };
    return {
      items: allItems.filter(
        (i) =>
          i.imperative_summary.toLowerCase().includes(q) ||
          (i.sender ?? "").toLowerCase().includes(q) ||
          (i.channel_or_context ?? "").toLowerCase().includes(q) ||
          (i.workstream_title ?? "").toLowerCase().includes(q),
      ),
      ledger: state.shadow_ledger.filter((e) =>
        e.summary.toLowerCase().includes(q),
      ),
    };
  }, [searchQuery, allItems, state.shadow_ledger]);

  const inboxCount = useMemo(() => {
    const ids = new Set<string>();
    for (const item of [...state.up_next, ...state.held_items]) {
      if (
        item.category === "DIRECT_ASK" ||
        item.category === "TEAM_ASK_UNCLAIMED"
      ) {
        ids.add(item.id);
      }
    }
    return ids.size;
  }, [state.up_next, state.held_items]);

  const heldAndSnoozedCount = state.held_items.length + state.snoozed_items.length;
  const okHealthCount = state.source_health.filter((s) => s.status === "ok").length;
  const hasDegraded = state.source_health.some(
    (s) => s.status === "degraded" || s.status === "error",
  );
  const isBorderless = theme.cardVariant === "borderless";

  const tabs: Array<{
    id: RadarTab;
    label: string;
    count: number;
    icon: typeof Layers;
  }> = [
    {
      id: "workstreams",
      label: "Workstreams",
      count: state.workstreams.length,
      icon: Layers,
    },
    {
      id: "inbox",
      label: "Knowledge Inbox",
      count: inboxCount,
      icon: Inbox,
    },
    {
      id: "held",
      label: "Held & Snoozed",
      count: heldAndSnoozedCount,
      icon: Clock,
    },
    {
      id: "muted",
      label: "Muted Noise",
      count: state.muted_items.length,
      icon: VolumeX,
    },
    {
      id: "ledger",
      label: "Shadow Ledger",
      count: state.shadow_ledger.length,
      icon: BookOpen,
    },
  ];

  const handleSync = async () => {
    setSyncing(true);
    try {
      await actions.triggerSync();
    } finally {
      window.setTimeout(() => setSyncing(false), 450);
    }
  };

  return (
    <div
      className="flex h-full min-w-0 flex-col"
      style={{
        backgroundColor: theme.colors.canvas,
        color: theme.colors.primary,
      }}
    >
      {/* Top Bar */}
      <header
        className="shrink-0"
        style={{
          backgroundColor: theme.colors.header,
          borderBottom: `1px solid ${theme.colors.divider}`,
        }}
      >
        <div className="flex flex-wrap items-center justify-between gap-3 px-6 py-3">
          <div className="flex min-w-0 flex-1 items-center gap-4">
            <div className="flex shrink-0 items-center gap-2">
              <Compass
                size={18}
                strokeWidth={2}
                style={{ color: theme.colors.link }}
                aria-hidden="true"
              />
              <span className="text-[15px] font-semibold tracking-[-0.02em]">
                Radar
              </span>
              <span
                title={connected ? "Live WebSocket connected" : "Sample dataset"}
                className="h-2 w-2 rounded-full"
                style={{
                  backgroundColor: connected
                    ? theme.colors.ok.text
                    : theme.colors.warn.text,
                }}
              />
            </div>

            {/* Search */}
            <div ref={searchRef} className="relative w-full max-w-[360px] min-w-[180px]">
              <div
                className="flex h-9 items-center gap-2 px-3 transition-colors"
                style={{
                  backgroundColor: isBorderless ? theme.colors.card : theme.colors.inset,
                  border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
                  borderRadius: theme.radius.control,
                }}
              >
                <Search
                  size={14}
                  strokeWidth={1.9}
                  style={{ color: theme.colors.muted }}
                  aria-hidden="true"
                />
                <input
                  type="text"
                  value={searchQuery}
                  onFocus={() => {
                    if (searchQuery.trim()) setSearchOpen(true);
                  }}
                  onChange={(e) => {
                    setSearchQuery(e.target.value);
                    setSearchOpen(true);
                  }}
                  placeholder="Search workstreams, asks, or ledger…"
                  aria-label="Search cockpit items"
                  className="w-full bg-transparent text-[12.5px] focus:outline-none"
                  style={{ color: theme.colors.primary }}
                />
                {searchQuery ? (
                  <button
                    type="button"
                    aria-label="Clear search"
                    onClick={() => {
                      setSearchQuery("");
                      setSearchOpen(false);
                    }}
                    style={{ color: theme.colors.muted }}
                  >
                    <X size={13} />
                  </button>
                ) : null}
              </div>

              {searchOpen && searchQuery.trim() ? (
                <div
                  role="listbox"
                  aria-label="Search results"
                  className="absolute left-0 right-0 top-full z-50 mt-1.5 max-h-[340px] overflow-y-auto p-1.5"
                  style={{
                    backgroundColor: isBorderless ? theme.colors.canvas : theme.colors.card,
                    border: `1px solid ${theme.colors.borderStrong}`,
                    borderRadius: theme.radius.card,
                    boxShadow: theme.shadow.popover,
                  }}
                >
                  {searchMatches.items.length === 0 &&
                  searchMatches.ledger.length === 0 ? (
                    <p
                      className="px-3 py-4 text-center text-[12px]"
                      style={{ color: theme.colors.muted }}
                    >
                      No matches for &ldquo;{searchQuery.trim()}&rdquo;
                    </p>
                  ) : (
                    <div className="space-y-1">
                      {searchMatches.items.map((item) => {
                        const isClaude = item.source === "claude";
                        const sess = item.workstream_id
                          ? sessionByWorkstream.get(item.workstream_id)
                          : undefined;
                        const href = isClaude
                          ? buildTerminalHref(sess?.terminal_target, sess?.cwd)
                          : item.deep_link;
                        return (
                          <div
                            key={item.id}
                            className="sample-hover-bg flex flex-col gap-1 px-2.5 py-2"
                            style={{ borderRadius: theme.radius.control }}
                          >
                            <div className="flex items-center gap-2">
                              <SourceTag
                                source={item.source}
                                theme={theme}
                                context={shortSourceContext(
                                  item,
                                  isClaude
                                    ? formatTerminalLabel(sess?.terminal_target)
                                    : null,
                                )}
                              />
                              <span
                                className="text-[11px]"
                                style={{ color: theme.colors.muted }}
                              >
                                {item.status}
                              </span>
                            </div>
                            <div className="text-[12.5px]">
                              <HyperlinkText
                                href={href}
                                label={item.imperative_summary}
                                linkKind={isClaude ? "terminal" : "external"}
                                tier="primary"
                                onOpenLink={(h, lbl) => {
                                  setSearchOpen(false);
                                  onOpenLink(h, lbl);
                                }}
                                iconSize={11.5}
                              >
                                {item.imperative_summary}
                              </HyperlinkText>
                            </div>
                          </div>
                        );
                      })}
                      {searchMatches.ledger.map((entry) => (
                        <div
                          key={entry.id}
                          className="sample-hover-bg flex flex-col gap-1 px-2.5 py-2"
                          style={{ borderRadius: theme.radius.control }}
                        >
                          <div className="flex items-center gap-2">
                            <SourceTag source={entry.source} theme={theme} />
                            <span
                              className="text-[11px]"
                              style={{ color: theme.colors.muted }}
                            >
                              Shadow ledger
                            </span>
                          </div>
                          <div className="text-[12.5px]">
                            <HyperlinkText
                              href={entry.deep_link}
                              label={entry.summary}
                              tier="primary"
                              onOpenLink={(h, lbl) => {
                                setSearchOpen(false);
                                onOpenLink(h, lbl);
                              }}
                              iconSize={11.5}
                            >
                              {entry.summary}
                            </HyperlinkText>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ) : null}
            </div>
          </div>

          {/* Right Controls */}
          <div className="flex flex-wrap items-center gap-2">
            <SampleModeToggle
              mode={state.operating_mode}
              theme={theme}
              size="md"
              onChange={(mode) => {
                void actions.setMode(mode);
              }}
            />

            <button
              type="button"
              aria-pressed={Boolean(state.on_duty)}
              onClick={() =>
                void actions.setOnDutyMode(state.on_duty ? "off" : "on")
              }
              className="sample-hover-bg inline-flex h-9 items-center gap-1.5 px-3 text-[12px] font-medium"
              style={{
                borderRadius: theme.radius.control,
                backgroundColor: state.on_duty
                  ? theme.colors.warn.bg
                  : isBorderless
                    ? theme.colors.card
                    : theme.colors.inset,
                border: isBorderless
                  ? "none"
                  : `1px solid ${state.on_duty ? theme.colors.warn.border : theme.colors.border}`,
                color: state.on_duty
                  ? theme.colors.warn.text
                  : theme.colors.secondary,
              }}
            >
              {state.on_duty ? (
                <BellRing size={13.5} strokeWidth={1.9} />
              ) : (
                <BellOff size={13.5} strokeWidth={1.9} />
              )}
              <span>{state.on_duty ? "On duty" : "Off duty"}</span>
            </button>

            {/* Priority people */}
            <div ref={priorityRef} className="relative">
              <button
                type="button"
                aria-expanded={priorityOpen}
                onClick={() => {
                  setPriorityOpen((v) => !v);
                  setHealthOpen(false);
                }}
                className="sample-hover-bg inline-flex h-9 items-center gap-1.5 px-3 text-[12px] font-medium"
                style={{
                  borderRadius: theme.radius.control,
                  backgroundColor: isBorderless ? theme.colors.card : theme.colors.inset,
                  border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
                  color: theme.colors.secondary,
                }}
              >
                <Users size={13.5} strokeWidth={1.9} />
                <span>Priority</span>
                <span
                  className="px-1.5 py-0.5 text-[11px] font-semibold leading-none tabular-nums"
                  style={{
                    backgroundColor: theme.colors.focus.bg,
                    color: theme.colors.focus.text,
                    borderRadius: theme.radius.pill,
                  }}
                >
                  {(state.priority_people ?? []).length}
                </span>
              </button>

              {priorityOpen ? (
                <div
                  role="dialog"
                  aria-label="Priority people"
                  className="absolute right-0 top-full z-50 mt-1.5 w-[280px] p-3.5"
                  style={{
                    backgroundColor: isBorderless ? theme.colors.canvas : theme.colors.card,
                    border: `1px solid ${theme.colors.borderStrong}`,
                    borderRadius: theme.radius.card,
                    boxShadow: theme.shadow.popover,
                  }}
                >
                  <p className="text-[12.5px] font-semibold">Priority people</p>
                  <p
                    className="mt-1 text-[11.5px] leading-snug"
                    style={{ color: theme.colors.muted }}
                  >
                    Direct asks from these people stay visible longer in triage.
                  </p>
                  <div className="mt-3 flex flex-wrap gap-1.5">
                    {(state.priority_people ?? []).map((person) => (
                      <span
                        key={person}
                        className="inline-flex items-center gap-1 px-2 py-1 text-[11.5px] font-medium"
                        style={{
                          backgroundColor: theme.colors.focus.bg,
                          color: theme.colors.focus.text,
                          borderRadius: theme.radius.pill,
                        }}
                      >
                        <UserRound size={11} strokeWidth={1.9} />
                        {person}
                      </span>
                    ))}
                  </div>
                </div>
              ) : null}
            </div>

            {/* Source health */}
            <div ref={healthRef} className="relative">
              <button
                type="button"
                aria-expanded={healthOpen}
                onClick={() => {
                  setHealthOpen((v) => !v);
                  setPriorityOpen(false);
                }}
                className="sample-hover-bg inline-flex h-9 items-center gap-1.5 px-3 text-[12px] font-medium tabular-nums"
                style={{
                  borderRadius: theme.radius.control,
                  backgroundColor: isBorderless ? theme.colors.card : theme.colors.inset,
                  border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
                  color: hasDegraded ? theme.colors.warn.text : theme.colors.secondary,
                }}
              >
                <Activity size={13.5} strokeWidth={1.9} />
                <span>
                  {okHealthCount}/{state.source_health.length}
                </span>
              </button>

              {healthOpen ? (
                <div
                  role="dialog"
                  aria-label="Source health"
                  className="absolute right-0 top-full z-50 mt-1.5 w-[290px] p-2"
                  style={{
                    backgroundColor: isBorderless ? theme.colors.canvas : theme.colors.card,
                    border: `1px solid ${theme.colors.borderStrong}`,
                    borderRadius: theme.radius.card,
                    boxShadow: theme.shadow.popover,
                  }}
                >
                  {state.source_health.map((src) => {
                    const tone = theme.colors[HEALTH_TONE[src.status] ?? "neutral"];
                    return (
                      <div
                        key={src.name}
                        className="flex items-start justify-between gap-2 px-2.5 py-2"
                      >
                        <div className="min-w-0">
                          <p className="text-[12px] font-semibold capitalize">
                            {src.name}
                          </p>
                          <p
                            className="text-[11px]"
                            style={{ color: theme.colors.muted }}
                          >
                            {src.detail}
                          </p>
                        </div>
                        <span
                          className="shrink-0 px-1.5 py-0.5 text-[10.5px] font-medium capitalize"
                          style={{
                            backgroundColor: tone.bg,
                            color: tone.text,
                            borderRadius: theme.radius.pill,
                          }}
                        >
                          {src.status}
                        </span>
                      </div>
                    );
                  })}
                </div>
              ) : null}
            </div>

            <button
              type="button"
              onClick={() => void handleSync()}
              className="sample-hover-bg inline-flex h-9 items-center gap-1.5 px-3 text-[12px] font-medium"
              style={{
                borderRadius: theme.radius.control,
                backgroundColor: isBorderless ? theme.colors.card : theme.colors.inset,
                border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
                color: theme.colors.primary,
              }}
            >
              <RefreshCw
                size={13}
                strokeWidth={1.9}
                className={syncing ? "animate-spin" : ""}
              />
              <span>Sync</span>
            </button>
          </div>
        </div>

        {/* Tab Bar */}
        <nav
          aria-label="Sample Radar views"
          className="flex items-center gap-1 overflow-x-auto px-6"
        >
          {tabs.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                aria-current={active ? "page" : undefined}
                onClick={() => setActiveTab(tab.id)}
                className="relative inline-flex shrink-0 items-center gap-2 px-3 py-2.5 text-[13px] font-medium transition-colors"
                style={{
                  color: active ? theme.colors.primary : theme.colors.muted,
                }}
              >
                <Icon
                  size={14}
                  strokeWidth={active ? 2.1 : 1.85}
                  style={{
                    color: active ? theme.colors.link : theme.colors.muted,
                  }}
                  aria-hidden="true"
                />
                <span>{tab.label}</span>
                <span
                  className="px-1.5 py-0.5 text-[11px] font-medium leading-none tabular-nums"
                  style={{
                    backgroundColor: active
                      ? theme.colors.focus.bg
                      : theme.colors.pill,
                    color: active
                      ? theme.colors.focus.text
                      : theme.colors.secondary,
                    borderRadius: theme.radius.pill,
                  }}
                >
                  {tab.count}
                </span>
                {active ? (
                  <span
                    aria-hidden="true"
                    className="absolute bottom-0 left-3 right-3 h-[2px] rounded-t-full"
                    style={{ backgroundColor: theme.colors.link }}
                  />
                ) : null}
              </button>
            );
          })}
        </nav>
      </header>

      {/* Main Content */}
      <main className="flex-1 overflow-y-auto px-6 py-6">
        <div className="mx-auto max-w-[1180px]">
          {activeTab === "workstreams" ? (
            <SampleWorkstreamsView
              workstreams={state.workstreams}
              theme={theme}
              actions={actions}
              highlightedWorkstreamId={highlightedWorkstreamId}
              onClearHighlight={
                onSelectWorkstream ? () => onSelectWorkstream(null) : undefined
              }
              onOpenLink={onOpenLink}
            />
          ) : null}

          {activeTab === "inbox" ? (
            <SampleInboxView
              upNext={state.up_next}
              heldItems={state.held_items}
              waitingReplyItems={state.waiting_reply_items}
              wsById={wsById}
              activeFocusId={state.active_focus?.id}
              theme={theme}
              actions={actions}
              onSelectWorkstream={onSelectWorkstream}
              onOpenLink={onOpenLink}
            />
          ) : null}

          {activeTab === "held" ? (
            <SampleHeldView
              heldItems={state.held_items}
              snoozedItems={state.snoozed_items}
              wsById={wsById}
              activeFocusId={state.active_focus?.id}
              theme={theme}
              actions={actions}
              onSelectWorkstream={onSelectWorkstream}
              onOpenLink={onOpenLink}
            />
          ) : null}

          {activeTab === "muted" ? (
            <SampleMutedView
              mutedItems={state.muted_items}
              feedbackRules={state.feedback_rules}
              theme={theme}
              actions={actions}
              onOpenLink={onOpenLink}
            />
          ) : null}

          {activeTab === "ledger" ? (
            <SampleLedgerView
              entries={state.shadow_ledger}
              theme={theme}
              onOpenLink={onOpenLink}
            />
          ) : null}
        </div>
      </main>
    </div>
  );
}

/* ── Workstreams View ─────────────────────────────────────────────────────── */

function WorkstreamAgentStrip({
  session,
  theme,
  onOpenLink,
}: {
  session: ClaudeSessionDTO;
  theme: SampleThemeConfig;
  onOpenLink: (href: string, label?: string) => void;
}) {
  const toneKey =
    session.state === "WAITING_APPROVAL"
      ? "warn"
      : session.state === "RUNNING"
        ? "ok"
        : session.state === "WAITING_INPUT"
          ? "focus"
          : "neutral";
  const label =
    session.state === "WAITING_APPROVAL"
      ? "Waiting approval"
      : session.state === "RUNNING"
        ? "Running"
        : session.state === "WAITING_INPUT"
          ? "Waiting input"
          : "Idle";
  const tone = theme.colors[toneKey];
  const termLabel = formatTerminalLabel(session.terminal_target);
  const terminalHref = buildTerminalHref(session.terminal_target, session.cwd);
  const isBorderless = theme.cardVariant === "borderless";

  return (
    <div
      className="flex flex-wrap items-start justify-between gap-2.5 px-3 py-2.5"
      style={{
        backgroundColor: theme.colors.inset,
        border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
        borderRadius: theme.radius.control,
      }}
    >
      <div className="min-w-0 flex-1 space-y-1">
        <div className="flex flex-wrap items-center gap-2 text-[11.5px]">
          <span
            className="inline-flex items-center gap-1 font-semibold"
            style={{ color: theme.colors.terminal }}
          >
            <Terminal size={12} strokeWidth={2} aria-hidden="true" />
            <span>{session.repo_name}</span>
          </span>
          <span
            className="inline-flex items-center gap-1 px-1.5 py-0.5 text-[10.5px] font-medium leading-none"
            style={{
              backgroundColor: tone.bg,
              color: tone.text,
              borderRadius: theme.radius.pill,
            }}
          >
            {session.state === "WAITING_APPROVAL" ? (
              <PauseCircle size={10} strokeWidth={2} aria-hidden="true" />
            ) : null}
            {label}
          </span>
          {session.diff_stat ? (
            <span
              className="inline-flex items-center gap-0.5 text-[10.5px] tabular-nums"
              style={{ color: theme.colors.muted }}
            >
              <FileDiff size={10.5} strokeWidth={1.8} />
              {session.diff_stat}
            </span>
          ) : null}
        </div>
        {session.last_summary ? (
          <p
            className="line-clamp-1 text-[11.5px]"
            style={{ color: theme.colors.secondary }}
            title={session.last_summary}
          >
            {session.last_summary}
          </p>
        ) : null}
      </div>

      <div className="shrink-0 text-[11.5px]">
        <HyperlinkText
          href={terminalHref}
          label={`Focused ${termLabel} — ${session.repo_name}`}
          linkKind="terminal"
          iconSize={11}
          onOpenLink={onOpenLink}
        >
          Focus {termLabel}
        </HyperlinkText>
      </div>
    </div>
  );
}

function SampleWorkstreamCard({
  ws,
  theme,
  actions,
  highlighted,
  onOpenLink,
}: {
  ws: WorkstreamDTO;
  theme: SampleThemeConfig;
  actions: CockpitActions;
  highlighted?: boolean;
  onOpenLink: (href: string, label?: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(ws.breadcrumb ?? "");
  const inputRef = useRef<HTMLInputElement | null>(null);
  const isBorderless = theme.cardVariant === "borderless";

  useEffect(() => {
    if (!editing) setDraft(ws.breadcrumb ?? "");
  }, [ws.breadcrumb, editing]);

  useEffect(() => {
    if (editing) {
      inputRef.current?.focus();
      inputRef.current?.select();
    }
  }, [editing]);

  const commit = async () => {
    setEditing(false);
    const trimmed = draft.trim();
    if (trimmed === (ws.breadcrumb ?? "").trim()) return;
    await actions.updateWorkstream(ws.id, { breadcrumb: trimmed || null });
  };

  const openItems = ws.items.filter((i) => i.status !== "resolved");
  const titleHref = ws.pr_url || (ws.jira_key ? jiraUrl(ws.jira_key) : null);
  const prTone = theme.colors[prToneKey(ws.pr_status)];
  const primarySession = ws.sessions[0] ?? null;

  return (
    <article
      data-workstream-id={ws.id}
      className="sample-card-surface flex flex-col p-5"
      style={{
        backgroundColor: theme.colors.card,
        border: isBorderless
          ? highlighted
            ? `1.5px solid ${theme.colors.link}`
            : "none"
          : `1px solid ${highlighted ? theme.colors.link : theme.colors.border}`,
        borderRadius: theme.radius.card,
        boxShadow: highlighted
          ? `0 0 0 2px ${theme.colors.focus.bg}, ${theme.shadow.card}`
          : theme.shadow.card,
      }}
    >
      {/* Card Header */}
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            {ws.jira_key ? (
              <HyperlinkText
                href={jiraUrl(ws.jira_key)}
                label={ws.jira_key}
                onOpenLink={onOpenLink}
                variant="code"
                tier="reference"
                iconSize={11.5}
                className="text-[12px]"
              >
                {ws.jira_key}
              </HyperlinkText>
            ) : null}

            {ws.is_pinned_focus ? (
              <span
                className="inline-flex items-center gap-1 px-2 py-0.5 text-[11px] font-medium leading-none"
                style={{
                  backgroundColor: theme.colors.focus.bg,
                  color: theme.colors.focus.text,
                  borderRadius: theme.radius.pill,
                }}
              >
                <Focus size={11} strokeWidth={2} aria-hidden="true" />
                Active focus
              </span>
            ) : null}

            {ws.is_stale ? (
              <span
                className="inline-flex items-center gap-1 px-2 py-0.5 text-[11px] font-medium leading-none"
                style={{
                  backgroundColor: theme.colors.warn.bg,
                  color: theme.colors.warn.text,
                  borderRadius: theme.radius.pill,
                }}
              >
                <AlertCircle size={11} strokeWidth={2} aria-hidden="true" />
                Stale &gt;3h
              </span>
            ) : null}
          </div>

          <h3 className="mt-2 text-[15.5px] leading-snug tracking-[-0.015em]">
            <HyperlinkText
              href={titleHref}
              label={ws.title}
              onOpenLink={onOpenLink}
              variant="title"
              tier="primary"
              iconSize={13.5}
            >
              {ws.title}
            </HyperlinkText>
          </h3>
        </div>

        <button
          type="button"
          onClick={() => void actions.pinWorkstream(ws.id)}
          aria-pressed={ws.is_pinned_focus}
          className="sample-hover-bg inline-flex h-8 shrink-0 items-center gap-1.5 px-2.5 text-[12px] font-medium"
          style={{
            borderRadius: theme.radius.control,
            backgroundColor: ws.is_pinned_focus
              ? theme.colors.focus.bg
              : isBorderless
                ? theme.colors.canvas
                : theme.colors.inset,
            border: isBorderless
              ? "none"
              : `1px solid ${ws.is_pinned_focus ? theme.colors.focus.border : theme.colors.border}`,
            color: ws.is_pinned_focus
              ? theme.colors.focus.text
              : theme.colors.secondary,
          }}
        >
          {ws.is_pinned_focus ? (
            <>
              <PinOff size={12.5} strokeWidth={1.9} />
              <span>Pinned</span>
            </>
          ) : (
            <>
              <Pin size={12.5} strokeWidth={1.9} />
              <span>Pin focus</span>
            </>
          )}
        </button>
      </div>

      {/* Stale safeguard callout */}
      {ws.is_stale ? (
        <div
          className="mt-3.5 flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-[11.5px]"
          style={{
            backgroundColor: theme.colors.warn.bg,
            border: isBorderless
              ? "none"
              : `1px solid ${theme.colors.warn.border}`,
            borderRadius: theme.radius.control,
            color: theme.colors.warn.text,
          }}
        >
          <span className="inline-flex min-w-0 items-center gap-1.5">
            <AlertCircle size={13} strokeWidth={2} className="shrink-0" />
            <span>
              Idle {formatRelativeAge(ws.updated_at)}
              {ws.uncommitted_diff_stat
                ? ` with uncommitted changes (${ws.uncommitted_diff_stat})`
                : ""}
            </span>
          </span>
          {primarySession ? (
            <HyperlinkText
              href={buildTerminalHref(
                primarySession.terminal_target,
                primarySession.cwd,
              )}
              label={`Focused ${formatTerminalLabel(primarySession.terminal_target)} — ${primarySession.repo_name}`}
              linkKind="terminal"
              iconSize={11}
              onOpenLink={onOpenLink}
              className="shrink-0 text-[11.5px]"
            >
              Open {formatTerminalLabel(primarySession.terminal_target)}
            </HyperlinkText>
          ) : null}
        </div>
      ) : null}

      {/* Zone 1: Code & Delivery */}
      <div
        className="mt-3.5 flex flex-wrap items-center gap-x-3.5 gap-y-2 text-[12px]"
        style={{ color: theme.colors.secondary }}
      >
        {ws.git_branch ? (
          <span className="inline-flex max-w-full items-center gap-1.5">
            <GitBranch
              size={12.5}
              strokeWidth={1.8}
              style={{ color: theme.colors.muted }}
            />
            <span className="truncate">{ws.git_branch}</span>
          </span>
        ) : null}

        {ws.pr_url ? (
          <span className="inline-flex items-center gap-1.5">
            <GitPullRequest
              size={12.5}
              strokeWidth={1.8}
              style={{ color: theme.colors.muted }}
            />
            <HyperlinkText
              href={ws.pr_url}
              label={prLabelFromUrl(ws.pr_url)}
              tier="reference"
              onOpenLink={onOpenLink}
              iconSize={11.5}
            >
              {prLabelFromUrl(ws.pr_url)}
            </HyperlinkText>
          </span>
        ) : null}

        {ws.pr_status ? (
          <span
            className="inline-flex items-center px-2 py-0.5 text-[11px] font-medium leading-none"
            style={{
              backgroundColor: prTone.bg,
              color: prTone.text,
              borderRadius: theme.radius.pill,
            }}
          >
            {ws.pr_status}
          </span>
        ) : null}

        {!ws.is_stale && ws.uncommitted_diff_stat ? (
          <span
            className="inline-flex items-center gap-1 tabular-nums"
            style={{ color: theme.colors.muted }}
          >
            <FileDiff size={12} strokeWidth={1.8} />
            {ws.uncommitted_diff_stat}
          </span>
        ) : null}

        <span
          className="ml-auto inline-flex items-center gap-1 tabular-nums"
          style={{ color: theme.colors.muted }}
        >
          <Clock size={11.5} strokeWidth={1.8} />
          {formatRelativeAge(ws.updated_at)}
        </span>
      </div>

      {/* Zone 2: Linked Agent Session(s) */}
      {ws.sessions.length > 0 ? (
        <div className="mt-3.5 space-y-2">
          {ws.sessions.map((session) => (
            <WorkstreamAgentStrip
              key={session.session_id}
              session={session}
              theme={theme}
              onOpenLink={onOpenLink}
            />
          ))}
        </div>
      ) : null}

      {/* Next step breadcrumb */}
      <div
        className="mt-3 px-3 py-2"
        style={{
          backgroundColor: theme.colors.inset,
          borderRadius: theme.radius.control,
        }}
      >
        {editing ? (
          <div className="flex items-center gap-2">
            <input
              ref={inputRef}
              type="text"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onBlur={() => void commit()}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  void commit();
                } else if (e.key === "Escape") {
                  e.preventDefault();
                  setDraft(ws.breadcrumb ?? "");
                  setEditing(false);
                }
              }}
              aria-label={`Breadcrumb for ${ws.title}`}
              className="w-full bg-transparent text-[12px] focus:outline-none"
              style={{ color: theme.colors.primary }}
            />
            <button
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => void commit()}
              style={{ color: theme.colors.ok.text }}
              aria-label="Save breadcrumb"
            >
              <CircleCheck size={14} />
            </button>
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setEditing(true)}
            className="sample-hover-bg group -mx-1 flex w-[calc(100%+8px)] items-start gap-2 rounded-[6px] px-1 py-0.5 text-left text-[12px]"
            style={{ color: theme.colors.secondary }}
          >
            <CornerDownRight
              size={12.5}
              strokeWidth={1.85}
              className="mt-0.5 shrink-0"
              style={{ color: theme.colors.muted }}
            />
            <span className="min-w-0 flex-1 leading-snug">
              {ws.breadcrumb || "Add next step breadcrumb…"}
            </span>
            <Pencil
              size={11.5}
              strokeWidth={1.8}
              className="mt-0.5 shrink-0 opacity-0 transition-opacity group-hover:opacity-80"
              style={{ color: theme.colors.muted }}
            />
          </button>
        )}
      </div>

      {/* Zone 3: Related Threads & Alerts */}
      {openItems.length > 0 ? (
        <div
          className="mt-4 pt-3"
          style={{ borderTop: `1px solid ${theme.colors.divider}` }}
        >
          <p
            className="mb-2 text-[11px] font-medium"
            style={{ color: theme.colors.muted }}
          >
            Related items ({openItems.length})
          </p>
          <ul className="space-y-1.5">
            {openItems.map((item) => {
              const isClaude = item.source === "claude";
              const itemHref = isClaude
                ? buildTerminalHref(
                    primarySession?.terminal_target ?? "iterm2",
                    primarySession?.cwd ?? ws.repo_path,
                  )
                : item.deep_link;
              const context = shortSourceContext(
                item,
                isClaude
                  ? formatTerminalLabel(primarySession?.terminal_target)
                  : null,
              );

              return (
                <li
                  key={item.id}
                  className="sample-hover-bg -mx-1.5 flex flex-wrap items-center gap-2 rounded-[8px] px-1.5 py-1.5 text-[12px]"
                >
                  <SourceTag
                    source={item.source}
                    theme={theme}
                    context={context}
                    size="sm"
                  />
                  <div className="min-w-[140px] flex-1 truncate">
                    <HyperlinkText
                      href={itemHref}
                      label={
                        isClaude
                          ? `Focused ${formatTerminalLabel(primarySession?.terminal_target)} — ${ws.title}`
                          : item.imperative_summary
                      }
                      tier="primary"
                      linkKind={isClaude ? "terminal" : "external"}
                      onOpenLink={onOpenLink}
                      iconSize={11.5}
                    >
                      {item.imperative_summary}
                    </HyperlinkText>
                  </div>
                  <SampleEffortTag bucket={item.effort_bucket} theme={theme} />
                  <span
                    className="shrink-0 text-[11px] tabular-nums"
                    style={{ color: theme.colors.muted }}
                  >
                    {formatRelativeAge(item.created_at)}
                  </span>
                  <button
                    type="button"
                    aria-label={`Mark ${item.imperative_summary} done`}
                    title="Mark done"
                    onClick={() => void actions.resolveItem(item.id)}
                    className="sample-hover-bg inline-flex h-6 w-6 shrink-0 items-center justify-center opacity-70 hover:opacity-100"
                    style={{
                      color: theme.colors.ok.text,
                      borderRadius: theme.radius.control,
                    }}
                  >
                    <CircleCheck size={13.5} strokeWidth={1.9} />
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}
    </article>
  );
}

function SampleWorkstreamsView({
  workstreams,
  theme,
  actions,
  highlightedWorkstreamId,
  onClearHighlight,
  onOpenLink,
}: {
  workstreams: WorkstreamDTO[];
  theme: SampleThemeConfig;
  actions: CockpitActions;
  highlightedWorkstreamId?: string | null;
  onClearHighlight?: () => void;
  onOpenLink: (href: string, label?: string) => void;
}) {
  const [filter, setFilter] = useState<WorkstreamFilter>("ALL");
  const isBorderless = theme.cardVariant === "borderless";

  const counts = useMemo(() => {
    return {
      ALL: workstreams.length,
      FOCUS: workstreams.filter((w) => w.is_pinned_focus).length,
      ATTENTION: workstreams.filter(workstreamNeedsAttention).length,
      STALE: workstreams.filter((w) => w.is_stale).length,
    };
  }, [workstreams]);

  const sorted = useMemo(() => {
    const filtered = workstreams.filter((ws) => {
      if (filter === "FOCUS") return ws.is_pinned_focus;
      if (filter === "ATTENTION") return workstreamNeedsAttention(ws);
      if (filter === "STALE") return ws.is_stale;
      return true;
    });
    return [...filtered].sort((a, b) => {
      if (a.is_pinned_focus !== b.is_pinned_focus) return a.is_pinned_focus ? -1 : 1;
      if (a.is_stale !== b.is_stale) return a.is_stale ? -1 : 1;
      return Date.parse(b.updated_at) - Date.parse(a.updated_at);
    });
  }, [workstreams, filter]);

  const filters: Array<{ key: WorkstreamFilter; label: string; count: number }> = [
    { key: "ALL", label: "All", count: counts.ALL },
    { key: "FOCUS", label: "Active focus", count: counts.FOCUS },
    { key: "ATTENTION", label: "Needs attention", count: counts.ATTENTION },
    { key: "STALE", label: "Stale", count: counts.STALE },
  ];

  const highlightedWs = highlightedWorkstreamId
    ? workstreams.find((w) => w.id === highlightedWorkstreamId)
    : undefined;

  return (
    <section aria-label="Sample workstreams board" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2.5">
        <div
          role="group"
          aria-label="Filter workstreams"
          className="flex flex-wrap items-center gap-1.5"
        >
          {filters.map((f) => {
            const active = filter === f.key;
            return (
              <button
                key={f.key}
                type="button"
                aria-pressed={active}
                onClick={() => setFilter(f.key)}
                className="sample-hover-bg inline-flex items-center gap-1.5 px-3 py-1.5 text-[12px] font-medium"
                style={{
                  borderRadius: theme.radius.pill,
                  backgroundColor: active
                    ? theme.colors.focus.bg
                    : theme.colors.card,
                  border: isBorderless
                    ? "none"
                    : `1px solid ${active ? theme.colors.focus.border : theme.colors.border}`,
                  color: active ? theme.colors.focus.text : theme.colors.secondary,
                }}
              >
                <span>{f.label}</span>
                <span className="tabular-nums opacity-75">{f.count}</span>
              </button>
            );
          })}
        </div>

        {highlightedWs && onClearHighlight ? (
          <button
            type="button"
            onClick={onClearHighlight}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 text-[11.5px] font-medium"
            style={{
              backgroundColor: theme.colors.focus.bg,
              color: theme.colors.focus.text,
              borderRadius: theme.radius.pill,
            }}
          >
            <span>Highlighted {highlightedWs.jira_key || highlightedWs.title}</span>
            <X size={12} />
          </button>
        ) : (
          <span className="text-[11.5px]" style={{ color: theme.colors.muted }}>
            Amber links focus local terminals; blue links open web tools.
          </span>
        )}
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        {sorted.map((ws) => (
          <SampleWorkstreamCard
            key={ws.id}
            ws={ws}
            theme={theme}
            actions={actions}
            highlighted={highlightedWorkstreamId === ws.id}
            onOpenLink={onOpenLink}
          />
        ))}
      </div>
    </section>
  );
}

/* ── Knowledge Inbox View ─────────────────────────────────────────────────── */

function SampleInboxView({
  upNext,
  heldItems,
  waitingReplyItems,
  wsById,
  activeFocusId,
  theme,
  actions,
  onSelectWorkstream,
  onOpenLink,
}: {
  upNext: AttentionItemDTO[];
  heldItems: AttentionItemDTO[];
  waitingReplyItems: AttentionItemDTO[];
  wsById: Map<string, WorkstreamDTO>;
  activeFocusId?: string | null;
  theme: SampleThemeConfig;
  actions: CockpitActions;
  onSelectWorkstream?: (wsId: string) => void;
  onOpenLink: (href: string, label?: string) => void;
}) {
  const [filter, setFilter] = useState<InboxFilter>("ALL");
  const [openDraftIds, setOpenDraftIds] = useState<Record<string, boolean>>(() => {
    const map: Record<string, boolean> = {};
    for (const item of [...upNext, ...heldItems]) {
      if (item.precheck?.status === "completed") map[item.id] = true;
    }
    return map;
  });
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const isBorderless = theme.cardVariant === "borderless";

  const entries = useMemo(() => {
    const seen = new Set<string>();
    const combined: Array<{ item: AttentionItemDTO; isHeld: boolean }> = [];
    for (const item of upNext) {
      if (
        (item.category === "DIRECT_ASK" || item.category === "TEAM_ASK_UNCLAIMED") &&
        !seen.has(item.id)
      ) {
        seen.add(item.id);
        combined.push({ item, isHeld: false });
      }
    }
    for (const item of heldItems) {
      if (
        (item.category === "DIRECT_ASK" || item.category === "TEAM_ASK_UNCLAIMED") &&
        !seen.has(item.id)
      ) {
        seen.add(item.id);
        combined.push({ item, isHeld: true });
      }
    }
    return combined;
  }, [upNext, heldItems]);

  const filtered = entries.filter((e) => {
    if (filter === "ALL") return true;
    if (filter === "HELD") return e.isHeld;
    return e.item.effort_bucket === filter;
  });

  const filters: Array<{ key: InboxFilter; label: string; count: number }> = [
    { key: "ALL", label: "All", count: entries.length },
    {
      key: "MICRO_2M",
      label: "~2m",
      count: entries.filter((e) => e.item.effort_bucket === "MICRO_2M").length,
    },
    {
      key: "SHORT_15M",
      label: "~15m",
      count: entries.filter((e) => e.item.effort_bucket === "SHORT_15M").length,
    },
    {
      key: "DEEP_30M_PLUS",
      label: "~30m+",
      count: entries.filter((e) => e.item.effort_bucket === "DEEP_30M_PLUS").length,
    },
    { key: "HELD", label: "Held", count: entries.filter((e) => e.isHeld).length },
  ];

  return (
    <section aria-label="Sample knowledge inbox" className="space-y-5">
      <div className="flex flex-wrap items-center gap-2">
        {filters.map((f) => {
          const active = filter === f.key;
          return (
            <button
              key={f.key}
              type="button"
              aria-pressed={active}
              onClick={() => setFilter(f.key)}
              className="sample-hover-bg inline-flex items-center gap-1.5 px-3 py-1.5 text-[12px] font-medium"
              style={{
                borderRadius: theme.radius.pill,
                backgroundColor: active
                  ? theme.colors.focus.bg
                  : theme.colors.card,
                border: isBorderless
                  ? "none"
                  : `1px solid ${active ? theme.colors.focus.border : theme.colors.border}`,
                color: active ? theme.colors.focus.text : theme.colors.secondary,
              }}
            >
              <span>{f.label}</span>
              <span className="tabular-nums opacity-75">{f.count}</span>
            </button>
          );
        })}
      </div>

      <div className="space-y-3">
        {filtered.map(({ item, isHeld }) => {
          const precheck = item.precheck ?? null;
          const draftOpen = Boolean(openDraftIds[item.id]);
          const ws = item.workstream_id ? wsById.get(item.workstream_id) : undefined;

          return (
            <article
              key={item.id}
              className="sample-card-surface overflow-hidden"
              style={{
                backgroundColor: theme.colors.card,
                border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
                borderRadius: theme.radius.card,
                boxShadow: theme.shadow.card,
              }}
            >
              <div className="p-5">
                <div className="flex flex-wrap items-center gap-2 text-[12px]">
                  <SourceTag
                    source={item.source}
                    theme={theme}
                    context={shortSourceContext(item)}
                    size="md"
                  />
                  <SampleEffortTag bucket={item.effort_bucket} theme={theme} />

                  {ws ? (
                    <WorkstreamTag
                      label={ws.jira_key || ws.title}
                      tone={getWorkstreamTone(ws, activeFocusId)}
                      theme={theme}
                      onSelect={
                        onSelectWorkstream
                          ? () => onSelectWorkstream(ws.id)
                          : undefined
                      }
                    />
                  ) : null}

                  <span
                    className="px-2 py-0.5 text-[11px] font-medium leading-none"
                    style={{
                      backgroundColor:
                        item.category === "DIRECT_ASK"
                          ? theme.colors.focus.bg
                          : theme.colors.pill,
                      color:
                        item.category === "DIRECT_ASK"
                          ? theme.colors.focus.text
                          : theme.colors.secondary,
                      borderRadius: theme.radius.pill,
                    }}
                  >
                    {item.category === "DIRECT_ASK" ? "Direct ask" : "Team ask"}
                  </span>

                  {isHeld ? (
                    <span
                      className="px-2 py-0.5 text-[11px] font-medium leading-none"
                      style={{
                        backgroundColor: theme.colors.warn.bg,
                        color: theme.colors.warn.text,
                        borderRadius: theme.radius.pill,
                      }}
                    >
                      Held
                    </span>
                  ) : null}

                  {item.is_priority_person ? (
                    <span
                      className="inline-flex items-center gap-1 px-2 py-0.5 text-[11px] font-medium leading-none"
                      style={{
                        backgroundColor: theme.colors.warn.bg,
                        color: theme.colors.warn.text,
                        borderRadius: theme.radius.pill,
                      }}
                    >
                      <Flag size={10.5} strokeWidth={2} />
                      Priority
                    </span>
                  ) : null}

                  {item.sender ? (
                    <span
                      className="inline-flex items-center gap-1 font-medium"
                      style={{ color: theme.colors.secondary }}
                    >
                      <UserRound size={12} strokeWidth={1.8} />
                      {item.sender}
                    </span>
                  ) : null}

                  <span
                    className="ml-auto inline-flex items-center gap-1 text-[11.5px] tabular-nums"
                    style={{ color: theme.colors.muted }}
                  >
                    <Clock size={11.5} strokeWidth={1.8} />
                    {formatRelativeAge(item.created_at)}
                  </span>
                </div>

                <h3 className="mt-2.5 text-[14.5px] leading-snug">
                  <HyperlinkText
                    href={item.deep_link}
                    label={item.imperative_summary}
                    onOpenLink={onOpenLink}
                    variant="title"
                    tier="primary"
                    iconSize={13}
                  >
                    {item.imperative_summary}
                  </HyperlinkText>
                </h3>

                {item.llm_reason ? (
                  <p
                    className="mt-1.5 text-[12.5px]"
                    style={{ color: theme.colors.secondary }}
                  >
                    {item.llm_reason}
                  </p>
                ) : null}

                <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      if (precheck?.status === "completed") {
                        setOpenDraftIds((prev) => ({
                          ...prev,
                          [item.id]: !prev[item.id],
                        }));
                      } else {
                        void actions.triggerPrecheck(item.id);
                        setOpenDraftIds((prev) => ({ ...prev, [item.id]: true }));
                      }
                    }}
                    className="sample-hover-bg inline-flex h-8 items-center gap-1.5 px-3 text-[12px] font-medium"
                    style={{
                      borderRadius: theme.radius.control,
                      backgroundColor:
                        precheck?.status === "completed"
                          ? theme.colors.focus.bg
                          : theme.colors.inset,
                      border: isBorderless
                        ? "none"
                        : `1px solid ${precheck?.status === "completed" ? theme.colors.focus.border : theme.colors.border}`,
                      color:
                        precheck?.status === "completed"
                          ? theme.colors.focus.text
                          : theme.colors.primary,
                    }}
                  >
                    {precheck?.status === "completed" ? (
                      draftOpen ? (
                        <ChevronDown size={13} />
                      ) : (
                        <ChevronRight size={13} />
                      )
                    ) : null}
                    <ScanSearch size={13} strokeWidth={1.9} />
                    <span>
                      {precheck?.status === "completed"
                        ? "Draft answer"
                        : "Run pre-check"}
                    </span>
                  </button>

                  <div className="flex items-center gap-1">
                    <button
                      type="button"
                      onClick={() => void actions.resolveItem(item.id)}
                      className="sample-hover-bg inline-flex h-8 items-center gap-1.5 px-2.5 text-[12px] font-medium"
                      style={{
                        color: theme.colors.ok.text,
                        borderRadius: theme.radius.control,
                      }}
                    >
                      <CircleCheck size={13} strokeWidth={1.9} />
                      <span>Done</span>
                    </button>
                    <SampleSnoozeMenu
                      theme={theme}
                      compact={false}
                      onSnooze={(preset: SnoozePreset) =>
                        void actions.snoozeItem(item.id, preset)
                      }
                    />
                    <button
                      type="button"
                      onClick={() => void actions.markWaitingItem(item.id)}
                      className="sample-hover-bg inline-flex h-8 items-center gap-1.5 px-2.5 text-[12px] font-medium"
                      style={{
                        color: theme.colors.secondary,
                        borderRadius: theme.radius.control,
                      }}
                    >
                      <Hourglass size={12.5} strokeWidth={1.85} />
                      <span>Waiting</span>
                    </button>
                  </div>
                </div>
              </div>

              {precheck?.status === "completed" && draftOpen ? (
                <div
                  className="px-5 py-4"
                  style={{
                    backgroundColor: theme.colors.inset,
                    borderTop: `1px solid ${theme.colors.divider}`,
                  }}
                >
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <span
                      className="text-[12px] font-semibold"
                      style={{ color: theme.colors.focus.text }}
                    >
                      Suggested reply
                    </span>
                    <button
                      type="button"
                      onClick={() => {
                        if (!precheck.draft_answer) return;
                        void copyText(precheck.draft_answer).then(() => {
                          setCopiedId(item.id);
                          window.setTimeout(() => setCopiedId(null), 1600);
                        });
                      }}
                      className="sample-hover-bg inline-flex h-7 items-center gap-1.5 px-2.5 text-[11.5px] font-medium"
                      style={{
                        backgroundColor: theme.colors.card,
                        border: isBorderless
                          ? "none"
                          : `1px solid ${theme.colors.border}`,
                        borderRadius: theme.radius.control,
                        color:
                          copiedId === item.id
                            ? theme.colors.ok.text
                            : theme.colors.secondary,
                      }}
                    >
                      <Copy size={11.5} strokeWidth={1.85} />
                      <span>{copiedId === item.id ? "Copied" : "Copy"}</span>
                    </button>
                  </div>
                  <p
                    className="text-[13px] leading-relaxed"
                    style={{ color: theme.colors.primary }}
                  >
                    {precheck.draft_answer}
                  </p>
                  {precheck.references.length > 0 ? (
                    <div className="mt-3 flex flex-wrap gap-2">
                      {precheck.references.map((ref) => (
                        <span
                          key={`${ref.file}:${ref.line ?? ""}`}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 text-[11.5px]"
                          style={{
                            backgroundColor: theme.colors.card,
                            border: isBorderless
                              ? "none"
                              : `1px solid ${theme.colors.border}`,
                            borderRadius: theme.radius.control,
                            color: theme.colors.secondary,
                            fontFamily: theme.fontMono,
                          }}
                        >
                          <FileCode2 size={12} style={{ color: theme.colors.link }} />
                          <span>
                            {ref.file.split("/").slice(-2).join("/")}
                            {ref.line ? `:${ref.line}` : ""}
                          </span>
                        </span>
                      ))}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </article>
          );
        })}
      </div>

      {/* Waiting Reply */}
      {waitingReplyItems.length > 0 ? (
        <div
          className="overflow-hidden"
          style={{
            backgroundColor: theme.colors.card,
            border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
            borderRadius: theme.radius.card,
            boxShadow: theme.shadow.card,
          }}
        >
          <div
            className="flex items-center gap-2 px-5 py-3"
            style={{ borderBottom: `1px solid ${theme.colors.divider}` }}
          >
            <Hourglass size={13.5} style={{ color: theme.colors.muted }} />
            <span className="text-[13px] font-semibold">Waiting reply</span>
            <span
              className="px-1.5 py-0.5 text-[11px] font-medium tabular-nums"
              style={{
                backgroundColor: theme.colors.pill,
                color: theme.colors.secondary,
                borderRadius: theme.radius.pill,
              }}
            >
              {waitingReplyItems.length}
            </span>
          </div>
          <div>
            {waitingReplyItems.map((item) => {
              const ws = item.workstream_id
                ? wsById.get(item.workstream_id)
                : undefined;
              return (
                <div
                  key={item.id}
                  className="flex flex-wrap items-center gap-2.5 px-5 py-3 text-[13px]"
                >
                  <SourceTag
                    source={item.source}
                    theme={theme}
                    context={shortSourceContext(item)}
                  />
                  {ws ? (
                    <WorkstreamTag
                      label={ws.jira_key || ws.title}
                      tone={getWorkstreamTone(ws, activeFocusId)}
                      theme={theme}
                      onSelect={
                        onSelectWorkstream
                          ? () => onSelectWorkstream(ws.id)
                          : undefined
                      }
                    />
                  ) : null}
                  <div className="min-w-[160px] flex-1 truncate">
                    <HyperlinkText
                      href={item.deep_link}
                      label={item.imperative_summary}
                      tier="primary"
                      onOpenLink={onOpenLink}
                      iconSize={12}
                    >
                      {item.imperative_summary}
                    </HyperlinkText>
                  </div>
                  <span
                    className="text-[11.5px] tabular-nums"
                    style={{ color: theme.colors.muted }}
                  >
                    {formatRelativeAge(item.created_at)}
                  </span>
                  <button
                    type="button"
                    onClick={() => void actions.reopenItem(item.id)}
                    className="sample-hover-bg inline-flex h-7 items-center gap-1 px-2.5 text-[11.5px] font-medium"
                    style={{
                      backgroundColor: theme.colors.inset,
                      border: isBorderless
                        ? "none"
                        : `1px solid ${theme.colors.border}`,
                      borderRadius: theme.radius.control,
                      color: theme.colors.primary,
                    }}
                  >
                    <RotateCcw size={11.5} />
                    <span>Reopen</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => void actions.resolveItem(item.id)}
                    className="sample-hover-bg inline-flex h-7 items-center gap-1 px-2.5 text-[11.5px] font-medium"
                    style={{
                      color: theme.colors.ok.text,
                      borderRadius: theme.radius.control,
                    }}
                  >
                    <CircleCheck size={12.5} />
                    <span>Done</span>
                  </button>
                </div>
              );
            })}
          </div>
        </div>
      ) : null}
    </section>
  );
}

/* ── Held & Snoozed View ──────────────────────────────────────────────────── */

function SampleHeldView({
  heldItems,
  snoozedItems,
  wsById,
  activeFocusId,
  theme,
  actions,
  onSelectWorkstream,
  onOpenLink,
}: {
  heldItems: AttentionItemDTO[];
  snoozedItems: AttentionItemDTO[];
  wsById: Map<string, WorkstreamDTO>;
  activeFocusId?: string | null;
  theme: SampleThemeConfig;
  actions: CockpitActions;
  onSelectWorkstream?: (wsId: string) => void;
  onOpenLink: (href: string, label?: string) => void;
}) {
  const isBorderless = theme.cardVariant === "borderless";
  const combined = [
    ...heldItems.map((item) => ({ item, bucket: "Held" as const })),
    ...snoozedItems.map((item) => ({ item, bucket: "Snoozed" as const })),
  ];

  return (
    <section aria-label="Sample held and snoozed queue" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <h2 className="text-[14px] font-semibold">Held &amp; snoozed</h2>
          <span
            className="px-2 py-0.5 text-[11px] font-medium tabular-nums"
            style={{
              backgroundColor: theme.colors.pill,
              color: theme.colors.secondary,
              borderRadius: theme.radius.pill,
            }}
          >
            {combined.length}
          </span>
        </div>
        <span className="text-[12px]" style={{ color: theme.colors.muted }}>
          Every deferred ask, PR review, and snoozed item stays visible here.
        </span>
      </div>

      {combined.length === 0 ? (
        <div
          className="flex flex-col items-center gap-2 px-6 py-12 text-center"
          style={{
            backgroundColor: theme.colors.card,
            border: isBorderless
              ? "none"
              : `1px dashed ${theme.colors.borderStrong}`,
            borderRadius: theme.radius.card,
          }}
        >
          <CircleCheck
            size={20}
            style={{ color: theme.colors.ok.text }}
            aria-hidden="true"
          />
          <p className="text-[13px] font-semibold">Nothing held or snoozed</p>
        </div>
      ) : (
        <div className="space-y-3">
          {combined.map(({ item, bucket }) => {
            const ws = item.workstream_id
              ? wsById.get(item.workstream_id)
              : undefined;
            const badgeTone =
              bucket === "Held" ? theme.colors.warn : theme.colors.focus;

            return (
              <article
                key={item.id}
                className="sample-card-surface p-4"
                style={{
                  backgroundColor: theme.colors.card,
                  border: isBorderless
                    ? "none"
                    : `1px solid ${theme.colors.border}`,
                  borderRadius: theme.radius.card,
                  boxShadow: theme.shadow.card,
                }}
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1 space-y-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <SourceTag
                        source={item.source}
                        theme={theme}
                        context={shortSourceContext(item)}
                        size="md"
                      />
                      <span
                        className="px-2 py-0.5 text-[11px] font-medium leading-none"
                        style={{
                          backgroundColor: badgeTone.bg,
                          color: badgeTone.text,
                          borderRadius: theme.radius.pill,
                        }}
                      >
                        {bucket}
                      </span>
                      <span
                        className="px-2 py-0.5 text-[11px] font-medium leading-none"
                        style={{
                          backgroundColor: theme.colors.pill,
                          color: theme.colors.secondary,
                          borderRadius: theme.radius.pill,
                        }}
                      >
                        {CATEGORY_LABEL[item.category]}
                      </span>
                      <SampleEffortTag bucket={item.effort_bucket} theme={theme} />
                      {ws ? (
                        <WorkstreamTag
                          label={ws.jira_key || ws.title}
                          tone={getWorkstreamTone(ws, activeFocusId)}
                          theme={theme}
                          onSelect={
                            onSelectWorkstream
                              ? () => onSelectWorkstream(ws.id)
                              : undefined
                          }
                        />
                      ) : null}
                    </div>

                    <h3 className="text-[14px] leading-snug">
                      <HyperlinkText
                        href={item.deep_link}
                        label={item.imperative_summary}
                        tier="primary"
                        variant="title"
                        iconSize={12.5}
                        onOpenLink={onOpenLink}
                      >
                        {item.imperative_summary}
                      </HyperlinkText>
                    </h3>

                    {item.llm_reason ? (
                      <p
                        className="text-[12px]"
                        style={{ color: theme.colors.muted }}
                      >
                        {item.llm_reason}
                      </p>
                    ) : null}
                  </div>

                  <div className="flex shrink-0 items-center gap-1.5">
                    <ScoreChip
                      score={item.priority_score}
                      breakdown={item.score_breakdown}
                      theme={theme}
                    />
                    <button
                      type="button"
                      onClick={() => void actions.reopenItem(item.id)}
                      className="sample-hover-bg inline-flex h-8 items-center gap-1.5 px-2.5 text-[12px] font-medium"
                      style={{
                        backgroundColor: theme.colors.inset,
                        border: isBorderless
                          ? "none"
                          : `1px solid ${theme.colors.border}`,
                        borderRadius: theme.radius.control,
                        color: theme.colors.primary,
                      }}
                    >
                      <RotateCcw size={12} />
                      <span>Bring forward</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => void actions.resolveItem(item.id)}
                      className="sample-hover-bg inline-flex h-8 items-center gap-1.5 px-2.5 text-[12px] font-medium"
                      style={{
                        color: theme.colors.ok.text,
                        borderRadius: theme.radius.control,
                      }}
                    >
                      <CircleCheck size={13} />
                      <span>Done</span>
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}

/* ── Muted Noise View ─────────────────────────────────────────────────────── */

function SampleMutedView({
  mutedItems,
  feedbackRules,
  theme,
  actions,
  onOpenLink,
}: {
  mutedItems: AttentionItemDTO[];
  feedbackRules: CockpitStateSnapshot["feedback_rules"];
  theme: SampleThemeConfig;
  actions: CockpitActions;
  onOpenLink: (href: string, label?: string) => void;
}) {
  const [rulesOpen, setRulesOpen] = useState(true);
  const isBorderless = theme.cardVariant === "borderless";

  return (
    <section aria-label="Sample muted noise audit" className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <h2 className="text-[14px] font-semibold">Suppressed events</h2>
          <span
            className="px-2 py-0.5 text-[11px] font-medium tabular-nums"
            style={{
              backgroundColor: theme.colors.pill,
              color: theme.colors.secondary,
              borderRadius: theme.radius.pill,
            }}
          >
            {mutedItems.length}
          </span>
        </div>
        <span className="text-[12px]" style={{ color: theme.colors.muted }}>
          Overrides teach the classifier what to keep visible.
        </span>
      </div>

      <div className="space-y-3">
        {mutedItems.map((item) => (
          <article
            key={item.id}
            className="sample-card-surface p-5"
            style={{
              backgroundColor: theme.colors.card,
              border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
              borderRadius: theme.radius.card,
              boxShadow: theme.shadow.card,
            }}
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0 flex-1 space-y-2">
                <div
                  className="flex flex-wrap items-center gap-2.5 text-[12px]"
                  style={{ color: theme.colors.secondary }}
                >
                  <SourceTag
                    source={item.source}
                    theme={theme}
                    context={shortSourceContext(item)}
                    size="md"
                  />
                  {item.sender ? (
                    <span className="inline-flex items-center gap-1 font-medium">
                      <UserRound size={11.5} style={{ color: theme.colors.muted }} />
                      {item.sender}
                    </span>
                  ) : null}
                  <span
                    className="inline-flex items-center gap-1 text-[11.5px] tabular-nums"
                    style={{ color: theme.colors.muted }}
                  >
                    <Clock size={11} />
                    {formatRelativeAge(item.created_at)}
                  </span>
                </div>

                <h3 className="text-[14px] leading-snug">
                  <HyperlinkText
                    href={item.deep_link}
                    label={item.imperative_summary}
                    onOpenLink={onOpenLink}
                    variant="title"
                    tier="primary"
                    iconSize={12.5}
                  >
                    {item.imperative_summary}
                  </HyperlinkText>
                </h3>
              </div>

              <button
                type="button"
                onClick={() => void actions.markNotNoise(item.id)}
                className="sample-hover-bg inline-flex h-8 shrink-0 items-center gap-1.5 px-3 text-[12px] font-medium"
                style={{
                  borderRadius: theme.radius.control,
                  backgroundColor: theme.colors.warn.bg,
                  border: isBorderless
                    ? "none"
                    : `1px solid ${theme.colors.warn.border}`,
                  color: theme.colors.warn.text,
                }}
              >
                <BellRing size={12.5} strokeWidth={1.9} />
                <span>Not noise</span>
              </button>
            </div>

            <div
              className="mt-3 flex items-center gap-2 px-3 py-2 text-[12px]"
              style={{
                backgroundColor: theme.colors.inset,
                borderRadius: theme.radius.control,
                color: theme.colors.secondary,
              }}
            >
              <VolumeX
                size={13}
                className="shrink-0"
                style={{ color: theme.colors.muted }}
              />
              <span>{item.llm_reason || "Filtered as low-signal noise."}</span>
            </div>
          </article>
        ))}
      </div>

      {/* Override Rules */}
      <div
        className="overflow-hidden"
        style={{
          backgroundColor: theme.colors.card,
          border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
          borderRadius: theme.radius.card,
          boxShadow: theme.shadow.card,
        }}
      >
        <button
          type="button"
          onClick={() => setRulesOpen((v) => !v)}
          aria-expanded={rulesOpen}
          className="sample-hover-bg flex w-full items-center justify-between gap-2 px-5 py-3.5 text-left"
        >
          <span className="flex items-center gap-2 text-[13px] font-semibold">
            {rulesOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            Active override rules
            <span
              className="px-1.5 py-0.5 text-[11px] font-medium tabular-nums"
              style={{
                backgroundColor: theme.colors.pill,
                color: theme.colors.secondary,
                borderRadius: theme.radius.pill,
              }}
            >
              {feedbackRules.length}
            </span>
          </span>
          <span className="text-[12px]" style={{ color: theme.colors.muted }}>
            {rulesOpen ? "Hide" : "Show"}
          </span>
        </button>

        {rulesOpen ? (
          <div
            className="divide-y"
            style={{ borderTop: `1px solid ${theme.colors.divider}` }}
          >
            {feedbackRules.map((rule) => (
              <div
                key={rule.id}
                className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5"
                style={{ borderColor: theme.colors.divider }}
              >
                <div className="min-w-0 flex-1 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2 text-[11.5px]">
                    <SourceTag source={rule.source} theme={theme} size="sm" />
                    <span
                      className="px-2 py-0.5 font-medium"
                      style={{
                        backgroundColor: theme.colors.pill,
                        color: theme.colors.secondary,
                        borderRadius: theme.radius.pill,
                      }}
                    >
                      {CATEGORY_LABEL[rule.original_category]}
                    </span>
                    <MoveRight size={12} style={{ color: theme.colors.muted }} />
                    <span
                      className="px-2 py-0.5 font-medium"
                      style={{
                        backgroundColor: theme.colors.ok.bg,
                        color: theme.colors.ok.text,
                        borderRadius: theme.radius.pill,
                      }}
                    >
                      {CATEGORY_LABEL[rule.corrected_category]}
                    </span>
                  </div>
                  <p className="text-[13px] font-medium">{rule.pattern_summary}</p>
                  {rule.note ? (
                    <p
                      className="text-[12px]"
                      style={{ color: theme.colors.muted }}
                    >
                      {rule.note}
                    </p>
                  ) : null}
                </div>
                <button
                  type="button"
                  aria-label="Delete rule"
                  onClick={() => void actions.deleteFeedbackRule(rule.id)}
                  className="sample-hover-bg inline-flex h-8 w-8 items-center justify-center"
                  style={{
                    color: theme.colors.muted,
                    borderRadius: theme.radius.control,
                  }}
                >
                  <Trash2 size={13.5} />
                </button>
              </div>
            ))}
          </div>
        ) : null}
      </div>
    </section>
  );
}

/* ── Shadow Ledger View ───────────────────────────────────────────────────── */

function SampleLedgerView({
  entries,
  theme,
  onOpenLink,
}: {
  entries: CockpitStateSnapshot["shadow_ledger"];
  theme: SampleThemeConfig;
  onOpenLink: (href: string, label?: string) => void;
}) {
  const [timeframe, setTimeframe] = useState<LedgerTimeframe>("TODAY");
  const [copied, setCopied] = useState(false);
  const isBorderless = theme.cardVariant === "borderless";

  const timeframes: Array<{ key: LedgerTimeframe; label: string }> = [
    { key: "TODAY", label: "Today" },
    { key: "WEEK", label: "This week" },
    { key: "ALL", label: "All" },
  ];

  const handleCopy = () => {
    const md = [
      `## Completed work (${entries.length})`,
      ...entries.map(
        (e) =>
          `- [${getSampleSourceLabel(e.source)}] ${e.summary}${
            e.deep_link ? ` (${e.deep_link})` : ""
          }`,
      ),
    ].join("\n");
    void copyText(md).then(() => {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    });
  };

  const categoryTone = (category: ItemCategory) => {
    if (category === "PROD_INCIDENT") return theme.colors.danger;
    if (category === "AGENT_BLOCKED") return theme.colors.warn;
    if (category === "PR_ACTION" || category === "PR_REVIEW_REQUEST") {
      return theme.colors.ok;
    }
    return theme.colors.focus;
  };

  return (
    <section aria-label="Sample shadow work ledger" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div
          role="group"
          aria-label="Ledger timeframe"
          className="inline-flex items-center p-0.5"
          style={{
            backgroundColor: isBorderless ? theme.colors.pill : theme.colors.inset,
            border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
            borderRadius: theme.radius.control,
          }}
        >
          {timeframes.map((tf) => {
            const active = timeframe === tf.key;
            return (
              <button
                key={tf.key}
                type="button"
                aria-pressed={active}
                onClick={() => setTimeframe(tf.key)}
                className="px-3 py-1.5 text-[12px] font-medium leading-none transition-colors"
                style={{
                  borderRadius: `calc(${theme.radius.control} - 2px)`,
                  backgroundColor: active
                    ? isBorderless
                      ? theme.colors.canvas
                      : theme.colors.card
                    : "transparent",
                  color: active ? theme.colors.primary : theme.colors.muted,
                }}
              >
                {tf.label}
              </button>
            );
          })}
        </div>

        <button
          type="button"
          onClick={handleCopy}
          className="sample-hover-bg inline-flex h-8 items-center gap-1.5 px-3 text-[12px] font-medium"
          style={{
            borderRadius: theme.radius.control,
            backgroundColor: copied ? theme.colors.ok.bg : theme.colors.card,
            border: isBorderless
              ? "none"
              : `1px solid ${copied ? theme.colors.ok.border : theme.colors.border}`,
            color: copied ? theme.colors.ok.text : theme.colors.primary,
          }}
        >
          {copied ? <CircleCheck size={13} /> : <Copy size={13} />}
          <span>{copied ? "Copied standup" : "Copy standup"}</span>
        </button>
      </div>

      <div
        className="overflow-x-auto"
        style={{
          backgroundColor: theme.colors.card,
          border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
          borderRadius: theme.radius.card,
          boxShadow: theme.shadow.card,
        }}
      >
        <table className="w-full border-collapse text-left">
          <thead>
            <tr
              className="text-[12px] font-medium"
              style={{
                borderBottom: `1px solid ${theme.colors.divider}`,
                color: theme.colors.muted,
              }}
            >
              <th className="w-[88px] py-3 pl-5 pr-3 font-medium">Time</th>
              <th className="w-[126px] px-3 py-3 font-medium">Source</th>
              <th className="w-[144px] px-3 py-3 font-medium">Category</th>
              <th className="py-3 pl-3 pr-5 font-medium">Summary</th>
            </tr>
          </thead>
          <tbody>
            {entries.map((entry, idx) => {
              const tone = categoryTone(entry.category);
              return (
                <tr
                  key={entry.id}
                  style={{
                    borderTop:
                      idx > 0 ? `1px solid ${theme.colors.divider}` : undefined,
                  }}
                >
                  <td
                    className="whitespace-nowrap py-3.5 pl-5 pr-3 text-[12px] tabular-nums"
                    style={{ color: theme.colors.muted }}
                  >
                    <span className="inline-flex items-center gap-1.5">
                      <Clock size={11.5} strokeWidth={1.8} />
                      {formatLedgerTime(entry.completed_at)}
                    </span>
                  </td>
                  <td className="whitespace-nowrap px-3 py-3.5">
                    <SourceTag source={entry.source} theme={theme} size="md" />
                  </td>
                  <td className="whitespace-nowrap px-3 py-3.5">
                    <span
                      className="inline-flex items-center px-2 py-0.5 text-[11px] font-medium leading-none"
                      style={{
                        backgroundColor: tone.bg,
                        color: tone.text,
                        borderRadius: theme.radius.pill,
                      }}
                    >
                      {CATEGORY_LABEL[entry.category]}
                    </span>
                  </td>
                  <td className="py-3.5 pl-3 pr-5 text-[13px]">
                    <HyperlinkText
                      href={entry.deep_link}
                      label={entry.summary}
                      tier="primary"
                      onOpenLink={onOpenLink}
                      iconSize={12}
                    >
                      {entry.summary}
                    </HyperlinkText>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
