import { useEffect, useId, useRef, useState } from "react";
import { Clock } from "lucide-react";
import type { SnoozePreset } from "../types/cockpit";

const SNOOZE_OPTIONS: Array<{ preset: SnoozePreset; label: string; hint: string }> = [
  { preset: "30m", label: "30m", hint: "Later today" },
  { preset: "2h", label: "2h", hint: "Next block" },
  { preset: "tomorrow", label: "Tomorrow", hint: "9:00 AM" },
];

export interface SnoozeMenuProps {
  onSnooze: (preset: SnoozePreset) => void;
  disabled?: boolean;
  compact?: boolean;
  align?: "left" | "right";
  className?: string;
}

export function SnoozeMenu({
  onSnooze,
  disabled = false,
  compact = true,
  align = "right",
  className = "",
}: SnoozeMenuProps) {
  const [open, setOpen] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuId = useId();

  useEffect(() => {
    if (!open) return;

    const handlePointerDown = (event: PointerEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(event.target as Node)
      ) {
        setOpen(false);
      }
    };

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        setOpen(false);
        triggerRef.current?.focus();
      }
    };

    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [open]);

  return (
    <div
      ref={containerRef}
      className={`relative inline-flex ${className}`}
      onClick={(e) => e.stopPropagation()}
    >
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        aria-label="Snooze item"
        title="Snooze"
        onClick={(e) => {
          e.stopPropagation();
          setOpen((prev) => !prev);
        }}
        className={`inline-flex items-center justify-center gap-1.5 rounded-[6px] text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820] disabled:opacity-40 disabled:pointer-events-none ${
          compact ? "h-7 w-7 p-0" : "h-7 px-2.5 text-[12px] font-medium"
        } ${open ? "bg-[#EFEADF] text-[#292820]" : ""}`}
      >
        <Clock size={14} strokeWidth={1.75} aria-hidden="true" />
        {!compact ? <span>Snooze</span> : null}
      </button>

      {open ? (
        <div
          id={menuId}
          role="menu"
          aria-label="Snooze presets"
          className={`absolute top-full mt-1 z-50 min-w-[152px] rounded-[12px] border border-[#E8E1D2] bg-[#FFFEFA] p-1 shadow-[0_8px_24px_rgba(41,40,32,0.10)] ${
            align === "right" ? "right-0" : "left-0"
          }`}
        >
          {SNOOZE_OPTIONS.map((option) => (
            <button
              key={option.preset}
              type="button"
              role="menuitem"
              onClick={(e) => {
                e.stopPropagation();
                setOpen(false);
                onSnooze(option.preset);
              }}
              className="flex w-full items-center justify-between gap-3 rounded-[8px] px-2.5 py-1.5 text-left text-[12px] text-[#292820] transition-colors hover:bg-[#F3EFE3]"
            >
              <span className="font-medium tabular-nums">{option.label}</span>
              <span className="text-[11px] text-[#858174]">{option.hint}</span>
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
