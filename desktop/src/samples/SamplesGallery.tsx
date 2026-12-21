import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { ArrowUpRight, RotateCcw, SlidersHorizontal, Terminal, X } from "lucide-react";
import { openDeepLink } from "../lib/tauri";
import type {
  AttentionItemDTO,
  CockpitActions,
  CockpitStateSnapshot,
  ItemPatchPayload,
  ManualIngestPayload,
  OperatingMode,
  SnoozePreset,
  WorkstreamPatchPayload,
} from "../types/cockpit";
import { SampleRadar } from "./components/SampleRadar";
import { SampleSidebar } from "./components/SampleSidebar";
import { createSampleSnapshot } from "./sampleData";
import {
  resolveThemeIdFromLocation,
  SAMPLE_THEME_LIST,
  SAMPLE_THEMES,
  type SampleThemeId,
} from "./themes";

export interface SamplesGalleryProps {
  liveState?: CockpitStateSnapshot | null;
  connected?: boolean;
  initialTheme?: SampleThemeId;
}

type GalleryLayout = "split" | "sidebar" | "radar";

function readInitialTheme(propTheme?: SampleThemeId): SampleThemeId {
  if (propTheme) return propTheme;
  if (typeof window === "undefined") return "graphite-quiet";
  const params = new URLSearchParams(window.location.search);
  return resolveThemeIdFromLocation(params.get("theme") ?? params.get("option"));
}

function recomputeCounts(next: CockpitStateSnapshot): CockpitStateSnapshot {
  const blockedAgents = next.claude_sessions.filter(
    (s) => s.state === "WAITING_APPROVAL" || s.state === "WAITING_INPUT",
  ).length;
  const urgentAlerts = next.up_next.filter(
    (i) => i.category === "PROD_INCIDENT",
  ).length;

  return {
    ...next,
    counts: {
      active: next.up_next.length,
      held: next.held_items.length,
      muted: next.muted_items.length,
      snoozed: next.snoozed_items.length,
      waiting_reply: next.waiting_reply_items.length,
      blocked_agents: blockedAgents,
      urgent_alerts: urgentAlerts,
    },
  };
}

export function SamplesGallery({
  liveState = null,
  connected = false,
  initialTheme,
}: SamplesGalleryProps) {
  const [themeId, setThemeId] = useState<SampleThemeId>(() =>
    readInitialTheme(initialTheme),
  );
  const [layout, setLayout] = useState<GalleryLayout>("split");
  const [showNotes, setShowNotes] = useState(false);
  const [useLiveData, setUseLiveData] = useState(false);
  const [sampleState, setSampleState] = useState<CockpitStateSnapshot>(() =>
    createSampleSnapshot(),
  );
  const [linkToast, setLinkToast] = useState<{
    href: string;
    label?: string;
    kind: "external" | "terminal";
  } | null>(null);
  const [highlightedWorkstreamId, setHighlightedWorkstreamId] = useState<
    string | null
  >(null);
  const toastTimerRef = useRef<number | null>(null);
  const highlightTimerRef = useRef<number | null>(null);

  const theme = SAMPLE_THEMES[themeId];
  const effectiveState =
    useLiveData && connected && liveState ? liveState : sampleState;

  const workstreamsById = useMemo(() => {
    const map = new Map<string, CockpitStateSnapshot["workstreams"][number]>();
    for (const ws of effectiveState.workstreams) {
      map.set(ws.id, ws);
    }
    return map;
  }, [effectiveState.workstreams]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const url = new URL(window.location.href);
    url.searchParams.set("option", String(theme.optionNumber));
    url.searchParams.set("theme", theme.id);
    window.history.replaceState(null, "", url.toString());
  }, [theme.id, theme.optionNumber]);

  useEffect(() => {
    return () => {
      if (toastTimerRef.current !== null) {
        window.clearTimeout(toastTimerRef.current);
      }
      if (highlightTimerRef.current !== null) {
        window.clearTimeout(highlightTimerRef.current);
      }
    };
  }, []);

  const handleSelectWorkstream = useCallback((wsId: string | null) => {
    if (highlightTimerRef.current !== null) {
      window.clearTimeout(highlightTimerRef.current);
      highlightTimerRef.current = null;
    }
    setHighlightedWorkstreamId((prev) => {
      const next = wsId && prev !== wsId ? wsId : null;
      if (next) {
        highlightTimerRef.current = window.setTimeout(() => {
          setHighlightedWorkstreamId(null);
          highlightTimerRef.current = null;
        }, 3200);
      }
      return next;
    });
  }, []);

  const handleOpenLink = useCallback((href: string, label?: string) => {
    const isTerminal = href.startsWith("terminal://");
    if (isTerminal) {
      try {
        const parsed = new URL(href);
        const terminal_target = decodeURIComponent(parsed.hostname || "iterm2");
        const cwd = parsed.searchParams.get("cwd") || undefined;
        void openDeepLink({ terminal_target, cwd });
      } catch {
        // Ignore malformed preview URIs
      }
    } else if (href.startsWith("http://") || href.startsWith("https://")) {
      void openDeepLink({ deep_link: href });
    }
    setLinkToast({ href, label, kind: isTerminal ? "terminal" : "external" });
    if (toastTimerRef.current !== null) {
      window.clearTimeout(toastTimerRef.current);
    }
    toastTimerRef.current = window.setTimeout(() => {
      setLinkToast(null);
      toastTimerRef.current = null;
    }, 2800);
  }, []);

  const removeFromLists = (
    snap: CockpitStateSnapshot,
    itemId: string,
  ): { next: CockpitStateSnapshot; found: AttentionItemDTO | null } => {
    let found: AttentionItemDTO | null = null;
    const filterList = (list: AttentionItemDTO[]) =>
      list.filter((item) => {
        if (item.id === itemId) {
          found = item;
          return false;
        }
        return true;
      });

    const next: CockpitStateSnapshot = {
      ...snap,
      up_next: filterList(snap.up_next),
      held_items: filterList(snap.held_items),
      snoozed_items: filterList(snap.snoozed_items),
      waiting_reply_items: filterList(snap.waiting_reply_items),
      muted_items: filterList(snap.muted_items),
    };
    return { next, found };
  };

  const sampleActions = useMemo<CockpitActions>(
    () => ({
      setMode: async (mode: OperatingMode) => {
        setSampleState((prev) => ({ ...prev, operating_mode: mode }));
      },
      ingestManual: async (payload: ManualIngestPayload | string) => {
        const text = typeof payload === "string" ? payload : payload.text;
        const item: AttentionItemDTO = {
          id: `item:manual:${Date.now()}`,
          raw_event_id: `raw:manual:${Date.now()}`,
          source: "manual",
          deep_link: null,
          workstream_id: null,
          workstream_title: null,
          status: "active",
          category: "DIRECT_ASK",
          effort_bucket: "MICRO_2M",
          urgency: 1,
          imperative_summary: text,
          sender: "You",
          channel_or_context: "Quick note",
          is_priority_person: false,
          priority_score: 75,
          created_at: new Date().toISOString(),
        };
        setSampleState((prev) =>
          recomputeCounts({ ...prev, up_next: [item, ...prev.up_next] }),
        );
      },
      resolveItem: async (itemId: string) => {
        setSampleState((prev) => {
          const { next, found } = removeFromLists(prev, itemId);
          const updatedWorkstreams = next.workstreams.map((ws) => ({
            ...ws,
            items: ws.items.filter((i) => i.id !== itemId),
          }));
          const ledger = found
            ? [
                {
                  id: Date.now(),
                  item_id: found.id,
                  source: found.source,
                  category: found.category,
                  summary: found.imperative_summary,
                  deep_link: found.deep_link,
                  completed_at: new Date().toISOString(),
                },
                ...next.shadow_ledger,
              ]
            : next.shadow_ledger;
          return recomputeCounts({
            ...next,
            workstreams: updatedWorkstreams,
            shadow_ledger: ledger,
          });
        });
      },
      snoozeItem: async (itemId: string, _preset: SnoozePreset) => {
        setSampleState((prev) => {
          const { next, found } = removeFromLists(prev, itemId);
          if (!found) return prev;
          return recomputeCounts({
            ...next,
            snoozed_items: [{ ...found, status: "snoozed" }, ...next.snoozed_items],
          });
        });
      },
      markWaitingItem: async (itemId: string) => {
        setSampleState((prev) => {
          const { next, found } = removeFromLists(prev, itemId);
          if (!found) return prev;
          return recomputeCounts({
            ...next,
            waiting_reply_items: [
              { ...found, status: "waiting_reply" },
              ...next.waiting_reply_items,
            ],
          });
        });
      },
      reopenItem: async (itemId: string) => {
        setSampleState((prev) => {
          const { next, found } = removeFromLists(prev, itemId);
          if (!found) return prev;
          return recomputeCounts({
            ...next,
            up_next: [{ ...found, status: "active" }, ...next.up_next],
          });
        });
      },
      markNotNoise: async (itemId: string) => {
        setSampleState((prev) => {
          const { next, found } = removeFromLists(prev, itemId);
          if (!found) return prev;
          const promoted: AttentionItemDTO = {
            ...found,
            status: "active",
            category: "DIRECT_ASK",
          };
          return recomputeCounts({
            ...next,
            up_next: [promoted, ...next.up_next],
            feedback_rules: [
              {
                id: `rule:demo:${Date.now()}`,
                item_id: found.id,
                source: found.source,
                pattern_summary: found.imperative_summary,
                original_category: "FYI_MUTED",
                corrected_category: "DIRECT_ASK",
                note: "Marked not noise in sample review",
                created_at: new Date().toISOString(),
              },
              ...next.feedback_rules,
            ],
          });
        });
      },
      pinItemFocus: async (itemId: string) => {
        setSampleState((prev) => {
          const target = prev.up_next.find((i) => i.id === itemId);
          if (!target?.workstream_id) return prev;
          const workstreams = prev.workstreams.map((ws) => ({
            ...ws,
            is_pinned_focus: ws.id === target.workstream_id,
          }));
          return {
            ...prev,
            workstreams,
            active_focus: workstreams.find((ws) => ws.is_pinned_focus) ?? prev.active_focus,
          };
        });
      },
      triggerPrecheck: async (itemId: string) => {
        setSampleState((prev) => {
          const patch = (item: AttentionItemDTO): AttentionItemDTO =>
            item.id === itemId
              ? {
                  ...item,
                  precheck: {
                    id: `precheck:${itemId}`,
                    item_id: itemId,
                    status: "completed",
                    repo_path: "/Users/dev/repos/platform-config",
                    draft_answer:
                      "Drafted from repo config: staging HikariCP maximum-pool-size is set to 20 with a 30s connection timeout.",
                    references: [
                      {
                        file: "config/application-staging.yml",
                        line: 18,
                        note: "Datasource pool settings",
                      },
                    ],
                    created_at: new Date().toISOString(),
                    completed_at: new Date().toISOString(),
                  },
                }
              : item;

          return {
            ...prev,
            up_next: prev.up_next.map(patch),
            held_items: prev.held_items.map(patch),
          };
        });
      },
      pinWorkstream: async (workstreamId: string) => {
        setSampleState((prev) => {
          const workstreams = prev.workstreams.map((ws) => ({
            ...ws,
            is_pinned_focus: ws.id === workstreamId,
          }));
          return {
            ...prev,
            workstreams,
            active_focus:
              workstreams.find((ws) => ws.id === workstreamId) ?? null,
          };
        });
      },
      resolveWorkstream: async (workstreamId: string) => {
        setSampleState((prev) => {
          const target = prev.workstreams.find((ws) => ws.id === workstreamId);
          const workstreams = prev.workstreams.filter(
            (ws) => ws.id !== workstreamId,
          );
          const ledgerEntry = target
            ? [
                {
                  id: Date.now(),
                  item_id: null,
                  source: target.jira_key
                    ? ("jira" as const)
                    : target.pr_url
                      ? ("github" as const)
                      : ("manual" as const),
                  category: target.jira_key
                    ? ("PLANNED_TICKET" as const)
                    : ("PR_ACTION" as const),
                  summary: `Completed workstream: ${target.title}`,
                  deep_link: target.pr_url ?? null,
                  completed_at: new Date().toISOString(),
                },
              ]
            : [];
          return {
            ...prev,
            workstreams,
            active_focus:
              prev.active_focus?.id === workstreamId ? null : prev.active_focus,
            shadow_ledger: [...ledgerEntry, ...prev.shadow_ledger],
          };
        });
      },
      updateWorkstream: async (
        workstreamId: string,
        patch: WorkstreamPatchPayload,
      ) => {
        setSampleState((prev) => {
          const workstreams = prev.workstreams.map((ws) =>
            ws.id === workstreamId ? { ...ws, ...patch } : ws,
          );
          const activeFocus =
            prev.active_focus?.id === workstreamId
              ? { ...prev.active_focus, ...patch }
              : prev.active_focus;
          return { ...prev, workstreams, active_focus: activeFocus };
        });
      },
      updateItem: async (itemId: string, patch: ItemPatchPayload) => {
        setSampleState((prev) => {
          const applyPatch = (items: AttentionItemDTO[]) =>
            items.map((it) => (it.id === itemId ? { ...it, ...patch } : it));
          return {
            ...prev,
            up_next: applyPatch(prev.up_next),
            held_items: applyPatch(prev.held_items),
            snoozed_items: applyPatch(prev.snoozed_items),
            waiting_reply_items: applyPatch(prev.waiting_reply_items),
            workstreams: prev.workstreams.map((ws) => ({
              ...ws,
              items: applyPatch(ws.items),
            })),
          };
        });
      },
      completeSession: async (sessionId: string) => {
        setSampleState((prev) => {
          const target = prev.claude_sessions.find(
            (s) => s.session_id === sessionId,
          );
          const nowIso = new Date().toISOString();
          const claude_sessions = prev.claude_sessions.map((s) =>
            s.session_id === sessionId
              ? { ...s, state: "IDLE" as const, updated_at: nowIso }
              : s,
          );
          const workstreams = prev.workstreams.map((ws) => ({
            ...ws,
            sessions: ws.sessions.map((s) =>
              s.session_id === sessionId
                ? { ...s, state: "IDLE" as const, updated_at: nowIso }
                : s,
            ),
          }));
          const ledgerEntry = target
            ? [
                {
                  id: Date.now(),
                  item_id: null,
                  source: "claude" as const,
                  category: "AGENT_BLOCKED" as const,
                  summary: `Completed Claude session${target.repo_name ? ` (${target.repo_name})` : ""}: ${target.last_summary || target.git_branch || target.session_id}`,
                  deep_link: null,
                  completed_at: nowIso,
                },
              ]
            : [];
          return recomputeCounts({
            ...prev,
            claude_sessions,
            workstreams,
            shadow_ledger: [...ledgerEntry, ...prev.shadow_ledger],
          });
        });
      },
      dismissSession: async (sessionId: string) => {
        setSampleState((prev) =>
          recomputeCounts({
            ...prev,
            claude_sessions: prev.claude_sessions.filter(
              (s) => s.session_id !== sessionId,
            ),
            workstreams: prev.workstreams.map((ws) => ({
              ...ws,
              sessions: ws.sessions.filter((s) => s.session_id !== sessionId),
            })),
          }),
        );
      },
      triggerJump: async () => undefined,
      search: async () => ({ items: [], ledger: [] }),
      deleteFeedbackRule: async (ruleId: string) => {
        setSampleState((prev) => ({
          ...prev,
          feedback_rules: prev.feedback_rules.filter((r) => r.id !== ruleId),
        }));
      },
      setPriorityPeople: async (people: string[]) => {
        setSampleState((prev) => ({ ...prev, priority_people: people }));
      },
      setOnDutyMode: async (mode: "auto" | "on" | "off") => {
        setSampleState((prev) => ({
          ...prev,
          on_duty_override: mode,
          on_duty: mode === "auto" ? true : mode === "on",
        }));
      },
      triggerSync: async () => undefined,
      seedDemo: async () => {
        setSampleState(createSampleSnapshot());
      },
      resetDemo: async () => {
        setSampleState(createSampleSnapshot());
      },
    }),
    [],
  );

  const rootStyle: CSSProperties = {
    fontFamily: theme.fontSans,
    backgroundColor: theme.colors.canvas,
    color: theme.colors.primary,
    ["--sample-link" as string]: theme.colors.link,
    ["--sample-link-hover" as string]: theme.colors.linkHover,
    ["--sample-link-underline" as string]: theme.colors.linkUnderline,
    ["--sample-ink-primary" as string]: theme.colors.primary,
    ["--sample-title-underline" as string]: theme.colors.titleUnderline,
    ["--sample-terminal" as string]: theme.colors.terminal,
    ["--sample-terminal-underline" as string]: theme.colors.terminalUnderline,
    ["--sample-card-hover" as string]: theme.colors.cardHover,
    ["--sample-border-hover" as string]: theme.colors.borderStrong,
    ["--sample-hover-bg" as string]: theme.colors.hoverBg,
  };

  return (
    <div
      data-sample-mode={theme.mode}
      data-sample-theme={theme.id}
      className="flex h-screen w-screen flex-col overflow-hidden"
      style={rootStyle}
    >
      {/* Compact Review Switcher Bar */}
      <div
        role="region"
        aria-label="Design option switcher"
        className="shrink-0 px-4 py-2"
        style={{
          backgroundColor: theme.colors.header,
          borderBottom: `1px solid ${theme.colors.divider}`,
        }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className="mr-1 text-[12px] font-semibold"
              style={{ color: theme.colors.secondary }}
            >
              Design samples
            </span>

            <div
              role="group"
              aria-label="Choose design option"
              className="inline-flex flex-wrap items-center gap-1"
            >
              {SAMPLE_THEME_LIST.map((opt) => {
                const active = opt.id === themeId;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setThemeId(opt.id)}
                    className="inline-flex h-8 items-center gap-2 px-2.5 text-[12px] font-medium transition-colors"
                    style={{
                      borderRadius: theme.radius.control,
                      backgroundColor: active
                        ? theme.colors.focus.bg
                        : theme.colors.pill,
                      border: `1px solid ${
                        active ? theme.colors.focus.border : "transparent"
                      }`,
                      color: active
                        ? theme.colors.focus.text
                        : theme.colors.secondary,
                    }}
                  >
                    <span className="inline-flex items-center -space-x-1" aria-hidden="true">
                      {opt.swatches.map((hex) => (
                        <span
                          key={hex}
                          className="h-2.5 w-2.5 rounded-full"
                          style={{
                            backgroundColor: hex,
                            border: "1px solid rgba(128,128,128,0.35)",
                          }}
                        />
                      ))}
                    </span>
                    <span>
                      {opt.optionNumber}. {opt.name}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* View scope */}
            <div
              role="group"
              aria-label="Preview layout"
              className="inline-flex items-center p-0.5"
              style={{
                backgroundColor: theme.colors.pill,
                borderRadius: theme.radius.control,
              }}
            >
              {(["split", "sidebar", "radar"] as GalleryLayout[]).map((mode) => {
                const active = layout === mode;
                const label =
                  mode === "split"
                    ? "Split"
                    : mode === "sidebar"
                      ? "Sidebar"
                      : "Radar";
                return (
                  <button
                    key={mode}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setLayout(mode)}
                    className="px-2.5 py-1 text-[11.5px] font-medium capitalize leading-none transition-colors"
                    style={{
                      borderRadius: `calc(${theme.radius.control} - 2px)`,
                      backgroundColor: active
                        ? theme.mode === "light"
                          ? "#FFFFFF"
                          : theme.colors.card
                        : "transparent",
                      color: active
                        ? theme.colors.primary
                        : theme.colors.muted,
                    }}
                  >
                    {label}
                  </button>
                );
              })}
            </div>

            {connected && liveState ? (
              <button
                type="button"
                aria-pressed={useLiveData}
                onClick={() => setUseLiveData((v) => !v)}
                className="inline-flex h-8 items-center px-2.5 text-[11.5px] font-medium"
                style={{
                  borderRadius: theme.radius.control,
                  backgroundColor: useLiveData
                    ? theme.colors.ok.bg
                    : theme.colors.pill,
                  color: useLiveData
                    ? theme.colors.ok.text
                    : theme.colors.secondary,
                }}
              >
                {useLiveData ? "Live data" : "Sample data"}
              </button>
            ) : null}

            <button
              type="button"
              aria-expanded={showNotes}
              onClick={() => setShowNotes((v) => !v)}
              className="inline-flex h-8 items-center gap-1.5 px-2.5 text-[11.5px] font-medium"
              style={{
                borderRadius: theme.radius.control,
                backgroundColor: showNotes
                  ? theme.colors.focus.bg
                  : theme.colors.pill,
                color: showNotes
                  ? theme.colors.focus.text
                  : theme.colors.secondary,
              }}
            >
              <SlidersHorizontal size={12.5} strokeWidth={1.9} />
              <span>Design notes</span>
            </button>

            <button
              type="button"
              onClick={() => setSampleState(createSampleSnapshot())}
              className="inline-flex h-8 items-center gap-1.5 px-2.5 text-[11.5px] font-medium"
              style={{
                borderRadius: theme.radius.control,
                backgroundColor: theme.colors.pill,
                color: theme.colors.secondary,
              }}
            >
              <RotateCcw size={12} strokeWidth={1.9} />
              <span>Reset</span>
            </button>
          </div>
        </div>

        {showNotes ? (
          <div
            className="mt-2 flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-[12px]"
            style={{
              backgroundColor: theme.colors.inset,
              borderRadius: theme.radius.control,
              color: theme.colors.secondary,
            }}
          >
            <p className="min-w-0 flex-1">
              <strong style={{ color: theme.colors.primary }}>
                Option {theme.optionNumber} — {theme.name} ({theme.fontLabel}):
              </strong>{" "}
              {theme.designNotes}
            </p>
            <a
              href="#/split"
              className="sample-hyperlink shrink-0 text-[12px] font-medium"
            >
              Back to current app
            </a>
          </div>
        ) : null}
      </div>

      {/* Preview Workspace */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {layout === "split" || layout === "sidebar" ? (
          <div
            className={`h-full overflow-hidden ${
              layout === "sidebar" ? "mx-auto py-4" : "shrink-0"
            }`}
          >
            <SampleSidebar
              state={effectiveState}
              connected={useLiveData ? connected : true}
              theme={theme}
              actions={sampleActions}
              workstreamsById={workstreamsById}
              highlightedWorkstreamId={highlightedWorkstreamId}
              onSelectWorkstream={(wsId) => handleSelectWorkstream(wsId)}
              onOpenLink={handleOpenLink}
              onOpenRadar={() => {
                if (layout === "sidebar") setLayout("split");
              }}
            />
          </div>
        ) : null}

        {layout === "split" || layout === "radar" ? (
          <div className="min-w-0 flex-1 overflow-hidden">
            <SampleRadar
              state={effectiveState}
              connected={useLiveData ? connected : true}
              theme={theme}
              actions={sampleActions}
              highlightedWorkstreamId={highlightedWorkstreamId}
              onSelectWorkstream={handleSelectWorkstream}
              onOpenLink={handleOpenLink}
            />
          </div>
        ) : null}
      </div>

      {/* Hyperlink Toast Feedback */}
      {linkToast ? (
        <div
          role="status"
          className="fixed bottom-4 right-4 z-50 flex max-w-[380px] items-center gap-2.5 px-3.5 py-2.5 text-[12px]"
          style={{
            backgroundColor:
              theme.cardVariant === "borderless"
                ? theme.colors.primary
                : theme.colors.card,
            color:
              theme.cardVariant === "borderless"
                ? theme.colors.canvas
                : theme.colors.primary,
            border:
              theme.cardVariant === "borderless"
                ? "none"
                : `1px solid ${theme.colors.borderStrong}`,
            borderRadius: theme.radius.control,
            boxShadow: theme.shadow.popover,
          }}
        >
          {linkToast.kind === "terminal" ? (
            <Terminal
              size={14}
              className="shrink-0"
              style={{ color: theme.colors.terminal }}
            />
          ) : (
            <ArrowUpRight
              size={14}
              className="shrink-0"
              style={{ color: theme.colors.link }}
            />
          )}
          <div className="min-w-0 flex-1">
            <p className="truncate font-semibold">
              {linkToast.label || "Opened link"}
            </p>
            <p className="truncate text-[11px] opacity-80">{linkToast.href}</p>
          </div>
          <button
            type="button"
            aria-label="Dismiss notification"
            onClick={() => setLinkToast(null)}
            className="shrink-0 opacity-70 hover:opacity-100"
          >
            <X size={13} />
          </button>
        </div>
      ) : null}
    </div>
  );
}
