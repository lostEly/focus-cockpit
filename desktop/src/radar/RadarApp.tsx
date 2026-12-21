import { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  Bell,
  BellOff,
  BookOpen,
  Clock,
  Database,
  ExternalLink,
  Inbox,
  Layers,
  Loader2,
  Menu,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  UserRound,
  VolumeX,
  X,
} from "lucide-react";
import { ModeToggle } from "../components/ModeToggle";
import { SourceIcon } from "../components/SourceIcon";
import { formatRelativeAge, searchCockpit } from "../lib/api";
import { openDeepLink } from "../lib/tauri";
import type {
  CockpitActions,
  CockpitStateSnapshot,
  SearchResponse,
  SourceHealthDTO,
  SourceHealthStatus,
} from "../types/cockpit";
import { HeldSnoozedView } from "./HeldSnoozedView";
import { KnowledgeKeeperInbox } from "./KnowledgeKeeperInbox";
import { MutedNoiseAudit } from "./MutedNoiseAudit";
import { ShadowWorkLedger } from "./ShadowWorkLedger";
import { WorkstreamsBoard } from "./WorkstreamsBoard";

export type RadarTab = "workstreams" | "inbox" | "held" | "muted" | "ledger";

export interface RadarAppProps {
  state: CockpitStateSnapshot | null;
  connected: boolean;
  actions: CockpitActions;
  onSeedDemo?: () => void;
  activeTab?: RadarTab;
  onTabChange?: (tab: RadarTab) => void;
  onOpenMobileMenu?: () => void;
}

const HEALTH_STATUS_META: Record<
  SourceHealthStatus,
  { dot: string; label: string; text: string }
> = {
  ok: { dot: "bg-[#79A989]", label: "OK", text: "text-[#2B5A3B]" },
  degraded: { dot: "bg-[#DDAF45]", label: "Degraded", text: "text-[#594110]" },
  unconfigured: {
    dot: "bg-[#858174]",
    label: "Unconfigured",
    text: "text-[#858174]",
  },
  error: { dot: "bg-[#C95B48]", label: "Error", text: "text-[#9E3C2B]" },
};

function getAggregateHealth(sources: SourceHealthDTO[]): {
  dot: string;
  okCount: number;
  total: number;
  label: string;
} {
  if (sources.length === 0) {
    return {
      dot: "bg-[#858174]",
      okCount: 0,
      total: 0,
      label: "No sources",
    };
  }
  const okCount = sources.filter((s) => s.status === "ok").length;
  const hasError = sources.some((s) => s.status === "error");
  const hasDegraded = sources.some((s) => s.status === "degraded");

  if (hasError) {
    return {
      dot: "bg-[#C95B48]",
      okCount,
      total: sources.length,
      label: "Source error",
    };
  }
  if (hasDegraded) {
    return {
      dot: "bg-[#DDAF45]",
      okCount,
      total: sources.length,
      label: "Degraded",
    };
  }
  if (okCount === 0) {
    return {
      dot: "bg-[#858174]",
      okCount,
      total: sources.length,
      label: "Unconfigured",
    };
  }
  return {
    dot: "bg-[#79A989]",
    okCount,
    total: sources.length,
    label: "Healthy",
  };
}

export function RadarApp({
  state,
  connected,
  actions,
  onSeedDemo,
  activeTab: controlledTab,
  onTabChange,
  onOpenMobileMenu,
}: RadarAppProps) {
  const [internalTab, setInternalTab] = useState<RadarTab>("workstreams");
  const activeTab = controlledTab ?? internalTab;
  const setActiveTab = (tab: RadarTab) => {
    if (onTabChange) {
      onTabChange(tab);
    } else {
      setInternalTab(tab);
    }
  };

  const [syncing, setSyncing] = useState(false);
  const [seeding, setSeeding] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [confirmReset, setConfirmReset] = useState(false);
  const [healthOpen, setHealthOpen] = useState(false);
  const [priorityOpen, setPriorityOpen] = useState(false);
  const [newPerson, setNewPerson] = useState("");
  const [savingPeople, setSavingPeople] = useState(false);

  // Search state
  const [searchQuery, setSearchQuery] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchLoading, setSearchLoading] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [searchResults, setSearchResults] = useState<SearchResponse | null>(
    null,
  );

  const searchContainerRef = useRef<HTMLDivElement | null>(null);
  const healthContainerRef = useRef<HTMLDivElement | null>(null);
  const priorityContainerRef = useRef<HTMLDivElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const searchSeqRef = useRef(0);

  // Close popovers on outside click / Escape
  useEffect(() => {
    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (
        searchContainerRef.current &&
        !searchContainerRef.current.contains(target)
      ) {
        setSearchOpen(false);
      }
      if (
        healthContainerRef.current &&
        !healthContainerRef.current.contains(target)
      ) {
        setHealthOpen(false);
        setConfirmReset(false);
      }
      if (
        priorityContainerRef.current &&
        !priorityContainerRef.current.contains(target)
      ) {
        setPriorityOpen(false);
      }
    };

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setSearchOpen(false);
        setHealthOpen(false);
        setPriorityOpen(false);
        setConfirmReset(false);
      } else if (
        (event.metaKey || event.ctrlKey) &&
        event.key.toLowerCase() === "k"
      ) {
        event.preventDefault();
        searchInputRef.current?.focus();
        setSearchOpen(true);
      }
    };

    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, []);

  // Debounced FTS5 search
  useEffect(() => {
    const trimmed = searchQuery.trim();
    if (!trimmed) {
      setSearchResults(null);
      setSearchLoading(false);
      setSearchError(null);
      return;
    }

    const seq = ++searchSeqRef.current;
    setSearchLoading(true);
    setSearchError(null);

    const timer = setTimeout(() => {
      searchCockpit(trimmed)
        .then((res) => {
          if (searchSeqRef.current !== seq) return;
          setSearchResults(res);
          setSearchOpen(true);
        })
        .catch((err) => {
          if (searchSeqRef.current !== seq) return;
          setSearchError(
            err instanceof Error ? err.message : "Search request failed",
          );
          setSearchResults(null);
        })
        .finally(() => {
          if (searchSeqRef.current === seq) {
            setSearchLoading(false);
          }
        });
    }, 200);

    return () => clearTimeout(timer);
  }, [searchQuery]);

  const workstreams = state?.workstreams ?? [];
  const upNext = state?.up_next ?? [];
  const heldItems = state?.held_items ?? [];
  const snoozedItems = state?.snoozed_items ?? [];
  const waitingReplyItems = state?.waiting_reply_items ?? [];
  const mutedItems = state?.muted_items ?? [];
  const shadowLedger = state?.shadow_ledger ?? [];
  const feedbackRules = state?.feedback_rules ?? [];
  const sourceHealth = state?.source_health ?? [];
  const priorityPeople = state?.priority_people ?? [];
  const suggestedPeople = state?.suggested_people ?? [];

  const updatePeople = async (next: string[]) => {
    if (savingPeople) return;
    setSavingPeople(true);
    try {
      await actions.setPriorityPeople(next);
    } finally {
      setSavingPeople(false);
    }
  };

  const handleAddPerson = async (rawName: string) => {
    const trimmed = rawName.trim();
    if (!trimmed) return;
    if (
      priorityPeople.some((p) => p.toLowerCase() === trimmed.toLowerCase())
    ) {
      setNewPerson("");
      return;
    }
    setNewPerson("");
    await updatePeople([...priorityPeople, trimmed]);
  };

  const handleRemovePerson = async (name: string) => {
    await updatePeople(
      priorityPeople.filter((p) => p.toLowerCase() !== name.toLowerCase()),
    );
  };

  const inboxCount = useMemo(() => {
    const seen = new Set<string>();
    for (const item of [...upNext, ...heldItems]) {
      if (
        item.category === "DIRECT_ASK" ||
        item.category === "TEAM_ASK_UNCLAIMED"
      ) {
        seen.add(item.id);
      }
    }
    return seen.size;
  }, [upNext, heldItems]);

  const heldAndSnoozedCount = heldItems.length + snoozedItems.length;

  const isEmpty =
    state !== null &&
    workstreams.length === 0 &&
    upNext.length === 0 &&
    heldItems.length === 0 &&
    snoozedItems.length === 0 &&
    waitingReplyItems.length === 0 &&
    mutedItems.length === 0;

  const healthSummary = useMemo(
    () => getAggregateHealth(sourceHealth),
    [sourceHealth],
  );

  const tabs: Array<{
    id: RadarTab;
    label: string;
    count: number;
    icon: typeof Layers;
  }> = [
    {
      id: "workstreams",
      label: "Workstreams",
      count: workstreams.length,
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
      count: state?.counts.muted ?? mutedItems.length,
      icon: VolumeX,
    },
    {
      id: "ledger",
      label: "Shadow Ledger",
      count: shadowLedger.length,
      icon: BookOpen,
    },
  ];

  const handleSync = async () => {
    setSyncing(true);
    try {
      await actions.triggerSync();
    } finally {
      setSyncing(false);
    }
  };

  const handleSeedDemo = async () => {
    setSeeding(true);
    try {
      if (onSeedDemo) {
        onSeedDemo();
      } else {
        await actions.seedDemo();
      }
    } finally {
      setSeeding(false);
    }
  };

  const handleResetDemo = async () => {
    setResetting(true);
    try {
      await actions.resetDemo();
      setConfirmReset(false);
      setHealthOpen(false);
    } finally {
      setResetting(false);
    }
  };

  const totalSearchMatches =
    (searchResults?.items.length ?? 0) + (searchResults?.ledger.length ?? 0);

  return (
    <div className="flex h-full w-full min-w-0 max-w-full flex-col overflow-x-hidden sticky-desk-bg text-[#292820]">
      {/* Top Header */}
      <header className="shrink-0 bg-[#F8F5EC] bg-[radial-gradient(ellipse_at_94%_100%,rgba(221,175,69,0.20),transparent_48%)]">
        <div className="flex flex-col gap-3 px-4 pt-4 pb-3 md:flex-row md:flex-wrap md:items-center md:justify-between md:px-6 lg:px-8">
          <div className="flex min-w-0 items-center justify-between gap-3 md:justify-start">
            <div className="flex min-w-0 items-center gap-2.5">
              {onOpenMobileMenu ? (
                <button
                  type="button"
                  aria-label="Open navigation menu"
                  onClick={onOpenMobileMenu}
                  className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] border border-[#E8E1D2] bg-[#FFFEFA] text-[#292820] transition-colors hover:bg-[#F3EFE3] md:hidden"
                >
                  <Menu size={18} strokeWidth={1.75} />
                </button>
              ) : null}

              <Layers
                size={19}
                strokeWidth={1.9}
                className="shrink-0 text-[#DDAF45]"
                aria-hidden="true"
              />
              <h1 className="text-[20px] font-bold tracking-[-0.02em] text-[#292820] leading-tight">
                Radar
              </h1>
            </div>
          </div>

          {/* Search + Utility Controls */}
          <div className="flex min-w-0 flex-wrap items-center gap-2 sm:gap-2.5 md:flex-1 md:justify-end">
            {/* Instant FTS5 Search */}
            <div
              ref={searchContainerRef}
              className="relative w-full min-w-0 sm:max-w-[340px] sm:flex-1 md:flex-initial"
            >
              <div className="flex h-9 items-center gap-2 rounded-full border border-[#E8E1D2] bg-[#FFFEFA] px-3.5 transition-colors focus-within:border-[#5285B8]/60">
                {searchLoading ? (
                  <Loader2
                    size={15}
                    className="shrink-0 animate-spin text-[#5285B8]"
                  />
                ) : (
                  <Search
                    size={15}
                    strokeWidth={1.75}
                    className="shrink-0 text-[#858174]"
                  />
                )}
                <input
                  ref={searchInputRef}
                  type="text"
                  value={searchQuery}
                  onFocus={() => {
                    if (searchQuery.trim()) setSearchOpen(true);
                  }}
                  onChange={(e) => {
                    setSearchQuery(e.target.value);
                    setSearchOpen(true);
                  }}
                  placeholder="Search workstreams, asks, or PRs…"
                  aria-label="Search cockpit items and ledger"
                  className="w-full bg-transparent text-[13px] text-[#292820] placeholder:text-[#858174] focus:outline-none"
                />
                {searchQuery ? (
                  <button
                    type="button"
                    aria-label="Clear search"
                    onClick={() => {
                      setSearchQuery("");
                      setSearchResults(null);
                      setSearchOpen(false);
                    }}
                    className="text-[#858174] hover:text-[#292820]"
                  >
                    <X size={14} />
                  </button>
                ) : (
                  <kbd className="hidden sm:inline-flex rounded-[5px] bg-[#F2EDE0] px-1.5 py-0.5 font-mono text-[10px] leading-none text-[#858174]">
                    ⌘K
                  </kbd>
                )}
              </div>

              {/* Search Results Dropdown */}
              {searchOpen && searchQuery.trim().length > 0 ? (
                <div
                  role="listbox"
                  aria-label="Search results"
                  className="absolute left-0 right-0 top-full z-50 mt-1.5 max-h-[380px] overflow-y-auto rounded-[14px] border border-[#E8E1D2] bg-[#FFFEFA] shadow-[0_10px_28px_rgba(82,62,24,0.14)]"
                >
                  {searchError ? (
                    <div className="px-3.5 py-3 text-[12.5px] text-[#9E3C2B]">
                      {searchError}
                    </div>
                  ) : searchLoading && !searchResults ? (
                    <div className="flex items-center gap-2 px-3.5 py-3 text-[12.5px] text-[#858174]">
                      <Loader2 size={14} className="animate-spin text-[#5285B8]" />
                      <span>Searching…</span>
                    </div>
                  ) : searchResults && totalSearchMatches === 0 ? (
                    <div className="px-3.5 py-5 text-center text-[12.5px] text-[#858174]">
                      No matches for &ldquo;{searchQuery.trim()}&rdquo;
                    </div>
                  ) : searchResults ? (
                    <div className="divide-y divide-[#E8E1D2]">
                      {searchResults.items.length > 0 ? (
                        <div className="p-2">
                          <div className="px-2 py-1 text-[11px] font-semibold text-[#858174]">
                            Attention items ({searchResults.items.length})
                          </div>
                          {searchResults.items.map((item) => (
                            <button
                              key={item.id}
                              type="button"
                              onClick={() => {
                                setSearchOpen(false);
                                if (item.deep_link) {
                                  void openDeepLink({
                                    deep_link: item.deep_link,
                                  });
                                }
                              }}
                              className="flex w-full items-start gap-2.5 rounded-[8px] px-2 py-2 text-left transition-colors hover:bg-[#F3EFE3]"
                            >
                              <SourceIcon
                                source={item.source}
                                size={15}
                                className="mt-0.5"
                              />
                              <div className="min-w-0 flex-1">
                                <p className="truncate text-[13px] font-semibold text-[#292820]">
                                  {item.imperative_summary}
                                </p>
                                <div className="mt-0.5 flex items-center gap-2 text-[11.5px] text-[#858174]">
                                  <span className="capitalize">{item.status.replace("_", " ")}</span>
                                  {item.sender ? (
                                    <span className="truncate">{item.sender}</span>
                                  ) : null}
                                  <span className="tabular-nums">
                                    {formatRelativeAge(item.created_at)}
                                  </span>
                                </div>
                              </div>
                              {item.deep_link ? (
                                <ExternalLink
                                  size={13}
                                  className="mt-0.5 shrink-0 text-[#858174]"
                                />
                              ) : null}
                            </button>
                          ))}
                        </div>
                      ) : null}

                      {searchResults.ledger.length > 0 ? (
                        <div className="p-2">
                          <div className="px-2 py-1 text-[11px] font-semibold text-[#858174]">
                            Shadow ledger ({searchResults.ledger.length})
                          </div>
                          {searchResults.ledger.map((entry) => (
                            <button
                              key={entry.id}
                              type="button"
                              onClick={() => {
                                setSearchOpen(false);
                                if (entry.deep_link) {
                                  void openDeepLink({
                                    deep_link: entry.deep_link,
                                  });
                                }
                              }}
                              className="flex w-full items-start gap-2.5 rounded-[8px] px-2 py-2 text-left transition-colors hover:bg-[#F3EFE3]"
                            >
                              <SourceIcon
                                source={entry.source}
                                size={15}
                                className="mt-0.5"
                              />
                              <div className="min-w-0 flex-1">
                                <p className="truncate text-[13px] font-medium text-[#292820]">
                                  {entry.summary}
                                </p>
                                <div className="mt-0.5 flex items-center gap-2 text-[11.5px] text-[#858174]">
                                  <span>{entry.category}</span>
                                  <span className="tabular-nums">
                                    {formatRelativeAge(entry.completed_at)}
                                  </span>
                                </div>
                              </div>
                              {entry.deep_link ? (
                                <ExternalLink
                                  size={13}
                                  className="mt-0.5 shrink-0 text-[#858174]"
                                />
                              ) : null}
                            </button>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              ) : null}
            </div>

            {isEmpty ? (
              <button
                type="button"
                disabled={seeding}
                onClick={() => void handleSeedDemo()}
                className="inline-flex h-9 items-center gap-1.5 rounded-full border border-[#BBD2E8] bg-[#E3EEF8] px-3.5 text-[12.5px] font-semibold text-[#2D5B8A] transition-colors hover:bg-[#E3EEF8] disabled:opacity-50"
              >
                {seeding ? (
                  <Loader2 size={14} className="animate-spin" />
                ) : (
                  <Database size={14} strokeWidth={1.75} />
                )}
                <span>Load Demo Data</span>
              </button>
            ) : null}

            <ModeToggle
              mode={state?.operating_mode ?? "FOCUS"}
              disabled={!state}
              size="sm"
              onChange={(mode) => {
                void actions.setMode(mode);
              }}
            />

            {/* On-Duty Toggle */}
            <button
              type="button"
              disabled={!state}
              aria-pressed={Boolean(state?.on_duty)}
              onClick={() => {
                const next = state?.on_duty ? "off" : "on";
                void actions.setOnDutyMode(next);
              }}
              onContextMenu={(e) => {
                e.preventDefault();
                void actions.setOnDutyMode("auto");
              }}
              title={`${state?.on_duty_detail || "PagerDuty on-duty status"} — click to toggle, right-click for Auto`}
              className={`relative inline-flex h-9 items-center gap-1.5 rounded-full px-3 text-[12px] font-semibold transition-colors disabled:opacity-40 ${
                state?.on_duty
                  ? "bg-[#F6E6BD] text-[#594110] hover:bg-[#F4D98E]"
                  : "text-[#858174] hover:bg-[#F3EFE3] hover:text-[#292820]"
              }`}
            >
              {state?.on_duty ? (
                <Bell size={16} strokeWidth={1.75} className="shrink-0" />
              ) : (
                <BellOff size={16} strokeWidth={1.75} className="shrink-0" />
              )}
              <span className="sr-only xl:not-sr-only">
                {state?.on_duty ? "On Duty" : "Off Duty"}
              </span>
              {state?.on_duty ? (
                <span
                  aria-hidden="true"
                  className="absolute right-1.5 top-1.5 h-1.5 w-1.5 rounded-full bg-[#C95B48]"
                />
              ) : null}
            </button>

            {/* Priority People Popover */}
            <div ref={priorityContainerRef} className="relative">
              <button
                type="button"
                aria-expanded={priorityOpen}
                aria-haspopup="dialog"
                onClick={() => {
                  setPriorityOpen((prev) => !prev);
                  setHealthOpen(false);
                }}
                title="Manage priority people (+20 base score for direct asks)"
                className="inline-flex h-9 items-center gap-1.5 rounded-full px-3 text-[12px] font-semibold text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820]"
              >
                <UserRound size={16} strokeWidth={1.75} className="shrink-0" />
                <span className="hidden xl:inline">Priority</span>
                <span className="text-[11.5px] font-bold tabular-nums text-[#5285B8]">
                  {priorityPeople.length}
                </span>
              </button>

              {priorityOpen ? (
                <div
                  role="dialog"
                  aria-label="Priority people"
                  className="absolute right-0 top-full z-50 mt-1.5 w-[330px] rounded-[14px] border border-[#E8E1D2] bg-[#FFFEFA] shadow-[0_10px_28px_rgba(82,62,24,0.14)]"
                >
                  <div className="flex items-center justify-between border-b border-[#E8E1D2] px-3.5 py-2.5">
                    <span className="text-[13px] font-bold text-[#292820]">
                      Priority People
                    </span>
                    <span className="font-mono text-[11px] text-[#858174]">
                      profile.yaml
                    </span>
                  </div>

                  <div className="space-y-3 p-3.5">
                    <p className="text-[12px] leading-snug text-[#858174]">
                      Direct asks from priority people get{" "}
                      <span className="font-mono font-semibold text-[#5285B8]">+20</span> base
                      priority and ground local LLM triage.
                    </p>

                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        void handleAddPerson(newPerson);
                      }}
                      className="flex items-center gap-1.5"
                    >
                      <input
                        type="text"
                        value={newPerson}
                        onChange={(e) => setNewPerson(e.target.value)}
                        placeholder="Name, @handle, or Slack ID…"
                        aria-label="Add priority person"
                        className="h-8 min-w-0 flex-1 rounded-[8px] border border-[#E8E1D2] bg-[#FFFEFA] px-2.5 text-[12.5px] text-[#292820] placeholder:text-[#858174] focus:border-[#5285B8] focus:outline-none"
                      />
                      <button
                        type="submit"
                        disabled={savingPeople || !newPerson.trim()}
                        className="inline-flex h-8 shrink-0 items-center gap-1 rounded-[8px] border border-[#BBD2E8] bg-[#E3EEF8] px-2.5 text-[12px] font-semibold text-[#2D5B8A] transition-colors hover:bg-[#E3EEF8] disabled:opacity-40"
                      >
                        <Plus size={12} strokeWidth={2.2} />
                        <span>Add</span>
                      </button>
                    </form>

                    <div>
                      <div className="mb-1.5 text-[11px] font-semibold text-[#858174]">
                        Active ({priorityPeople.length})
                      </div>
                      {priorityPeople.length === 0 ? (
                        <p className="text-[12px] text-[#858174]">
                          None configured yet.
                        </p>
                      ) : (
                        <div className="flex flex-wrap gap-1.5">
                          {priorityPeople.map((person) => (
                            <span
                              key={person}
                              className="inline-flex items-center gap-1 rounded-full border border-[#BBD2E8] bg-[#E3EEF8] px-2.5 py-0.5 text-[12px] font-medium text-[#2D5B8A]"
                            >
                              <span className="truncate max-w-[200px]">
                                {person}
                              </span>
                              <button
                                type="button"
                                disabled={savingPeople}
                                aria-label={`Remove ${person}`}
                                onClick={() => void handleRemovePerson(person)}
                                className="text-[#2D5B8A]/70 hover:text-[#9E3C2B] disabled:opacity-40"
                              >
                                <X size={12} />
                              </button>
                            </span>
                          ))}
                        </div>
                      )}
                    </div>

                    {suggestedPeople.length > 0 ? (
                      <div className="border-t border-[#E8E1D2] pt-2.5">
                        <div className="mb-1.5 text-[11px] font-semibold text-[#858174]">
                          Detected from your inbox
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {suggestedPeople.slice(0, 10).map((person) => (
                            <button
                              key={person}
                              type="button"
                              disabled={savingPeople}
                              onClick={() => void handleAddPerson(person)}
                              className="inline-flex items-center gap-1 rounded-full border border-[#E8E1D2] bg-[#FFFEFA] px-2 py-0.5 text-[12px] font-medium text-[#858174] transition-colors hover:border-[#BBD2E8] hover:bg-[#E3EEF8]/50 hover:text-[#2D5B8A] disabled:opacity-40"
                            >
                              <Plus size={11} className="text-[#5285B8]" />
                              <span className="truncate max-w-[180px]">
                                {person}
                              </span>
                            </button>
                          ))}
                        </div>
                      </div>
                    ) : null}
                  </div>
                </div>
              ) : null}
            </div>

            {/* Source Health Popover */}
            <div ref={healthContainerRef} className="relative">
              <button
                type="button"
                aria-expanded={healthOpen}
                aria-haspopup="dialog"
                onClick={() => {
                  setHealthOpen((prev) => !prev);
                  setPriorityOpen(false);
                }}
                title={`Source health: ${healthSummary.label}`}
                className="inline-flex h-9 items-center gap-1.5 rounded-full px-3 text-[12px] font-semibold text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820]"
              >
                <span
                  className={`h-2 w-2 rounded-full shrink-0 ${healthSummary.dot}`}
                />
                <Activity size={15} strokeWidth={1.75} className="shrink-0" />
                <span className="tabular-nums text-[12px]">
                  {healthSummary.okCount}/{healthSummary.total}
                </span>
              </button>

              {healthOpen ? (
                <div
                  role="dialog"
                  aria-label="Source health"
                  className="absolute right-0 top-full z-50 mt-1.5 w-[300px] rounded-[14px] border border-[#E8E1D2] bg-[#FFFEFA] shadow-[0_10px_28px_rgba(82,62,24,0.14)]"
                >
                  <div className="flex items-center justify-between border-b border-[#E8E1D2] px-3.5 py-2.5">
                    <span className="text-[13px] font-bold text-[#292820]">
                      Source Health
                    </span>
                    <span className="text-[11px] font-medium text-[#858174]">
                      {connected ? "Live" : "Offline"}
                    </span>
                  </div>

                  <div className="max-h-[260px] divide-y divide-[#E8E1D2] overflow-y-auto">
                    {sourceHealth.length === 0 ? (
                      <div className="px-3.5 py-3 text-[12px] text-[#858174]">
                        No source health records reported yet.
                      </div>
                    ) : (
                      sourceHealth.map((src) => {
                        const meta =
                          HEALTH_STATUS_META[src.status] ??
                          HEALTH_STATUS_META.unconfigured;
                        return (
                          <div key={src.name} className="px-3.5 py-2.5">
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex items-center gap-2 min-w-0">
                                <span
                                  className={`h-2 w-2 rounded-full shrink-0 ${meta.dot}`}
                                />
                                <span className="truncate text-[13px] font-semibold capitalize text-[#292820]">
                                  {src.name}
                                </span>
                              </div>
                              <div className="flex items-center gap-2 shrink-0 text-[11px]">
                                <span className={`font-semibold ${meta.text}`}>{meta.label}</span>
                                {src.last_sync_at ? (
                                  <span className="tabular-nums text-[#858174]">
                                    {formatRelativeAge(src.last_sync_at)}
                                  </span>
                                ) : null}
                              </div>
                            </div>
                            <p className="mt-0.5 text-[12px] text-[#858174] break-words">
                              {src.detail}
                            </p>
                          </div>
                        );
                      })
                    )}
                  </div>

                  {/* Utility footer with Reset Demo */}
                  <div className="flex items-center justify-between border-t border-[#E8E1D2] px-3.5 py-2.5">
                    <span className="text-[11.5px] text-[#858174]">
                      Demo utilities
                    </span>
                    {confirmReset ? (
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => setConfirmReset(false)}
                          className="rounded-[6px] border border-[#E8E1D2] bg-[#FFFEFA] px-2 py-0.5 text-[11.5px] font-medium text-[#858174] hover:text-[#292820]"
                        >
                          Cancel
                        </button>
                        <button
                          type="button"
                          disabled={resetting}
                          onClick={() => void handleResetDemo()}
                          className="inline-flex items-center gap-1 rounded-[6px] border border-[#EDBEB5] bg-[#FCEAE6] px-2 py-0.5 text-[11.5px] font-semibold text-[#9E3C2B] hover:bg-[#FCEAE6] disabled:opacity-50"
                        >
                          {resetting ? (
                            <Loader2 size={11} className="animate-spin" />
                          ) : null}
                          <span>Confirm</span>
                        </button>
                      </div>
                    ) : (
                      <button
                        type="button"
                        onClick={() => setConfirmReset(true)}
                        className="inline-flex items-center gap-1 rounded-[6px] px-2 py-0.5 text-[11.5px] font-medium text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820]"
                      >
                        <RotateCcw size={11} />
                        <span>Reset Demo</span>
                      </button>
                    )}
                  </div>
                </div>
              ) : null}
            </div>

            {/* Sync Now */}
            <button
              type="button"
              disabled={syncing || !connected}
              onClick={() => void handleSync()}
              title="Sync sources now"
              aria-label="Sync Now"
              className="inline-flex h-9 items-center gap-1.5 rounded-full px-3 text-[12px] font-semibold text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820] disabled:opacity-40"
            >
              <RefreshCw
                size={15}
                strokeWidth={1.75}
                className={syncing ? "animate-spin text-[#5285B8]" : ""}
              />
              <span className="hidden xl:inline">Sync</span>
            </button>
          </div>
        </div>

        {/* Horizontal Navigation Tabs */}
        <nav
          aria-label="Radar views"
          className="flex items-center gap-1 overflow-x-auto sticky-divider-b px-4 md:px-6 lg:px-8"
        >
          {tabs.map((tab) => {
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                aria-current={active ? "page" : undefined}
                onClick={() => setActiveTab(tab.id)}
                className={`relative inline-flex shrink-0 items-center gap-2 px-3 py-2.5 text-[13.5px] transition-colors ${
                  active
                    ? "font-bold text-[#292820]"
                    : "font-medium text-[#858174] hover:text-[#292820]"
                }`}
              >
                <span>{tab.label}</span>
                <span
                  className={`rounded-full px-2 py-0.5 text-[11px] font-semibold leading-none tabular-nums ${
                    active
                      ? "bg-[#DCEBFA] text-[#356699]"
                      : "bg-[#EFEADF] text-[#292820]"
                  }`}
                >
                  {tab.count}
                </span>
                {active ? (
                  <span
                    aria-hidden="true"
                    className="absolute bottom-0 left-0 right-0 h-[2.5px] rounded-t-full bg-[#5285B8]"
                  />
                ) : null}
              </button>
            );
          })}
        </nav>
      </header>

        {/* Main Scrollable Workspace */}
      <main className="flex-1 min-w-0 overflow-x-hidden overflow-y-auto px-3 py-5 sm:px-4 md:px-6 md:py-6 lg:px-8">
        <div className="mx-auto w-full min-w-0 max-w-[1280px]">
          {activeTab === "workstreams" ? (
            <WorkstreamsBoard
              workstreams={workstreams}
              actions={actions}
              onDuty={state?.on_duty}
              sourceHealth={sourceHealth}
            />
          ) : null}

          {activeTab === "inbox" ? (
            <KnowledgeKeeperInbox
              upNext={upNext}
              heldItems={heldItems}
              waitingReplyItems={waitingReplyItems}
              actions={actions}
            />
          ) : null}

          {activeTab === "held" ? (
            <HeldSnoozedView
              heldItems={heldItems}
              snoozedItems={snoozedItems}
              actions={actions}
            />
          ) : null}

          {activeTab === "muted" ? (
            <MutedNoiseAudit
              mutedItems={mutedItems}
              feedbackRules={feedbackRules}
              actions={actions}
            />
          ) : null}

          {activeTab === "ledger" ? (
            <ShadowWorkLedger
              entries={shadowLedger}
              serverTime={state?.server_time}
            />
          ) : null}
        </div>
      </main>
    </div>
  );
}
