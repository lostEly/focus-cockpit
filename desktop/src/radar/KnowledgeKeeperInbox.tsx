import { useEffect, useMemo, useState } from "react";
import { safeHref } from "../lib/url";
import {
  AlertCircle,
  Check,
  ChevronDown,
  ChevronRight,
  Copy,
  ExternalLink,
  FileCode2,
  Hourglass,
  Inbox,
  Loader2,
  RotateCcw,
  ScanSearch,
  Star,
} from "lucide-react";
import { EffortBadge } from "../components/EffortBadge";
import { SnoozeMenu } from "../components/SnoozeMenu";
import { SourceIcon } from "../components/SourceIcon";
import { formatRelativeAge } from "../lib/api";
import { openDeepLink } from "../lib/tauri";
import type {
  AttentionItemDTO,
  CockpitActions,
  EffortBucket,
  SnoozePreset,
} from "../types/cockpit";

export interface KnowledgeKeeperInboxProps {
  upNext: AttentionItemDTO[];
  heldItems: AttentionItemDTO[];
  waitingReplyItems: AttentionItemDTO[];
  actions: CockpitActions;
}

type InboxFilter = "ALL" | EffortBucket | "HELD";

function isAskCategory(item: AttentionItemDTO): boolean {
  return (
    item.category === "DIRECT_ASK" || item.category === "TEAM_ASK_UNCLAIMED"
  );
}

interface InboxEntry {
  item: AttentionItemDTO;
  isHeld: boolean;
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

function InboxCard({
  item,
  isHeld,
  actions,
}: {
  item: AttentionItemDTO;
  isHeld: boolean;
  actions: CockpitActions;
}) {
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [draftOpen, setDraftOpen] = useState(
    item.precheck?.status === "completed",
  );
  const [copiedDraft, setCopiedDraft] = useState(false);

  const precheck = item.precheck ?? null;
  const isPrecheckRunning =
    precheck?.status === "pending" || precheck?.status === "running";
  const isPrecheckCompleted = precheck?.status === "completed";
  const isPrecheckFailed = precheck?.status === "failed";

  useEffect(() => {
    if (precheck?.status === "completed") {
      setDraftOpen(true);
    }
  }, [precheck?.status, precheck?.completed_at]);

  const runAction = async (key: string, fn: () => Promise<void>) => {
    setBusyAction(key);
    try {
      await fn();
    } finally {
      setBusyAction(null);
    }
  };

  const handlePrecheckClick = () => {
    if (isPrecheckCompleted) {
      setDraftOpen((prev) => !prev);
      return;
    }
    if (isPrecheckRunning) return;
    void runAction("precheck", () => actions.triggerPrecheck(item.id));
  };

  const handleCopyDraft = () => {
    if (!precheck?.draft_answer) return;
    void copyText(precheck.draft_answer).then(() => {
      setCopiedDraft(true);
      setTimeout(() => setCopiedDraft(false), 1800);
    });
  };

  return (
    <article className="px-5 py-4 transition-colors hover:bg-[#FFFEFA]/80">
      {/* Top metadata row */}
      <div className="flex flex-wrap items-center gap-2.5 text-[12px]">
        <SourceIcon source={item.source} size={15} />
        <EffortBadge bucket={item.effort_bucket} variant="inline" />

        <span
          className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-semibold leading-none ${
            item.category === "DIRECT_ASK"
              ? "bg-[#E3EEF8] text-[#2D5B8A]"
              : "bg-[#EFEADF] text-[#858174]"
          }`}
        >
          {item.category === "DIRECT_ASK" ? "Direct ask" : "Team ask"}
        </span>

        {isHeld ? (
          <span className="inline-flex items-center gap-1.5 text-[12px] font-semibold text-[#594110]">
            <span className="h-1.5 w-1.5 rounded-full bg-[#DDAF45]" />
            Held
          </span>
        ) : null}

        {item.is_priority_person ? (
          <span
            title="Priority person"
            className="inline-flex items-center gap-1 text-[12px] font-semibold text-[#594110]"
          >
            <Star size={12} strokeWidth={2} className="fill-[#DDAF45] text-[#DDAF45]" />
            <span>Priority</span>
          </span>
        ) : null}

        {item.sender ? (
          <span className="font-semibold text-[#292820]">{item.sender}</span>
        ) : null}
        {item.channel_or_context ? (
          <span className="font-mono text-[12px] text-[#858174] truncate max-w-[200px]">
            {item.channel_or_context}
          </span>
        ) : null}

        <span className="ml-auto text-[12px] tabular-nums text-[#858174] shrink-0">
          {formatRelativeAge(item.created_at)}
        </span>
      </div>

      {/* Summary */}
      <div className="mt-2 text-[14.5px] font-semibold leading-snug">
        {safeHref(item.deep_link) ? (
          <a
            href={safeHref(item.deep_link)}
            target="_blank"
            rel="noopener noreferrer"
            onClick={(e) => {
              e.preventDefault();
              void openDeepLink({ deep_link: item.deep_link });
            }}
            className="text-[#292820] transition-colors hover:text-[#5285B8] hover:underline hover:underline-offset-2"
          >
            {item.imperative_summary}
          </a>
        ) : (
          <span className="text-[#292820]">{item.imperative_summary}</span>
        )}
      </div>

      {item.llm_reason ? (
        <p className="mt-1 text-[12.5px] text-[#858174]">{item.llm_reason}</p>
      ) : null}

      {/* Actions */}
      <div className="mt-3.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            disabled={isPrecheckRunning || busyAction === "precheck"}
            onClick={handlePrecheckClick}
            className={`inline-flex h-7 items-center gap-1.5 rounded-[8px] border px-2.5 text-[12px] font-semibold transition-colors disabled:opacity-60 ${
              isPrecheckCompleted
                ? "border-[#BBD2E8] bg-[#E3EEF8] text-[#2D5B8A] hover:bg-[#E3EEF8]"
                : isPrecheckFailed
                  ? "border-[#EDBEB5] bg-[#FCEAE6] text-[#9E3C2B] hover:bg-[#FCEAE6]"
                  : "border-[#E8E1D2] bg-[#FFFEFA] text-[#292820] hover:bg-[#F3EFE3]"
            }`}
          >
            {isPrecheckRunning || busyAction === "precheck" ? (
              <>
                <Loader2
                  size={13}
                  strokeWidth={2}
                  className="animate-spin text-[#5285B8]"
                />
                <span>Checking…</span>
              </>
            ) : isPrecheckCompleted ? (
              <>
                {draftOpen ? (
                  <ChevronDown size={13} strokeWidth={2} />
                ) : (
                  <ChevronRight size={13} strokeWidth={2} />
                )}
                <ScanSearch size={13} strokeWidth={1.85} />
                <span>Draft Answer</span>
              </>
            ) : isPrecheckFailed ? (
              <>
                <RotateCcw size={13} strokeWidth={1.85} />
                <span>Retry Pre-Check</span>
              </>
            ) : (
              <>
                <ScanSearch size={13} strokeWidth={1.85} className="text-[#5285B8]" />
                <span>Pre-Check</span>
              </>
            )}
          </button>

          {isPrecheckCompleted ? (
            <button
              type="button"
              disabled={busyAction === "precheck"}
              onClick={() =>
                void runAction("precheck", () =>
                  actions.triggerPrecheck(item.id),
                )
              }
              title="Re-run pre-check"
              className="inline-flex h-7 w-7 items-center justify-center rounded-[8px] text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820]"
            >
              <RotateCcw size={12.5} strokeWidth={1.85} />
            </button>
          ) : null}
        </div>

        <div className="flex items-center gap-1">
          <button
            type="button"
            disabled={busyAction !== null}
            onClick={() =>
              void runAction("done", () => actions.resolveItem(item.id))
            }
            className="inline-flex h-7 items-center gap-1 rounded-[8px] px-2.5 text-[12px] font-semibold text-[#858174] transition-colors hover:bg-[#DCEEE1] hover:text-[#2B5A3B] disabled:opacity-40"
          >
            <Check size={13} strokeWidth={2} />
            <span>Done</span>
          </button>

          <SnoozeMenu
            compact={false}
            disabled={busyAction !== null}
            onSnooze={(preset: SnoozePreset) =>
              void runAction("snooze", () =>
                actions.snoozeItem(item.id, preset),
              )
            }
          />

          <button
            type="button"
            disabled={busyAction !== null}
            onClick={() =>
              void runAction("waiting", () =>
                actions.markWaitingItem(item.id),
              )
            }
            className="inline-flex h-7 items-center gap-1 rounded-[8px] px-2.5 text-[12px] font-semibold text-[#858174] transition-colors hover:bg-[#F6E6BD] hover:text-[#594110] disabled:opacity-40"
          >
            <Hourglass size={13} strokeWidth={1.8} />
            <span>Waiting</span>
          </button>

          {item.deep_link ? (
            <button
              type="button"
              onClick={() => void openDeepLink({ deep_link: item.deep_link })}
              className="inline-flex h-7 items-center gap-1 rounded-[8px] px-2.5 text-[12px] font-semibold text-[#858174] transition-colors hover:bg-[#E3EEF8] hover:text-[#2D5B8A]"
            >
              <ExternalLink size={12.5} strokeWidth={1.8} />
              <span>Open</span>
            </button>
          ) : null}
        </div>
      </div>

      {/* Pre-Check error banner */}
      {isPrecheckFailed ? (
        <div className="mt-3 flex items-start gap-2 rounded-[10px] border border-[#EDBEB5] bg-[#FCEAE6] px-3 py-2 text-[12px] text-[#9E3C2B]">
          <AlertCircle size={14} strokeWidth={1.85} className="mt-0.5 shrink-0" />
          <span className="min-w-0 flex-1 break-words">
            {precheck?.error || "Pre-check failed while inspecting repository."}
          </span>
        </div>
      ) : null}

      {/* Expandable Draft Answer */}
      {isPrecheckCompleted && draftOpen ? (
        <div className="mt-3 rounded-[10px] border border-[#E8E1D2] bg-[#FFFEFA] p-3.5">
          <div className="mb-2 flex items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-2">
              <span className="text-[12px] font-bold text-[#2D5B8A]">
                Draft answer
              </span>
              {precheck?.repo_path ? (
                <span className="truncate font-mono text-[11px] text-[#858174]">
                  {precheck.repo_path}
                </span>
              ) : null}
            </div>
            {precheck?.draft_answer ? (
              <button
                type="button"
                onClick={handleCopyDraft}
                className="inline-flex h-6 items-center gap-1 rounded-[6px] border border-[#E8E1D2] bg-[#FFFEFA] px-2 text-[11px] font-semibold text-[#292820] transition-colors hover:bg-[#F3EFE3]"
              >
                {copiedDraft ? (
                  <>
                    <Check size={11} className="text-[#4E8361]" />
                    <span className="text-[#2B5A3B]">Copied</span>
                  </>
                ) : (
                  <>
                    <Copy size={11} />
                    <span>Copy</span>
                  </>
                )}
              </button>
            ) : null}
          </div>

          <div className="whitespace-pre-wrap text-[13.5px] leading-relaxed text-[#292820]">
            {precheck?.draft_answer || "No draft answer returned."}
          </div>

          {precheck?.references && precheck.references.length > 0 ? (
            <div className="mt-2.5 flex flex-wrap items-center gap-2">
              {precheck.references.map((ref, idx) => {
                const label =
                  ref.line !== undefined && ref.line !== null
                    ? `${ref.file}:${ref.line}`
                    : ref.file;
                return (
                  <span
                    key={`${ref.file}:${ref.line ?? ""}:${idx}`}
                    title={ref.note ?? label}
                    className="inline-flex items-center gap-1.5 font-mono text-[11.5px] text-[#5285B8]"
                  >
                    <FileCode2
                      size={13}
                      strokeWidth={1.75}
                      className="shrink-0 text-[#858174]"
                    />
                    <span>{label}</span>
                  </span>
                );
              })}
            </div>
          ) : null}
        </div>
      ) : null}
    </article>
  );
}

export function KnowledgeKeeperInbox({
  upNext,
  heldItems,
  waitingReplyItems,
  actions,
}: KnowledgeKeeperInboxProps) {
  const [filter, setFilter] = useState<InboxFilter>("ALL");
  const [waitingBusyId, setWaitingBusyId] = useState<string | null>(null);

  const entries = useMemo<InboxEntry[]>(() => {
    const seen = new Set<string>();
    const combined: InboxEntry[] = [];

    for (const item of upNext) {
      if (!isAskCategory(item) || seen.has(item.id)) continue;
      seen.add(item.id);
      combined.push({ item, isHeld: item.status === "held" });
    }

    for (const item of heldItems) {
      if (!isAskCategory(item) || seen.has(item.id)) continue;
      seen.add(item.id);
      combined.push({ item, isHeld: true });
    }

    return combined.sort((a, b) => {
      if (a.isHeld !== b.isHeld) return a.isHeld ? 1 : -1;
      return b.item.priority_score - a.item.priority_score;
    });
  }, [upNext, heldItems]);

  const counts = useMemo(() => {
    return {
      ALL: entries.length,
      MICRO_2M: entries.filter((e) => e.item.effort_bucket === "MICRO_2M")
        .length,
      SHORT_15M: entries.filter((e) => e.item.effort_bucket === "SHORT_15M")
        .length,
      DEEP_30M_PLUS: entries.filter(
        (e) => e.item.effort_bucket === "DEEP_30M_PLUS",
      ).length,
      HELD: entries.filter((e) => e.isHeld).length,
    };
  }, [entries]);

  const filtered = useMemo(() => {
    if (filter === "ALL") return entries;
    if (filter === "HELD") return entries.filter((e) => e.isHeld);
    return entries.filter((e) => e.item.effort_bucket === filter);
  }, [entries, filter]);

  const filterChips: Array<{ key: InboxFilter; label: string; count: number }> = [
    { key: "ALL", label: "All", count: counts.ALL },
    { key: "MICRO_2M", label: "~2m", count: counts.MICRO_2M },
    { key: "SHORT_15M", label: "~15m", count: counts.SHORT_15M },
    { key: "DEEP_30M_PLUS", label: "~30m+", count: counts.DEEP_30M_PLUS },
    { key: "HELD", label: "Held", count: counts.HELD },
  ];

  const handleWaitingAction = async (
    itemId: string,
    action: "reopen" | "done",
  ) => {
    setWaitingBusyId(itemId);
    try {
      if (action === "reopen") {
        await actions.reopenItem(itemId);
      } else {
        await actions.resolveItem(itemId);
      }
    } finally {
      setWaitingBusyId(null);
    }
  };

  return (
    <section aria-label="Knowledge Keeper Inbox" className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div
          role="group"
          aria-label="Filter asks"
          className="flex flex-wrap items-center gap-1.5"
        >
          {filterChips.map((chip) => {
            const active = filter === chip.key;
            return (
              <button
                key={chip.key}
                type="button"
                aria-pressed={active}
                onClick={() => setFilter(chip.key)}
                className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[12px] font-semibold transition-colors ${
                  active
                    ? "bg-[#F4D98E] text-[#3B2C10] shadow-[0_1px_2px_rgba(140,100,20,0.12)]"
                    : "border border-[#E8E1D2] bg-[#FFFEFA] text-[#858174] hover:bg-[#F3EFE3] hover:text-[#292820]"
                }`}
              >
                <span>{chip.label}</span>
                <span className="tabular-nums opacity-80">{chip.count}</span>
              </button>
            );
          })}
        </div>
        <span className="text-[12px] text-[#858174]">
          Direct &amp; unclaimed team asks
        </span>
      </div>

      {/* Flat divided list */}
      {filtered.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-[14px] border border-dashed border-[#DFD6C3] bg-[#FFFEFA]/60 px-6 py-16 text-center">
          <Inbox
            size={24}
            strokeWidth={1.6}
            className="text-[#858174] mb-2.5"
            aria-hidden="true"
          />
          <p className="text-[14.5px] font-bold text-[#292820]">
            {entries.length === 0
              ? "Inbox is clear"
              : "No asks match this filter"}
          </p>
          <p className="mt-1 max-w-sm text-[13px] text-[#858174]">
            {entries.length === 0
              ? "Direct asks and unclaimed team questions will batch here so you can answer them on your schedule."
              : "Try another effort bucket or switch back to All."}
          </p>
        </div>
      ) : (
        <div className="divide-y divide-[#E8E1D2] overflow-hidden rounded-[14px] sticky-note-card">
          {filtered.map(({ item, isHeld }) => (
            <InboxCard
              key={item.id}
              item={item}
              isHeld={isHeld}
              actions={actions}
            />
          ))}
        </div>
      )}

      {/* Waiting Reply section */}
      {waitingReplyItems.length > 0 ? (
        <div className="overflow-hidden rounded-[14px] sticky-note-card">
          <div className="flex items-center gap-2 border-b-2 border-[#E2DAC8] bg-[#F3EFE3] px-5 py-3">
            <Hourglass
              size={14}
              strokeWidth={1.75}
              className="text-[#858174]"
              aria-hidden="true"
            />
            <span className="text-[13px] font-bold text-[#292820]">
              Waiting reply
            </span>
            <span className="rounded-full bg-[#EFEADF] px-2 py-0.5 text-[11px] font-semibold tabular-nums text-[#858174]">
              {waitingReplyItems.length}
            </span>
          </div>

          <div className="divide-y divide-[#E8E1D2]">
            {waitingReplyItems.map((item) => (
              <div
                key={item.id}
                className="flex flex-wrap items-center gap-3 px-5 py-3 text-[13px] transition-colors hover:bg-[#FFFEFA]/70"
              >
                <SourceIcon source={item.source} size={15} />
                {item.sender ? (
                  <span className="text-[12.5px] font-semibold text-[#858174] shrink-0">
                    {item.sender}
                  </span>
                ) : null}
                {safeHref(item.deep_link) ? (
                  <a
                    href={safeHref(item.deep_link)}
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={(e) => {
                      e.preventDefault();
                      void openDeepLink({ deep_link: item.deep_link });
                    }}
                    title={item.deep_link ?? undefined}
                    className="min-w-0 flex-1 truncate text-left font-medium text-[#292820] transition-colors hover:text-[#5285B8] hover:underline hover:underline-offset-2"
                  >
                    {item.imperative_summary}
                  </a>
                ) : (
                  <span className="min-w-0 flex-1 truncate font-medium text-[#292820]">
                    {item.imperative_summary}
                  </span>
                )}
                <span className="text-[12px] tabular-nums text-[#858174] shrink-0">
                  {formatRelativeAge(item.created_at)}
                </span>
                <div className="flex items-center gap-1.5 shrink-0">
                  {item.deep_link ? (
                    <button
                      type="button"
                      onClick={() =>
                        void openDeepLink({ deep_link: item.deep_link })
                      }
                      aria-label={`Open ${item.imperative_summary}`}
                      className="inline-flex h-7 items-center gap-1 rounded-[8px] border border-[#BBD2E8] bg-[#E3EEF8] px-2.5 text-[12px] font-semibold text-[#2D5B8A] transition-colors hover:bg-[#E3EEF8]"
                    >
                      <ExternalLink size={12} strokeWidth={1.8} />
                      <span>Open</span>
                    </button>
                  ) : null}
                  <button
                    type="button"
                    disabled={waitingBusyId === item.id}
                    onClick={() => void handleWaitingAction(item.id, "reopen")}
                    className="inline-flex h-7 items-center gap-1 rounded-[8px] border border-[#E8E1D2] bg-[#FFFEFA] px-2.5 text-[12px] font-semibold text-[#292820] transition-colors hover:bg-[#F3EFE3] disabled:opacity-40"
                  >
                    <RotateCcw size={12} strokeWidth={1.8} />
                    <span>Reopen</span>
                  </button>
                  <button
                    type="button"
                    disabled={waitingBusyId === item.id}
                    onClick={() => void handleWaitingAction(item.id, "done")}
                    className="inline-flex h-7 items-center gap-1 rounded-[8px] px-2 text-[12px] font-semibold text-[#858174] transition-colors hover:bg-[#DCEEE1] hover:text-[#2B5A3B] disabled:opacity-40"
                  >
                    <Check size={13} strokeWidth={2} />
                    <span>Done</span>
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </section>
  );
}
