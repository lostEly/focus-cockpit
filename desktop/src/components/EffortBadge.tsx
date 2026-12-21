import type { EffortBucket } from "../types/cockpit";

interface EffortMeta {
  label: string;
  className: string;
  inlineClassName: string;
  title: string;
}

const EFFORT_META: Record<EffortBucket, EffortMeta> = {
  MICRO_2M: {
    label: "~2m",
    title: "Micro task (~2 minutes)",
    className: "bg-[#DCEEE1] text-[#2B5A3B]",
    inlineClassName: "text-[#858174]",
  },
  SHORT_15M: {
    label: "~15m",
    title: "Short task (~15 minutes)",
    className: "bg-[#E3EEF8] text-[#2D5B8A]",
    inlineClassName: "text-[#858174]",
  },
  DEEP_30M_PLUS: {
    label: "~30m+",
    title: "Deep work (30+ minutes)",
    className: "bg-[#F6E6BD] text-[#594110]",
    inlineClassName: "text-[#858174]",
  },
};

export interface EffortBadgeProps {
  bucket: EffortBucket;
  variant?: "badge" | "inline";
  className?: string;
}

export function EffortBadge({
  bucket,
  variant = "badge",
  className = "",
}: EffortBadgeProps) {
  const meta = EFFORT_META[bucket] ?? EFFORT_META.SHORT_15M;

  if (variant === "inline") {
    return (
      <span
        title={meta.title}
        className={`inline-flex items-center text-[12px] font-normal leading-none tabular-nums shrink-0 ${meta.inlineClassName} ${className}`}
      >
        {meta.label}
      </span>
    );
  }

  return (
    <span
      title={meta.title}
      className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-medium leading-none tracking-tight tabular-nums shrink-0 ${meta.className} ${className}`}
    >
      {meta.label}
    </span>
  );
}
