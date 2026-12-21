import { useMemo, useState } from "react";
import { safeHref } from "../lib/url";
import {
  AppWindow,
  ArrowDown,
  ArrowUp,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Hourglass,
  RotateCcw,
  Target,
  Trash2,
} from "lucide-react";
import { EffortBadge } from "../components/EffortBadge";
import { SnoozeMenu } from "../components/SnoozeMenu";
import { SourceIcon } from "../components/SourceIcon";
import { formatRelativeAge } from "../lib/api";
import {
  buildAttentionTopics,
  partitionAttentionTopics,
  SIDEBAR_PRIORITY_META,
  stepPriority,
  type AttentionTopic,
} from "../lib/attentionTopics";
import { openDeepLink } from "../lib/tauri";
import type {
  AttentionItemDTO,
  ClaudeSessionDTO,
  ClaudeSessionState,
  ItemPatchPayload,
  ItemStatus,
  OperatingMode,
  SnoozePreset,
  WorkstreamDTO,
  WorkstreamPatchPayload,
} from "../types/cockpit";

function formatScoreTooltip(item: AttentionItemDTO): string {
  const b = item.score_breakdown;
  if (!b) return `Priority score: ${Math.round(item.priority_score)}`;
  const fmt = (n: number) => (n >= 0 ? `+${Math.round(n)}` : `${Math.round(n)}`);
  return [
    `Score Breakdown`,
    `base: ${Math.round(b.base)}`,
    `urgency: ${fmt(b.urgency)}`,
    `aging: ${fmt(b.aging)}`,
    `affinity: ${fmt(b.affinity)}`,
    `mode: ${fmt(b.mode)}`,
    `total: ${Math.round(b.total)}`,
  ].join("\n");
}

function formatContextLine(item: AttentionItemDTO): string {
  const parts: string[] = [];
  if (item.sender) parts.push(item.sender);
  if (item.channel_or_context) parts.push(item.channel_or_context);
  if (parts.length === 0 && item.workstream_title) {
    parts.push(item.workstream_title);
  }
  return parts.join(" · ");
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

const RELATED_SESSION_META: Record<
  ClaudeSessionState,
  { label: string; className: string }
> = {
  WAITING_APPROVAL: {
    label: "Approve",
    className: "border-[#E6CE8D] bg-[#F6E6BD] text-[#594110]",
  },
  WAITING_INPUT: {
    label: "Input",
    className: "border-[#BBD2E8] bg-[#E3EEF8] text-[#2D5B8A]",
  },
  READY: {
    label: "Ready",
    className: "border-[#B5D5BF] bg-[#DCEEE1] text-[#2B5A3B]",
  },
  RUNNING: {
    label: "Running",
    className: "border-[#B5D5BF] bg-[#DCEEE1] text-[#2B5A3B]",
  },
  IDLE: {
    label: "Idle",
    className: "border-[#E8E1D2] bg-[#F3EFE3] text-[#858174]",
  },
};

export interface UpNextQueueProps {
  items: AttentionItemDTO[];
  workstreams?: WorkstreamDTO[];
  heldItems?: AttentionItemDTO[];
  snoozedItems?: AttentionItemDTO[];
  waitingReplyItems?: AttentionItemDTO[];
  operatingMode: OperatingMode;
  heldCount: number;
  activeFocusId?: string | null;
  onResolve: (itemId: string) => Promise<void>;
  onSnooze: (itemId: string, preset: SnoozePreset) => Promise<void>;
  onMarkWaiting: (itemId: string) => Promise<void>;
  onPinFocus: (itemId: string) => Promise<void>;
  onReopen?: (itemId: string) => Promise<void>;
  onUpdateWorkstream?: (
    workstreamId: string,
    patch: WorkstreamPatchPayload,
  ) => Promise<void>;
  onUpdateItem?: (itemId: string, patch: ItemPatchPayload) => Promise<void>;
  onCompleteSession?: (sessionId: string) => Promise<void>;
  onDismissSession?: (sessionId: string) => Promise<void>;
  onSwitchToTriage?: () => void;
}

export function UpNextQueue({
  items,
  workstreams,
  heldItems,
  snoozedItems,
  waitingReplyItems,
  operatingMode,
  heldCount,
  activeFocusId,
  onResolve,
  onSnooze,
  onMarkWaiting,
  onPinFocus,
  onReopen,
  onUpdateWorkstream,
  onUpdateItem,
  onCompleteSession,
  onDismissSession,
  onSwitchToTriage,
}: UpNextQueueProps) {
  const [busyId, setBusyId] = useState<string | null>(null);
  const [busySessionId, setBusySessionId] = useState<string | null>(null);
  const [busyTopicId, setBusyTopicId] = useState<string | null>(null);
  const [expandedRelatedTopicIds, setExpandedRelatedTopicIds] = useState<
    Set<string>
  >(() => new Set());
  const [lowPriorityExpanded, setLowPriorityExpanded] = useState(false);

  const topics = useMemo(
    () =>
      buildAttentionTopics({
        up_next: items,
        workstreams,
        held_items: heldItems,
        snoozed_items: snoozedItems,
        waiting_reply_items: waitingReplyItems,
      }),
    [items, workstreams, heldItems, snoozedItems, waitingReplyItems],
  );

  const { visibleTierGroups, lowPriorityTopics, orderedActiveItems } = useMemo(
    () => partitionAttentionTopics(topics),
    [topics],
  );

  const shortcutIndexById = useMemo(() => {
    const map = new Map<string, number>();
    for (let i = 0; i < Math.min(5, orderedActiveItems.length); i++) {
      map.set(orderedActiveItems[i].id, i);
    }
    return map;
  }, [orderedActiveItems]);

  const toggleRelatedTopic = (topicId: string) => {
    setExpandedRelatedTopicIds((prev) => {
      const next = new Set(prev);
      if (next.has(topicId)) {
        next.delete(topicId);
      } else {
        next.add(topicId);
      }
      return next;
    });
  };

  const runItemAction = async (itemId: string, fn: () => Promise<void>) => {
    if (busyId === itemId) return;
    setBusyId(itemId);
    try {
      await fn();
    } catch {
      // Errors surfaced by parent hook state; keep row interactive.
    } finally {
      setBusyId((curr) => (curr === itemId ? null : curr));
    }
  };

  const handleStepTopicPriority = async (
    topic: AttentionTopic,
    direction: "up" | "down",
  ) => {
    const nextTier = stepPriority(topic.priorityTier, direction);
    if (!nextTier || busyTopicId === topic.id) return;
    setBusyTopicId(topic.id);
    try {
      if (topic.workstream) {
        if (onUpdateWorkstream) {
          await onUpdateWorkstream(topic.workstream.id, {
            priority_override: nextTier,
          });
        }
      } else if (onUpdateItem) {
        await Promise.all(
          topic.activeItems.map((it) =>
            onUpdateItem(it.id, { priority_override: nextTier }),
          ),
        );
      }
    } catch {
      // Errors surfaced by parent hook state.
    } finally {
      setBusyTopicId((curr) => (curr === topic.id ? null : curr));
    }
  };

  const renderActiveRow = (
    item: AttentionItemDTO,
    options?: {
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
    },
  ) => {
    const age = formatRelativeAge(item.created_at);
    const contextLine = formatContextLine(item);
    const isBusy = busyId === item.id;
    const isPinnedWorkstream = Boolean(
      activeFocusId && item.workstream_id === activeFocusId,
    );
    const displayScore = Math.round(
      item.score_breakdown?.total ?? item.priority_score,
    );
    const shortcutIndex = shortcutIndexById.get(item.id);
    const compact = options?.compact ?? false;

    return (
      <div
        className={`group relative rounded-[10px] transition-colors hover:bg-[#FFFEFA]/80 focus-within:bg-[#FFFEFA]/80 ${
          options?.borderClass ?? ""
        } ${isBusy ? "opacity-55" : ""}`}
      >
        <div
          role="button"
          tabIndex={0}
          onClick={() => {
            void openDeepLink({ item_id: item.id, deep_link: item.deep_link });
          }}
          onKeyDown={(e) => {
            if (e.target !== e.currentTarget) return;
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              void openDeepLink({ item_id: item.id, deep_link: item.deep_link });
            }
          }}
          className={`cursor-pointer rounded-[10px] outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-[#5285B8] ${
            compact ? "px-2.5 py-2.5" : "px-3 py-2.5"
          }`}
        >
          {/* Top metadata line */}
          <div className="mb-1 flex items-center justify-between gap-1.5">
            <div className="flex min-w-0 items-center gap-1.5">
              <SourceIcon source={item.source} size={compact ? 13 : 14} />
              <EffortBadge bucket={item.effort_bucket} />
              {typeof shortcutIndex === "number" && (
                <kbd
                  title={`Jump shortcut: Option+${shortcutIndex + 1}`}
                  className="inline-flex shrink-0 items-center rounded-[5px] bg-[#EFEADF] px-1.5 py-0.5 font-mono text-[10px] font-medium leading-none text-[#858174] tabular-nums"
                >
                  ⌥{shortcutIndex + 1}
                </kbd>
              )}
            </div>

            <div className="flex shrink-0 items-center gap-1.5 text-[11px] tabular-nums">
              {age && <span className="text-[#858174]">{age}</span>}
              <span
                title={formatScoreTooltip(item)}
                className="font-mono text-[10.5px] font-medium text-[#858174]"
              >
                {displayScore}
              </span>
            </div>
          </div>

          {/* Summary */}
          <p
            className={`font-semibold leading-snug text-[#292820] line-clamp-3 transition-colors group-hover:text-[#5285B8] ${
              compact ? "text-[12.5px]" : "text-[13px]"
            }`}
          >
            {item.imperative_summary}
          </p>

          {/* Context + hover quick-action bar */}
          <div className="relative mt-1.5 flex min-h-[22px] items-center justify-between gap-2">
            <div className="flex min-w-0 flex-1 items-center gap-1.5">
              {item.is_priority_person && (
                <span
                  title="Priority sender"
                  aria-label="Priority sender"
                  className="h-1.5 w-1.5 shrink-0 rounded-full bg-[#5285B8]"
                />
              )}
              <span className="truncate text-[11.5px] text-[#858174]">
                {contextLine ||
                  item.category.replace(/_/g, " ").toLowerCase()}
              </span>
            </div>

            {/* Quick actions — visible on hover / focus-within */}
            <div
              onClick={(e) => e.stopPropagation()}
              onKeyDown={(e) => e.stopPropagation()}
              className="pointer-events-none flex shrink-0 items-center gap-0.5 rounded-[8px] border border-[#E8E1D2] bg-[#FFFEFA] p-0.5 shadow-sm opacity-0 transition-opacity group-hover:pointer-events-auto group-hover:opacity-100 group-focus-within:pointer-events-auto group-focus-within:opacity-100"
            >
              {options?.priorityControls ? (
                <>
                  <button
                    type="button"
                    disabled={
                      options.priorityControls.busy ||
                      options.priorityControls.tier === "critical"
                    }
                    aria-label={`Increase priority for ${options.priorityControls.title}`}
                    title={
                      options.priorityControls.hasOverride
                        ? `Priority manually set (${options.priorityControls.tierLabel}) — increase`
                        : "Increase priority"
                    }
                    onClick={() => options.priorityControls?.onStep("up")}
                    className={`inline-flex h-6 w-5 items-center justify-center rounded-[5px] transition-colors hover:bg-[#F6E6BD] disabled:opacity-25 ${
                      options.priorityControls.hasOverride &&
                      (options.priorityControls.tier === "critical" ||
                        options.priorityControls.tier === "high")
                        ? "text-[#594110]"
                        : "text-[#858174] hover:text-[#594110]"
                    }`}
                  >
                    <ArrowUp size={12} strokeWidth={2} aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    disabled={
                      options.priorityControls.busy ||
                      options.priorityControls.tier === "low"
                    }
                    aria-label={`Decrease priority for ${options.priorityControls.title}`}
                    title="Decrease priority"
                    onClick={() => options.priorityControls?.onStep("down")}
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
                disabled={isBusy}
                aria-label="Mark done"
                title="Done"
                onClick={() =>
                  void runItemAction(item.id, () => onResolve(item.id))
                }
                className="inline-flex h-6 w-6 items-center justify-center rounded-[5px] text-[#858174] transition-colors hover:bg-[#DCEEE1] hover:text-[#2B5A3B] disabled:opacity-40"
              >
                <Check size={12.5} strokeWidth={2.2} aria-hidden="true" />
              </button>

              <SnoozeMenu
                compact
                align="right"
                disabled={isBusy}
                onSnooze={(preset) =>
                  void runItemAction(item.id, () => onSnooze(item.id, preset))
                }
              />

              <button
                type="button"
                disabled={isBusy}
                aria-label="Mark waiting for reply"
                title="Waiting"
                onClick={() =>
                  void runItemAction(item.id, () => onMarkWaiting(item.id))
                }
                className="inline-flex h-6 w-6 items-center justify-center rounded-[5px] text-[#858174] transition-colors hover:bg-[#F6E6BD] hover:text-[#594110] disabled:opacity-40"
              >
                <Hourglass size={12} strokeWidth={1.85} aria-hidden="true" />
              </button>

              <button
                type="button"
                disabled={isBusy}
                aria-label="Pin as active focus"
                title={
                  isPinnedWorkstream ? "Already active focus" : "Pin focus"
                }
                onClick={() =>
                  void runItemAction(item.id, () => onPinFocus(item.id))
                }
                className={`inline-flex h-6 w-6 items-center justify-center rounded-[5px] transition-colors disabled:opacity-40 ${
                  isPinnedWorkstream
                    ? "bg-[#E3EEF8] text-[#2D5B8A]"
                    : "text-[#858174] hover:bg-[#E3EEF8] hover:text-[#2D5B8A]"
                }`}
              >
                <Target size={12.5} strokeWidth={1.85} aria-hidden="true" />
              </button>
            </div>
          </div>
        </div>
      </div>
    );
  };

  const renderRelatedRow = (item: AttentionItemDTO) => {
    const statusMeta = RELATED_STATUS_META[item.status] ?? {
      label: item.status.replace(/_/g, " "),
      className: "border-[#E8E1D2] bg-[#F3EFE3] text-[#858174]",
    };
    const age = formatRelativeAge(item.created_at);
    const isBusy = busyId === item.id;

    return (
      <div
        className={`group relative flex items-start gap-2 rounded-[6px] px-2 py-1.5 transition-colors hover:bg-[#F3EFE3]/70 ${
          isBusy ? "opacity-55" : ""
        }`}
      >
        <span className="mt-0.5 shrink-0 opacity-85">
          <SourceIcon source={item.source} size={12.5} />
        </span>

        <div className="min-w-0 flex-1">
          {safeHref(item.deep_link) ? (
            <a
              href={safeHref(item.deep_link)}
              target="_blank"
              rel="noopener noreferrer"
              onClick={(e) => {
                e.preventDefault();
                void openDeepLink({ deep_link: item.deep_link });
              }}
              className="block truncate text-[11.5px] leading-snug text-[#858174] transition-colors hover:text-[#5285B8]"
            >
              {item.imperative_summary}
            </a>
          ) : (
            <span className="block truncate text-[11.5px] leading-snug text-[#858174]">
              {item.imperative_summary}
            </span>
          )}

          <div className="mt-0.5 flex items-center gap-1.5 text-[10px] text-[#858174] tabular-nums">
            <span
              className={`inline-flex items-center rounded-full border px-1.5 py-px text-[9.5px] font-medium leading-none ${statusMeta.className}`}
            >
              {statusMeta.label}
            </span>
            {age ? <span className="shrink-0">{age}</span> : null}
          </div>
        </div>

        {onReopen ? (
          <div className="hidden items-center rounded-[6px] border border-[#E8E1D2] bg-[#FFFEFA] p-0.5 shadow-sm group-hover:flex group-focus-within:flex">
            <button
              type="button"
              disabled={isBusy}
              aria-label={`Reopen ${item.imperative_summary}`}
              title="Reopen into Up Next"
              onClick={() =>
                void runItemAction(item.id, () => onReopen(item.id))
              }
              className="inline-flex h-5 w-5 items-center justify-center rounded-[4px] text-[#858174] hover:bg-[#E3EEF8] hover:text-[#2D5B8A] disabled:opacity-40"
            >
              <RotateCcw size={11} strokeWidth={1.9} aria-hidden="true" />
            </button>
          </div>
        ) : null}
      </div>
    );
  };

  const runSessionAction = async (
    sessionId: string,
    fn: (id: string) => Promise<void>,
  ) => {
    if (busySessionId === sessionId) return;
    setBusySessionId(sessionId);
    try {
      await fn(sessionId);
    } catch {
      // Errors surfaced by parent hook state; keep row interactive.
    } finally {
      setBusySessionId((curr) => (curr === sessionId ? null : curr));
    }
  };

  const renderRelatedSessionRow = (session: ClaudeSessionDTO) => {
    const meta = RELATED_SESSION_META[session.state] ?? RELATED_SESSION_META.IDLE;
    const displayTitle =
      session.last_summary ||
      session.git_branch ||
      session.repo_name ||
      "Claude session";
    const age = formatRelativeAge(session.updated_at);

    return (
      <div className="group relative flex items-start gap-2 rounded-[6px] px-2 py-1.5 transition-colors hover:bg-[#F3EFE3]/70">
        <span className="mt-0.5 shrink-0 opacity-85">
          <SourceIcon source="claude" size={12.5} />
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
            className="block w-full truncate text-left text-[11.5px] leading-snug text-[#858174] transition-colors hover:text-[#5285B8]"
          >
            {displayTitle}
          </button>

          <div className="mt-0.5 flex items-center gap-1.5 text-[10px] text-[#858174] tabular-nums">
            <span
              className={`inline-flex items-center rounded-full border px-1.5 py-px text-[9.5px] font-medium leading-none ${meta.className}`}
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
          {session.state !== "IDLE" && onCompleteSession ? (
            <button
              type="button"
              disabled={busySessionId === session.session_id}
              aria-label={`Complete session ${displayTitle}`}
              title="Mark session complete"
              onClick={(e) => {
                e.stopPropagation();
                void runSessionAction(session.session_id, onCompleteSession);
              }}
              className="inline-flex h-5 w-5 items-center justify-center rounded-[4px] text-[#858174] hover:bg-[#DCEEE1] hover:text-[#2B5A3B] disabled:opacity-40"
            >
              <Check size={10.5} strokeWidth={2.1} aria-hidden="true" />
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
            <AppWindow size={10.5} strokeWidth={1.9} aria-hidden="true" />
          </button>
          {onDismissSession ? (
            <button
              type="button"
              disabled={busySessionId === session.session_id}
              aria-label={`Remove session ${displayTitle}`}
              title="Remove irrelevant session"
              onClick={(e) => {
                e.stopPropagation();
                void runSessionAction(session.session_id, onDismissSession);
              }}
              className="inline-flex h-5 w-5 items-center justify-center rounded-[4px] text-[#858174] hover:bg-[#FCEAE6] hover:text-[#9E3C2B] disabled:opacity-40"
            >
              <Trash2 size={10.5} strokeWidth={1.9} aria-hidden="true" />
            </button>
          ) : null}
        </div>
      </div>
    );
  };

  const renderTopic = (topic: AttentionTopic) => {
    const tierMeta = SIDEBAR_PRIORITY_META[topic.priorityTier];
    const isExpanded = expandedRelatedTopicIds.has(topic.id);
    const hasMultipleActive = topic.activeItems.length >= 2;
    const totalRelated =
      topic.otherRelatedItems.length + topic.relatedSessions.length;
    const hasOtherRelated = totalRelated > 0;
    const toggleLabel = hasMultipleActive
      ? `${totalRelated} more related`
      : `${totalRelated} related`;
    const canAdjustPriority = topic.workstream
      ? Boolean(onUpdateWorkstream)
      : Boolean(onUpdateItem);
    const topicPriorityBusy = busyTopicId === topic.id;

    if (hasMultipleActive) {
      return (
        <li key={topic.id}>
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
                {canAdjustPriority ? (
                  <>
                    <button
                      type="button"
                      disabled={
                        topicPriorityBusy || topic.priorityTier === "critical"
                      }
                      aria-label={`Increase priority for ${topic.title}`}
                      title={
                        topic.hasPriorityOverride
                          ? `Priority manually set (${tierMeta.label}) — increase`
                          : "Increase priority"
                      }
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleStepTopicPriority(topic, "up");
                      }}
                      className={`inline-flex h-5 w-5 items-center justify-center rounded-[5px] transition-colors hover:bg-[#F3EFE3] disabled:opacity-25 ${
                        topic.hasPriorityOverride &&
                        (topic.priorityTier === "critical" ||
                          topic.priorityTier === "high")
                          ? "text-[#594110]"
                          : "text-[#858174] hover:text-[#594110]"
                      }`}
                    >
                      <ArrowUp size={11} strokeWidth={2} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      disabled={
                        topicPriorityBusy || topic.priorityTier === "low"
                      }
                      aria-label={`Decrease priority for ${topic.title}`}
                      title="Decrease priority"
                      onClick={(e) => {
                        e.stopPropagation();
                        void handleStepTopicPriority(topic, "down");
                      }}
                      className="inline-flex h-5 w-5 items-center justify-center rounded-[5px] text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820] disabled:opacity-25"
                    >
                      <ArrowDown size={11} strokeWidth={2} aria-hidden="true" />
                    </button>
                  </>
                ) : null}
                <span className="ml-0.5 shrink-0 px-1 text-[11.5px] font-semibold leading-none text-[#292820] tabular-nums">
                  {topic.activeItems.length}
                </span>
              </div>
            </div>

            <ul className="divide-y divide-[#E8E1D2] pb-0.5">
              {topic.activeItems.map((item) => (
                <li key={item.id}>
                  {renderActiveRow(item, { compact: true })}
                </li>
              ))}
            </ul>

            {hasOtherRelated ? (
              <div className="border-t border-[#E8E1D2] px-2 py-1.5">
                <button
                  type="button"
                  aria-expanded={isExpanded}
                  onClick={() => toggleRelatedTopic(topic.id)}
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
                        {renderRelatedSessionRow(sess)}
                      </li>
                    ))}
                    {topic.otherRelatedItems.map((rel) => (
                      <li key={rel.id}>{renderRelatedRow(rel)}</li>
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
    return (
      <li key={topic.id}>
        <div
          className={`overflow-hidden rounded-[14px] sticky-note-card ${
            topic.priorityTier === "critical"
              ? `border-l-[3px] ${tierMeta.borderClass}`
              : ""
          }`}
        >
          {renderActiveRow(singleItem, {
            priorityControls: canAdjustPriority
              ? {
                  title: topic.title,
                  tier: topic.priorityTier,
                  tierLabel: tierMeta.label,
                  hasOverride: topic.hasPriorityOverride,
                  busy: topicPriorityBusy,
                  onStep: (direction) =>
                    void handleStepTopicPriority(topic, direction),
                }
              : undefined,
          })}
          {hasOtherRelated ? (
            <div className="border-t border-[#E8E1D2] px-2 py-1.5">
              <button
                type="button"
                aria-expanded={isExpanded}
                onClick={() => toggleRelatedTopic(topic.id)}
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
                      {renderRelatedSessionRow(sess)}
                    </li>
                  ))}
                  {topic.otherRelatedItems.map((rel) => (
                    <li key={rel.id}>{renderRelatedRow(rel)}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
        </div>
      </li>
    );
  };

  return (
    <section
      aria-label="Up Next attention queue"
      className="flex min-h-0 flex-1 flex-col bg-transparent"
    >
      <div className="flex shrink-0 items-center justify-between gap-2 px-3 py-2">
        <span className="text-[14px] font-bold text-[#292820]">
          Up Next
        </span>
        <span
          title={`${items.length} active items across ${topics.length} topics`}
          className="text-[13px] font-semibold text-[#292820] tabular-nums"
        >
          {topics.length}
        </span>
      </div>

      {topics.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-2 px-5 py-8 text-center">
          <CheckCircle2
            size={22}
            strokeWidth={1.75}
            className="text-[#4E8361]"
            aria-hidden="true"
          />
          <p className="text-[13.5px] font-bold text-[#292820]">
            Queue is clear
          </p>
          <p className="text-[12px] leading-relaxed text-[#858174]">
            {heldCount > 0 ? (
              <>
                {heldCount} held item{heldCount === 1 ? "" : "s"} waiting in{" "}
                {operatingMode === "FOCUS" && onSwitchToTriage ? (
                  <button
                    type="button"
                    onClick={onSwitchToTriage}
                    className="font-semibold text-[#594110] underline-offset-2 hover:underline"
                  >
                    TRIAGE mode
                  </button>
                ) : (
                  <span className="font-semibold text-[#292820]">
                    TRIAGE mode
                  </span>
                )}
                .
              </>
            ) : (
              "Nothing needs your attention right now."
            )}
          </p>
        </div>
      ) : (
        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-2 pb-12">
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
                <span className="text-[11.5px] font-medium text-[#858174] tabular-nums">
                  {group.topics.length}
                </span>
              </div>

              <ul className="space-y-2">
                {group.topics.map((topic) => renderTopic(topic))}
              </ul>
            </div>
          ))}

          {visibleTierGroups.length === 0 && lowPriorityTopics.length > 0 ? (
            <p className="px-2 py-1 text-[12px] text-[#858174]">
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
                  {lowPriorityTopics.map((topic) => renderTopic(topic))}
                </ul>
              ) : null}
            </div>
          ) : null}
        </div>
      )}
    </section>
  );
}
