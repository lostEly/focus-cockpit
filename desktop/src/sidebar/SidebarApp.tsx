import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { safeHref } from "../lib/url";
import {
  AlertCircle,
  AlertTriangle,
  AppWindow,
  ArrowDown,
  ArrowUp,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  Clock,
  Compass,
  Home,
  Hourglass,
  Inbox,
  Layers,
  Pin,
  RotateCcw,
  Trash2,
  VolumeX,
  X,
  Zap,
} from "lucide-react";
import { SourceIcon } from "../components/SourceIcon";
import { SnoozeMenu } from "../components/SnoozeMenu";
import { formatRelativeAge } from "../lib/api";
import {
  buildAttentionTopics,
  partitionAttentionTopics,
  SIDEBAR_PRIORITY_META,
  stepPriority,
  type AttentionTopic,
} from "../lib/attentionTopics";
import {
  getHudPinned,
  isTauri,
  listenTauriEvent,
  openDeepLink,
  openRadarWindow,
  setHudPinned,
  setSidebarCollapsed,
  startSidebarDragging,
} from "../lib/tauri";
import type { RadarTab } from "../radar/RadarApp";
import type {
  AttentionItemDTO,
  ClaudeSessionDTO,
  ClaudeSessionState,
  CockpitActions,
  CockpitCounts,
  CockpitStateSnapshot,
  ItemStatus,
  OperatingMode,
} from "../types/cockpit";
import { ActiveFocusHeader } from "./ActiveFocusHeader";
import { ClaudeSessionsStrip } from "./ClaudeSessionsStrip";
import { CollapsedRail } from "./CollapsedRail";
import { QuickDumpFooter } from "./QuickDumpFooter";
import { UpNextQueue } from "./UpNextQueue";

const EMPTY_COUNTS: CockpitCounts = {
  active: 0,
  held: 0,
  muted: 0,
  snoozed: 0,
  waiting_reply: 0,
  blocked_agents: 0,
  urgent_alerts: 0,
};

function parseSlotPayload(payload: unknown): number | null {
  if (typeof payload === "number" && Number.isInteger(payload)) {
    return payload >= 1 && payload <= 5 ? payload : null;
  }
  if (typeof payload === "string") {
    const parsed = Number.parseInt(payload, 10);
    return parsed >= 1 && parsed <= 5 ? parsed : null;
  }
  if (payload && typeof payload === "object" && "slot" in payload) {
    return parseSlotPayload((payload as { slot: unknown }).slot);
  }
  return null;
}

const GENERIC_BRANCHES = new Set(["main", "master", "dev", "develop", "head"]);
const JIRA_KEY_EXTRACT_RE = /\b([A-Z][A-Z0-9]+-\d+)\b/;

function extractSessionJiraKey(
  summary?: string | null,
  branch?: string | null,
): string | null {
  const fromSummary = summary ? JIRA_KEY_EXTRACT_RE.exec(summary)?.[1] : null;
  if (fromSummary) return fromSummary;
  const fromBranch = branch ? JIRA_KEY_EXTRACT_RE.exec(branch)?.[1] : null;
  return fromBranch ?? null;
}

const WORKSPACE_SESSION_META: Record<
  ClaudeSessionState,
  { dotClass: string; label: string; pillClass: string }
> = {
  WAITING_APPROVAL: {
    dotClass: "bg-[#DDAF45]",
    label: "Approve",
    pillClass: "border-[#E6CE8D] bg-[#F6E6BD] text-[#594110]",
  },
  WAITING_INPUT: {
    dotClass: "bg-[#5285B8]",
    label: "Input",
    pillClass: "border-[#BBD2E8] bg-[#E3EEF8] text-[#2D5B8A]",
  },
  READY: {
    dotClass: "bg-[#79A989]",
    label: "Ready",
    pillClass: "border-[#B5D5BF] bg-[#DCEEE1] text-[#2B5A3B]",
  },
  RUNNING: {
    dotClass: "bg-[#79A989]",
    label: "Running",
    pillClass: "border-[#B5D5BF] bg-[#DCEEE1] text-[#2B5A3B]",
  },
  IDLE: {
    dotClass: "bg-[#DDAF45]",
    label: "Idle",
    pillClass: "border-[#E6CE8D] bg-[#F6E6BD] text-[#594110]",
  },
};

function sessionRank(state: ClaudeSessionState): number {
  if (state === "WAITING_APPROVAL") return 0;
  if (state === "WAITING_INPUT") return 1;
  if (state === "READY") return 2;
  if (state === "RUNNING") return 3;
  return 4;
}

const RELATED_STATUS_META: Partial<
  Record<ItemStatus, { label: string; className: string }>
> = {
  waiting_reply: {
    label: "Waiting",
    className: "border-[#E6CE8D] bg-[#F6E6BD] text-[#594110]",
  },
  held: {
    label: "Held",
    className: "border-[#E8E1D2] bg-[#F3EFE3] text-[#858174]",
  },
  snoozed: {
    label: "Snoozed",
    className: "border-[#BBD2E8] bg-[#E3EEF8] text-[#2D5B8A]",
  },
};

function extractClaudeSessionId(item: AttentionItemDTO): string | undefined {
  if (item.source !== "claude" || !item.raw_event_id.startsWith("claude:")) {
    return undefined;
  }
  const parts = item.raw_event_id.split(":");
  return parts[1] || undefined;
}

function WorkspaceActiveItemRow({
  item,
  linkedSession,
  metaLabel,
  actions,
  borderClass,
  compact = false,
  priorityControls,
}: {
  item: AttentionItemDTO;
  linkedSession?: ClaudeSessionDTO;
  metaLabel?: string | null;
  actions: CockpitActions;
  borderClass?: string;
  compact?: boolean;
  priorityControls?: {
    title: string;
    tier: AttentionTopic["priorityTier"];
    tierLabel: string;
    hasOverride: boolean;
    busy: boolean;
    onStep: (direction: "up" | "down") => void;
  };
}) {
  const isIncident = item.category === "PROD_INCIDENT" || item.urgency >= 3;
  const isAgentBlocked =
    item.category === "AGENT_BLOCKED" &&
    !(item.source === "claude" && item.raw_event_id.endsWith(":ready"));
  const isLocalClaude = item.source === "claude" && !item.deep_link;
  const age = formatRelativeAge(item.created_at);

  return (
    <div
      className={`group relative flex items-start gap-2 rounded-[10px] transition-colors hover:bg-[#FFFEFA]/80 ${
        compact ? "px-2.5 py-2" : `pl-2.5 pr-2 py-2.5 ${borderClass ?? ""}`
      }`}
    >
      <span className="mt-0.5 shrink-0">
        {isIncident ? (
          <AlertCircle
            size={compact ? 14 : 15}
            strokeWidth={1.8}
            className="text-[#C95B48]"
            aria-hidden="true"
          />
        ) : isAgentBlocked ? (
          <AlertTriangle
            size={compact ? 14 : 15}
            strokeWidth={1.8}
            className="text-[#DDAF45]"
            aria-hidden="true"
          />
        ) : (
          <SourceIcon source={item.source} size={compact ? 13.5 : 14.5} />
        )}
      </span>

      <div className="min-w-0 flex-1">
        {isLocalClaude ? (
          <button
            type="button"
            onClick={() =>
              void openDeepLink({
                item_id: item.id,
                session_id:
                  linkedSession?.session_id ?? extractClaudeSessionId(item),
                terminal_target: linkedSession?.terminal_target,
                cwd: linkedSession?.cwd,
              })
            }
            className={`block w-full truncate text-left font-semibold leading-snug text-[#292820] transition-colors hover:text-[#5285B8] ${
              compact ? "text-[12.5px]" : "text-[13px]"
            }`}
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
            className={`block truncate font-semibold leading-snug text-[#292820] transition-colors hover:text-[#5285B8] ${
              compact ? "text-[12.5px]" : "text-[13px]"
            }`}
          >
            {item.imperative_summary}
          </a>
        ) : (
          <span
            className={`block truncate font-semibold leading-snug text-[#292820] ${
              compact ? "text-[12.5px]" : "text-[13px]"
            }`}
          >
            {item.imperative_summary}
          </span>
        )}

        <div className="mt-0.5 flex items-center gap-1.5 text-[11.5px] text-[#858174] tabular-nums">
          {metaLabel ? (
            <span className="truncate text-[#858174]">{metaLabel}</span>
          ) : null}
          {metaLabel && age ? <span aria-hidden="true">·</span> : null}
          {age ? <span className="shrink-0">{age}</span> : null}
        </div>
      </div>

      {/* Subtle hover quick actions */}
      <div className="absolute right-1.5 top-1.5 hidden items-center gap-0.5 rounded-[8px] border border-[#E8E1D2] bg-[#FFFEFA] p-0.5 shadow-sm group-hover:flex group-focus-within:flex">
        {priorityControls ? (
          <>
            <button
              type="button"
              disabled={priorityControls.busy || priorityControls.tier === "critical"}
              aria-label={`Increase priority for ${priorityControls.title}`}
              title={
                priorityControls.hasOverride
                  ? `Priority manually set (${priorityControls.tierLabel}) — increase`
                  : "Increase priority"
              }
              onClick={(e) => {
                e.stopPropagation();
                priorityControls.onStep("up");
              }}
              className={`inline-flex h-6 w-5 items-center justify-center rounded-[5px] transition-colors hover:bg-[#F6E6BD] disabled:opacity-25 ${
                priorityControls.hasOverride &&
                (priorityControls.tier === "critical" ||
                  priorityControls.tier === "high")
                  ? "text-[#594110]"
                  : "text-[#858174] hover:text-[#594110]"
              }`}
            >
              <ArrowUp size={12} strokeWidth={2} aria-hidden="true" />
            </button>
            <button
              type="button"
              disabled={priorityControls.busy || priorityControls.tier === "low"}
              aria-label={`Decrease priority for ${priorityControls.title}`}
              title="Decrease priority"
              onClick={(e) => {
                e.stopPropagation();
                priorityControls.onStep("down");
              }}
              className="inline-flex h-6 w-5 items-center justify-center rounded-[5px] text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820] disabled:opacity-25"
            >
              <ArrowDown size={12} strokeWidth={2} aria-hidden="true" />
            </button>
            <span
              className="mx-0.5 h-3.5 w-px bg-[#E2DAC8]"
              aria-hidden="true"
            />
          </>
        ) : null}
        <button
          type="button"
          aria-label="Mark done"
          title="Done"
          onClick={() => void actions.resolveItem(item.id)}
          className="inline-flex h-6 w-6 items-center justify-center rounded-[5px] text-[#858174] hover:bg-[#DCEEE1] hover:text-[#2B5A3B]"
        >
          <Check size={12.5} strokeWidth={2} />
        </button>
        <SnoozeMenu
          compact
          align="right"
          onSnooze={(preset) => void actions.snoozeItem(item.id, preset)}
        />
        <button
          type="button"
          aria-label="Mark waiting"
          title="Waiting"
          onClick={() => void actions.markWaitingItem(item.id)}
          className="inline-flex h-6 w-6 items-center justify-center rounded-[5px] text-[#858174] hover:bg-[#F6E6BD] hover:text-[#594110]"
        >
          <Hourglass size={12} strokeWidth={1.85} />
        </button>
        <button
          type="button"
          aria-label="Pin focus"
          title="Pin focus"
          onClick={() => void actions.pinItemFocus(item.id)}
          className="inline-flex h-6 w-6 items-center justify-center rounded-[5px] text-[#858174] hover:bg-[#E3EEF8] hover:text-[#2D5B8A]"
        >
          <Pin size={12} strokeWidth={1.85} />
        </button>
      </div>
    </div>
  );
}

function WorkspaceRelatedItemRow({
  item,
  linkedSession,
  onReopen,
}: {
  item: AttentionItemDTO;
  linkedSession?: ClaudeSessionDTO;
  onReopen: (itemId: string) => Promise<void>;
}) {
  const statusMeta = RELATED_STATUS_META[item.status] ?? {
    label: item.status.replace(/_/g, " "),
    className: "border-[#E8E1D2] bg-[#F3EFE3] text-[#858174]",
  };
  const isLocalClaude = item.source === "claude" && !item.deep_link;
  const age = formatRelativeAge(item.created_at);

  return (
    <div className="group relative flex items-start gap-2 rounded-[6px] px-2 py-1.5 transition-colors hover:bg-[#F3EFE3]/70">
      <span className="mt-0.5 shrink-0 opacity-85">
        <SourceIcon source={item.source} size={13} />
      </span>

      <div className="min-w-0 flex-1">
        {isLocalClaude ? (
          <button
            type="button"
            onClick={() =>
              void openDeepLink({
                item_id: item.id,
                session_id:
                  linkedSession?.session_id ?? extractClaudeSessionId(item),
                terminal_target: linkedSession?.terminal_target,
                cwd: linkedSession?.cwd,
              })
            }
            className="block w-full truncate text-left text-[12px] font-normal leading-snug text-[#858174] transition-colors hover:text-[#5285B8]"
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
            className="block truncate text-[12px] font-normal leading-snug text-[#858174] transition-colors hover:text-[#5285B8]"
          >
            {item.imperative_summary}
          </a>
        ) : (
          <span className="block truncate text-[12px] font-normal leading-snug text-[#858174]">
            {item.imperative_summary}
          </span>
        )}

        <div className="mt-0.5 flex items-center gap-1.5 text-[10.5px] text-[#858174] tabular-nums">
          <span
            className={`inline-flex items-center rounded-full border px-1.5 py-px text-[10px] font-medium leading-none ${statusMeta.className}`}
          >
            {statusMeta.label}
          </span>
          {item.channel_or_context || item.sender ? (
            <span className="truncate">
              {item.channel_or_context || item.sender}
            </span>
          ) : null}
          {age ? (
            <>
              <span aria-hidden="true">·</span>
              <span className="shrink-0">{age}</span>
            </>
          ) : null}
        </div>
      </div>

      <div className="absolute right-1 top-1 hidden items-center rounded-[6px] border border-[#E8E1D2] bg-[#FFFEFA] p-0.5 shadow-sm group-hover:flex group-focus-within:flex">
        <button
          type="button"
          aria-label={`Reopen ${item.imperative_summary}`}
          title="Reopen into Needs attention"
          onClick={() => void onReopen(item.id)}
          className="inline-flex h-5 w-5 items-center justify-center rounded-[4px] text-[#858174] hover:bg-[#E3EEF8] hover:text-[#2D5B8A]"
        >
          <RotateCcw size={11} strokeWidth={1.9} aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}

function WorkspaceRelatedSessionRow({
  session,
  onCompleteSession,
  onDismissSession,
}: {
  session: ClaudeSessionDTO;
  onCompleteSession: (sessionId: string) => Promise<void>;
  onDismissSession: (sessionId: string) => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const meta =
    WORKSPACE_SESSION_META[session.state] ?? WORKSPACE_SESSION_META.IDLE;
  const displayTitle =
    session.last_summary ||
    session.git_branch ||
    session.repo_name ||
    "Claude session";
  const age = formatRelativeAge(session.updated_at);

  const runAction = async (fn: (id: string) => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    try {
      await fn(session.session_id);
    } catch {
      // Error surfaced by parent hook state.
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="group relative flex items-start gap-2 rounded-[6px] px-2 py-1.5 transition-colors hover:bg-[#F3EFE3]/70">
      <span className="mt-0.5 shrink-0 opacity-85">
        <SourceIcon source="claude" size={13} />
      </span>

      <div className="min-w-0 flex-1">
        <button
          type="button"
          title={displayTitle}
          onClick={() =>
            void openDeepLink({
              session_id: session.session_id,
              terminal_target: session.terminal_target,
              cwd: session.cwd,
            })
          }
          className="block w-full truncate text-left text-[12px] font-normal leading-snug text-[#858174] transition-colors hover:text-[#5285B8]"
        >
          {displayTitle}
        </button>

        <div className="mt-0.5 flex items-center gap-1.5 text-[10.5px] text-[#858174] tabular-nums">
          <span
            className={`inline-flex items-center rounded-full border px-1.5 py-px text-[10px] font-medium leading-none ${meta.pillClass}`}
          >
            {meta.label}
          </span>
          {session.repo_name ? (
            <span className="truncate">{session.repo_name}</span>
          ) : null}
          {age ? (
            <>
              <span aria-hidden="true">·</span>
              <span className="shrink-0">{age}</span>
            </>
          ) : null}
        </div>
      </div>

      <div className="absolute right-1 top-1 hidden items-center gap-0.5 rounded-[6px] border border-[#E8E1D2] bg-[#FFFEFA] p-0.5 shadow-sm group-hover:flex group-focus-within:flex">
        {session.state !== "IDLE" ? (
          <button
            type="button"
            disabled={busy}
            aria-label={`Complete session ${displayTitle}`}
            title="Mark session complete"
            onClick={(e) => {
              e.stopPropagation();
              void runAction(onCompleteSession);
            }}
            className="inline-flex h-5 w-5 items-center justify-center rounded-[4px] text-[#858174] hover:bg-[#DCEEE1] hover:text-[#2B5A3B] disabled:opacity-40"
          >
            <Check size={11} strokeWidth={2.1} aria-hidden="true" />
          </button>
        ) : null}
        <button
          type="button"
          aria-label={`Focus Claude Desktop for ${displayTitle}`}
          title="Focus Claude Desktop"
          onClick={() =>
            void openDeepLink({
              session_id: session.session_id,
              cwd: session.cwd,
              prefer_desktop: true,
            })
          }
          className="inline-flex h-5 w-5 items-center justify-center rounded-[4px] text-[#858174] hover:bg-[#E3EEF8] hover:text-[#2D5B8A]"
        >
          <AppWindow size={11} strokeWidth={1.9} aria-hidden="true" />
        </button>
        <button
          type="button"
          disabled={busy}
          aria-label={`Remove session ${displayTitle}`}
          title="Remove irrelevant session"
          onClick={(e) => {
            e.stopPropagation();
            void runAction(onDismissSession);
          }}
          className="inline-flex h-5 w-5 items-center justify-center rounded-[4px] text-[#858174] hover:bg-[#FCEAE6] hover:text-[#9E3C2B] disabled:opacity-40"
        >
          <Trash2 size={11} strokeWidth={1.9} aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}

function WorkspaceAttentionTopic({
  topic,
  linkedSession,
  isExpanded,
  onToggleExpand,
  priorityBusy,
  onStepPriority,
  actions,
}: {
  topic: AttentionTopic;
  linkedSession?: ClaudeSessionDTO;
  isExpanded: boolean;
  onToggleExpand: () => void;
  priorityBusy: boolean;
  onStepPriority: (direction: "up" | "down") => void;
  actions: CockpitActions;
}) {
  const tierMeta = SIDEBAR_PRIORITY_META[topic.priorityTier];
  const hasMultipleActive = topic.activeItems.length >= 2;
  const totalRelated =
    topic.otherRelatedItems.length + topic.relatedSessions.length;
  const hasOtherRelated = totalRelated > 0;
  const toggleLabel = hasMultipleActive
    ? `${totalRelated} more related`
    : `${totalRelated} related`;

  if (hasMultipleActive) {
    return (
      <li>
        <div
          className={`overflow-hidden rounded-[14px] sticky-note-card ${
            topic.priorityTier === "critical"
              ? `border-l-[3px] ${tierMeta.borderClass}`
              : ""
          }`}
        >
          <div className="flex items-center justify-between gap-2 px-3 pt-2.5 pb-1">
            <div className="flex min-w-0 items-center gap-1.5">
              {topic.jiraKey ? (
                <span className="shrink-0 text-[12px] font-semibold text-[#5285B8] underline decoration-[#5285B8]/50 underline-offset-2 tabular-nums">
                  {topic.jiraKey}
                </span>
              ) : null}
              <span
                title={topic.title}
                className="min-w-0 truncate text-[12px] font-semibold text-[#292820]"
              >
                {topic.title}
              </span>
            </div>
            <div className="flex shrink-0 items-center gap-0.5">
              <button
                type="button"
                disabled={priorityBusy || topic.priorityTier === "critical"}
                aria-label={`Increase priority for ${topic.title}`}
                title={
                  topic.hasPriorityOverride
                    ? `Priority manually set (${tierMeta.label}) — increase`
                    : "Increase priority"
                }
                onClick={(e) => {
                  e.stopPropagation();
                  onStepPriority("up");
                }}
                className={`inline-flex h-5 w-5 items-center justify-center rounded-[5px] transition-colors hover:bg-[#F3EFE3] disabled:opacity-25 ${
                  topic.hasPriorityOverride &&
                  (topic.priorityTier === "critical" ||
                    topic.priorityTier === "high")
                    ? "text-[#594110]"
                    : "text-[#858174] hover:text-[#594110]"
                }`}
              >
                <ArrowUp size={11.5} strokeWidth={2} aria-hidden="true" />
              </button>
              <button
                type="button"
                disabled={priorityBusy || topic.priorityTier === "low"}
                aria-label={`Decrease priority for ${topic.title}`}
                title="Decrease priority"
                onClick={(e) => {
                  e.stopPropagation();
                  onStepPriority("down");
                }}
                className="inline-flex h-5 w-5 items-center justify-center rounded-[5px] text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820] disabled:opacity-25"
              >
                <ArrowDown size={11.5} strokeWidth={2} aria-hidden="true" />
              </button>
              <span className="ml-0.5 shrink-0 px-1 text-[11.5px] font-semibold leading-none text-[#292820] tabular-nums">
                {topic.activeItems.length}
              </span>
            </div>
          </div>

          <ul className="divide-y divide-[#E8E1D2] pb-0.5">
            {topic.activeItems.map((item) => {
              const metaLabel =
                item.channel_or_context ||
                item.sender ||
                topic.workstream?.jira_status ||
                null;
              return (
                <li key={item.id}>
                  <WorkspaceActiveItemRow
                    item={item}
                    linkedSession={linkedSession}
                    metaLabel={metaLabel}
                    actions={actions}
                    compact
                  />
                </li>
              );
            })}
          </ul>

          {hasOtherRelated ? (
            <div className="border-t border-[#E8E1D2] px-2 py-1.5">
              <button
                type="button"
                aria-expanded={isExpanded}
                onClick={onToggleExpand}
                className="flex w-full items-center gap-1 rounded-[6px] px-1 py-0.5 text-[11.5px] font-semibold text-[#292820] transition-colors hover:bg-[#F3EFE3]"
              >
                {isExpanded ? (
                  <ChevronDown size={12} strokeWidth={2} aria-hidden="true" />
                ) : (
                  <ChevronRight size={12} strokeWidth={2} aria-hidden="true" />
                )}
                <span>{toggleLabel}</span>
              </button>
              {isExpanded ? (
                <ul className="mt-1 space-y-0.5 pl-1">
                  {topic.relatedSessions.map((sess) => (
                    <li key={`sess:${sess.session_id}`}>
                      <WorkspaceRelatedSessionRow
                        session={sess}
                        onCompleteSession={actions.completeSession}
                        onDismissSession={actions.dismissSession}
                      />
                    </li>
                  ))}
                  {topic.otherRelatedItems.map((rel) => (
                    <li key={rel.id}>
                      <WorkspaceRelatedItemRow
                        item={rel}
                        linkedSession={linkedSession}
                        onReopen={actions.reopenItem}
                      />
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
        </div>
      </li>
    );
  }

  const singleItem = topic.activeItems[0];
  const singleMetaLabel = topic.jiraKey || singleItem.sender || null;

  return (
    <li>
      <div
        className={`overflow-hidden rounded-[14px] sticky-note-card ${
          topic.priorityTier === "critical"
            ? `border-l-[3px] ${tierMeta.borderClass}`
            : ""
        }`}
      >
        <WorkspaceActiveItemRow
          item={singleItem}
          linkedSession={linkedSession}
          metaLabel={singleMetaLabel}
          actions={actions}
          priorityControls={{
            title: topic.title,
            tier: topic.priorityTier,
            tierLabel: tierMeta.label,
            hasOverride: topic.hasPriorityOverride,
            busy: priorityBusy,
            onStep: onStepPriority,
          }}
        />
        {hasOtherRelated ? (
          <div className="border-t border-[#E8E1D2] px-2 py-1.5">
            <button
              type="button"
              aria-expanded={isExpanded}
              onClick={onToggleExpand}
              className="flex w-full items-center gap-1 rounded-[6px] px-1 py-0.5 text-[11.5px] font-semibold text-[#292820] transition-colors hover:bg-[#F3EFE3]"
            >
              {isExpanded ? (
                <ChevronDown size={12} strokeWidth={2} aria-hidden="true" />
              ) : (
                <ChevronRight size={12} strokeWidth={2} aria-hidden="true" />
              )}
              <span>{toggleLabel}</span>
            </button>
            {isExpanded ? (
              <ul className="mt-1 space-y-0.5 pl-1">
                {topic.relatedSessions.map((sess) => (
                  <li key={`sess:${sess.session_id}`}>
                    <WorkspaceRelatedSessionRow
                      session={sess}
                      onCompleteSession={actions.completeSession}
                      onDismissSession={actions.dismissSession}
                    />
                  </li>
                ))}
                {topic.otherRelatedItems.map((rel) => (
                  <li key={rel.id}>
                    <WorkspaceRelatedItemRow
                      item={rel}
                      linkedSession={linkedSession}
                      onReopen={actions.reopenItem}
                    />
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}
      </div>
    </li>
  );
}

export interface SidebarAppProps {
  state: CockpitStateSnapshot | null;
  connected: boolean;
  actions: CockpitActions;
  onOpenRadar?: () => void;
  embedded?: boolean;
  variant?: "hud" | "workspace";
  activeTab?: RadarTab;
  onSelectTab?: (tab: RadarTab) => void;
  onCloseMobileDrawer?: () => void;
}

export function SidebarApp({
  state,
  connected,
  actions,
  onOpenRadar,
  embedded = false,
  variant = "hud",
  activeTab = "workstreams",
  onSelectTab,
  onCloseMobileDrawer,
}: SidebarAppProps) {
  const inTauri = variant === "hud" && !embedded && isTauri();
  const [collapsed, setCollapsed] = useState(false);
  const [pinned, setPinned] = useState(() => !inTauri);
  const [modePending, setModePending] = useState(false);
  const [expandedRelatedTopicIds, setExpandedRelatedTopicIds] = useState<
    Set<string>
  >(() => new Set());
  const [lowPriorityExpanded, setLowPriorityExpanded] = useState(false);
  const [busyPriorityTopicId, setBusyPriorityTopicId] = useState<string | null>(
    null,
  );
  const [busySessionId, setBusySessionId] = useState<string | null>(null);

  const handleSessionAction = useCallback(
    async (sessionId: string, fn: (id: string) => Promise<void>) => {
      if (busySessionId === sessionId) return;
      setBusySessionId(sessionId);
      try {
        await fn(sessionId);
      } catch {
        // Error surfaced by parent hook state.
      } finally {
        setBusySessionId((curr) => (curr === sessionId ? null : curr));
      }
    },
    [busySessionId],
  );

  const handleStepTopicPriority = useCallback(
    async (topic: AttentionTopic, direction: "up" | "down") => {
      const nextTier = stepPriority(topic.priorityTier, direction);
      if (!nextTier || busyPriorityTopicId === topic.id) return;
      setBusyPriorityTopicId(topic.id);
      try {
        if (topic.workstream) {
          await actions.updateWorkstream(topic.workstream.id, {
            priority_override: nextTier,
          });
        } else {
          await Promise.all(
            topic.activeItems.map((it) =>
              actions.updateItem(it.id, { priority_override: nextTier }),
            ),
          );
        }
      } catch {
        // Error surfaced by parent hook state.
      } finally {
        setBusyPriorityTopicId((curr) => (curr === topic.id ? null : curr));
      }
    },
    [actions, busyPriorityTopicId],
  );

  const toggleRelatedTopic = useCallback((topicId: string) => {
    setExpandedRelatedTopicIds((prev) => {
      const next = new Set(prev);
      if (next.has(topicId)) {
        next.delete(topicId);
      } else {
        next.add(topicId);
      }
      return next;
    });
  }, []);

  const attentionTopics = useMemo(
    () => buildAttentionTopics(state),
    [state],
  );
  const { visibleTierGroups, lowPriorityTopics, orderedActiveItems } = useMemo(
    () => partitionAttentionTopics(attentionTopics),
    [attentionTopics],
  );

  const quickDumpInputRef = useRef<HTMLInputElement | null>(null);
  const pendingFocusQuickDumpRef = useRef(false);
  const upNextRef = useRef<AttentionItemDTO[]>(orderedActiveItems);

  useEffect(() => {
    upNextRef.current = orderedActiveItems;
  }, [orderedActiveItems]);

  const applyCollapsed = useCallback(
    (next: boolean) => {
      setCollapsed(next);
      if (!embedded) {
        void setSidebarCollapsed(next);
      }
    },
    [embedded],
  );

  const toggleCollapsed = useCallback(() => {
    setCollapsed((prev) => {
      const next = !prev;
      if (!embedded) {
        void setSidebarCollapsed(next);
      }
      return next;
    });
  }, [embedded]);

  const togglePinned = useCallback(() => {
    setPinned((prev) => {
      const next = !prev;
      if (inTauri) {
        void setHudPinned(next);
      }
      return next;
    });
  }, [inTauri]);

  const handleStartDrag = useCallback(() => {
    if (inTauri) {
      void startSidebarDragging();
    }
  }, [inTauri]);

  // Sync initial HUD pinned state and listen to Rust-side changes (⌥P / tray menu / ⌥Space).
  useEffect(() => {
    if (!inTauri) return;
    let active = true;
    let unlisten: (() => void) | undefined;

    void getHudPinned().then((value) => {
      if (active) setPinned(value);
    });

    void listenTauriEvent<boolean>("hud-pinned-changed", (value) => {
      if (active) setPinned(Boolean(value));
    }).then((fn) => {
      if (active) {
        unlisten = fn;
      } else {
        fn();
      }
    });

    return () => {
      active = false;
      unlisten?.();
    };
  }, [inTauri]);

  const focusQuickDump = useCallback(() => {
    if (collapsed && variant === "hud") {
      pendingFocusQuickDumpRef.current = true;
      applyCollapsed(false);
      return;
    }
    requestAnimationFrame(() => {
      quickDumpInputRef.current?.focus();
    });
  }, [applyCollapsed, collapsed, variant]);

  useEffect(() => {
    if (!collapsed && pendingFocusQuickDumpRef.current) {
      pendingFocusQuickDumpRef.current = false;
      requestAnimationFrame(() => {
        quickDumpInputRef.current?.focus();
      });
    }
  }, [collapsed]);

  const jumpToSlot = useCallback((slot: number) => {
    const item = upNextRef.current[slot - 1];
    if (!item) return;
    void openDeepLink({ item_id: item.id, deep_link: item.deep_link });
  }, []);

  const focusQuickDumpRef = useRef(focusQuickDump);
  useEffect(() => {
    focusQuickDumpRef.current = focusQuickDump;
  }, [focusQuickDump]);

  // DOM keyboard shortcuts
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (!e.altKey || e.metaKey || e.ctrlKey) return;

      if (variant === "hud" && (e.code === "KeyP" || e.key.toLowerCase() === "p")) {
        e.preventDefault();
        togglePinned();
        return;
      }

      if (variant === "hud" && (e.code === "Backslash" || e.key === "\\")) {
        e.preventDefault();
        toggleCollapsed();
        return;
      }

      if (e.code === "Space" || e.key === " ") {
        e.preventDefault();
        focusQuickDumpRef.current();
        return;
      }

      const digitMatch = /^Digit([1-5])$/.exec(e.code);
      if (digitMatch) {
        e.preventDefault();
        jumpToSlot(Number(digitMatch[1]));
        return;
      }
      if (e.key >= "1" && e.key <= "5") {
        e.preventDefault();
        jumpToSlot(Number(e.key));
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [jumpToSlot, toggleCollapsed, togglePinned, variant]);

  // Tauri global shortcut events
  useEffect(() => {
    let active = true;
    const unlisteners: Array<() => void> = [];

    const bind = async () => {
      const unlistenQuickDump = await listenTauriEvent<unknown>(
        "focus-quick-dump",
        () => {
          if (active) focusQuickDumpRef.current();
        },
      );
      if (active) {
        unlisteners.push(unlistenQuickDump);
      } else {
        unlistenQuickDump();
      }

      const unlistenJumpSlot = await listenTauriEvent<unknown>(
        "deep-jump-slot",
        (payload) => {
          if (!active) return;
          const slot = parseSlotPayload(payload);
          if (slot !== null) jumpToSlot(slot);
        },
      );
      if (active) {
        unlisteners.push(unlistenJumpSlot);
      } else {
        unlistenJumpSlot();
      }
    };

    void bind();

    return () => {
      active = false;
      for (const unlisten of unlisteners) {
        unlisten();
      }
    };
  }, [jumpToSlot]);

  const operatingMode: OperatingMode = state?.operating_mode ?? "FOCUS";
  const counts: CockpitCounts = state?.counts ?? EMPTY_COUNTS;

  const handleModeChange = async (mode: OperatingMode) => {
    if (modePending || mode === operatingMode) return;
    setModePending(true);
    try {
      await actions.setMode(mode);
    } catch {
      // Handled by useCockpitState error reporting.
    } finally {
      setModePending(false);
    }
  };

  const handleOpenRadar = () => {
    if (onOpenRadar) {
      onOpenRadar();
      return;
    }
    void openRadarWindow();
  };

  // Workspace counts for sidebar navigation
  const workstreamsCount = state?.workstreams.length ?? 0;
  const inboxCount = useMemo(() => {
    const seen = new Set<string>();
    for (const item of [...(state?.up_next ?? []), ...(state?.held_items ?? [])]) {
      if (
        item.category === "DIRECT_ASK" ||
        item.category === "TEAM_ASK_UNCLAIMED"
      ) {
        seen.add(item.id);
      }
    }
    return seen.size;
  }, [state?.up_next, state?.held_items]);

  const heldAndSnoozedCount =
    (state?.held_items.length ?? 0) + (state?.snoozed_items.length ?? 0);
  const mutedCount = state?.counts.muted ?? state?.muted_items.length ?? 0;
  const ledgerCount = state?.shadow_ledger.length ?? 0;

  const sessionByWorkstream = useMemo(() => {
    const map = new Map<string, ClaudeSessionDTO>();
    for (const s of state?.claude_sessions ?? []) {
      if (s.workstream_id && !map.has(s.workstream_id)) {
        map.set(s.workstream_id, s);
      }
    }
    return map;
  }, [state?.claude_sessions]);

  if (variant === "workspace") {
    const navItems: Array<{
      id: "radar" | RadarTab;
      targetTab: RadarTab;
      label: string;
      icon: typeof Home;
      count?: number;
      showAlways?: boolean;
    }> = [
      { id: "radar", targetTab: "workstreams", label: "Radar", icon: Home },
      {
        id: "workstreams",
        targetTab: "workstreams",
        label: "Workstreams",
        icon: Layers,
        count: workstreamsCount,
      },
      {
        id: "inbox",
        targetTab: "inbox",
        label: "Knowledge Inbox",
        icon: Inbox,
        count: inboxCount,
      },
      {
        id: "held",
        targetTab: "held",
        label: "Held & Snoozed",
        icon: Clock,
        count: heldAndSnoozedCount,
      },
      {
        id: "muted",
        targetTab: "muted",
        label: "Muted Noise",
        icon: VolumeX,
        count: mutedCount,
      },
      {
        id: "ledger",
        targetTab: "ledger",
        label: "Shadow Ledger",
        icon: BookOpen,
        count: ledgerCount,
      },
    ];

    const workstreamMetaById = new Map(
      (state?.workstreams ?? []).map((ws) => [ws.id, ws]),
    );
    const allSessions = state?.claude_sessions ?? [];
    const blockedAgentsCount = allSessions.filter(
      (s) => s.state === "WAITING_APPROVAL" || s.state === "WAITING_INPUT",
    ).length;
    const readyAgentsCount = allSessions.filter(
      (s) => s.state === "READY",
    ).length;
    const runningAgentsCount = allSessions.filter(
      (s) => s.state === "RUNNING",
    ).length;
    const actionableAgents = [...allSessions]
      .filter(
        (s) =>
          s.state === "WAITING_APPROVAL" ||
          s.state === "WAITING_INPUT" ||
          s.state === "READY",
      )
      .sort((a, b) => sessionRank(a.state) - sessionRank(b.state));
    const agentsSubtitle =
      readyAgentsCount > 0 && blockedAgentsCount === 0
        ? "needs review"
        : readyAgentsCount > 0
          ? "attention"
          : "needs input";

    const handleNavClick = (tab: RadarTab) => {
      onSelectTab?.(tab);
      onCloseMobileDrawer?.();
    };

    return (
      <aside
        aria-label="Focus Cockpit navigation"
        className="flex h-full w-[270px] shrink-0 flex-col overflow-hidden sticky-sidebar-bg sticky-divider-r text-[#292820] lg:w-[290px] xl:w-[310px]"
      >
        {/* 1. Branding */}
        <div className="flex shrink-0 items-center justify-between gap-2 px-4 pt-4 pb-3">
          <div className="flex min-w-0 items-center gap-2.5">
            <Compass
              size={19}
              strokeWidth={1.9}
              className="shrink-0 text-[#5285B8]"
              aria-hidden="true"
            />
            <span className="truncate text-[15.5px] font-bold tracking-[-0.015em] text-[#292820]">
              Focus Cockpit
            </span>
            <span
              title={connected ? "Live daemon connected" : "Reconnecting…"}
              aria-label={connected ? "Connected" : "Reconnecting"}
              className={`h-2 w-2 shrink-0 rounded-full ${
                connected ? "bg-[#79A989]" : "bg-[#DDAF45]"
              }`}
            />
          </div>

          {onCloseMobileDrawer ? (
            <button
              type="button"
              aria-label="Close navigation menu"
              onClick={onCloseMobileDrawer}
              className="inline-flex h-8 w-8 items-center justify-center rounded-[8px] text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820] md:hidden"
            >
              <X size={18} strokeWidth={1.75} />
            </button>
          ) : null}
        </div>

        {/* Scrollable nav + sections */}
        <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-4">
          {/* 2. Primary Navigation */}
          <nav
            aria-label="Primary navigation"
            className="flex flex-col gap-0.5"
          >
            {navItems.map((item) => {
              const Icon = item.icon;
              const isSelected =
                item.id !== "radar" && activeTab === item.id;

              return (
                <button
                  key={item.id}
                  type="button"
                  aria-current={isSelected ? "page" : undefined}
                  onClick={() => handleNavClick(item.targetTab)}
                  title={item.label}
                  className={`flex w-full min-w-0 items-center justify-between gap-2 rounded-[10px] px-3 py-2 text-[13px] transition-colors ${
                    isSelected
                      ? "bg-[#F5E1B0] font-semibold text-[#292820]"
                      : "font-medium text-[#292820]/85 hover:bg-[#F3EFE3] hover:text-[#292820]"
                  }`}
                >
                  <span className="flex min-w-0 items-center gap-2.5">
                    <Icon
                      size={15.5}
                      strokeWidth={1.75}
                      className={
                        isSelected ? "shrink-0 text-[#292820]" : "shrink-0 text-[#5C594E]"
                      }
                      aria-hidden="true"
                    />
                    <span className="truncate">{item.label}</span>
                  </span>

                  {typeof item.count === "number" ? (
                    <span
                      className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold leading-none tabular-nums ${
                        isSelected
                          ? "bg-[#FFFEFA]/80 text-[#292820]"
                          : "bg-[#EFEADF] text-[#292820]"
                      }`}
                    >
                      {item.count}
                    </span>
                  ) : null}
                </button>
              );
            })}
          </nav>

          {/* 3. Needs attention (top priority) */}
          <div className="my-4 sticky-section-rule rounded-full" />

          <section aria-label="Needs attention" className="px-0.5">
            <div className="mb-2 flex items-center justify-between gap-2 px-1">
              <h2 className="text-[14px] font-bold text-[#292820]">
                Needs attention
              </h2>
              <span
                title={`${state?.up_next.length ?? 0} active items across ${attentionTopics.length} topics`}
                className="text-[12.5px] font-semibold text-[#292820] tabular-nums"
              >
                {attentionTopics.length}
              </span>
            </div>

            {attentionTopics.length === 0 ? (
              <p className="px-1 py-1.5 text-[12.5px] text-[#858174]">
                All clear right now
              </p>
            ) : (
              <div className="space-y-3">
                {visibleTierGroups.map((group) => (
                  <div
                    key={group.tier}
                    aria-label={`${group.meta.label} priority items`}
                    className="space-y-1.5"
                  >
                    <div className="flex items-center gap-1.5 px-1">
                      <span
                        className={`h-2 w-2 shrink-0 rounded-full ${group.meta.dotClass}`}
                        aria-hidden="true"
                      />
                      <span
                        className={`text-[12px] font-semibold tracking-[0.01em] ${group.meta.labelClass}`}
                      >
                        {group.meta.label}
                      </span>
                      <span className="text-[11px] font-medium text-[#858174] tabular-nums">
                        {group.topics.length}
                      </span>
                    </div>

                    <ul className="space-y-2">
                      {group.topics.map((topic) => (
                        <WorkspaceAttentionTopic
                          key={topic.id}
                          topic={topic}
                          linkedSession={
                            topic.workstream
                              ? sessionByWorkstream.get(topic.workstream.id)
                              : undefined
                          }
                          isExpanded={expandedRelatedTopicIds.has(topic.id)}
                          onToggleExpand={() => toggleRelatedTopic(topic.id)}
                          priorityBusy={busyPriorityTopicId === topic.id}
                          onStepPriority={(direction) =>
                            void handleStepTopicPriority(topic, direction)
                          }
                          actions={actions}
                        />
                      ))}
                    </ul>
                  </div>
                ))}

                {visibleTierGroups.length === 0 &&
                lowPriorityTopics.length > 0 ? (
                  <p className="px-1 py-1 text-[12px] text-[#858174]">
                    No urgent, high, or medium items
                  </p>
                ) : null}

                {lowPriorityTopics.length > 0 ? (
                  <div className="border-t-2 border-[#E2DAC8] pt-2.5">
                    <button
                      type="button"
                      aria-expanded={lowPriorityExpanded}
                      onClick={() => setLowPriorityExpanded((prev) => !prev)}
                      className="flex w-full items-center justify-between gap-2 rounded-[8px] px-1.5 py-1 text-left transition-colors hover:bg-[#F3EFE3]/80"
                    >
                      <span className="flex items-center gap-1.5">
                        {lowPriorityExpanded ? (
                          <ChevronDown
                            size={13}
                            strokeWidth={2}
                            className="text-[#292820]"
                            aria-hidden="true"
                          />
                        ) : (
                          <ChevronRight
                            size={13}
                            strokeWidth={2}
                            className="text-[#292820]"
                            aria-hidden="true"
                          />
                        )}
                        <span
                          className={`h-2 w-2 shrink-0 rounded-full ${SIDEBAR_PRIORITY_META.low.dotClass}`}
                          aria-hidden="true"
                        />
                        <span
                          className={`text-[12.5px] font-semibold tracking-[0.01em] ${SIDEBAR_PRIORITY_META.low.labelClass}`}
                        >
                          {SIDEBAR_PRIORITY_META.low.label}
                        </span>
                      </span>
                      <span className="inline-flex h-5 min-w-[20px] items-center justify-center rounded-full bg-[#EFEADF] px-1.5 text-[11px] font-semibold leading-none text-[#292820] tabular-nums">
                        {lowPriorityTopics.length}
                      </span>
                    </button>

                    {lowPriorityExpanded ? (
                      <ul className="mt-1.5 space-y-2">
                        {lowPriorityTopics.map((topic) => (
                          <WorkspaceAttentionTopic
                            key={topic.id}
                            topic={topic}
                            linkedSession={
                              topic.workstream
                                ? sessionByWorkstream.get(topic.workstream.id)
                                : undefined
                            }
                            isExpanded={expandedRelatedTopicIds.has(topic.id)}
                            onToggleExpand={() => toggleRelatedTopic(topic.id)}
                            priorityBusy={busyPriorityTopicId === topic.id}
                            onStepPriority={(direction) =>
                              void handleStepTopicPriority(topic, direction)
                            }
                            actions={actions}
                          />
                        ))}
                      </ul>
                    ) : null}
                  </div>
                ) : null}
              </div>
            )}
          </section>

          {/* 4. Agents requiring input only */}
          <div className="my-4 sticky-section-rule rounded-full" />

          <section aria-label="Agents" className="px-0.5">
            <div className="mb-2 flex items-center justify-between gap-2 px-1">
              <div className="flex items-baseline gap-1.5">
                <Zap size={13.5} strokeWidth={2} className="shrink-0 self-center text-[#292820]" aria-hidden="true" />
                <h2 className="text-[14px] font-bold text-[#292820]">
                  Agents
                </h2>
                <span className="text-[11.5px] text-[#858174]">
                  {agentsSubtitle}
                </span>
              </div>
              <div className="flex items-center gap-2 text-[11.5px] tabular-nums">
                {blockedAgentsCount > 0 && (
                  <span className="inline-flex items-center gap-1 font-semibold text-[#594110]">
                    <span className="h-1.5 w-1.5 rounded-full bg-[#DDAF45] animate-agent-pulse" />
                    {blockedAgentsCount} wait
                  </span>
                )}
                {readyAgentsCount > 0 && (
                  <span className="inline-flex items-center gap-1 font-semibold text-[#2B5A3B]">
                    <span className="h-1.5 w-1.5 rounded-full bg-[#79A989]" />
                    {readyAgentsCount} ready
                  </span>
                )}
                {runningAgentsCount > 0 && (
                  <span className="inline-flex items-center gap-1 font-semibold text-[#2B5A3B]">
                    <span className="h-1.5 w-1.5 rounded-full bg-[#79A989]" />
                    {runningAgentsCount} run
                  </span>
                )}
                {blockedAgentsCount === 0 &&
                  readyAgentsCount === 0 &&
                  runningAgentsCount === 0 && (
                    <span className="text-[12.5px] font-semibold text-[#292820]">0</span>
                  )}
              </div>
            </div>

            {actionableAgents.length === 0 ? (
              <p className="px-1 py-1.5 text-[12px] text-[#858174]">
                No agents waiting for input
              </p>
            ) : (
              <ul className="space-y-1.5">
                {actionableAgents.map((session) => {
                  const meta =
                    WORKSPACE_SESSION_META[session.state] ??
                    WORKSPACE_SESSION_META.WAITING_INPUT;
                  const linkedWs = session.workstream_id
                    ? workstreamMetaById.get(session.workstream_id)
                    : undefined;
                  const ticketKey =
                    linkedWs?.jira_key ??
                    extractSessionJiraKey(
                      session.last_summary,
                      session.git_branch,
                    );
                  const displayTitle =
                    session.last_summary ||
                    linkedWs?.title ||
                    session.git_branch ||
                    session.repo_name;
                  const showBranch =
                    Boolean(session.git_branch) &&
                    !GENERIC_BRANCHES.has(
                      session.git_branch!.trim().toLowerCase(),
                    ) &&
                    session.git_branch !== ticketKey;

                  return (
                    <li key={session.session_id} className="group relative">
                      <button
                        type="button"
                        title={displayTitle}
                        onClick={() =>
                          void openDeepLink({
                            session_id: session.session_id,
                            terminal_target: session.terminal_target,
                            cwd: session.cwd,
                          })
                        }
                        className="flex w-full flex-col gap-1 rounded-[12px] sticky-note-card px-2.5 py-2 text-left transition-colors hover:bg-[#FFFEFA]"
                      >
                        <div className="flex w-full min-w-0 items-start justify-between gap-2">
                          <span className="flex min-w-0 items-start gap-2">
                            <span
                              className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${meta.dotClass}`}
                              aria-hidden="true"
                            />
                            <span className="min-w-0 truncate text-[13px] font-semibold leading-snug text-[#292820] transition-colors group-hover:text-[#5285B8]">
                              {displayTitle}
                            </span>
                          </span>
                          <span
                            className={`shrink-0 rounded-full border px-1.5 py-0.5 text-[10.5px] font-semibold leading-none ${meta.pillClass}`}
                          >
                            {meta.label}
                          </span>
                        </div>

                        <div className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5 pl-4 text-[11.5px] text-[#858174] tabular-nums">
                          {ticketKey ? (
                            <span className="font-semibold text-[#5285B8]">
                              {ticketKey}
                            </span>
                          ) : null}
                          {ticketKey && session.repo_name ? (
                            <span aria-hidden="true">·</span>
                          ) : null}
                          {session.repo_name ? (
                            <span className="text-[#858174]">
                              {session.repo_name}
                            </span>
                          ) : null}
                          {showBranch ? (
                            <>
                              <span aria-hidden="true">·</span>
                              <span className="max-w-[140px] truncate font-mono text-[11px]">
                                {session.git_branch}
                              </span>
                            </>
                          ) : null}
                          <span aria-hidden="true">·</span>
                          <span>{formatRelativeAge(session.updated_at)}</span>
                        </div>
                      </button>

                      <div className="absolute right-1.5 bottom-1.5 hidden items-center gap-0.5 rounded-[8px] border border-[#E8E1D2] bg-[#FFFEFA] p-0.5 shadow-sm group-hover:flex group-focus-within:flex">
                        <button
                          type="button"
                          disabled={busySessionId === session.session_id}
                          aria-label={`Complete session ${displayTitle}`}
                          title="Mark session complete"
                          onClick={(e) => {
                            e.stopPropagation();
                            void handleSessionAction(
                              session.session_id,
                              actions.completeSession,
                            );
                          }}
                          className="inline-flex h-5 w-5 items-center justify-center rounded-[5px] text-[#858174] hover:bg-[#DCEEE1] hover:text-[#2B5A3B] disabled:opacity-40"
                        >
                          <Check size={11} strokeWidth={2.1} aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          aria-label={`Focus Claude Desktop for ${displayTitle}`}
                          title="Focus Claude Desktop"
                          onClick={() =>
                            void openDeepLink({
                              session_id: session.session_id,
                              cwd: session.cwd,
                              prefer_desktop: true,
                            })
                          }
                          className="inline-flex h-5 w-5 items-center justify-center rounded-[5px] text-[#858174] hover:bg-[#E3EEF8] hover:text-[#2D5B8A]"
                        >
                          <AppWindow size={11} strokeWidth={1.9} aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          disabled={busySessionId === session.session_id}
                          aria-label={`Remove session ${displayTitle}`}
                          title="Remove irrelevant session"
                          onClick={(e) => {
                            e.stopPropagation();
                            void handleSessionAction(
                              session.session_id,
                              actions.dismissSession,
                            );
                          }}
                          className="inline-flex h-5 w-5 items-center justify-center rounded-[5px] text-[#858174] hover:bg-[#FCEAE6] hover:text-[#9E3C2B] disabled:opacity-40"
                        >
                          <Trash2 size={11} strokeWidth={1.9} aria-hidden="true" />
                        </button>
                      </div>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        </div>

        {/* 5. Bottom Quick Note */}
        <QuickDumpFooter
          ref={quickDumpInputRef}
          variant="workspace"
          counts={counts}
          onIngestManual={(text) => actions.ingestManual(text)}
        />
      </aside>
    );
  }

  /* ── Standalone Edge HUD variant (#/sidebar & Tauri Window 1) ──────────── */
  if (collapsed) {
    return (
      <CollapsedRail
        operatingMode={operatingMode}
        focusStartedAt={state?.focus_started_at}
        counts={counts}
        connected={connected}
        pinned={pinned}
        isBrowserDimmed={!pinned && !inTauri}
        onExpand={() => applyCollapsed(false)}
        onTogglePinned={togglePinned}
        onStartDrag={handleStartDrag}
        onToggleMode={() =>
          void handleModeChange(operatingMode === "FOCUS" ? "TRIAGE" : "FOCUS")
        }
        onOpenRadar={handleOpenRadar}
      />
    );
  }

  return (
    <aside
      aria-label="Focus Cockpit sidebar"
      className={`relative flex h-full w-[280px] shrink-0 flex-col overflow-hidden sticky-divider-r sticky-pad-bg text-[#292820] transition-opacity duration-150 ${
        !pinned && !inTauri ? "opacity-45" : "opacity-100"
      }`}
    >
      <ActiveFocusHeader
        operatingMode={operatingMode}
        activeFocus={state?.active_focus}
        focusStartedAt={state?.focus_started_at}
        connected={connected}
        pinned={pinned}
        modePending={modePending}
        onModeChange={(mode) => void handleModeChange(mode)}
        onUpdateBreadcrumb={(workstreamId, breadcrumb) =>
          actions.updateWorkstream(workstreamId, { breadcrumb })
        }
        onTogglePinned={togglePinned}
        onStartDrag={handleStartDrag}
        onCollapse={() => applyCollapsed(true)}
      />

      <ClaudeSessionsStrip
        sessions={state?.claude_sessions ?? []}
        workstreams={state?.workstreams ?? []}
        onCompleteSession={actions.completeSession}
        onDismissSession={actions.dismissSession}
      />

      <div className="flex flex-1 min-h-0 flex-col overflow-hidden">
        <UpNextQueue
          items={state?.up_next ?? []}
          workstreams={state?.workstreams}
          heldItems={state?.held_items}
          snoozedItems={state?.snoozed_items}
          waitingReplyItems={state?.waiting_reply_items}
          operatingMode={operatingMode}
          heldCount={counts.held}
          activeFocusId={state?.active_focus?.id}
          onResolve={actions.resolveItem}
          onSnooze={actions.snoozeItem}
          onMarkWaiting={actions.markWaitingItem}
          onPinFocus={actions.pinItemFocus}
          onReopen={actions.reopenItem}
          onUpdateWorkstream={actions.updateWorkstream}
          onUpdateItem={actions.updateItem}
          onCompleteSession={actions.completeSession}
          onDismissSession={actions.dismissSession}
          onSwitchToTriage={() => void handleModeChange("TRIAGE")}
        />
      </div>

      <QuickDumpFooter
        ref={quickDumpInputRef}
        counts={counts}
        onIngestManual={(text) => actions.ingestManual(text)}
        onOpenRadar={onOpenRadar}
      />

      <div aria-hidden="true" className="sticky-corner-curl" />
    </aside>
  );
}
