import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import {
  ArrowUpRight,
  Clock,
  Flame,
  Focus,
  GitPullRequest,
  Layers,
  Mail,
  MessageSquare,
  PenLine,
  SquareKanban,
  Terminal,
  Timer,
  type LucideIcon,
} from "lucide-react";
import type {
  AttentionItemDTO,
  EffortBucket,
  EventSource,
  OperatingMode,
  ScoreBreakdown,
  SnoozePreset,
} from "../../types/cockpit";
import type { SampleThemeConfig } from "../themes";

const SOURCE_CONFIG: Record<
  EventSource,
  { label: string; icon: LucideIcon }
> = {
  claude: { label: "Claude", icon: Terminal },
  slack: { label: "Slack", icon: MessageSquare },
  github: { label: "GitHub", icon: GitPullRequest },
  jira: { label: "Jira", icon: SquareKanban },
  sentry: { label: "Sentry", icon: Flame },
  gmail: { label: "Gmail", icon: Mail },
  manual: { label: "Note", icon: PenLine },
};

export function getSampleSourceLabel(source: EventSource): string {
  return SOURCE_CONFIG[source]?.label ?? source;
}

export function formatTerminalLabel(target?: string | null): string {
  if (!target) return "Terminal";
  const lower = target.toLowerCase();
  if (lower.includes("iterm")) return "iTerm";
  if (lower.includes("vscode") || lower.includes("code")) return "VS Code";
  if (lower.includes("warp")) return "Warp";
  if (lower.includes("kitty")) return "Kitty";
  if (lower.includes("tmux")) return "tmux";
  return target;
}

export function buildTerminalHref(
  target?: string | null,
  cwd?: string | null,
): string {
  const host = encodeURIComponent(target || "terminal");
  const query = cwd ? `?cwd=${encodeURIComponent(cwd)}` : "";
  return `terminal://${host}${query}`;
}

export function shortSourceContext(
  item: Pick<AttentionItemDTO, "source" | "channel_or_context">,
  terminalLabel?: string | null,
): string | null {
  if (item.source === "claude") {
    return terminalLabel || "Terminal";
  }
  const raw = item.channel_or_context?.trim();
  if (!raw) return null;
  if (item.source === "github") {
    const hashMatch = /#(\d+)/.exec(raw);
    if (hashMatch) return `#${hashMatch[1]}`;
  }
  if (item.source === "jira") {
    return raw;
  }
  return raw.length > 20 ? `${raw.slice(0, 19)}…` : raw;
}

export interface HyperlinkTextProps {
  href?: string | null;
  children: ReactNode;
  label?: string;
  onOpenLink: (href: string, label?: string) => void;
  variant?: "title" | "inline" | "code";
  tier?: "primary" | "reference";
  linkKind?: "external" | "terminal";
  className?: string;
  iconSize?: number;
  showExternalIcon?: boolean;
  title?: string;
}

export function HyperlinkText({
  href,
  children,
  label,
  onOpenLink,
  variant = "inline",
  tier = "primary",
  linkKind = "external",
  className = "",
  iconSize = 12,
  showExternalIcon = true,
  title,
}: HyperlinkTextProps) {
  if (!href) {
    return (
      <span className={className} title={title}>
        {children}
      </span>
    );
  }

  const isTerminal = linkKind === "terminal";
  const linkClass = isTerminal
    ? "sample-terminal-link"
    : tier === "reference"
      ? "sample-hyperlink"
      : "sample-title-link";

  const weightClass =
    variant === "title"
      ? "font-semibold"
      : variant === "code"
        ? "font-medium tabular-nums"
        : "font-medium";

  return (
    <a
      href={href}
      target={isTerminal ? undefined : "_blank"}
      rel={isTerminal ? undefined : "noreferrer"}
      title={title ?? href}
      onClick={(e) => {
        e.preventDefault();
        e.stopPropagation();
        onOpenLink(href, label);
      }}
      className={`${linkClass} group/link inline items-baseline ${weightClass} ${className}`}
    >
      <span>{children}</span>
      {showExternalIcon ? (
        isTerminal ? (
          <Terminal
            size={iconSize}
            strokeWidth={2}
            aria-hidden="true"
            className="ml-1 inline-block -translate-y-[1px] opacity-70 transition-opacity duration-150 group-hover/link:opacity-100"
          />
        ) : (
          <ArrowUpRight
            size={iconSize}
            strokeWidth={2}
            aria-hidden="true"
            className="ml-0.5 inline-block -translate-y-[1px] opacity-55 transition-transform duration-150 group-hover/link:translate-x-[1px] group-hover/link:-translate-y-[2px] group-hover/link:opacity-100"
          />
        )
      ) : null}
    </a>
  );
}

export interface SampleSourceIconProps {
  source: EventSource;
  theme: SampleThemeConfig;
  size?: number;
  showLabel?: boolean;
  className?: string;
}

export function SampleSourceIcon({
  source,
  theme,
  size = 13,
  showLabel = false,
  className = "",
}: SampleSourceIconProps) {
  const cfg = SOURCE_CONFIG[source] ?? SOURCE_CONFIG.manual;
  const Icon = cfg.icon;
  const palette = theme.colors.source[source] ?? theme.colors.source.manual;
  const isBare = theme.sourceIconVariant === "bare";

  const containerSize = Math.max(20, size + 9);

  return (
    <span
      className={`inline-flex shrink-0 items-center gap-1.5 ${className}`}
      title={showLabel ? undefined : cfg.label}
      aria-label={showLabel ? undefined : cfg.label}
    >
      {isBare ? (
        <Icon
          size={size}
          strokeWidth={1.85}
          style={{ color: palette.fg }}
          aria-hidden="true"
        />
      ) : (
        <span
          className="inline-flex shrink-0 items-center justify-center rounded-full"
          style={{
            width: `${containerSize}px`,
            height: `${containerSize}px`,
            backgroundColor: palette.wash,
            color: palette.fg,
          }}
        >
          <Icon size={size} strokeWidth={1.85} aria-hidden="true" />
        </span>
      )}
      {showLabel ? (
        <span
          className="text-[12px] font-medium leading-none"
          style={{ color: theme.colors.secondary }}
        >
          {cfg.label}
        </span>
      ) : null}
    </span>
  );
}

export interface SourceTagProps {
  source: EventSource;
  theme: SampleThemeConfig;
  context?: string | null;
  size?: "sm" | "md";
  className?: string;
}

export function SourceTag({
  source,
  theme,
  context,
  size = "sm",
  className = "",
}: SourceTagProps) {
  const cfg = SOURCE_CONFIG[source] ?? SOURCE_CONFIG.manual;
  const Icon = cfg.icon;
  const palette = theme.colors.source[source] ?? theme.colors.source.manual;
  const isBare = theme.sourceIconVariant === "bare";

  return (
    <span
      className={`inline-flex max-w-full shrink-0 items-center gap-1.5 leading-none ${
        size === "sm" ? "px-2 py-1 text-[10.5px]" : "px-2.5 py-1 text-[11.5px]"
      } ${className}`}
      style={{
        backgroundColor: isBare ? theme.colors.pill : palette.wash,
        color: palette.fg,
        borderRadius: theme.radius.pill,
      }}
    >
      <Icon
        size={size === "sm" ? 11 : 12}
        strokeWidth={2}
        className="shrink-0"
        aria-hidden="true"
      />
      <span className="shrink-0 font-semibold">{cfg.label}</span>
      {context ? (
        <>
          <span
            aria-hidden="true"
            className="h-2.5 w-px shrink-0 opacity-25"
            style={{ backgroundColor: "currentColor" }}
          />
          <span
            className="max-w-[118px] truncate font-normal opacity-90"
            style={{ color: theme.colors.secondary }}
          >
            {context}
          </span>
        </>
      ) : null}
    </span>
  );
}

export interface WorkstreamTagProps {
  label: string;
  tone?: "focus" | "danger" | "warn" | "neutral";
  theme: SampleThemeConfig;
  active?: boolean;
  onSelect?: () => void;
  className?: string;
}

export function WorkstreamTag({
  label,
  tone = "neutral",
  theme,
  active = false,
  onSelect,
  className = "",
}: WorkstreamTagProps) {
  const dotColor =
    tone === "focus"
      ? theme.colors.link
      : tone === "danger"
        ? theme.colors.danger.text
        : tone === "warn"
          ? theme.colors.warn.text
          : theme.colors.muted;

  const baseStyle = {
    backgroundColor: active ? theme.colors.focus.bg : theme.colors.inset,
    border:
      theme.cardVariant === "borderless"
        ? "none"
        : `1px solid ${active ? theme.colors.focus.border : theme.colors.border}`,
    color: active ? theme.colors.focus.text : theme.colors.secondary,
    borderRadius: "6px",
  };

  if (onSelect) {
    return (
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          onSelect();
        }}
        title={`Highlight workstream ${label}`}
        className={`sample-hover-bg inline-flex max-w-[140px] shrink-0 items-center gap-1.5 px-1.5 py-0.5 text-[10.5px] font-medium leading-none tabular-nums ${className}`}
        style={baseStyle}
      >
        <span
          aria-hidden="true"
          className="h-1.5 w-1.5 shrink-0 rounded-full"
          style={{ backgroundColor: dotColor }}
        />
        <span className="truncate">{label}</span>
      </button>
    );
  }

  return (
    <span
      className={`inline-flex max-w-[140px] shrink-0 items-center gap-1.5 px-1.5 py-0.5 text-[10.5px] font-medium leading-none tabular-nums ${className}`}
      style={baseStyle}
    >
      <span
        aria-hidden="true"
        className="h-1.5 w-1.5 shrink-0 rounded-full"
        style={{ backgroundColor: dotColor }}
      />
      <span className="truncate">{label}</span>
    </span>
  );
}

function formatScoreTitle(
  score: number,
  breakdown?: ScoreBreakdown | null,
): string {
  if (!breakdown) return `Priority score: ${Math.round(score)}`;
  const fmt = (n: number) => (n >= 0 ? `+${Math.round(n)}` : `${Math.round(n)}`);
  return [
    `Priority score breakdown`,
    `Base: ${Math.round(breakdown.base)}`,
    `Urgency: ${fmt(breakdown.urgency)}`,
    `Aging: ${fmt(breakdown.aging)}`,
    `Affinity: ${fmt(breakdown.affinity)}`,
    `Mode: ${fmt(breakdown.mode)}`,
    `Total: ${Math.round(breakdown.total)}`,
  ].join("\n");
}

export interface ScoreChipProps {
  score: number;
  breakdown?: ScoreBreakdown | null;
  theme: SampleThemeConfig;
}

export function ScoreChip({ score, breakdown, theme }: ScoreChipProps) {
  const display = Math.round(breakdown?.total ?? score);
  return (
    <span
      title={formatScoreTitle(score, breakdown)}
      className="inline-flex shrink-0 items-center px-1.5 py-0.5 text-[10px] font-medium leading-none tabular-nums"
      style={{
        backgroundColor: theme.colors.inset,
        color: theme.colors.muted,
        border:
          theme.cardVariant === "borderless"
            ? "none"
            : `1px solid ${theme.colors.border}`,
        borderRadius: "5px",
      }}
    >
      {display}
    </span>
  );
}

const EFFORT_META: Record<
  EffortBucket,
  { label: string; title: string; toneKey: "ok" | "focus" | "warn" }
> = {
  MICRO_2M: { label: "~2m", title: "Quick (~2 minutes)", toneKey: "ok" },
  SHORT_15M: { label: "~15m", title: "Short (~15 minutes)", toneKey: "focus" },
  DEEP_30M_PLUS: {
    label: "~30m+",
    title: "Deep work (30+ minutes)",
    toneKey: "warn",
  },
};

export interface SampleEffortTagProps {
  bucket: EffortBucket;
  theme: SampleThemeConfig;
  className?: string;
}

export function SampleEffortTag({
  bucket,
  theme,
  className = "",
}: SampleEffortTagProps) {
  const meta = EFFORT_META[bucket] ?? EFFORT_META.SHORT_15M;
  const tone = theme.colors[meta.toneKey];

  if (theme.effortVariant === "inline") {
    return (
      <span
        title={meta.title}
        className={`inline-flex shrink-0 items-center gap-1 text-[11px] font-medium leading-none tabular-nums ${className}`}
        style={{ color: tone.text }}
      >
        <Timer size={11} strokeWidth={1.9} aria-hidden="true" />
        <span>{meta.label}</span>
      </span>
    );
  }

  return (
    <span
      title={meta.title}
      className={`inline-flex shrink-0 items-center gap-1 px-1.5 py-0.5 text-[10.5px] font-medium leading-none tabular-nums ${className}`}
      style={{
        backgroundColor: tone.bg,
        borderColor: tone.border,
        borderWidth: "1px",
        borderStyle: "solid",
        color: tone.text,
        borderRadius: theme.radius.pill,
      }}
    >
      <Timer size={10} strokeWidth={1.9} aria-hidden="true" />
      <span>{meta.label}</span>
    </span>
  );
}

export interface SampleModeToggleProps {
  mode: OperatingMode;
  theme: SampleThemeConfig;
  onChange: (mode: OperatingMode) => void;
  size?: "sm" | "md";
  fullWidth?: boolean;
}

export function SampleModeToggle({
  mode,
  theme,
  onChange,
  size = "sm",
  fullWidth = false,
}: SampleModeToggleProps) {
  const options: Array<{
    value: OperatingMode;
    label: string;
    icon: LucideIcon;
    toneKey: "focus" | "warn";
    title: string;
  }> = [
    {
      value: "FOCUS",
      label: "Focus",
      icon: Focus,
      toneKey: "focus",
      title: "Focus mode — holds low-urgency asks so deep work stays quiet",
    },
    {
      value: "TRIAGE",
      label: "Triage",
      icon: Layers,
      toneKey: "warn",
      title: "Triage mode — brings quick asks forward between blocks",
    },
  ];

  const isBorderless = theme.cardVariant === "borderless";

  return (
    <div
      role="group"
      aria-label="Operating mode"
      className={`inline-flex items-center p-0.5 ${fullWidth ? "w-full" : ""}`}
      style={{
        backgroundColor: isBorderless ? theme.colors.pill : theme.colors.inset,
        border: isBorderless ? "none" : `1px solid ${theme.colors.border}`,
        borderRadius: theme.radius.control,
      }}
    >
      {options.map((opt) => {
        const active = mode === opt.value;
        const Icon = opt.icon;
        const tone = theme.colors[opt.toneKey];

        return (
          <button
            key={opt.value}
            type="button"
            aria-pressed={active}
            title={opt.title}
            onClick={() => {
              if (!active) onChange(opt.value);
            }}
            className={`inline-flex items-center justify-center gap-1.5 font-medium leading-none transition-colors ${
              fullWidth ? "flex-1" : ""
            } ${
              size === "sm"
                ? "px-2.5 py-1.5 text-[11.5px]"
                : "px-3 py-1.5 text-[12px]"
            }`}
            style={{
              borderRadius: `calc(${theme.radius.control} - 2px)`,
              backgroundColor: active
                ? isBorderless
                  ? theme.colors.canvas
                  : theme.colors.card
                : "transparent",
              color: active ? tone.text : theme.colors.muted,
              boxShadow:
                active && theme.mode === "light"
                  ? "0 1px 2px rgba(15, 23, 42, 0.08)"
                  : "none",
            }}
          >
            <Icon size={size === "sm" ? 12 : 13} strokeWidth={2} aria-hidden="true" />
            <span>{opt.label}</span>
          </button>
        );
      })}
    </div>
  );
}

const SNOOZE_PRESETS: Array<{ preset: SnoozePreset; label: string; hint: string }> = [
  { preset: "30m", label: "30m", hint: "Later today" },
  { preset: "2h", label: "2h", hint: "Next block" },
  { preset: "tomorrow", label: "Tomorrow", hint: "9:00 AM" },
];

export interface SampleSnoozeMenuProps {
  theme: SampleThemeConfig;
  onSnooze: (preset: SnoozePreset) => void;
  compact?: boolean;
  align?: "left" | "right";
}

export function SampleSnoozeMenu({
  theme,
  onSnooze,
  compact = true,
  align = "right",
}: SampleSnoozeMenuProps) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const menuId = useId();

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        setOpen(false);
      }
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  return (
    <div ref={rootRef} className="relative inline-flex">
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        aria-label="Snooze item"
        title="Snooze"
        onClick={(e) => {
          e.stopPropagation();
          setOpen((prev) => !prev);
        }}
        className={`sample-hover-bg inline-flex items-center justify-center gap-1 font-medium transition-colors ${
          compact ? "h-6 w-6" : "h-7 px-2.5 text-[11.5px]"
        }`}
        style={{
          color: open ? theme.colors.primary : theme.colors.secondary,
          backgroundColor: open ? theme.colors.pill : "transparent",
          borderRadius: theme.radius.control,
        }}
      >
        <Clock size={12.5} strokeWidth={1.85} aria-hidden="true" />
        {!compact ? <span>Snooze</span> : null}
      </button>

      {open ? (
        <div
          id={menuId}
          role="menu"
          aria-label="Snooze presets"
          className={`absolute top-full z-50 mt-1 min-w-[144px] p-1 ${
            align === "right" ? "right-0" : "left-0"
          }`}
          style={{
            backgroundColor:
              theme.cardVariant === "borderless"
                ? theme.colors.canvas
                : theme.colors.card,
            border: `1px solid ${theme.colors.borderStrong}`,
            borderRadius: theme.radius.control,
            boxShadow: theme.shadow.popover,
          }}
        >
          {SNOOZE_PRESETS.map((opt) => (
            <button
              key={opt.preset}
              type="button"
              role="menuitem"
              onClick={(e) => {
                e.stopPropagation();
                setOpen(false);
                onSnooze(opt.preset);
              }}
              className="sample-hover-bg flex w-full items-center justify-between gap-3 px-2.5 py-1.5 text-left text-[12px] transition-colors"
              style={{
                color: theme.colors.primary,
                borderRadius: `calc(${theme.radius.control} - 2px)`,
              }}
            >
              <span className="font-medium tabular-nums">{opt.label}</span>
              <span className="text-[11px]" style={{ color: theme.colors.muted }}>
                {opt.hint}
              </span>
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
