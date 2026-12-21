import {
  AlertTriangle,
  GitPullRequest,
  Layers,
  Mail,
  MessageSquare,
  PenLine,
  Terminal,
  type LucideIcon,
} from "lucide-react";
import type { EventSource } from "../types/cockpit";

interface SourceMeta {
  label: string;
  icon: LucideIcon;
  colorClass: string;
}

const SOURCE_META: Record<EventSource, SourceMeta> = {
  claude: {
    label: "Claude",
    icon: Terminal,
    colorClass: "text-[#B88922]",
  },
  slack: {
    label: "Slack",
    icon: MessageSquare,
    colorClass: "text-[#4A473D]",
  },
  github: {
    label: "GitHub",
    icon: GitPullRequest,
    colorClass: "text-[#292820]",
  },
  jira: {
    label: "Jira",
    icon: Layers,
    colorClass: "text-[#5285B8]",
  },
  sentry: {
    label: "Sentry",
    icon: AlertTriangle,
    colorClass: "text-[#C95B48]",
  },
  gmail: {
    label: "Gmail",
    icon: Mail,
    colorClass: "text-[#C46B3B]",
  },
  manual: {
    label: "Capture",
    icon: PenLine,
    colorClass: "text-[#4E8361]",
  },
};

export function getSourceLabel(source: EventSource): string {
  return SOURCE_META[source]?.label ?? source;
}

export interface SourceIconProps {
  source: EventSource;
  size?: number;
  showLabel?: boolean;
  className?: string;
}

export function SourceIcon({
  source,
  size = 16,
  showLabel = false,
  className = "",
}: SourceIconProps) {
  const meta = SOURCE_META[source] ?? SOURCE_META.manual;
  const Icon = meta.icon;

  return (
    <span
      className={`inline-flex items-center gap-1.5 shrink-0 ${className}`}
      title={showLabel ? undefined : meta.label}
      aria-label={showLabel ? undefined : meta.label}
    >
      <Icon
        size={size}
        strokeWidth={1.75}
        className={`shrink-0 ${meta.colorClass}`}
        aria-hidden="true"
      />
      {showLabel ? (
        <span className="text-[12px] font-medium text-[#858174] leading-none">
          {meta.label}
        </span>
      ) : null}
    </span>
  );
}
