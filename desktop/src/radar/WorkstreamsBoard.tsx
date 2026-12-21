import { useEffect, useMemo, useRef, useState } from "react";
import { safeHref } from "../lib/url";
import {
  AlertCircle,
  AppWindow,
  ArrowDown,
  ArrowUp,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  FileDiff,
  GitBranch,
  GitPullRequest,
  Layers,
  Pencil,
  Pin,
  PinOff,
  RefreshCw,
  Terminal,
  Trash2,
} from "lucide-react";
import { EffortBadge } from "../components/EffortBadge";
import { SourceIcon } from "../components/SourceIcon";
import { formatRelativeAge } from "../lib/api";
import {
  deriveWorkstreamPriority,
  PRIORITY_TIER_ORDER,
  stepPriority,
} from "../lib/attentionTopics";
import { openDeepLink } from "../lib/tauri";
import type {
  AttentionItemDTO,
  ClaudeSessionDTO,
  ClaudeSessionState,
  CockpitActions,
  SourceHealthDTO,
  WorkstreamDTO,
  WorkstreamPriorityTier,
} from "../types/cockpit";

const PRIORITY_META: Record<
  WorkstreamPriorityTier,
  {
    label: string;
    dotClass: string;
    labelClass: string;
    ruleClass: string;
    expandedCardClass: string;
    collapsedCardClass: string;
  }
> = {
  critical: {
    label: "Urgent",
    dotClass: "bg-[#C95B48]",
    labelClass: "text-[#9E3C2B]",
    ruleClass: "bg-[#EDBEB5]",
    expandedCardClass:
      "sticky-note-card border-l-[3px] border-l-[#C95B48]",
    collapsedCardClass:
      "sticky-note-card border-l-[3px] border-l-[#C95B48] hover:bg-[#FBF9F2]",
  },
  high: {
    label: "High priority",
    dotClass: "bg-[#DDAF45]",
    labelClass: "text-[#292820]",
    ruleClass: "bg-[#EAD39C]",
    expandedCardClass: "sticky-note-card",
    collapsedCardClass: "sticky-note-card hover:bg-[#FBF9F2]",
  },
  normal: {
    label: "Active",
    dotClass: "bg-[#5285B8]",
    labelClass: "text-[#292820]",
    ruleClass: "bg-[#E2DAC8]",
    expandedCardClass: "sticky-note-card",
    collapsedCardClass: "sticky-note-card hover:bg-[#FBF9F2]",
  },
  low: {
    label: "Low priority",
    dotClass: "bg-[#858174]",
    labelClass: "text-[#292820]",
    ruleClass: "bg-[#E2DAC8]",
    expandedCardClass: "sticky-note-card",
    collapsedCardClass: "sticky-note-card hover:bg-[#FBF9F2]",
  },
};

export interface WorkstreamsBoardProps {
  workstreams: WorkstreamDTO[];
  actions: CockpitActions;
  onDuty?: boolean;
  sourceHealth?: SourceHealthDTO[];
}

function parsePrLabel(prUrl: string): string {
  const match = /\/pull\/(\d+)/i.exec(prUrl);
  return match ? `PR #${match[1]}` : "Pull request";
}

function formatDiffDisplay(stat?: string | null): string | null {
  if (!stat) return null;
  const plusMinus = /\+(\d+)\s*\/\s*-(\d+)/.exec(stat);
  if (plusMinus) return `+${plusMinus[1]} / -${plusMinus[2]}`;
  const insDel = /(\d+)\s+insertion.*?(\d+)\s+deletion/i.exec(stat);
  if (insDel) return `+${insDel[1]} / -${insDel[2]}`;
  const spacePm = /\+(\d+)\s+-(\d+)/.exec(stat);
  if (spacePm) return `+${spacePm[1]} / -${spacePm[2]}`;
  return stat;
}

function formatStatusText(status: string): string {
  if (!status.includes("_") && status !== status.toUpperCase()) return status;
  const lower = status.toLowerCase().replace(/_/g, " ");
  const cased = lower.charAt(0).toUpperCase() + lower.slice(1);
  return cased
    .replace(/\bci\b/gi, "CI")
    .replace(/\bpr\b/gi, "PR")
    .replace(/\bdlq\b/gi, "DLQ");
}

type PrKind = "error" | "success" | "warning";

function getPrKind(status?: string | null): PrKind {
  if (!status) return "warning";
  const s = status.toLowerCase();
  if (
    s.includes("fail") ||
    s.includes("error") ||
    s.includes("changes") ||
    s.includes("conflict")
  ) {
    return "error";
  }
  if (
    s.includes("approv") ||
    s.includes("merg") ||
    s.includes("pass") ||
    s.includes("green") ||
    s.includes("success")
  ) {
    return "success";
  }
  return "warning";
}

const SESSION_META: Record<
  ClaudeSessionState,
  { dotClass: string; label: string; pillClass: string; isWaiting: boolean }
> = {
  WAITING_APPROVAL: {
    dotClass: "bg-[#DDAF45]",
    label: "Waiting approval",
    pillClass: "border-[#E6CE8D] bg-[#F6E6BD] text-[#594110]",
    isWaiting: true,
  },
  WAITING_INPUT: {
    dotClass: "bg-[#5285B8]",
    label: "Waiting input",
    pillClass: "border-[#BBD2E8] bg-[#E3EEF8] text-[#2D5B8A]",
    isWaiting: true,
  },
  READY: {
    dotClass: "bg-[#79A989]",
    label: "Ready to review",
    pillClass: "border-[#B5D5BF] bg-[#DCEEE1] text-[#2B5A3B]",
    isWaiting: true,
  },
  RUNNING: {
    dotClass: "bg-[#79A989]",
    label: "Running",
    pillClass: "border-[#B5D5BF] bg-[#DCEEE1] text-[#2B5A3B]",
    isWaiting: false,
  },
  IDLE: {
    dotClass: "bg-[#DDAF45]",
    label: "Idle",
    pillClass: "border-[#E6CE8D] bg-[#F6E6BD] text-[#594110]",
    isWaiting: false,
  },
};

function ReviewStatusBadge({ status }: { status?: string | null }) {
  if (!status) return null;
  const kind = getPrKind(status);
  const label = formatStatusText(status);

  if (kind === "error") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-[#EDBEB5] bg-[#FCEAE6] px-2.5 py-1 text-[12px] font-semibold leading-none text-[#9E3C2B] shrink-0">
        {label.toLowerCase().includes("fail") ? (
          <AlertCircle size={13} strokeWidth={1.9} aria-hidden="true" />
        ) : (
          <RefreshCw size={12} strokeWidth={1.9} aria-hidden="true" />
        )}
        <span>{label}</span>
      </span>
    );
  }

  if (kind === "success") {
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full border border-[#B5D5BF] bg-[#DCEEE1] px-2.5 py-1 text-[12px] font-semibold leading-none text-[#2B5A3B] shrink-0">
        <Check size={13} strokeWidth={2} aria-hidden="true" />
        <span>{label}</span>
      </span>
    );
  }

  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-[#E6CE8D] bg-[#F6E6BD] px-2.5 py-1 text-[12px] font-semibold leading-none text-[#594110] shrink-0">
      <Clock size={12} strokeWidth={1.9} aria-hidden="true" />
      <span>{label}</span>
    </span>
  );
}

function SessionActivityRow({
  session,
  busy,
  onComplete,
  onDismiss,
}: {
  session: ClaudeSessionDTO;
  busy: boolean;
  onComplete: (sessionId: string) => void;
  onDismiss: (sessionId: string) => void;
}) {
  const meta = SESSION_META[session.state] ?? SESSION_META.IDLE;
  const title =
    session.last_summary || session.git_branch || session.repo_name;
  const age = formatRelativeAge(session.updated_at);

  return (
    <li className="flex min-w-0 items-center justify-between gap-2.5 py-2.5 first:pt-1 last:pb-0.5">
      <div className="flex min-w-0 flex-1 items-start gap-2.5">
        <Terminal
          size={15}
          strokeWidth={1.8}
          className="mt-0.5 shrink-0 text-[#858174]"
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1">
          <button
            type="button"
            onClick={() =>
              void openDeepLink({
                session_id: session.session_id,
                terminal_target: session.terminal_target,
                cwd: session.cwd,
              })
            }
            title={title}
            className="block max-w-full truncate text-left text-[13.5px] font-medium leading-snug text-[#292820] transition-colors hover:text-[#5285B8]"
          >
            {title}
          </button>
          <div className="mt-0.5 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-[11.5px] text-[#858174] tabular-nums">
            <span className="text-[#858174]">{session.repo_name}</span>
            {session.git_branch ? (
              <>
                <span aria-hidden="true">·</span>
                <span className="max-w-[180px] truncate font-mono text-[11px]">
                  {session.git_branch}
                </span>
              </>
            ) : null}
            {age ? (
              <>
                <span aria-hidden="true">·</span>
                <span>{age}</span>
              </>
            ) : null}
          </div>
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-1">
        {session.state !== "IDLE" ? (
          <button
            type="button"
            disabled={busy}
            aria-label={`Complete session ${title}`}
            title="Mark session complete"
            onClick={() => onComplete(session.session_id)}
            className="inline-flex h-6 w-6 items-center justify-center rounded-[6px] text-[#858174] transition-colors hover:bg-[#DCEEE1] hover:text-[#2B5A3B] disabled:opacity-40"
          >
            <Check size={13} strokeWidth={2} aria-hidden="true" />
          </button>
        ) : null}
        <button
          type="button"
          aria-label={`Focus Claude Desktop for ${title}`}
          title="Focus Claude Desktop"
          onClick={() =>
            void openDeepLink({
              session_id: session.session_id,
              cwd: session.cwd,
              prefer_desktop: true,
            })
          }
          className="inline-flex h-6 w-6 items-center justify-center rounded-[6px] text-[#858174] transition-colors hover:bg-[#E3EEF8] hover:text-[#2D5B8A]"
        >
          <AppWindow size={12.5} strokeWidth={1.85} aria-hidden="true" />
        </button>
        <button
          type="button"
          disabled={busy}
          aria-label={`Remove session ${title}`}
          title="Remove irrelevant session"
          onClick={() => onDismiss(session.session_id)}
          className="inline-flex h-6 w-6 items-center justify-center rounded-[6px] text-[#858174] transition-colors hover:bg-[#FCEAE6] hover:text-[#9E3C2B] disabled:opacity-40"
        >
          <Trash2 size={12.5} strokeWidth={1.85} aria-hidden="true" />
        </button>
        <span
          className={`inline-flex shrink-0 items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11.5px] font-semibold leading-none ${meta.pillClass}`}
        >
          <span
            className={`h-1.5 w-1.5 rounded-full ${meta.dotClass}`}
            aria-hidden="true"
          />
          <span>{meta.label}</span>
        </span>
      </div>
    </li>
  );
}

function ActivityRow({
  item,
  ws,
  busy,
  onResolve,
}: {
  item: AttentionItemDTO;
  ws: WorkstreamDTO;
  busy: boolean;
  onResolve: (id: string) => void;
}) {
  const primarySession = ws.sessions[0] ?? null;
  const contextChip =
    item.source === "slack" && item.channel_or_context
      ? item.channel_or_context
      : item.source === "jira" && ws.jira_key
        ? ws.jira_key
        : null;

  const isLocalClaude = item.source === "claude" && !item.deep_link;

  return (
    <li className="group flex min-w-0 items-center gap-2.5 py-2.5 first:pt-1 last:pb-0.5">
      <SourceIcon source={item.source} size={16} />

      <div className="min-w-0 max-w-full flex-1 overflow-hidden flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-[13.5px] leading-snug">
        {contextChip ? (
          safeHref(item.deep_link) ? (
            <a
              href={safeHref(item.deep_link)}
              target="_blank"
              rel="noopener noreferrer"
              onClick={(e) => {
                e.preventDefault();
                void openDeepLink({ deep_link: item.deep_link });
              }}
              className="shrink-0 font-semibold text-[#5285B8] hover:underline hover:underline-offset-2"
            >
              {contextChip}
            </a>
          ) : (
            <span className="shrink-0 font-semibold text-[#5285B8]">
              {contextChip}
            </span>
          )
        ) : null}

        {isLocalClaude ? (
          <button
            type="button"
            onClick={() =>
              void openDeepLink({
                item_id: item.id,
                session_id: primarySession?.session_id,
                terminal_target: primarySession?.terminal_target,
                cwd: primarySession?.cwd ?? ws.repo_path,
              })
            }
            className="min-w-0 max-w-full truncate text-left font-medium text-[#292820] transition-colors hover:text-[#5285B8]"
          >
            {item.imperative_summary}
          </button>
        ) : safeHref(item.deep_link) ? (
          <a
            href={safeHref(item.deep_link)}
            target="_blank"
            rel="noopener noreferrer"
            onClick={(e) => {
              e.preventDefault();
              void openDeepLink({ deep_link: item.deep_link });
            }}
            className="min-w-0 max-w-full truncate font-medium text-[#292820] transition-colors hover:text-[#5285B8] hover:underline hover:underline-offset-2"
          >
            {item.imperative_summary}
          </a>
        ) : (
          <span className="min-w-0 max-w-full truncate font-medium text-[#292820]">
            {item.imperative_summary}
          </span>
        )}
      </div>

      <div className="flex shrink-0 items-center gap-1.5">
        {item.status === "waiting_reply" ? (
          <span className="inline-flex items-center rounded-full border border-[#E6CE8D] bg-[#F6E6BD] px-2 py-0.5 text-[11px] font-semibold leading-none text-[#594110]">
            Waiting
          </span>
        ) : null}
        <EffortBadge bucket={item.effort_bucket} variant="inline" />
        <button
          type="button"
          disabled={busy}
          onClick={() => onResolve(item.id)}
          title="Mark done"
          aria-label={`Mark ${item.imperative_summary} done`}
          className="hidden h-6 w-6 items-center justify-center rounded-[6px] text-[#858174] opacity-0 transition-all hover:bg-[#DCEEE1] hover:text-[#2B5A3B] sm:inline-flex group-hover:opacity-100 focus-visible:opacity-100 disabled:opacity-40"
        >
          <Check size={14} strokeWidth={2} />
        </button>
      </div>
    </li>
  );
}

function WorkstreamItem({
  ws,
  tier,
  expanded,
  onToggleExpand,
  actions,
}: {
  ws: WorkstreamDTO;
  tier: WorkstreamPriorityTier;
  expanded: boolean;
  onToggleExpand: () => void;
  actions: CockpitActions;
}) {
  const [editingBreadcrumb, setEditingBreadcrumb] = useState(false);
  const [draftBreadcrumb, setDraftBreadcrumb] = useState(ws.breadcrumb ?? "");
  const [savingBreadcrumb, setSavingBreadcrumb] = useState(false);
  const [pinBusy, setPinBusy] = useState(false);
  const [resolveBusy, setResolveBusy] = useState(false);
  const [priorityBusy, setPriorityBusy] = useState(false);
  const [busyItemId, setBusyItemId] = useState<string | null>(null);
  const [busySessionId, setBusySessionId] = useState<string | null>(null);
  const [showAllIdleSessions, setShowAllIdleSessions] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!editingBreadcrumb) {
      setDraftBreadcrumb(ws.breadcrumb ?? "");
    }
  }, [ws.breadcrumb, editingBreadcrumb]);

  useEffect(() => {
    if (editingBreadcrumb) {
      inputRef.current?.focus();
      inputRef.current?.select();
    }
  }, [editingBreadcrumb]);

  const commitBreadcrumb = async () => {
    const trimmed = draftBreadcrumb.trim();
    const current = (ws.breadcrumb ?? "").trim();
    if (trimmed === current) {
      setEditingBreadcrumb(false);
      return;
    }

    setSavingBreadcrumb(true);
    try {
      await actions.updateWorkstream(ws.id, {
        breadcrumb: trimmed || null,
      });
    } finally {
      setSavingBreadcrumb(false);
      setEditingBreadcrumb(false);
    }
  };

  const handlePinToggle = async () => {
    setPinBusy(true);
    try {
      await actions.pinWorkstream(ws.id);
    } finally {
      setPinBusy(false);
    }
  };

  const handleResolveWorkstream = async () => {
    setResolveBusy(true);
    try {
      await actions.resolveWorkstream(ws.id);
    } finally {
      setResolveBusy(false);
    }
  };

  const handleStepPriority = async (direction: "up" | "down") => {
    const nextTier = stepPriority(tier, direction);
    if (!nextTier) return;
    setPriorityBusy(true);
    try {
      await actions.updateWorkstream(ws.id, { priority_override: nextTier });
    } finally {
      setPriorityBusy(false);
    }
  };

  const handleResolveItem = async (itemId: string) => {
    setBusyItemId(itemId);
    try {
      await actions.resolveItem(itemId);
    } finally {
      setBusyItemId(null);
    }
  };

  const handleCompleteSession = async (sessionId: string) => {
    setBusySessionId(sessionId);
    try {
      await actions.completeSession(sessionId);
    } finally {
      setBusySessionId((curr) => (curr === sessionId ? null : curr));
    }
  };

  const handleDismissSession = async (sessionId: string) => {
    setBusySessionId(sessionId);
    try {
      await actions.dismissSession(sessionId);
    } finally {
      setBusySessionId((curr) => (curr === sessionId ? null : curr));
    }
  };

  const openItems = ws.items.filter((i) => i.status !== "resolved");
  const diffStat = formatDiffDisplay(
    ws.uncommitted_diff_stat || ws.sessions[0]?.diff_stat,
  );
  const age = formatRelativeAge(ws.updated_at);
  const prKind = getPrKind(ws.pr_status);
  const priorityMeta = PRIORITY_META[tier];
  const activeAgentDot = ws.sessions.some((s) => s.state === "WAITING_APPROVAL")
    ? "bg-[#DDAF45]"
    : ws.sessions.some((s) => s.state === "WAITING_INPUT")
      ? "bg-[#5285B8]"
      : ws.sessions.some((s) => s.state === "RUNNING")
        ? "bg-[#79A989]"
        : null;

  const pinnedAccentExpanded =
    ws.is_pinned_focus && tier !== "critical"
      ? "sticky-note-card border-[#BBD2E8]"
      : priorityMeta.expandedCardClass;
  const pinnedAccentCollapsed =
    ws.is_pinned_focus && tier !== "critical"
      ? "sticky-note-card border-[#BBD2E8] hover:bg-[#FBF9F2]"
      : priorityMeta.collapsedCardClass;

  if (!expanded) {
    return (
      <article
        className={`min-w-0 overflow-hidden rounded-[14px] transition-colors ${pinnedAccentCollapsed}`}
      >
        <div
          role="button"
          tabIndex={0}
          aria-expanded={false}
          onClick={onToggleExpand}
          onKeyDown={(e) => {
            if (e.target !== e.currentTarget) return;
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              onToggleExpand();
            }
          }}
          className="flex min-w-0 flex-col gap-1.5 px-4 py-3 cursor-pointer outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-[#5285B8] rounded-[14px]"
        >
          {/* Top row */}
          <div className="flex min-w-0 items-center gap-2.5">
            <ChevronRight
              size={15}
              strokeWidth={1.9}
              className="shrink-0 text-[#858174]"
              aria-hidden="true"
            />

            {ws.jira_key ? (
              <span className="shrink-0 text-[13.5px] font-semibold text-[#5285B8] underline decoration-[#5285B8]/40 underline-offset-2 tabular-nums">
                {ws.jira_key}
              </span>
            ) : null}

            <h3 className="min-w-0 flex-1 truncate text-[14.5px] font-semibold text-[#292820]">
              {ws.title}
            </h3>

            <div className="flex shrink-0 items-center gap-0.5">
              <button
                type="button"
                disabled={priorityBusy || tier === "critical"}
                onClick={(e) => {
                  e.stopPropagation();
                  void handleStepPriority("up");
                }}
                aria-label={`Increase priority for ${ws.title}`}
                title="Increase priority"
                className="inline-flex h-7 w-6 items-center justify-center rounded-[6px] text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#594110] disabled:opacity-25"
              >
                <ArrowUp size={13.5} strokeWidth={1.9} aria-hidden="true" />
              </button>
              <button
                type="button"
                disabled={priorityBusy || tier === "low"}
                onClick={(e) => {
                  e.stopPropagation();
                  void handleStepPriority("down");
                }}
                aria-label={`Decrease priority for ${ws.title}`}
                title="Decrease priority"
                className="inline-flex h-7 w-6 items-center justify-center rounded-[6px] text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820] disabled:opacity-25"
              >
                <ArrowDown size={13.5} strokeWidth={1.9} aria-hidden="true" />
              </button>
              <button
                type="button"
                disabled={resolveBusy}
                onClick={(e) => {
                  e.stopPropagation();
                  void handleResolveWorkstream();
                }}
                aria-label={`Complete workstream ${ws.title}`}
                title="Mark workstream done"
                className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-[6px] text-[#858174] transition-colors hover:bg-[#DCEEE1] hover:text-[#2B5A3B] disabled:opacity-40"
              >
                <CheckCircle2 size={15} strokeWidth={1.85} aria-hidden="true" />
              </button>
            </div>
          </div>

          {/* Bottom metadata row */}
          <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 pl-6 text-[12px] text-[#858174]">
            {ws.is_stale ? (
              <span className="inline-flex items-center gap-1 rounded-full border border-[#E6CE8D] bg-[#F6E6BD] px-2 py-0.5 text-[11.5px] font-semibold leading-none text-[#594110]">
                <Clock size={11} strokeWidth={1.9} aria-hidden="true" />
                <span>Stale &gt;3h</span>
              </span>
            ) : prKind === "error" && ws.pr_status ? (
              <span className="inline-flex items-center gap-1 rounded-full border border-[#EDBEB5] bg-[#FCEAE6] px-2 py-0.5 text-[11.5px] font-semibold leading-none text-[#9E3C2B]">
                <AlertCircle size={11} strokeWidth={1.9} aria-hidden="true" />
                <span>{formatStatusText(ws.pr_status)}</span>
              </span>
            ) : ws.pr_status ? (
              <ReviewStatusBadge status={ws.pr_status} />
            ) : null}

            {ws.jira_status ? (
              <span className="text-[11.5px] text-[#858174]">
                {ws.jira_status}
              </span>
            ) : null}

            {activeAgentDot ? (
              <span
                className={`h-2 w-2 rounded-full shrink-0 ${activeAgentDot}`}
                title="Linked agent session active"
                aria-hidden="true"
              />
            ) : null}

            {openItems.length > 0 ? (
              <span className="text-[#858174] tabular-nums">
                {openItems.length} open
              </span>
            ) : null}

            {diffStat ? (
              <span className="font-mono text-[11.5px] text-[#858174] tabular-nums">
                {diffStat}
              </span>
            ) : null}

            <span className="ml-auto text-[12px] text-[#858174] tabular-nums">
              {age}
            </span>
          </div>
        </div>
      </article>
    );
  }

  return (
    <article
      className={`flex min-w-0 flex-col overflow-hidden rounded-[14px] p-4 sm:p-5 transition-colors ${pinnedAccentExpanded}`}
    >
      {/* Header */}
      <div className="flex min-w-0 flex-col gap-2.5">
        <div className="flex min-w-0 items-start justify-between gap-2">
          <div className="flex min-w-0 flex-1 items-start gap-2">
            <button
              type="button"
              aria-expanded={true}
              aria-label={`Collapse ${ws.title}`}
              onClick={onToggleExpand}
              className="mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-[6px] text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820]"
            >
              <ChevronDown size={16} strokeWidth={1.9} aria-hidden="true" />
            </button>

            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                {ws.jira_key ? (
                  (() => {
                    const jiraUrl = safeHref(
                      ws.items.find(
                        (it) =>
                          it.source === "jira" &&
                          it.deep_link &&
                          it.deep_link.includes(ws.jira_key!),
                      )?.deep_link,
                    );
                    return jiraUrl ? (
                      <a
                        href={jiraUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        onClick={(e) => {
                          e.preventDefault();
                          void openDeepLink({ deep_link: jiraUrl });
                        }}
                        className="shrink-0 text-[14.5px] font-semibold text-[#5285B8] underline decoration-[#5285B8]/40 underline-offset-2 tabular-nums hover:decoration-[#5285B8]"
                      >
                        {ws.jira_key}
                      </a>
                    ) : (
                      <span className="shrink-0 text-[14.5px] font-semibold text-[#5285B8] tabular-nums">
                        {ws.jira_key}
                      </span>
                    );
                  })()
                ) : null}

                <h3 className="min-w-0 text-[16.5px] font-bold leading-snug tracking-[-0.015em] text-[#292820] break-words">
                  {safeHref(ws.pr_url) ? (
                    <a
                      href={safeHref(ws.pr_url)}
                      target="_blank"
                      rel="noopener noreferrer"
                      onClick={(e) => {
                        e.preventDefault();
                        void openDeepLink({ deep_link: ws.pr_url });
                      }}
                      className="transition-colors hover:text-[#5285B8]"
                    >
                      {ws.title}
                    </a>
                  ) : (
                    ws.title
                  )}
                </h3>
              </div>
            </div>
          </div>

          {/* Right Header Controls */}
          <div className="flex shrink-0 items-center gap-1">
            <button
              type="button"
              disabled={priorityBusy || tier === "critical"}
              onClick={() => void handleStepPriority("up")}
              aria-label={`Increase priority for ${ws.title}`}
              title={
                ws.priority_override
                  ? `Priority manually set (${PRIORITY_META[tier].label}) — increase`
                  : "Increase priority"
              }
              className={`inline-flex h-7 w-6 items-center justify-center rounded-[6px] transition-colors disabled:opacity-25 ${
                ws.priority_override && (tier === "critical" || tier === "high")
                  ? "text-[#594110] hover:bg-[#F6E6BD]"
                  : "text-[#858174] hover:bg-[#F3EFE3] hover:text-[#594110]"
              }`}
            >
              <ArrowUp size={13.5} strokeWidth={1.9} aria-hidden="true" />
            </button>

            <button
              type="button"
              disabled={priorityBusy || tier === "low"}
              onClick={() => void handleStepPriority("down")}
              aria-label={`Decrease priority for ${ws.title}`}
              title="Decrease priority"
              className="inline-flex h-7 w-6 items-center justify-center rounded-[6px] text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820] disabled:opacity-25"
            >
              <ArrowDown size={13.5} strokeWidth={1.9} aria-hidden="true" />
            </button>

            <button
              type="button"
              disabled={pinBusy}
              onClick={() => void handlePinToggle()}
              aria-pressed={ws.is_pinned_focus}
              title={
                ws.is_pinned_focus
                  ? "Pinned as active focus (click to unpin)"
                  : "Pin as active focus"
              }
              className={`inline-flex h-7 w-7 items-center justify-center rounded-[6px] transition-colors disabled:opacity-40 ${
                ws.is_pinned_focus
                  ? "text-[#5285B8] hover:bg-[#E3EEF8]"
                  : "text-[#858174] hover:bg-[#F3EFE3] hover:text-[#292820]"
              }`}
            >
              {ws.is_pinned_focus ? (
                <PinOff size={14} strokeWidth={1.85} aria-hidden="true" />
              ) : (
                <Pin size={14} strokeWidth={1.85} aria-hidden="true" />
              )}
            </button>

            <button
              type="button"
              disabled={resolveBusy}
              onClick={() => void handleResolveWorkstream()}
              aria-label={`Complete workstream ${ws.title}`}
              title="Mark workstream done"
              className="inline-flex h-7 items-center gap-1.5 rounded-full border border-[#E8E1D2] bg-[#FFFEFA] px-3 text-[12px] font-semibold text-[#292820] transition-colors hover:border-[#79A989] hover:bg-[#DCEEE1] hover:text-[#2B5A3B] disabled:opacity-40"
            >
              <CheckCircle2 size={13} strokeWidth={1.9} aria-hidden="true" />
              <span>Complete</span>
            </button>
          </div>
        </div>

        {/* Status & Metadata row */}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 pl-8 text-[12px] text-[#858174]">
          {ws.is_stale ? (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-[#E6CE8D] bg-[#F6E6BD] px-2.5 py-0.5 text-[11.5px] font-semibold leading-none text-[#594110]">
              <Clock size={11} strokeWidth={1.9} aria-hidden="true" />
              <span>Stale &gt;3h</span>
            </span>
          ) : null}

          <ReviewStatusBadge status={ws.pr_status} />

          {ws.jira_status ? (
            <span className="rounded-full border border-[#E8E1D2] bg-[#F3EFE3] px-2 py-0.5 text-[11.5px] font-medium leading-none text-[#858174]">
              {ws.jira_status}
            </span>
          ) : null}

          {ws.git_branch ? (
            <span className="inline-flex max-w-full items-center gap-1">
              <GitBranch
                size={13}
                strokeWidth={1.75}
                className="shrink-0 text-[#858174]"
                aria-hidden="true"
              />
              <span className="truncate font-mono text-[11.5px]">
                {ws.git_branch}
              </span>
            </span>
          ) : null}

          {ws.pr_url && safeHref(ws.pr_url) ? (
            <span className="inline-flex items-center gap-1">
              <GitPullRequest
                size={13}
                strokeWidth={1.75}
                className="shrink-0 text-[#858174]"
                aria-hidden="true"
              />
              <a
                href={safeHref(ws.pr_url)}
                target="_blank"
                rel="noopener noreferrer"
                onClick={(e) => {
                  e.preventDefault();
                  void openDeepLink({ deep_link: ws.pr_url });
                }}
                className="font-semibold text-[#5285B8] underline decoration-[#5285B8]/40 underline-offset-2 transition-colors hover:decoration-[#5285B8]"
              >
                {parsePrLabel(ws.pr_url)}
              </a>
            </span>
          ) : null}

          {diffStat ? (
            <span className="inline-flex items-center gap-1 font-mono text-[11.5px] text-[#858174] tabular-nums">
              <FileDiff
                size={13}
                strokeWidth={1.75}
                className="shrink-0 text-[#858174]"
                aria-hidden="true"
              />
              <span>{diffStat}</span>
            </span>
          ) : null}

          <span className="ml-auto text-[12px] text-[#858174] tabular-nums">
            {age}
          </span>
        </div>
      </div>

      {/* Stacked Card Body */}
      <div className="mt-4 space-y-4 border-t border-[#E8E1D2] pt-3.5">
        {/* Next Action */}
        <div className="min-w-0">
          <p className="mb-1 flex items-center gap-1.5 text-[12px] font-semibold text-[#858174]">
            <Pencil size={12.5} strokeWidth={1.8} className="shrink-0" aria-hidden="true" />
            <span>Next action</span>
          </p>

          {editingBreadcrumb ? (
            <div className="flex items-center gap-2">
              <input
                ref={inputRef}
                type="text"
                value={draftBreadcrumb}
                disabled={savingBreadcrumb}
                placeholder="Add next action or post-deploy note…"
                onChange={(e) => setDraftBreadcrumb(e.target.value)}
                onBlur={() => void commitBreadcrumb()}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    void commitBreadcrumb();
                  } else if (e.key === "Escape") {
                    e.preventDefault();
                    setDraftBreadcrumb(ws.breadcrumb ?? "");
                    setEditingBreadcrumb(false);
                  }
                }}
                aria-label="Next action breadcrumb"
                className="h-8 w-full rounded-[8px] border border-[#5285B8]/60 bg-[#FFFEFA] px-2.5 text-[13.5px] text-[#292820] placeholder:text-[#858174] focus:outline-none"
              />
              <button
                type="button"
                aria-label="Save breadcrumb"
                onMouseDown={(e) => {
                  e.preventDefault();
                  void commitBreadcrumb();
                }}
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[8px] bg-[#DCEEE1] text-[#2B5A3B] hover:bg-[#C3E0CC]"
              >
                <Check size={14} strokeWidth={2} />
              </button>
            </div>
          ) : (
            <button
              type="button"
              title="Adding a note also prevents auto-resolution after PR merge"
              onClick={() => setEditingBreadcrumb(true)}
              className="group flex w-full items-start justify-between gap-2 rounded-[6px] py-0.5 text-left transition-colors hover:text-[#5285B8]"
            >
              <span
                className={`text-[13.5px] leading-relaxed ${
                  ws.breadcrumb
                    ? "text-[#292820] group-hover:text-[#5285B8]"
                    : "text-[#858174] italic"
                }`}
              >
                {ws.breadcrumb || "Add next action or post-deploy note…"}
              </span>
              <Pencil
                size={13}
                strokeWidth={1.75}
                className="mt-1 shrink-0 text-[#858174] opacity-0 transition-opacity group-hover:opacity-100"
                aria-hidden="true"
              />
            </button>
          )}
        </div>

        {/* Related Activity (includes linked agent sessions) */}
        <div className="min-w-0 border-t border-[#E8E1D2] pt-3">
          <p className="mb-1 flex items-center gap-1.5 text-[12px] font-semibold text-[#858174]">
            <Layers size={12.5} strokeWidth={1.8} className="shrink-0" aria-hidden="true" />
            <span>Related activity</span>
          </p>

          {(() => {
            const nonIdleSessions = ws.sessions.filter(
              (s) => s.state !== "IDLE",
            );
            const allIdleSessions = ws.sessions.filter(
              (s) => s.state === "IDLE",
            );
            const hiddenIdleCount = Math.max(0, allIdleSessions.length - 2);
            const visibleIdleSessions = showAllIdleSessions
              ? allIdleSessions
              : allIdleSessions.slice(0, 2);
            const visibleSessions = [...nonIdleSessions, ...visibleIdleSessions];

            if (visibleSessions.length === 0 && openItems.length === 0) {
              return (
                <p className="py-0.5 text-[12.5px] text-[#858174]">
                  No open linked activity
                </p>
              );
            }

            return (
              <>
                <ul className="divide-y divide-[#E8E1D2]">
                  {visibleSessions.map((session) => (
                    <SessionActivityRow
                      key={session.session_id}
                      session={session}
                      busy={busySessionId === session.session_id}
                      onComplete={(id) => void handleCompleteSession(id)}
                      onDismiss={(id) => void handleDismissSession(id)}
                    />
                  ))}
                  {openItems.map((item) => (
                    <ActivityRow
                      key={item.id}
                      item={item}
                      ws={ws}
                      busy={busyItemId === item.id}
                      onResolve={(id) => void handleResolveItem(id)}
                    />
                  ))}
                </ul>
                {hiddenIdleCount > 0 ? (
                  <button
                    type="button"
                    aria-expanded={showAllIdleSessions}
                    onClick={() => setShowAllIdleSessions((prev) => !prev)}
                    className="mt-1 inline-flex items-center gap-1 rounded-[6px] px-1.5 py-0.5 text-[11.5px] font-semibold text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820]"
                  >
                    {showAllIdleSessions ? (
                      <ChevronDown size={12.5} strokeWidth={1.9} aria-hidden="true" />
                    ) : (
                      <ChevronRight size={12.5} strokeWidth={1.9} aria-hidden="true" />
                    )}
                    <span>
                      {showAllIdleSessions
                        ? `Hide ${hiddenIdleCount} older session${hiddenIdleCount === 1 ? "" : "s"}`
                        : `${hiddenIdleCount} older session${hiddenIdleCount === 1 ? "" : "s"}`}
                    </span>
                  </button>
                ) : null}
              </>
            );
          })()}
        </div>
      </div>
    </article>
  );
}

export function WorkstreamsBoard({
  workstreams,
  actions,
  onDuty,
  sourceHealth,
}: WorkstreamsBoardProps) {
  const ranked = useMemo(() => {
    return workstreams
      .map((ws) => ({
        ws,
        ...deriveWorkstreamPriority(ws),
      }))
      .sort((a, b) => {
        if (b.score !== a.score) return b.score - a.score;
        return Date.parse(b.ws.updated_at) - Date.parse(a.ws.updated_at);
      });
  }, [workstreams]);

  const [expandedIds, setExpandedIds] = useState<Set<string>>(() => {
    return new Set(ranked.slice(0, 2).map((entry) => entry.ws.id));
  });
  const autoExpandedRef = useRef(expandedIds.size > 0);

  useEffect(() => {
    if (!autoExpandedRef.current && ranked.length > 0) {
      setExpandedIds(new Set(ranked.slice(0, 2).map((entry) => entry.ws.id)));
      autoExpandedRef.current = true;
    }
  }, [ranked]);

  const groupedSections = useMemo(() => {
    return PRIORITY_TIER_ORDER.map((tier) => ({
      tier,
      meta: PRIORITY_META[tier],
      entries: ranked.filter((entry) => entry.tier === tier),
    })).filter((group) => group.entries.length > 0);
  }, [ranked]);

  const toggleExpand = (id: string) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  if (workstreams.length === 0) {
    return (
      <section aria-label="Workstreams board">
        <div className="flex flex-col items-center justify-center rounded-[14px] border border-dashed border-[#E8E1D2] bg-[#FFFEFA]/60 px-6 py-16 text-center">
          <Layers
            size={24}
            strokeWidth={1.6}
            className="mb-2.5 text-[#858174]"
            aria-hidden="true"
          />
          <p className="text-[14.5px] font-bold text-[#292820]">
            No active workstreams
          </p>
          <p className="mt-1 max-w-sm text-[13px] text-[#858174]">
            Active branches, pull requests, Jira tickets, and Claude sessions
            will group automatically here as events arrive.
          </p>
        </div>
      </section>
    );
  }

  const okCount = sourceHealth
    ? sourceHealth.filter((s) => s.status === "ok").length
    : 0;

  return (
    <section aria-label="Workstreams board" className="w-full min-w-0 space-y-6">
      <div className="flex min-w-0 flex-wrap items-baseline justify-between gap-2">
        <div className="flex items-center gap-2">
          <Layers size={18} strokeWidth={1.9} className="shrink-0 text-[#292820]" aria-hidden="true" />
          <h2 className="text-[20px] font-bold tracking-[-0.015em] text-[#292820]">
            Workstreams
          </h2>
        </div>

        <div className="flex flex-wrap items-center gap-2.5 text-[12.5px] text-[#858174] tabular-nums">
          <span>{workstreams.length} active</span>

          {onDuty !== undefined ? (
            <>
              <span className="h-3.5 w-px bg-[#E8E1D2]" aria-hidden="true" />
              <span className={onDuty ? "font-semibold text-[#292820]" : "text-[#858174]"}>
                {onDuty ? "On duty" : "Off duty"}
              </span>
            </>
          ) : null}

          {sourceHealth && sourceHealth.length > 0 ? (
            <>
              <span className="h-3.5 w-px bg-[#E8E1D2]" aria-hidden="true" />
              <span>
                {okCount}/{sourceHealth.length} sources
              </span>
            </>
          ) : null}
        </div>
      </div>

      <div className="space-y-6">
        {groupedSections.map((section) => (
          <div
            key={section.tier}
            aria-label={`${section.meta.label} workstreams`}
            className="space-y-3"
          >
            <div className="flex items-center gap-2.5">
              <span
                className={`h-2 w-2 shrink-0 rounded-full ${section.meta.dotClass}`}
                aria-hidden="true"
              />
              <h3
                className={`text-[12.5px] font-bold tracking-[0.01em] ${section.meta.labelClass}`}
              >
                {section.meta.label}
              </h3>
              <span className="rounded-full bg-[#EFEADF] px-2 py-0.5 text-[11px] font-semibold leading-none text-[#858174] tabular-nums">
                {section.entries.length}
              </span>
              <span
                className={`h-[2px] flex-1 rounded-full ${section.meta.ruleClass}`}
                aria-hidden="true"
              />
            </div>

            <div className="grid w-full min-w-0 grid-cols-1 items-start gap-4 xl:grid-cols-2">
              {section.entries.map((entry) => (
                <WorkstreamItem
                  key={entry.ws.id}
                  ws={entry.ws}
                  tier={entry.tier}
                  expanded={expandedIds.has(entry.ws.id)}
                  onToggleExpand={() => toggleExpand(entry.ws.id)}
                  actions={actions}
                />
              ))}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
