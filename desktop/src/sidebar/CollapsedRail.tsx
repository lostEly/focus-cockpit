import { Compass, GripHorizontal, PanelLeftOpen, Pin } from "lucide-react";
import type { CockpitCounts, OperatingMode } from "../types/cockpit";
import { useFocusElapsed } from "./ActiveFocusHeader";

export interface CollapsedRailProps {
  operatingMode: OperatingMode;
  focusStartedAt?: string | null;
  counts: CockpitCounts;
  connected: boolean;
  pinned: boolean;
  isBrowserDimmed?: boolean;
  onExpand: () => void;
  onTogglePinned: () => void;
  onStartDrag: () => void;
  onToggleMode?: () => void;
  onOpenRadar: () => void;
}

export function CollapsedRail({
  operatingMode,
  focusStartedAt,
  counts,
  connected,
  pinned,
  isBrowserDimmed = false,
  onExpand,
  onTogglePinned,
  onStartDrag,
  onToggleMode,
  onOpenRadar,
}: CollapsedRailProps) {
  const compactElapsed = useFocusElapsed(focusStartedAt, true);
  const isFocus = operatingMode === "FOCUS";

  return (
    <aside
      aria-label="Collapsed Focus Cockpit rail"
      className={`flex h-full w-[36px] shrink-0 flex-col items-center justify-between sticky-divider-r sticky-pad-bg py-2.5 select-none transition-opacity duration-150 ${
        isBrowserDimmed ? "opacity-45" : "opacity-100"
      }`}
    >
      {/* Top section */}
      <div className="flex flex-col items-center gap-2">
        <div
          data-tauri-drag-region
          onMouseDown={(e) => {
            if (e.button !== 0) return;
            onStartDrag();
          }}
          title="Drag to reposition rail"
          className="flex h-4 w-6 items-center justify-center rounded-[4px] text-[#858174] cursor-grab active:cursor-grabbing hover:text-[#858174]"
        >
          <GripHorizontal
            size={13}
            strokeWidth={1.75}
            className="pointer-events-none"
            aria-hidden="true"
          />
        </div>

        <span
          title={connected ? "Daemon connected" : "Reconnecting to daemon…"}
          aria-label={connected ? "Connected" : "Reconnecting"}
          className={`h-2 w-2 rounded-full ${
            connected ? "bg-[#79A989]" : "bg-[#DDAF45] animate-pulse"
          }`}
        />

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
          className={`inline-flex h-7 w-7 items-center justify-center rounded-[6px] transition-colors ${
            pinned
              ? "bg-[#E8D59C]/80 text-[#5285B8] hover:bg-[#E2CC8B]"
              : "text-[#858174] hover:bg-[#EFE2BE]/80 hover:text-[#292820]"
          }`}
        >
          <Pin size={12.5} strokeWidth={1.85} aria-hidden="true" />
        </button>

        <button
          type="button"
          onClick={onExpand}
          aria-label="Expand sidebar"
          title="Expand sidebar (⌥\)"
          className="inline-flex h-7 w-7 items-center justify-center rounded-[6px] text-[#858174] transition-colors hover:bg-[#EFE2BE]/80 hover:text-[#292820]"
        >
          <PanelLeftOpen size={14} strokeWidth={1.8} aria-hidden="true" />
        </button>

        <div className="h-[2px] w-5 rounded-full bg-[#E2DAC8]" />

        {/* Mode indicator */}
        <button
          type="button"
          onClick={onToggleMode}
          title={`${operatingMode} mode${onToggleMode ? " (click to switch)" : ""}`}
          aria-label={`Operating mode ${operatingMode}`}
          className={`flex h-7 w-7 items-center justify-center rounded-full border text-[11px] font-bold leading-none transition-colors ${
            isFocus
              ? "border-[#BBD2E8] bg-[#E3EEF8] text-[#2D5B8A] hover:bg-[#C6DFF8]"
              : "border-[#E2BF62] bg-[#F4D98E] text-[#3B2C10] hover:bg-[#F1CD6A]"
          }`}
        >
          {isFocus ? "F" : "T"}
        </button>

        {/* Compact elapsed timer */}
        <span
          title="Elapsed focus time"
          className="font-mono text-[10px] font-semibold leading-none text-[#858174] tabular-nums"
        >
          {compactElapsed}
        </span>

        {(counts.blocked_agents > 0 || counts.urgent_alerts > 0) && (
          <div className="h-[2px] w-5 rounded-full bg-[#E2DAC8]" />
        )}

        {counts.blocked_agents > 0 && (
          <button
            type="button"
            onClick={onExpand}
            title={`${counts.blocked_agents} Claude session${counts.blocked_agents === 1 ? "" : "s"} waiting for you`}
            aria-label={`${counts.blocked_agents} blocked agents`}
            className="flex flex-col items-center gap-1 rounded-[8px] border border-[#E6CE8D] bg-[#F6E6BD] px-1.5 py-1.5 transition-colors hover:bg-[#F4D98E]"
          >
            <span className="h-2 w-2 rounded-full bg-[#DDAF45] animate-agent-pulse" />
            <span className="font-mono text-[10px] font-bold leading-none text-[#594110] tabular-nums">
              {counts.blocked_agents}
            </span>
          </button>
        )}

        {counts.urgent_alerts > 0 && (
          <button
            type="button"
            onClick={onExpand}
            title={`${counts.urgent_alerts} urgent alert${counts.urgent_alerts === 1 ? "" : "s"}`}
            aria-label={`${counts.urgent_alerts} urgent alerts`}
            className="flex flex-col items-center gap-1 rounded-[8px] border border-[#EDBEB5] bg-[#FCEAE6] px-1.5 py-1.5 transition-colors hover:bg-[#F7D1C9]"
          >
            <span className="h-2 w-2 rounded-full bg-[#C95B48]" />
            <span className="font-mono text-[10px] font-bold leading-none text-[#9E3C2B] tabular-nums">
              {counts.urgent_alerts}
            </span>
          </button>
        )}
      </div>

      {/* Bottom radar shortcut */}
      <button
        type="button"
        onClick={onOpenRadar}
        aria-label="Open Radar window"
        title={`Radar · ${counts.held} held · ${counts.muted} muted`}
        className="relative inline-flex h-8 w-8 items-center justify-center rounded-full border border-[#E8E1D2] bg-[#FFFEFA] text-[#858174] shadow-sm transition-colors hover:bg-[#FFFEFA] hover:text-[#5285B8]"
      >
        <Compass size={15} strokeWidth={1.85} aria-hidden="true" />
        {counts.held > 0 && (
          <span className="absolute -top-1 -right-1 flex h-3.5 min-w-[14px] items-center justify-center rounded-full bg-[#5285B8] px-0.5 font-mono text-[8.5px] font-bold leading-none text-[#FFFEFA] tabular-nums">
            {counts.held > 9 ? "9+" : counts.held}
          </span>
        )}
      </button>
    </aside>
  );
}
