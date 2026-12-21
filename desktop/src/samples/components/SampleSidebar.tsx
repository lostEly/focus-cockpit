import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import {
  ChevronDown,
  ChevronRight,
  CircleCheck,
  CircleDot,
  Clock,
  Compass,
  CornerDownRight,
  FileDiff,
  GitBranch,
  Hourglass,
  PanelLeftClose,
  PanelLeftOpen,
  PauseCircle,
  Pencil,
  Pin,
  PinOff,
  PlayCircle,
  Plus,
  Terminal,
  UserRound,
  X,
} from "lucide-react";
import { formatRelativeAge } from "../../lib/api";
import { useFocusElapsed } from "../../sidebar/ActiveFocusHeader";
import type {
  AttentionItemDTO,
  ClaudeSessionDTO,
  ClaudeSessionState,
  CockpitActions,
  CockpitStateSnapshot,
  SnoozePreset,
  WorkstreamDTO,
} from "../../types/cockpit";
import { jiraUrl } from "../sampleData";
import type { SampleThemeConfig } from "../themes";
import {
  buildTerminalHref,
  formatTerminalLabel,
  HyperlinkText,
  SampleEffortTag,
  SampleModeToggle,
  SampleSnoozeMenu,
  ScoreChip,
  shortSourceContext,
  SourceTag,
  WorkstreamTag,
} from "./SamplePrimitives";

export interface SampleSidebarProps {
  state: CockpitStateSnapshot;
  connected: boolean;
  theme: SampleThemeConfig;
  actions: CockpitActions;
  workstreamsById?: Map<string, WorkstreamDTO>;
  highlightedWorkstreamId?: string | null;
  onSelectWorkstream?: (wsId: string) => void;
  onOpenLink: (href: string, label?: string) => void;
  onOpenRadar?: () => void;
}

const SESSION_META: Record<
  ClaudeSessionState,
  {
    label: string;
    toneKey: "warn" | "focus" | "ok" | "neutral";
    icon: typeof PauseCircle;
  }
> = {
  WAITING_APPROVAL: {
    label: "Waiting",
    toneKey: "warn",
    icon: PauseCircle,
  },
  WAITING_INPUT: {
    label: "Input",
    toneKey: "focus",
    icon: PauseCircle,
  },
  READY: {
    label: "Ready",
    toneKey: "ok",
    icon: CircleDot,
  },
  RUNNING: {
    label: "Running",
    toneKey: "ok",
    icon: PlayCircle,
  },
  IDLE: {
    label: "Idle",
    toneKey: "neutral",
    icon: CircleDot,
  },
};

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

function SessionRow({
  session,
  theme,
  onOpenLink,
}: {
  session: ClaudeSessionDTO;
  theme: SampleThemeConfig;
  onOpenLink: (href: string, label?: string) => void;
}) {
  const meta = SESSION_META[session.state] ?? SESSION_META.IDLE;
  const Icon = meta.icon;
  const tone = theme.colors[meta.toneKey];
  const isBorderless = theme.cardVariant === "borderless";
  const termLabel = formatTerminalLabel(session.terminal_target);
  const terminalHref = buildTerminalHref(session.terminal_target, session.cwd);
  const isWaiting =
    session.state === "WAITING_APPROVAL" || session.state === "WAITING_INPUT";

  return (
    <button
      type="button"
      onClick={() =>
        onOpenLink(terminalHref, `Focused ${termLabel} — ${session.repo_name}`)
      }
      title={session.last_summary || session.cwd}
      className="sample-card-surface flex w-full flex-col gap-1 px-2.5 py-1.5 text-left"
      style={{
        backgroundColor: theme.colors.card,
        border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
        borderRadius: theme.radius.control,
        boxShadow:
          theme.cardVariant === "elevated"
            ? "0 1px 2px rgba(15, 23, 42, 0.03)"
            : "none",
      }}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="flex min-w-0 items-center gap-1.5">
          <Icon
            size={12.5}
            strokeWidth={2}
            style={{ color: tone.text }}
            className="shrink-0"
            aria-hidden="true"
          />
          <span
            className="truncate text-[11.5px] font-semibold"
            style={{ color: theme.colors.primary }}
          >
            {session.repo_name}
          </span>
        </span>

        {session.state === "IDLE" ? (
          <span
            className="inline-flex shrink-0 items-center gap-1 text-[10.5px] tabular-nums"
            style={{ color: theme.colors.muted }}
          >
            <Clock size={10} strokeWidth={1.8} aria-hidden="true" />
            {formatRelativeAge(session.updated_at)}
          </span>
        ) : (
          <span
            className="shrink-0 px-1.5 py-0.5 text-[10px] font-medium leading-none"
            style={{
              backgroundColor: tone.bg,
              color: tone.text,
              borderRadius: theme.radius.pill,
            }}
          >
            {meta.label}
          </span>
        )}
      </div>

      {isWaiting && session.last_summary ? (
        <p
          className="line-clamp-1 pl-[18px] text-[10.5px] leading-snug"
          style={{ color: theme.colors.secondary }}
        >
          {session.last_summary}
        </p>
      ) : null}

      <div
        className="flex items-center justify-between gap-2 pl-[18px] text-[10.5px]"
        style={{ color: theme.colors.muted }}
      >
        <span className="flex min-w-0 items-center gap-1">
          {isWaiting ? (
            <>
              <Terminal
                size={10}
                strokeWidth={1.9}
                style={{ color: theme.colors.terminal }}
                className="shrink-0"
                aria-hidden="true"
              />
              <span
                className="truncate font-medium"
                style={{ color: theme.colors.terminal }}
              >
                Focus {termLabel}
              </span>
            </>
          ) : (
            <>
              <GitBranch
                size={10}
                strokeWidth={1.8}
                className="shrink-0"
                aria-hidden="true"
              />
              <span className="truncate">
                {session.git_branch || session.cwd}
              </span>
            </>
          )}
        </span>
        {session.diff_stat ? (
          <span className="inline-flex shrink-0 items-center gap-0.5 tabular-nums">
            <FileDiff size={10} strokeWidth={1.8} aria-hidden="true" />
            {session.diff_stat}
          </span>
        ) : null}
      </div>
    </button>
  );
}

export function SampleSidebar({
  state,
  connected,
  theme,
  actions,
  workstreamsById,
  highlightedWorkstreamId,
  onSelectWorkstream,
  onOpenLink,
  onOpenRadar,
}: SampleSidebarProps) {
  const [collapsed, setCollapsed] = useState(false);
  const [pinned, setPinned] = useState(true);
  const [showIdleAgents, setShowIdleAgents] = useState(false);
  const [editingBreadcrumb, setEditingBreadcrumb] = useState(false);
  const [draftBreadcrumb, setDraftBreadcrumb] = useState(
    state.active_focus?.breadcrumb ?? "",
  );
  const [quickNote, setQuickNote] = useState("");
  const [noteSaved, setNoteSaved] = useState(false);

  const breadcrumbRef = useRef<HTMLInputElement | null>(null);
  const elapsed = useFocusElapsed(state.focus_started_at);
  const compactElapsed = useFocusElapsed(state.focus_started_at, true);

  const wsMap = useMemo(() => {
    if (workstreamsById) return workstreamsById;
    const map = new Map<string, WorkstreamDTO>();
    for (const ws of state.workstreams) map.set(ws.id, ws);
    return map;
  }, [workstreamsById, state.workstreams]);

  const sessionByWorkstream = useMemo(() => {
    const map = new Map<string, ClaudeSessionDTO>();
    for (const s of state.claude_sessions) {
      if (s.workstream_id && !map.has(s.workstream_id)) {
        map.set(s.workstream_id, s);
      }
    }
    return map;
  }, [state.claude_sessions]);

  useEffect(() => {
    setDraftBreadcrumb(state.active_focus?.breadcrumb ?? "");
  }, [state.active_focus?.id, state.active_focus?.breadcrumb]);

  useEffect(() => {
    if (editingBreadcrumb) {
      breadcrumbRef.current?.focus();
      breadcrumbRef.current?.select();
    }
  }, [editingBreadcrumb]);

  const activeFocus = state.active_focus ?? null;
  const activeFocusHref =
    activeFocus?.pr_url ||
    (activeFocus?.jira_key ? jiraUrl(activeFocus.jira_key) : null);

  const activeSessions = state.claude_sessions.filter((s) => s.state !== "IDLE");
  const idleSessions = state.claude_sessions.filter((s) => s.state === "IDLE");
  const waitingCount = state.claude_sessions.filter(
    (s) => s.state === "WAITING_APPROVAL" || s.state === "WAITING_INPUT",
  ).length;
  const runningCount = state.claude_sessions.filter(
    (s) => s.state === "RUNNING",
  ).length;

  const groupedQueue = useMemo(() => {
    const visible = state.up_next.slice(0, 7);
    const attention: AttentionItemDTO[] = [];
    const inFocus: AttentionItemDTO[] = [];
    const other: AttentionItemDTO[] = [];

    for (const item of visible) {
      if (
        item.category === "AGENT_BLOCKED" ||
        item.category === "PROD_INCIDENT"
      ) {
        attention.push(item);
      } else if (activeFocus && item.workstream_id === activeFocus.id) {
        inFocus.push(item);
      } else {
        other.push(item);
      }
    }

    const groups: Array<{
      id: string;
      label: string;
      items: AttentionItemDTO[];
    }> = [];
    if (attention.length > 0) {
      groups.push({
        id: "attention",
        label: "Needs attention",
        items: attention,
      });
    }
    if (inFocus.length > 0) {
      groups.push({
        id: "focus",
        label: activeFocus?.jira_key
          ? `In ${activeFocus.jira_key}`
          : "In active focus",
        items: inFocus,
      });
    }
    if (other.length > 0) {
      groups.push({ id: "other", label: "Other streams", items: other });
    }
    return groups;
  }, [state.up_next, activeFocus]);

  const isBorderless = theme.cardVariant === "borderless";

  const commitBreadcrumb = async () => {
    setEditingBreadcrumb(false);
    if (!activeFocus) return;
    const trimmed = draftBreadcrumb.trim();
    const prev = (activeFocus.breadcrumb ?? "").trim();
    if (trimmed === prev) return;
    await actions.updateWorkstream(activeFocus.id, {
      breadcrumb: trimmed || null,
    });
  };

  const handleQuickDump = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = quickNote.trim();
    if (!trimmed) return;
    await actions.ingestManual(trimmed);
    setQuickNote("");
    setNoteSaved(true);
    window.setTimeout(() => setNoteSaved(false), 1200);
  };

  if (collapsed) {
    return (
      <aside
        aria-label="Sample collapsed rail"
        className={`flex h-full w-[44px] shrink-0 flex-col items-center justify-between py-3 transition-opacity ${
          pinned ? "opacity-100" : "opacity-50"
        }`}
        style={{
          backgroundColor: theme.colors.sidebar,
          borderRight: `1px solid ${theme.colors.divider}`,
        }}
      >
        <div className="flex flex-col items-center gap-2.5">
          <span
            title={connected ? "Connected" : "Offline"}
            className="h-2 w-2 rounded-full"
            style={{
              backgroundColor: connected
                ? theme.colors.ok.text
                : theme.colors.warn.text,
            }}
          />
          <button
            type="button"
            onClick={() => setCollapsed(false)}
            aria-label="Expand sample sidebar"
            title="Expand sidebar"
            className="sample-hover-bg inline-flex h-7 w-7 items-center justify-center"
            style={{
              color: theme.colors.secondary,
              backgroundColor: theme.colors.pill,
              borderRadius: theme.radius.control,
            }}
          >
            <PanelLeftOpen size={14} strokeWidth={1.9} />
          </button>
          <span
            className="text-[11px] font-medium tabular-nums"
            style={{ color: theme.colors.muted }}
          >
            {compactElapsed}
          </span>
          {state.counts.blocked_agents > 0 ? (
            <button
              type="button"
              onClick={() => setCollapsed(false)}
              title={`${state.counts.blocked_agents} agent waiting`}
              className="inline-flex h-7 w-7 items-center justify-center text-[11px] font-semibold tabular-nums"
              style={{
                backgroundColor: theme.colors.warn.bg,
                color: theme.colors.warn.text,
                borderRadius: theme.radius.control,
              }}
            >
              {state.counts.blocked_agents}
            </button>
          ) : null}
        </div>
        <button
          type="button"
          onClick={onOpenRadar}
          title="Open Radar"
          className="inline-flex h-7 w-7 items-center justify-center"
          style={{
            color: theme.colors.link,
            backgroundColor: theme.colors.focus.bg,
            borderRadius: theme.radius.control,
          }}
        >
          <Compass size={14} strokeWidth={1.9} />
        </button>
      </aside>
    );
  }

  let shortcutSlot = 0;

  return (
    <aside
      aria-label="Sample Focus Cockpit sidebar"
      className={`flex h-full w-[280px] shrink-0 flex-col overflow-hidden transition-opacity ${
        pinned ? "opacity-100" : "opacity-55"
      }`}
      style={{
        backgroundColor: theme.colors.sidebar,
        borderRight: `1px solid ${theme.colors.divider}`,
        color: theme.colors.primary,
      }}
    >
      {/* Top chrome & Active Focus */}
      <div
        className="shrink-0 space-y-2.5 px-3 pb-2.5 pt-2.5"
        style={{
          borderBottom: `1px solid ${theme.colors.divider}`,
        }}
      >
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <Compass
              size={14}
              strokeWidth={2}
              style={{ color: theme.colors.link }}
              aria-hidden="true"
            />
            <span className="truncate text-[12.5px] font-semibold tracking-[-0.01em]">
              Focus Cockpit
            </span>
            <span
              title={connected ? "Live daemon connected" : "Offline sample mode"}
              className="h-1.5 w-1.5 shrink-0 rounded-full"
              style={{
                backgroundColor: connected
                  ? theme.colors.ok.text
                  : theme.colors.warn.text,
              }}
            />
          </div>

          <div className="flex shrink-0 items-center gap-1">
            <button
              type="button"
              onClick={() => setPinned((p) => !p)}
              aria-pressed={pinned}
              aria-label={pinned ? "Unpin HUD" : "Pin HUD"}
              title={pinned ? "Pinned (opaque)" : "Unpinned (dimmed)"}
              className="sample-hover-bg inline-flex h-6 w-6 items-center justify-center"
              style={{
                borderRadius: theme.radius.control,
                backgroundColor: pinned ? theme.colors.focus.bg : "transparent",
                color: pinned ? theme.colors.focus.text : theme.colors.muted,
              }}
            >
              {pinned ? (
                <Pin size={12.5} strokeWidth={1.9} />
              ) : (
                <PinOff size={12.5} strokeWidth={1.9} />
              )}
            </button>
            <button
              type="button"
              onClick={() => setCollapsed(true)}
              aria-label="Collapse sample sidebar"
              title="Collapse to rail"
              className="sample-hover-bg inline-flex h-6 w-6 items-center justify-center"
              style={{
                borderRadius: theme.radius.control,
                color: theme.colors.muted,
              }}
            >
              <PanelLeftClose size={13} strokeWidth={1.85} />
            </button>
          </div>
        </div>

        {/* Active Focus Card */}
        <div
          className="p-2.5"
          style={{
            backgroundColor: theme.colors.card,
            border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
            borderRadius: theme.radius.card,
            boxShadow: theme.shadow.card,
          }}
        >
          <div className="mb-1 flex items-center justify-between gap-2">
            {activeFocus?.jira_key ? (
              <HyperlinkText
                href={jiraUrl(activeFocus.jira_key)}
                label={activeFocus.jira_key}
                onOpenLink={onOpenLink}
                variant="code"
                tier="reference"
                iconSize={10.5}
                className="text-[11px]"
              >
                {activeFocus.jira_key}
              </HyperlinkText>
            ) : (
              <span
                className="text-[11px] font-medium"
                style={{ color: theme.colors.muted }}
              >
                Active focus
              </span>
            )}

            <span
              className="inline-flex items-center gap-1 text-[11px] font-medium tabular-nums"
              style={{ color: theme.colors.secondary }}
            >
              <Clock
                size={10.5}
                strokeWidth={1.9}
                style={{ color: theme.colors.link }}
                aria-hidden="true"
              />
              {elapsed}
            </span>
          </div>

          {activeFocus ? (
            <>
              <div className="text-[12.5px] leading-snug">
                <HyperlinkText
                  href={activeFocusHref}
                  label={activeFocus.title}
                  onOpenLink={onOpenLink}
                  variant="title"
                  tier="primary"
                  iconSize={11.5}
                >
                  {activeFocus.title}
                </HyperlinkText>
              </div>

              <div className="mt-1.5">
                {editingBreadcrumb ? (
                  <div className="flex items-center gap-1">
                    <input
                      ref={breadcrumbRef}
                      type="text"
                      value={draftBreadcrumb}
                      onChange={(e) => setDraftBreadcrumb(e.target.value)}
                      onBlur={() => void commitBreadcrumb()}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          e.preventDefault();
                          void commitBreadcrumb();
                        } else if (e.key === "Escape") {
                          e.preventDefault();
                          setDraftBreadcrumb(activeFocus.breadcrumb ?? "");
                          setEditingBreadcrumb(false);
                        }
                      }}
                      placeholder="Where you left off…"
                      aria-label="Active focus breadcrumb"
                      className="h-6 min-w-0 flex-1 px-2 text-[11px] focus:outline-none"
                      style={{
                        backgroundColor: theme.colors.inset,
                        border: `1px solid ${theme.colors.borderStrong}`,
                        borderRadius: theme.radius.control,
                        color: theme.colors.primary,
                      }}
                    />
                    <button
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => void commitBreadcrumb()}
                      aria-label="Save breadcrumb"
                      className="inline-flex h-6 w-6 shrink-0 items-center justify-center"
                      style={{
                        color: theme.colors.ok.text,
                        backgroundColor: theme.colors.ok.bg,
                        borderRadius: theme.radius.control,
                      }}
                    >
                      <CircleCheck size={12.5} />
                    </button>
                    <button
                      type="button"
                      onMouseDown={(e) => e.preventDefault()}
                      onClick={() => {
                        setDraftBreadcrumb(activeFocus.breadcrumb ?? "");
                        setEditingBreadcrumb(false);
                      }}
                      aria-label="Cancel edit"
                      className="inline-flex h-6 w-6 shrink-0 items-center justify-center"
                      style={{
                        color: theme.colors.muted,
                        borderRadius: theme.radius.control,
                      }}
                    >
                      <X size={12.5} />
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => setEditingBreadcrumb(true)}
                    className="sample-hover-bg group -mx-1 flex w-[calc(100%+8px)] items-start gap-1.5 rounded-[6px] px-1 py-0.5 text-left text-[11px]"
                    style={{ color: theme.colors.secondary }}
                  >
                    <CornerDownRight
                      size={11}
                      strokeWidth={1.85}
                      className="mt-0.5 shrink-0"
                      style={{ color: theme.colors.muted }}
                      aria-hidden="true"
                    />
                    <span className="min-w-0 flex-1 truncate leading-snug">
                      {activeFocus.breadcrumb || "Add a context breadcrumb…"}
                    </span>
                    <Pencil
                      size={10}
                      strokeWidth={1.8}
                      className="mt-0.5 shrink-0 opacity-0 transition-opacity group-hover:opacity-80"
                      style={{ color: theme.colors.muted }}
                      aria-hidden="true"
                    />
                  </button>
                )}
              </div>
            </>
          ) : (
            <p className="text-[12px]" style={{ color: theme.colors.muted }}>
              No focus workstream pinned
            </p>
          )}
        </div>

        <SampleModeToggle
          mode={state.operating_mode}
          theme={theme}
          fullWidth
          onChange={(mode) => {
            void actions.setMode(mode);
          }}
        />
      </div>

      {/* Scrollable middle: Agents + Grouped Up Next */}
      <div className="min-h-0 flex-1 space-y-3.5 overflow-y-auto px-3 py-2.5">
        {/* Agents */}
        <section aria-label="Agent sessions" className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <span
              className="inline-flex items-center gap-1.5 text-[11.5px] font-semibold"
              style={{ color: theme.colors.secondary }}
            >
              <Terminal size={12.5} strokeWidth={1.9} aria-hidden="true" />
              Agents
            </span>
            <div className="flex items-center gap-2 text-[10.5px] tabular-nums">
              {waitingCount > 0 ? (
                <span style={{ color: theme.colors.warn.text }}>
                  {waitingCount} waiting
                </span>
              ) : null}
              {runningCount > 0 ? (
                <span style={{ color: theme.colors.ok.text }}>
                  {runningCount} running
                </span>
              ) : null}
            </div>
          </div>

          <div className="space-y-1.5">
            {activeSessions.map((session) => (
              <SessionRow
                key={session.session_id}
                session={session}
                theme={theme}
                onOpenLink={onOpenLink}
              />
            ))}

            {idleSessions.length > 0 ? (
              <div className="space-y-1">
                <button
                  type="button"
                  aria-expanded={showIdleAgents}
                  onClick={() => setShowIdleAgents((v) => !v)}
                  className="sample-hover-bg flex w-full items-center justify-between rounded-[6px] px-2 py-1 text-[10.5px]"
                  style={{ color: theme.colors.muted }}
                >
                  <span className="inline-flex items-center gap-1">
                    {showIdleAgents ? (
                      <ChevronDown size={11} />
                    ) : (
                      <ChevronRight size={11} />
                    )}
                    <span>
                      {idleSessions.length} idle session
                      {idleSessions.length === 1 ? "" : "s"}
                    </span>
                  </span>
                  <span className="truncate max-w-[120px]">
                    {idleSessions[0].repo_name}
                  </span>
                </button>
                {showIdleAgents
                  ? idleSessions.map((session) => (
                      <SessionRow
                        key={session.session_id}
                        session={session}
                        theme={theme}
                        onOpenLink={onOpenLink}
                      />
                    ))
                  : null}
              </div>
            ) : null}
          </div>
        </section>

        {/* Up Next Queue (Grouped) */}
        <section aria-label="Up next queue" className="space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <span
              className="text-[11.5px] font-semibold"
              style={{ color: theme.colors.secondary }}
            >
              Up next
            </span>
            <span
              className="px-1.5 py-0.5 text-[10.5px] font-medium leading-none tabular-nums"
              style={{
                backgroundColor: theme.colors.pill,
                color: theme.colors.secondary,
                borderRadius: theme.radius.pill,
              }}
            >
              {state.up_next.length}
            </span>
          </div>

          {groupedQueue.length === 0 ? (
            <div
              className="flex flex-col items-center gap-1.5 px-4 py-6 text-center"
              style={{
                backgroundColor: theme.colors.card,
                border: isBorderless
                  ? "none"
                  : `1px dashed ${theme.colors.borderStrong}`,
                borderRadius: theme.radius.card,
              }}
            >
              <CircleCheck
                size={18}
                strokeWidth={1.7}
                style={{ color: theme.colors.ok.text }}
                aria-hidden="true"
              />
              <p className="text-[12px] font-semibold">Queue is clear</p>
              <p className="text-[11px]" style={{ color: theme.colors.muted }}>
                {state.counts.held > 0
                  ? `${state.counts.held} held for Triage.`
                  : "Nothing needs attention right now."}
              </p>
            </div>
          ) : (
            <div className="space-y-3">
              {groupedQueue.map((group) => (
                <div key={group.id} className="space-y-1.5">
                  <div
                    className="flex items-center justify-between px-0.5 text-[10.5px] font-medium"
                    style={{ color: theme.colors.muted }}
                  >
                    <span>{group.label}</span>
                    <span className="tabular-nums">{group.items.length}</span>
                  </div>

                  <ul className="space-y-1.5">
                    {group.items.map((item) => {
                      shortcutSlot += 1;
                      const slot = shortcutSlot <= 5 ? shortcutSlot : null;
                      const age = formatRelativeAge(item.created_at);
                      const ws = item.workstream_id
                        ? wsMap.get(item.workstream_id)
                        : undefined;
                      const linkedSession = item.workstream_id
                        ? sessionByWorkstream.get(item.workstream_id)
                        : undefined;
                      const isClaude = item.source === "claude";
                      const termLabel = linkedSession
                        ? formatTerminalLabel(linkedSession.terminal_target)
                        : "Terminal";
                      const itemHref = isClaude
                        ? buildTerminalHref(
                            linkedSession?.terminal_target ?? "iterm2",
                            linkedSession?.cwd ?? ws?.repo_path,
                          )
                        : item.deep_link;
                      const contextText = shortSourceContext(
                        item,
                        isClaude ? termLabel : null,
                      );
                      const isHighlighted = Boolean(
                        highlightedWorkstreamId &&
                          item.workstream_id === highlightedWorkstreamId,
                      );

                      return (
                        <li
                          key={item.id}
                          className="sample-card-surface group relative px-2.5 py-2"
                          style={{
                            backgroundColor: theme.colors.card,
                            border: isBorderless
                              ? "none"
                              : `1px solid ${
                                  isHighlighted
                                    ? theme.colors.focus.border
                                    : theme.colors.border
                                }`,
                            borderRadius: theme.radius.card,
                            boxShadow:
                              theme.cardVariant === "elevated"
                                ? "0 1px 2px rgba(15, 23, 42, 0.03)"
                                : "none",
                          }}
                        >
                          {/* Source + effort + age/score row */}
                          <div className="mb-1.5 flex items-center justify-between gap-1.5">
                            <div className="flex min-w-0 items-center gap-1.5">
                              <SourceTag
                                source={item.source}
                                theme={theme}
                                context={contextText}
                                size="sm"
                              />
                              <SampleEffortTag
                                bucket={item.effort_bucket}
                                theme={theme}
                              />
                            </div>

                            <div
                              className="flex shrink-0 items-center gap-1 text-[10px] tabular-nums"
                              style={{ color: theme.colors.muted }}
                            >
                              {slot ? (
                                <kbd
                                  className="px-1 py-px leading-none"
                                  style={{
                                    backgroundColor: theme.colors.inset,
                                    border: isBorderless
                                      ? "none"
                                      : `1px solid ${theme.colors.border}`,
                                    borderRadius: "4px",
                                  }}
                                >
                                  ⌥{slot}
                                </kbd>
                              ) : null}
                              <span>{age}</span>
                            </div>
                          </div>

                          {/* 2-Tier Hyperlinked Summary */}
                          <div className="text-[12px] leading-snug">
                            <HyperlinkText
                              href={itemHref}
                              label={
                                isClaude
                                  ? `Focused ${termLabel} — ${linkedSession?.repo_name ?? "Claude"}`
                                  : item.imperative_summary
                              }
                              onOpenLink={onOpenLink}
                              variant="title"
                              tier="primary"
                              linkKind={isClaude ? "terminal" : "external"}
                              iconSize={11}
                            >
                              {item.imperative_summary}
                            </HyperlinkText>
                          </div>

                          {/* Footer: Workstream tag + sender + Done (always visible) + secondary hover actions */}
                          <div className="mt-1.5 flex min-h-[22px] items-center justify-between gap-1.5">
                            <div className="flex min-w-0 items-center gap-1.5">
                              {ws ? (
                                <WorkstreamTag
                                  label={ws.jira_key || ws.title}
                                  tone={getWorkstreamTone(ws, activeFocus?.id)}
                                  theme={theme}
                                  active={isHighlighted}
                                  onSelect={
                                    onSelectWorkstream
                                      ? () => onSelectWorkstream(ws.id)
                                      : undefined
                                  }
                                />
                              ) : item.sender ? (
                                <span
                                  className="inline-flex min-w-0 items-center gap-1 text-[10.5px]"
                                  style={{ color: theme.colors.muted }}
                                >
                                  <UserRound
                                    size={10}
                                    strokeWidth={1.8}
                                    className="shrink-0"
                                    aria-hidden="true"
                                  />
                                  <span className="truncate">{item.sender}</span>
                                </span>
                              ) : null}

                              <ScoreChip
                                score={item.priority_score}
                                breakdown={item.score_breakdown}
                                theme={theme}
                              />
                            </div>

                            <div className="flex shrink-0 items-center gap-0.5">
                              <div className="flex items-center gap-0.5 opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
                                <SampleSnoozeMenu
                                  theme={theme}
                                  compact
                                  align="right"
                                  onSnooze={(preset: SnoozePreset) =>
                                    void actions.snoozeItem(item.id, preset)
                                  }
                                />
                                <button
                                  type="button"
                                  aria-label="Mark waiting"
                                  title="Waiting"
                                  onClick={() =>
                                    void actions.markWaitingItem(item.id)
                                  }
                                  className="sample-hover-bg inline-flex h-6 w-6 items-center justify-center"
                                  style={{
                                    color: theme.colors.secondary,
                                    borderRadius: theme.radius.control,
                                  }}
                                >
                                  <Hourglass size={11.5} strokeWidth={1.85} />
                                </button>
                                <button
                                  type="button"
                                  aria-label="Pin focus"
                                  title="Pin focus"
                                  onClick={() =>
                                    void actions.pinItemFocus(item.id)
                                  }
                                  className="sample-hover-bg inline-flex h-6 w-6 items-center justify-center"
                                  style={{
                                    color: theme.colors.link,
                                    borderRadius: theme.radius.control,
                                  }}
                                >
                                  <Pin size={11.5} strokeWidth={1.85} />
                                </button>
                              </div>

                              {/* Always-visible quiet Done action */}
                              <button
                                type="button"
                                aria-label={`Mark ${item.imperative_summary} done`}
                                title="Mark done"
                                onClick={() =>
                                  void actions.resolveItem(item.id)
                                }
                                className="sample-hover-bg inline-flex h-6 w-6 items-center justify-center opacity-70 hover:opacity-100"
                                style={{
                                  color: theme.colors.ok.text,
                                  borderRadius: theme.radius.control,
                                }}
                              >
                                <CircleCheck size={13} strokeWidth={1.9} />
                              </button>
                            </div>
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>

      {/* Footer Quick Dump + Radar Summary */}
      <footer
        className="shrink-0 space-y-2 px-3 py-2.5"
        style={{
          borderTop: `1px solid ${theme.colors.divider}`,
        }}
      >
        <form onSubmit={(e) => void handleQuickDump(e)} className="relative">
          <Plus
            size={12.5}
            strokeWidth={2}
            className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2"
            style={{ color: theme.colors.muted }}
            aria-hidden="true"
          />
          <input
            type="text"
            value={quickNote}
            onChange={(e) => setQuickNote(e.target.value)}
            placeholder="Quick note… (⌥Space)"
            aria-label="Quick note capture"
            className="h-8 w-full pl-8 pr-8 text-[11.5px] focus:outline-none"
            style={{
              backgroundColor: theme.colors.card,
              border: isBorderless
                ? "none"
                : `1px solid ${theme.colors.border}`,
              borderRadius: theme.radius.control,
              color: theme.colors.primary,
            }}
          />
          {noteSaved ? (
            <CircleCheck
              size={13.5}
              strokeWidth={2.1}
              className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2"
              style={{ color: theme.colors.ok.text }}
              aria-label="Saved"
            />
          ) : null}
        </form>

        <button
          type="button"
          onClick={onOpenRadar}
          className="sample-card-surface flex h-8 w-full items-center justify-between gap-2 px-2.5 text-[11.5px] font-medium"
          style={{
            backgroundColor: theme.colors.card,
            border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
            borderRadius: theme.radius.control,
            color: theme.colors.primary,
          }}
        >
          <span className="inline-flex items-center gap-1.5">
            <Compass
              size={13}
              strokeWidth={1.9}
              style={{ color: theme.colors.link }}
              aria-hidden="true"
            />
            <span className="font-semibold">Radar</span>
          </span>
          <span className="flex items-center gap-1.5 text-[10.5px] tabular-nums">
            <span
              className="px-1.5 py-0.5 leading-none"
              style={{
                backgroundColor: theme.colors.pill,
                color: theme.colors.secondary,
                borderRadius: theme.radius.pill,
              }}
            >
              {state.counts.held} held
            </span>
            <span
              className="px-1.5 py-0.5 leading-none"
              style={{
                backgroundColor: theme.colors.pill,
                color: theme.colors.muted,
                borderRadius: theme.radius.pill,
              }}
            >
              {state.counts.muted} muted
            </span>
          </span>
        </button>
      </footer>
    </aside>
  );
}
