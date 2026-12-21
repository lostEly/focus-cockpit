import { useState } from "react";
import { Check, Clock, RotateCcw } from "lucide-react";
import { EffortBadge } from "../components/EffortBadge";
import { SourceIcon } from "../components/SourceIcon";
import { formatRelativeAge } from "../lib/api";
import { openDeepLink } from "../lib/tauri";
import { safeHref } from "../lib/url";
import type { AttentionItemDTO, CockpitActions } from "../types/cockpit";

export interface HeldSnoozedViewProps {
  heldItems: AttentionItemDTO[];
  snoozedItems: AttentionItemDTO[];
  actions: CockpitActions;
}

export function HeldSnoozedView({
  heldItems,
  snoozedItems,
  actions,
}: HeldSnoozedViewProps) {
  const [busyId, setBusyId] = useState<string | null>(null);

  const entries = [
    ...heldItems.map((item) => ({ item, stateLabel: "Held" as const })),
    ...snoozedItems.map((item) => ({ item, stateLabel: "Snoozed" as const })),
  ];

  const handleAction = async (
    itemId: string,
    kind: "reopen" | "done",
  ) => {
    setBusyId(itemId);
    try {
      if (kind === "reopen") {
        await actions.reopenItem(itemId);
      } else {
        await actions.resolveItem(itemId);
      }
    } finally {
      setBusyId(null);
    }
  };

  if (entries.length === 0) {
    return (
      <section aria-label="Held and snoozed items">
        <div className="flex flex-col items-center justify-center rounded-[14px] border border-dashed border-[#DFD6C3] bg-[#FFFEFA]/60 px-6 py-16 text-center">
          <Clock
            size={24}
            strokeWidth={1.6}
            className="mb-2.5 text-[#858174]"
            aria-hidden="true"
          />
          <p className="text-[14.5px] font-bold text-[#292820]">
            Nothing held or snoozed
          </p>
          <p className="mt-1 max-w-sm text-[13px] text-[#858174]">
            Items deferred during Focus mode or snoozed for later stay collected
            here so nothing drops out of sight.
          </p>
        </div>
      </section>
    );
  }

  return (
    <section aria-label="Held and snoozed items" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-[20px] font-bold tracking-[-0.015em] text-[#292820]">
          Held &amp; Snoozed
        </h2>
        <div className="flex items-center gap-3 text-[12px] font-medium text-[#858174] tabular-nums">
          <span>{heldItems.length} held</span>
          <span className="h-3.5 w-px bg-[#E8E1D2]" aria-hidden="true" />
          <span>{snoozedItems.length} snoozed</span>
        </div>
      </div>

      <div className="divide-y divide-[#E8E1D2] overflow-hidden rounded-[14px] sticky-note-card">
        {entries.map(({ item, stateLabel }) => {
          const isHeld = stateLabel === "Held";
          const isBusy = busyId === item.id;

          return (
            <div
              key={item.id}
              className="flex flex-col gap-3 px-4 py-3.5 transition-colors hover:bg-[#FFFEFA]/80 sm:flex-row sm:items-center"
            >
              <div className="flex min-w-0 flex-1 items-start gap-3">
                <SourceIcon source={item.source} size={16} className="mt-0.5" />

                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-2.5 text-[12px]">
                    <span className="inline-flex items-center gap-1.5 font-semibold">
                      <span
                        className={`h-2 w-2 rounded-full ${
                          isHeld ? "bg-[#DDAF45]" : "bg-[#5285B8]"
                        }`}
                        aria-hidden="true"
                      />
                      <span className={isHeld ? "text-[#594110]" : "text-[#2D5B8A]"}>
                        {stateLabel}
                      </span>
                    </span>

                    {item.sender ? (
                      <span className="text-[#858174]">{item.sender}</span>
                    ) : null}

                    {item.channel_or_context ? (
                      <span className="font-mono text-[#858174] truncate max-w-[200px]">
                        {item.channel_or_context}
                      </span>
                    ) : null}
                  </div>

                  <div className="text-[14px] leading-snug">
                    {safeHref(item.deep_link) ? (
                      <a
                        href={safeHref(item.deep_link)}
                        target="_blank"
                        rel="noopener noreferrer"
                        onClick={(e) => {
                          e.preventDefault();
                          void openDeepLink({ deep_link: item.deep_link });
                        }}
                        className="font-semibold text-[#292820] transition-colors hover:text-[#5285B8] hover:underline hover:underline-offset-2"
                      >
                        {item.imperative_summary}
                      </a>
                    ) : (
                      <span className="font-semibold text-[#292820]">
                        {item.imperative_summary}
                      </span>
                    )}
                  </div>

                  {item.llm_reason ? (
                    <p className="text-[12px] text-[#858174]">
                      {item.llm_reason}
                    </p>
                  ) : null}
                </div>
              </div>

              <div className="flex shrink-0 items-center gap-3 pl-7 sm:pl-0">
                <EffortBadge bucket={item.effort_bucket} variant="inline" />
                <span className="text-[12px] text-[#858174] tabular-nums">
                  {formatRelativeAge(item.created_at)}
                </span>

                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleAction(item.id, "reopen")}
                    className="inline-flex h-7 items-center gap-1.5 rounded-[8px] border border-[#E8E1D2] bg-[#FFFEFA] px-2.5 text-[12px] font-semibold text-[#292820] transition-colors hover:bg-[#F3EFE3] disabled:opacity-40"
                  >
                    <RotateCcw size={13} strokeWidth={1.75} />
                    <span>Reopen</span>
                  </button>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => void handleAction(item.id, "done")}
                    className="inline-flex h-7 items-center gap-1 rounded-[8px] px-2 text-[12px] font-semibold text-[#858174] transition-colors hover:bg-[#DCEEE1] hover:text-[#2B5A3B] disabled:opacity-40"
                  >
                    <Check size={14} strokeWidth={2} />
                    <span>Done</span>
                  </button>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
