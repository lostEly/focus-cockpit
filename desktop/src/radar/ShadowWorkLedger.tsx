import { useMemo, useState } from "react";
import { BookOpen, Check, Copy, ExternalLink } from "lucide-react";
import { getSourceLabel, SourceIcon } from "../components/SourceIcon";
import { openDeepLink } from "../lib/tauri";
import { safeHref } from "../lib/url";
import type { ItemCategory, ShadowLedgerEntryDTO } from "../types/cockpit";

export interface ShadowWorkLedgerProps {
  entries: ShadowLedgerEntryDTO[];
  serverTime?: string;
}

type Timeframe = "TODAY" | "WEEK" | "ALL";

const CATEGORY_META: Record<
  ItemCategory,
  { label: string; className: string }
> = {
  AGENT_BLOCKED: {
    label: "Agent Unblocked",
    className: "bg-[#F6E6BD] text-[#594110]",
  },
  PROD_INCIDENT: {
    label: "Incident",
    className: "bg-[#FCEAE6] text-[#9E3C2B]",
  },
  DIRECT_ASK: {
    label: "Direct Ask",
    className: "bg-[#E3EEF8] text-[#2D5B8A]",
  },
  TEAM_ASK_UNCLAIMED: {
    label: "Team Ask",
    className: "bg-[#E3EEF8] text-[#2D5B8A]",
  },
  PR_ACTION: {
    label: "PR Action",
    className: "bg-[#DCEEE1] text-[#2B5A3B]",
  },
  PR_REVIEW_REQUEST: {
    label: "PR Review",
    className: "bg-[#DCEEE1] text-[#2B5A3B]",
  },
  PLANNED_TICKET: {
    label: "Planned Ticket",
    className: "bg-[#E3EEF8] text-[#2D5B8A]",
  },
  FYI_MUTED: {
    label: "FYI",
    className: "bg-[#EFEADF] text-[#858174]",
  },
};

function getDayKey(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso.slice(0, 10);
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function formatDayHeading(dayKey: string, todayKey: string): string {
  if (dayKey === todayKey) return `Today (${dayKey})`;
  const parsed = new Date(`${dayKey}T12:00:00`);
  if (Number.isNaN(parsed.getTime())) return dayKey;
  return parsed.toLocaleDateString(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric",
  });
}

function formatEntryTime(iso: string, todayKey: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const hhmm = date.toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  if (getDayKey(iso) === todayKey) return hhmm;
  const shortDate = date.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
  });
  return `${shortDate} ${hhmm}`;
}

function buildStandupMarkdown(
  entries: ShadowLedgerEntryDTO[],
  todayKey: string,
  timeframe: Timeframe,
): string {
  if (entries.length === 0) {
    return "## Shadow Work Standup\n\n_No completed items in this timeframe._";
  }

  const label =
    timeframe === "TODAY"
      ? "Today"
      : timeframe === "WEEK"
        ? "This Week"
        : "All Recorded";

  const byDay = new Map<string, Map<ItemCategory, ShadowLedgerEntryDTO[]>>();

  for (const entry of entries) {
    const dayKey = getDayKey(entry.completed_at);
    let catMap = byDay.get(dayKey);
    if (!catMap) {
      catMap = new Map<ItemCategory, ShadowLedgerEntryDTO[]>();
      byDay.set(dayKey, catMap);
    }
    const bucket = catMap.get(entry.category) ?? [];
    bucket.push(entry);
    catMap.set(entry.category, bucket);
  }

  const lines: string[] = [`## Shadow Work (${label} · ${entries.length} items)`];
  const dayKeys = Array.from(byDay.keys()).sort((a, b) => b.localeCompare(a));

  for (const dayKey of dayKeys) {
    lines.push("", `### ${formatDayHeading(dayKey, todayKey)}`);
    const catMap = byDay.get(dayKey);
    if (!catMap) continue;
    for (const [category, catEntries] of catMap.entries()) {
      const catLabel = CATEGORY_META[category]?.label ?? category;
      lines.push(`**${catLabel}** (${catEntries.length})`);
      for (const entry of catEntries) {
        const src = getSourceLabel(entry.source);
        const linkSuffix = entry.deep_link ? ` ([link](${entry.deep_link}))` : "";
        lines.push(`- [${src}] ${entry.summary}${linkSuffix}`);
      }
    }
  }

  return lines.join("\n");
}

function copyToClipboard(text: string): Promise<void> {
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

export function ShadowWorkLedger({
  entries,
  serverTime,
}: ShadowWorkLedgerProps) {
  const [timeframe, setTimeframe] = useState<Timeframe>("TODAY");
  const [copied, setCopied] = useState(false);

  const nowMs = useMemo(() => {
    if (serverTime) {
      const parsed = Date.parse(serverTime);
      if (!Number.isNaN(parsed)) return parsed;
    }
    return Date.now();
  }, [serverTime]);

  const todayKey = useMemo(
    () => getDayKey(new Date(nowMs).toISOString()),
    [nowMs],
  );

  const filtered = useMemo(() => {
    const startOfToday = new Date(nowMs);
    startOfToday.setHours(0, 0, 0, 0);
    const weekCutoff = nowMs - 7 * 24 * 60 * 60 * 1000;

    return [...entries]
      .filter((entry) => {
        if (timeframe === "ALL") return true;
        const ts = Date.parse(entry.completed_at);
        if (Number.isNaN(ts)) return false;
        if (timeframe === "TODAY") {
          return getDayKey(entry.completed_at) === todayKey;
        }
        return ts >= weekCutoff;
      })
      .sort(
        (a, b) => Date.parse(b.completed_at) - Date.parse(a.completed_at),
      );
  }, [entries, timeframe, nowMs, todayKey]);

  const categoryBreakdown = useMemo(() => {
    const counts = new Map<ItemCategory, number>();
    for (const entry of filtered) {
      counts.set(entry.category, (counts.get(entry.category) ?? 0) + 1);
    }
    return Array.from(counts.entries()).sort((a, b) => b[1] - a[1]);
  }, [filtered]);

  const handleCopyStandup = () => {
    const md = buildStandupMarkdown(filtered, todayKey, timeframe);
    void copyToClipboard(md).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  };

  const timeframes: Array<{ key: Timeframe; label: string }> = [
    { key: "TODAY", label: "Today" },
    { key: "WEEK", label: "This Week" },
    { key: "ALL", label: "All" },
  ];

  return (
    <section aria-label="Shadow Work Ledger" className="space-y-4">
      {/* Controls */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div
          role="group"
          aria-label="Ledger timeframe"
          className="inline-flex items-center rounded-full border border-[#E8E1D2] bg-[#FFFEFA] p-0.5"
        >
          {timeframes.map((tf) => {
            const active = timeframe === tf.key;
            return (
              <button
                key={tf.key}
                type="button"
                aria-pressed={active}
                onClick={() => setTimeframe(tf.key)}
                className={`rounded-full px-3 py-1.5 text-[12px] font-semibold leading-none transition-colors ${
                  active
                    ? "bg-[#F4D98E] text-[#3B2C10] shadow-[0_1px_2px_rgba(140,100,20,0.12)]"
                    : "text-[#858174] hover:text-[#292820]"
                }`}
              >
                {tf.label}
              </button>
            );
          })}
        </div>

        <button
          type="button"
          disabled={filtered.length === 0}
          onClick={handleCopyStandup}
          className={`inline-flex h-8 items-center gap-1.5 rounded-full border px-3.5 text-[12.5px] font-semibold transition-colors disabled:opacity-40 disabled:pointer-events-none ${
            copied
              ? "border-[#B5D5BF] bg-[#DCEEE1] text-[#2B5A3B]"
              : "border-[#E8E1D2] bg-[#FFFEFA] text-[#292820] hover:bg-[#F3EFE3]"
          }`}
        >
          {copied ? (
            <>
              <Check size={14} strokeWidth={2} />
              <span>Copied</span>
            </>
          ) : (
            <>
              <Copy size={14} strokeWidth={1.75} />
              <span>Copy Standup</span>
            </>
          )}
        </button>
      </div>

      {/* Summary strip */}
      <div className="flex flex-wrap items-center gap-2.5 text-[12px] text-[#858174]">
        <span className="font-semibold text-[#292820] tabular-nums">
          {filtered.length} completed
        </span>
        {categoryBreakdown.map(([category, count]) => {
          const meta = CATEGORY_META[category] ?? CATEGORY_META.FYI_MUTED;
          return (
            <span
              key={category}
              className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${meta.className}`}
            >
              <span>{meta.label}</span>
              <span className="tabular-nums">{count}</span>
            </span>
          );
        })}
      </div>

      {/* Ledger table */}
      {filtered.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-[14px] border border-dashed border-[#DFD6C3] bg-[#FFFEFA]/60 px-6 py-16 text-center">
          <BookOpen
            size={24}
            strokeWidth={1.6}
            className="text-[#858174] mb-2.5"
            aria-hidden="true"
          />
          <p className="text-[14.5px] font-bold text-[#292820]">
            No shadow work logged
          </p>
          <p className="mt-1 max-w-sm text-[13px] text-[#858174]">
            Resolved asks, unblocked agents, PR reviews, and incident triage are
            recorded automatically for painless standups.
          </p>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-[14px] sticky-note-card">
          <table className="w-full border-collapse text-left">
            <thead>
              <tr className="border-b-2 border-[#E2DAC8] bg-[#F3EFE3] text-[12px] font-semibold text-[#858174]">
                <th className="py-3 pl-5 pr-3 font-semibold w-[108px]">Time</th>
                <th className="py-3 px-3 font-semibold w-[112px]">Source</th>
                <th className="py-3 px-3 font-semibold w-[144px]">Category</th>
                <th className="py-3 px-3 font-semibold">Summary</th>
                <th className="py-3 pl-3 pr-5 font-semibold w-[44px] text-right">
                  Link
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#E8E1D2] text-[13.5px]">
              {filtered.map((entry) => {
                const meta =
                  CATEGORY_META[entry.category] ?? CATEGORY_META.FYI_MUTED;
                return (
                  <tr
                    key={entry.id}
                    className="transition-colors hover:bg-[#FFFEFA]/80"
                  >
                    <td className="py-3 pl-5 pr-3 font-mono text-[12px] tabular-nums text-[#858174] whitespace-nowrap">
                      {formatEntryTime(entry.completed_at, todayKey)}
                    </td>
                    <td className="py-3 px-3 whitespace-nowrap">
                      <SourceIcon source={entry.source} size={15} showLabel />
                    </td>
                    <td className="py-3 px-3 whitespace-nowrap">
                      <span
                        className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold leading-none ${meta.className}`}
                      >
                        {meta.label}
                      </span>
                    </td>
                    <td className="py-3 px-3 font-medium text-[#292820]">
                      {safeHref(entry.deep_link) ? (
                        <a
                          href={safeHref(entry.deep_link)}
                          target="_blank"
                          rel="noopener noreferrer"
                          onClick={(e) => {
                            e.preventDefault();
                            void openDeepLink({ deep_link: entry.deep_link });
                          }}
                          className="transition-colors hover:text-[#5285B8] hover:underline hover:underline-offset-2"
                        >
                          {entry.summary}
                        </a>
                      ) : (
                        entry.summary
                      )}
                    </td>
                    <td className="py-3 pl-3 pr-5 text-right whitespace-nowrap">
                      {entry.deep_link ? (
                        <button
                          type="button"
                          onClick={() =>
                            void openDeepLink({ deep_link: entry.deep_link })
                          }
                          title="Open deep link"
                          aria-label="Open deep link"
                          className="inline-flex h-7 w-7 items-center justify-center rounded-[8px] text-[#858174] transition-colors hover:bg-[#E3EEF8] hover:text-[#2D5B8A]"
                        >
                          <ExternalLink size={13.5} strokeWidth={1.8} />
                        </button>
                      ) : (
                        <span className="text-[#858174]">—</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
