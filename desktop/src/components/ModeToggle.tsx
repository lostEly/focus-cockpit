import { Focus, Layers } from "lucide-react";
import type { OperatingMode } from "../types/cockpit";

export interface ModeToggleProps {
  mode: OperatingMode;
  onChange: (mode: OperatingMode) => void;
  disabled?: boolean;
  size?: "sm" | "md";
  className?: string;
}

const MODES: Array<{
  value: OperatingMode;
  label: string;
  activeClass: string;
  icon: typeof Focus;
  title: string;
}> = [
  {
    value: "FOCUS",
    label: "FOCUS",
    title: "Focus mode — holds low-urgency asks so deep work stays uninterrupted",
    activeClass:
      "bg-[#E3EEF8] text-[#2D5B8A] shadow-[0_1px_2px_rgba(82,133,184,0.14)]",
    icon: Focus,
  },
  {
    value: "TRIAGE",
    label: "TRIAGE",
    title: "Triage mode — boosts quick ~2m and ~15m asks between meetings",
    activeClass:
      "bg-[#F4D98E] text-[#292820] shadow-[0_1px_2px_rgba(221,175,69,0.2)]",
    icon: Layers,
  },
];

export function ModeToggle({
  mode,
  onChange,
  disabled = false,
  size = "sm",
  className = "",
}: ModeToggleProps) {
  const paddingClass =
    size === "sm" ? "px-2.5 py-1.5 text-[11px]" : "px-3 py-1.5 text-[12px]";

  return (
    <div
      role="group"
      aria-label="Operating mode"
      className={`inline-flex items-center rounded-full border border-[#E8E1D2] bg-[#FFFEFA] p-0.5 ${className}`}
    >
      {MODES.map((option) => {
        const isActive = mode === option.value;
        const Icon = option.icon;
        return (
          <button
            key={option.value}
            type="button"
            disabled={disabled}
            aria-pressed={isActive}
            title={option.title}
            onClick={() => {
              if (!isActive) onChange(option.value);
            }}
            className={`inline-flex items-center justify-center gap-1.5 rounded-full font-semibold leading-none transition-colors disabled:opacity-40 disabled:pointer-events-none ${paddingClass} ${
              isActive
                ? option.activeClass
                : "text-[#858174] hover:text-[#292820]"
            }`}
          >
            <Icon
              size={size === "sm" ? 13 : 14}
              strokeWidth={1.75}
              aria-hidden="true"
            />
            <span>{option.label}</span>
          </button>
        );
      })}
    </div>
  );
}
