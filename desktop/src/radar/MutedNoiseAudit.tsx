import { useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Trash2,
  VolumeX,
} from "lucide-react";
import { SourceIcon } from "../components/SourceIcon";
import { formatRelativeAge } from "../lib/api";
import { safeHref } from "../lib/url";
import { openDeepLink } from "../lib/tauri";
import type {
  AttentionItemDTO,
  CockpitActions,
  FeedbackRuleDTO,
  ItemCategory,
} from "../types/cockpit";

export interface MutedNoiseAuditProps {
  mutedItems: AttentionItemDTO[];
  feedbackRules: FeedbackRuleDTO[];
  actions: CockpitActions;
}

const CATEGORY_LABELS: Record<ItemCategory, string> = {
  AGENT_BLOCKED: "Agent Blocked",
  PROD_INCIDENT: "Prod Incident",
  DIRECT_ASK: "Direct Ask",
  TEAM_ASK_UNCLAIMED: "Team Ask",
  PR_ACTION: "PR Action",
  PR_REVIEW_REQUEST: "PR Review",
  PLANNED_TICKET: "Planned Ticket",
  FYI_MUTED: "FYI Muted",
};

export function MutedNoiseAudit({
  mutedItems,
  feedbackRules,
  actions,
}: MutedNoiseAuditProps) {
  const [busyItemId, setBusyItemId] = useState<string | null>(null);
  const [busyRuleId, setBusyRuleId] = useState<string | null>(null);
  const [rulesExpanded, setRulesExpanded] = useState(
    feedbackRules.length > 0,
  );

  const sortedItems = useMemo(() => {
    return [...mutedItems].sort(
      (a, b) => Date.parse(b.created_at) - Date.parse(a.created_at),
    );
  }, [mutedItems]);

  const sortedRules = useMemo(() => {
    return [...feedbackRules].sort(
      (a, b) => Date.parse(b.created_at) - Date.parse(a.created_at),
    );
  }, [feedbackRules]);

  const handleMarkNotNoise = async (itemId: string) => {
    setBusyItemId(itemId);
    try {
      await actions.markNotNoise(itemId);
    } finally {
      setBusyItemId(null);
    }
  };

  const handleDeleteRule = async (ruleId: string) => {
    setBusyRuleId(ruleId);
    try {
      await actions.deleteFeedbackRule(ruleId);
    } finally {
      setBusyRuleId(null);
    }
  };

  return (
    <section aria-label="Muted Noise Audit" className="space-y-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <h2 className="text-[20px] font-bold tracking-[-0.015em] text-[#292820]">
            Muted Noise
          </h2>
          <span className="rounded-full bg-[#EFEADF] px-2 py-0.5 text-[11px] font-semibold tabular-nums text-[#858174]">
            {mutedItems.length}
          </span>
        </div>
        <span className="text-[12.5px] text-[#858174]">
          Review why items were hidden — overrides create lasting rules.
        </span>
      </div>

      {/* Chronological muted feed */}
      {sortedItems.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-[14px] border border-dashed border-[#DFD6C3] bg-[#FFFEFA]/60 px-6 py-16 text-center">
          <VolumeX
            size={24}
            strokeWidth={1.6}
            className="text-[#858174] mb-2.5"
            aria-hidden="true"
          />
          <p className="text-[14.5px] font-bold text-[#292820]">
            No muted noise right now
          </p>
          <p className="mt-1 max-w-sm text-[13px] text-[#858174]">
            Low-signal notifications filtered out by triage appear here with a
            1-line explanation so nothing slips past unseen.
          </p>
        </div>
      ) : (
        <div className="divide-y divide-[#E8E1D2] overflow-hidden rounded-[14px] sticky-note-card">
          {sortedItems.map((item) => (
            <article
              key={item.id}
              className="flex flex-col gap-2 px-5 py-4 transition-colors hover:bg-[#FFFEFA]/80"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex flex-wrap items-center gap-2 text-[12px] text-[#858174]">
                    <SourceIcon source={item.source} size={15} />
                    {item.channel_or_context ? (
                      <span className="font-mono text-[#858174]">
                        {item.channel_or_context}
                      </span>
                    ) : null}
                    {item.sender ? (
                      <span className="font-medium text-[#858174]">
                        {item.sender}
                      </span>
                    ) : null}
                    <span className="tabular-nums text-[#858174]">
                      {formatRelativeAge(item.created_at)}
                    </span>
                  </div>

                  <div className="text-[14px] font-semibold leading-snug">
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
                      <span className="text-[#292820]">
                        {item.imperative_summary}
                      </span>
                    )}
                  </div>

                  <p className="text-[12.5px] text-[#858174]">
                    {item.llm_reason || "Classified as low-signal FYI noise."}
                  </p>
                </div>

                <div className="flex items-center gap-1.5 shrink-0">
                  {item.deep_link ? (
                    <button
                      type="button"
                      onClick={() =>
                        void openDeepLink({ deep_link: item.deep_link })
                      }
                      title="Open original message"
                      aria-label="Open original message"
                      className="inline-flex h-7 w-7 items-center justify-center rounded-[8px] border border-[#E8E1D2] bg-[#FFFEFA] text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820]"
                    >
                      <ExternalLink size={13} strokeWidth={1.8} />
                    </button>
                  ) : null}

                  <button
                    type="button"
                    disabled={busyItemId === item.id}
                    onClick={() => void handleMarkNotNoise(item.id)}
                    className="inline-flex h-7 items-center gap-1.5 rounded-[8px] border border-[#E6CE8D] bg-[#F6E6BD] px-2.5 text-[12px] font-semibold text-[#594110] transition-colors hover:bg-[#F4D98E] disabled:opacity-40"
                  >
                    <AlertTriangle size={13} strokeWidth={1.85} />
                    <span>Not Noise</span>
                  </button>
                </div>
              </div>
            </article>
          ))}
        </div>
      )}

      {/* Collapsible Active Override Rules */}
      <div className="overflow-hidden rounded-[14px] sticky-note-card">
        <button
          type="button"
          onClick={() => setRulesExpanded((prev) => !prev)}
          aria-expanded={rulesExpanded}
          className="flex w-full items-center justify-between gap-2 px-5 py-3 text-left transition-colors hover:bg-[#FFFEFA]/80"
        >
          <div className="flex items-center gap-2">
            {rulesExpanded ? (
              <ChevronDown size={15} className="text-[#858174]" />
            ) : (
              <ChevronRight size={15} className="text-[#858174]" />
            )}
            <span className="text-[13.5px] font-bold text-[#292820]">
              Active override rules
            </span>
            <span className="rounded-full bg-[#EFEADF] px-2 py-0.5 text-[11px] font-semibold tabular-nums text-[#858174]">
              {feedbackRules.length}
            </span>
          </div>
          <span className="text-[12px] font-medium text-[#858174]">
            {rulesExpanded ? "Hide" : "Show"}
          </span>
        </button>

        {rulesExpanded ? (
          <div className="border-t border-[#E8E1D2]">
            {sortedRules.length === 0 ? (
              <p className="px-5 py-4 text-[13px] text-[#858174]">
                No override rules yet. Click &ldquo;Not Noise&rdquo; on any
                muted item to teach the classifier.
              </p>
            ) : (
              <div className="divide-y divide-[#E8E1D2]">
                {sortedRules.map((rule) => (
                  <div
                    key={rule.id}
                    className="flex flex-wrap items-center justify-between gap-3 px-5 py-3.5"
                  >
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-2 text-[12px]">
                        <SourceIcon source={rule.source} size={14} />
                        <span className="rounded-full bg-[#EFEADF] px-2 py-0.5 text-[11px] font-medium text-[#858174]">
                          {CATEGORY_LABELS[rule.original_category] ??
                            rule.original_category}
                        </span>
                        <ArrowRight
                          size={12}
                          className="text-[#858174]"
                          aria-hidden="true"
                        />
                        <span className="rounded-full bg-[#DCEEE1] px-2 py-0.5 text-[11px] font-semibold text-[#2B5A3B]">
                          {CATEGORY_LABELS[rule.corrected_category] ??
                            rule.corrected_category}
                        </span>
                        <span className="text-[11.5px] tabular-nums text-[#858174]">
                          {formatRelativeAge(rule.created_at)}
                        </span>
                      </div>
                      <p className="text-[13.5px] font-medium text-[#292820]">
                        {rule.pattern_summary}
                      </p>
                      {rule.note ? (
                        <p className="text-[12px] text-[#858174]">
                          Note: {rule.note}
                        </p>
                      ) : null}
                    </div>

                    <button
                      type="button"
                      disabled={busyRuleId === rule.id}
                      onClick={() => void handleDeleteRule(rule.id)}
                      title="Delete override rule"
                      aria-label="Delete override rule"
                      className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px] text-[#858174] transition-colors hover:bg-[#FCEAE6] hover:text-[#9E3C2B] disabled:opacity-40"
                    >
                      <Trash2 size={14} strokeWidth={1.75} />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        ) : null}
      </div>
    </section>
  );
}
