import { useEffect, useRef, useState } from "react";
import {
  Check,
  GripVertical,
  PanelLeftClose,
  Pencil,
  Pin,
  Timer,
  X,
} from "lucide-react";
import { ModeToggle } from "../components/ModeToggle";
import type { OperatingMode, WorkstreamDTO } from "../types/cockpit";

export function formatFocusElapsed(
  startedAt?: string | null,
  nowMs: number = Date.now(),
  compact = false,
): string {
  if (!startedAt) return compact ? "--" : "00:00";
  const startMs = Date.parse(startedAt);
  if (Number.isNaN(startMs)) return compact ? "--" : "00:00";

  const totalSeconds = Math.max(0, Math.floor((nowMs - startMs) / 1000));
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;

  if (compact) {
    if (hours > 0) return `${hours}h`;
    if (minutes > 0) return `${minutes}m`;
    return `${seconds}s`;
  }

  const mm = String(minutes).padStart(2, "0");
  const ss = String(seconds).padStart(2, "0");
  if (hours > 0) {
    return `${hours}:${mm}:${ss}`;
  }
  return `${mm}:${ss}`;
}

export function useFocusElapsed(
  startedAt?: string | null,
  compact = false,
): string {
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  useEffect(() => {
    setNowMs(Date.now());
    if (!startedAt) return;
    const interval = window.setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    return () => window.clearInterval(interval);
  }, [startedAt]);

  return formatFocusElapsed(startedAt, nowMs, compact);
}

export interface ActiveFocusHeaderProps {
  operatingMode: OperatingMode;
  activeFocus: WorkstreamDTO | null | undefined;
  focusStartedAt?: string | null;
  connected: boolean;
  pinned: boolean;
  modePending?: boolean;
  onModeChange: (mode: OperatingMode) => void;
  onUpdateBreadcrumb: (
    workstreamId: string,
    breadcrumb: string | null,
  ) => Promise<void>;
  onTogglePinned: () => void;
  onStartDrag: () => void;
  onCollapse: () => void;
}

export function ActiveFocusHeader({
  operatingMode,
  activeFocus,
  focusStartedAt,
  connected,
  pinned,
  modePending = false,
  onModeChange,
  onUpdateBreadcrumb,
  onTogglePinned,
  onStartDrag,
  onCollapse,
}: ActiveFocusHeaderProps) {
  const elapsed = useFocusElapsed(focusStartedAt);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [saving, setSaving] = useState(false);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const cancelRef = useRef(false);

  useEffect(() => {
    setEditing(false);
    setDraft(activeFocus?.breadcrumb ?? "");
  }, [activeFocus?.id]);

  useEffect(() => {
    if (editing) {
      inputRef.current?.focus();
      inputRef.current?.select();
    }
  }, [editing]);

  const startEditing = () => {
    if (!activeFocus || saving) return;
    cancelRef.current = false;
    setDraft(activeFocus.breadcrumb ?? "");
    setEditing(true);
  };

  const cancelEditing = () => {
    cancelRef.current = true;
    setDraft(activeFocus?.breadcrumb ?? "");
    setEditing(false);
  };

  const commitBreadcrumb = async () => {
    if (cancelRef.current) {
      cancelRef.current = false;
      return;
    }
    if (!activeFocus || saving) {
      setEditing(false);
      return;
    }
    const nextTrimmed = draft.trim();
    const nextValue = nextTrimmed.length > 0 ? nextTrimmed : null;
    const prevValue = activeFocus.breadcrumb?.trim() || null;

    setEditing(false);
    if (nextValue === prevValue) {
      return;
    }

    setSaving(true);
    try {
      await onUpdateBreadcrumb(activeFocus.id, nextValue);
    } catch {
      setDraft(activeFocus.breadcrumb ?? "");
    } finally {
      setSaving(false);
    }
  };

  return (
    <header className="shrink-0 sticky-divider-b bg-[#F6EBC6]/55 px-3 pt-2.5 pb-3 select-none">
      {/* Top chrome row (drag handle) */}
      <div
        data-tauri-drag-region
        onMouseDown={(e) => {
          if (e.button !== 0) return;
          const target = e.target as HTMLElement | null;
          if (target?.closest("button, input, a")) return;
          onStartDrag();
        }}
        title="Drag to reposition sidebar"
        className="flex items-center justify-between gap-2 mb-2 -mx-1 px-1 py-0.5 rounded-[6px] cursor-grab active:cursor-grabbing"
      >
        <div
          data-tauri-drag-region
          className="flex items-center gap-1.5 min-w-0 pointer-events-none"
        >
          <GripVertical
            size={13}
            strokeWidth={1.75}
            className="text-[#858174] shrink-0"
            aria-hidden="true"
          />
          <span
            title={
              connected
                ? "Daemon connected (live)"
                : "Reconnecting to daemon…"
            }
            aria-label={connected ? "Connected" : "Reconnecting"}
            className={`inline-block h-2 w-2 rounded-full shrink-0 ${
              connected ? "bg-[#79A989]" : "bg-[#DDAF45] animate-pulse"
            }`}
          />
          <span className="text-[13.5px] font-bold text-[#292820] truncate">
            Focus Cockpit
          </span>
        </div>

        <div className="flex items-center gap-0.5 shrink-0">
          <button
            type="button"
            onClick={onTogglePinned}
            aria-pressed={pinned}
            aria-label={pinned ? "Unpin HUD" : "Pin HUD"}
            title={
              pinned
                ? "Pinned: opaque & clickable (click or ⌥P to unpin)"
                : "Unpinned: semi-transparent & click-through (press ⌥P or use menu bar icon to pin)"
            }
            className={`inline-flex h-6 items-center justify-center gap-1 rounded-[6px] px-1.5 transition-colors ${
              pinned
                ? "bg-[#EFEADF]/80 text-[#5285B8] hover:bg-[#E7E0D0]"
                : "text-[#858174] hover:bg-[#EFEADF]/80 hover:text-[#292820]"
            }`}
          >
            <Pin size={12.5} strokeWidth={1.85} aria-hidden="true" />
            {!pinned && (
              <span className="font-mono text-[9px] font-medium leading-none">
                ⌥P
              </span>
            )}
          </button>
          <button
            type="button"
            onClick={onCollapse}
            aria-label="Collapse sidebar to rail"
            title="Collapse to rail (⌥\)"
            className="inline-flex h-6 w-6 items-center justify-center rounded-[6px] text-[#858174] transition-colors hover:bg-[#EFEADF]/80 hover:text-[#292820]"
          >
            <PanelLeftClose size={13.5} strokeWidth={1.8} aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* Active focus block */}
      <div className="rounded-[14px] border border-[#E2D6B8] bg-[#FFFEFA] shadow-[inset_0_1px_0_rgba(255,255,255,0.45)] px-3 py-2.5 mb-2.5">
        <div className="flex items-center justify-between gap-2 mb-1">
          <div className="flex items-center gap-1.5 min-w-0">
            <span className="h-1.5 w-1.5 rounded-full bg-[#5285B8] shrink-0" />
            {activeFocus?.jira_key ? (
              <span className="font-mono text-[11.5px] font-semibold text-[#5285B8] shrink-0">
                {activeFocus.jira_key}
              </span>
            ) : (
              <span className="text-[12px] font-semibold text-[#292820] shrink-0">
                Active focus
              </span>
            )}
          </div>

          <span
            title="Elapsed time in current focus block"
            className="inline-flex items-center gap-1 font-mono text-[12px] font-semibold text-[#292820] tabular-nums shrink-0"
          >
            <Timer
              size={11.5}
              strokeWidth={1.85}
              className="text-[#4A3D2B]"
              aria-hidden="true"
            />
            {elapsed}
          </span>
        </div>

        {activeFocus ? (
          <>
            <p
              title={activeFocus.title}
              className="text-[13px] font-bold text-[#292820] leading-snug truncate"
            >
              {activeFocus.title}
            </p>

            <div className="mt-1">
              {editing ? (
                <div className="flex items-center gap-1">
                  <input
                    ref={inputRef}
                    type="text"
                    value={draft}
                    onChange={(e) => setDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        void commitBreadcrumb();
                      } else if (e.key === "Escape") {
                        e.preventDefault();
                        cancelEditing();
                      }
                    }}
                    onBlur={() => {
                      void commitBreadcrumb();
                    }}
                    placeholder="Where you left off…"
                    aria-label="Workstream breadcrumb"
                    maxLength={140}
                    className="h-6 min-w-0 flex-1 rounded-[6px] border border-[#5285B8]/60 bg-[#FFFEFA] px-2 text-[11.5px] text-[#292820] placeholder:text-[#858174] focus:outline-none"
                  />
                  <button
                    type="button"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => void commitBreadcrumb()}
                    aria-label="Save breadcrumb"
                    className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-[6px] bg-[#DCEEE1] text-[#2B5A3B]"
                  >
                    <Check size={11.5} strokeWidth={2.2} aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={cancelEditing}
                    aria-label="Cancel breadcrumb edit"
                    className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-[6px] text-[#858174] hover:bg-[#EFEADF]"
                  >
                    <X size={11.5} strokeWidth={2} aria-hidden="true" />
                  </button>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={startEditing}
                  disabled={saving}
                  title={
                    activeFocus.breadcrumb
                      ? `${activeFocus.breadcrumb} (click to edit)`
                      : "Click to add a 1-line breadcrumb"
                  }
                  className="group flex w-full items-center gap-1.5 rounded-[6px] px-1 -mx-1 py-0.5 text-left transition-colors hover:bg-[#EFEADF]/70 disabled:opacity-50"
                >
                  <span
                    className={`min-w-0 flex-1 truncate text-[12px] ${
                      activeFocus.breadcrumb
                        ? "text-[#858174] group-hover:text-[#292820]"
                        : "text-[#858174] group-hover:text-[#858174]"
                    }`}
                  >
                    {saving
                      ? "Saving breadcrumb…"
                      : activeFocus.breadcrumb || "Add breadcrumb…"}
                  </span>
                  <Pencil
                    size={10.5}
                    strokeWidth={1.75}
                    className="shrink-0 text-[#858174] opacity-0 transition-opacity group-hover:opacity-100"
                    aria-hidden="true"
                  />
                </button>
              )}
            </div>
          </>
        ) : (
          <p className="text-[12.5px] text-[#858174] leading-snug">
            No Focus Pinned
          </p>
        )}
      </div>

      {/* Mode toggle */}
      <ModeToggle
        mode={operatingMode}
        onChange={onModeChange}
        disabled={modePending}
        size="sm"
        className="w-full [&>button]:flex-1"
      />
    </header>
  );
}
