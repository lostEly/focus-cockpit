import type { EventSource } from "../types/cockpit";

export type SampleThemeId =
  | "nordic-paper"
  | "graphite-quiet"
  | "editorial-ledger";

export interface StatusTone {
  bg: string;
  border: string;
  text: string;
}

export interface SampleThemeConfig {
  id: SampleThemeId;
  optionNumber: 1 | 2 | 3;
  name: string;
  shortLabel: string;
  tagline: string;
  mode: "light" | "dark";
  cardVariant: "elevated" | "matte" | "borderless";
  sourceIconVariant: "soft-circle" | "tinted-circle" | "bare";
  effortVariant: "pill" | "inline";
  fontSans: string;
  fontMono: string;
  fontLabel: string;
  swatches: [string, string, string];
  designNotes: string;
  colors: {
    canvas: string;
    sidebar: string;
    header: string;
    card: string;
    cardHover: string;
    inset: string;
    pill: string;
    border: string;
    borderStrong: string;
    divider: string;
    primary: string;
    secondary: string;
    muted: string;
    link: string;
    linkHover: string;
    linkUnderline: string;
    titleUnderline: string;
    terminal: string;
    terminalUnderline: string;
    hoverBg: string;
    focus: StatusTone;
    warn: StatusTone;
    danger: StatusTone;
    ok: StatusTone;
    neutral: StatusTone;
    source: Record<EventSource, { fg: string; wash: string }>;
  };
  radius: {
    card: string;
    control: string;
    pill: string;
  };
  shadow: {
    card: string;
    popover: string;
    floatingBar: string;
  };
}

export const SAMPLE_THEMES: Record<SampleThemeId, SampleThemeConfig> = {
  "nordic-paper": {
    id: "nordic-paper",
    optionNumber: 1,
    name: "Nordic Paper",
    shortLabel: "Nordic Paper",
    tagline: "Daylight elevated cards on cool paper",
    mode: "light",
    cardVariant: "elevated",
    sourceIconVariant: "soft-circle",
    effortVariant: "pill",
    fontSans:
      '"Plus Jakarta Sans", -apple-system, BlinkMacSystemFont, sans-serif',
    fontMono: '"IBM Plex Mono", ui-monospace, SFMono-Regular, monospace',
    fontLabel: "Plus Jakarta Sans",
    swatches: ["#F5F6F8", "#FFFFFF", "#1D5FD6"],
    designNotes:
      "Cool daylight paper (#F5F6F8) with elevated white cards, whisper shadows, soft circular source icons, and classic blue underlined hyperlinks (#1D5FD6).",
    colors: {
      canvas: "#F5F6F8",
      sidebar: "#FAFBFD",
      header: "#FFFFFF",
      card: "#FFFFFF",
      cardHover: "#F8FAFC",
      inset: "#F1F3F7",
      pill: "#EEF1F6",
      border: "#E3E7EE",
      borderStrong: "#CBD3DF",
      divider: "#E8ECF2",
      primary: "#14181F",
      secondary: "#475262",
      muted: "#5A6577",
      link: "#1D5FD6",
      linkHover: "#1449AD",
      linkUnderline: "rgba(29, 95, 214, 0.34)",
      titleUnderline: "rgba(20, 24, 31, 0.22)",
      terminal: "#9A4D06",
      terminalUnderline: "rgba(154, 77, 6, 0.34)",
      hoverBg: "rgba(15, 23, 42, 0.05)",
      focus: {
        bg: "#EDF4FF",
        border: "#C3DAFE",
        text: "#174EB6",
      },
      warn: {
        bg: "#FEF6E6",
        border: "#F3D49A",
        text: "#9A4D06",
      },
      danger: {
        bg: "#FDEEEF",
        border: "#F6C3C7",
        text: "#A91D2A",
      },
      ok: {
        bg: "#EAF7EE",
        border: "#BCE3C8",
        text: "#166534",
      },
      neutral: {
        bg: "#EEF1F6",
        border: "#DFE4EC",
        text: "#475262",
      },
      source: {
        claude: { fg: "#9A4D06", wash: "#FEF3DE" },
        slack: { fg: "#9E2A7B", wash: "#FCEEF8" },
        github: { fg: "#2C3542", wash: "#EEF1F6" },
        jira: { fg: "#1D5FD6", wash: "#EDF4FF" },
        sentry: { fg: "#A91D2A", wash: "#FDEEEF" },
        gmail: { fg: "#B04614", wash: "#FDF1EB" },
        manual: { fg: "#166534", wash: "#EAF7EE" },
      },
    },
    radius: {
      card: "12px",
      control: "8px",
      pill: "999px",
    },
    shadow: {
      card: "0 1px 2px rgba(15, 23, 42, 0.04), 0 4px 14px rgba(15, 23, 42, 0.03)",
      popover:
        "0 8px 24px rgba(15, 23, 42, 0.10), 0 1px 3px rgba(15, 23, 42, 0.06)",
      floatingBar: "0 2px 10px rgba(15, 23, 42, 0.10)",
    },
  },

  "graphite-quiet": {
    id: "graphite-quiet",
    optionNumber: 2,
    name: "Graphite Quiet",
    shortLabel: "Graphite Quiet",
    tagline: "Calm matte charcoal with zero blue tint",
    mode: "dark",
    cardVariant: "matte",
    sourceIconVariant: "tinted-circle",
    effortVariant: "pill",
    fontSans: '"Manrope", -apple-system, BlinkMacSystemFont, sans-serif',
    fontMono: '"IBM Plex Mono", ui-monospace, SFMono-Regular, monospace',
    fontLabel: "Manrope",
    swatches: ["#18181A", "#232327", "#80BCFF"],
    designNotes:
      "True neutral matte charcoal (#18181A) with a 3-layer recognizability system: named source & destination chips, amber terminal links vs. two-tier web hyperlinks, distinct Slack/Jira/Claude/GitHub/Sentry hues, workstream tags & queue grouping.",
    colors: {
      canvas: "#18181A",
      sidebar: "#1B1B1E",
      header: "#1E1E21",
      card: "#232327",
      cardHover: "#29292E",
      inset: "#1B1B1E",
      pill: "#2B2B31",
      border: "#323238",
      borderStrong: "#43434B",
      divider: "#2C2C32",
      primary: "#F2F2F5",
      secondary: "#B9B9C3",
      muted: "#92929E",
      link: "#80BCFF",
      linkHover: "#A6D0FF",
      linkUnderline: "rgba(128, 188, 255, 0.38)",
      titleUnderline: "rgba(242, 242, 245, 0.24)",
      terminal: "#ECC078",
      terminalUnderline: "rgba(236, 192, 120, 0.36)",
      hoverBg: "rgba(255, 255, 255, 0.06)",
      focus: {
        bg: "rgba(128, 188, 255, 0.12)",
        border: "rgba(128, 188, 255, 0.28)",
        text: "#98C9FF",
      },
      warn: {
        bg: "rgba(229, 169, 82, 0.13)",
        border: "rgba(229, 169, 82, 0.28)",
        text: "#ECC078",
      },
      danger: {
        bg: "rgba(240, 124, 124, 0.13)",
        border: "rgba(240, 124, 124, 0.28)",
        text: "#F59B9B",
      },
      ok: {
        bg: "rgba(116, 198, 147, 0.13)",
        border: "rgba(116, 198, 147, 0.28)",
        text: "#8BD4A6",
      },
      neutral: {
        bg: "#2B2B31",
        border: "#3A3A42",
        text: "#C4C4CE",
      },
      source: {
        claude: { fg: "#ECC078", wash: "rgba(229, 169, 82, 0.14)" },
        slack: { fg: "#E3A7D2", wash: "rgba(227, 167, 210, 0.13)" },
        github: { fg: "#E4E4EA", wash: "rgba(228, 228, 234, 0.10)" },
        jira: { fg: "#80BCFF", wash: "rgba(128, 188, 255, 0.14)" },
        sentry: { fg: "#F59B9B", wash: "rgba(240, 124, 124, 0.14)" },
        gmail: { fg: "#F2B48C", wash: "rgba(242, 180, 140, 0.14)" },
        manual: { fg: "#8BD4A6", wash: "rgba(116, 198, 147, 0.14)" },
      },
    },
    radius: {
      card: "14px",
      control: "10px",
      pill: "999px",
    },
    shadow: {
      card: "inset 0 1px 0 rgba(255, 255, 255, 0.05), 0 2px 10px rgba(0, 0, 0, 0.24)",
      popover:
        "inset 0 1px 0 rgba(255, 255, 255, 0.06), 0 12px 32px rgba(0, 0, 0, 0.45)",
      floatingBar:
        "inset 0 1px 0 rgba(255, 255, 255, 0.06), 0 4px 12px rgba(0, 0, 0, 0.42)",
    },
  },

  "editorial-ledger": {
    id: "editorial-ledger",
    optionNumber: 3,
    name: "Editorial Ledger",
    shortLabel: "Editorial Ledger",
    tagline: "Pure white canvas with borderless tonal cards",
    mode: "light",
    cardVariant: "borderless",
    sourceIconVariant: "bare",
    effortVariant: "inline",
    fontSans:
      '"Instrument Sans", -apple-system, BlinkMacSystemFont, sans-serif',
    fontMono: '"IBM Plex Mono", ui-monospace, SFMono-Regular, monospace',
    fontLabel: "Instrument Sans",
    swatches: ["#FFFFFF", "#F6F7F9", "#0F62FE"],
    designNotes:
      "Pure white canvas (#FFFFFF), soft borderless tonal cards (#F6F7F9) with generous breathing room, zero drop shadows, bare crisp icons, and electric-blue underlined links (#0F62FE).",
    colors: {
      canvas: "#FFFFFF",
      sidebar: "#F9FAFB",
      header: "#FFFFFF",
      card: "#F6F7F9",
      cardHover: "#EFF1F5",
      inset: "#FFFFFF",
      pill: "#ECEFF4",
      border: "transparent",
      borderStrong: "#D6DBE4",
      divider: "#E9ECF1",
      primary: "#111317",
      secondary: "#49505C",
      muted: "#5A6270",
      link: "#0F62FE",
      linkHover: "#0043CE",
      linkUnderline: "rgba(15, 98, 254, 0.30)",
      titleUnderline: "rgba(17, 19, 23, 0.22)",
      terminal: "#944A07",
      terminalUnderline: "rgba(148, 74, 7, 0.32)",
      hoverBg: "rgba(17, 19, 23, 0.05)",
      focus: {
        bg: "#EBF2FF",
        border: "transparent",
        text: "#0B50D0",
      },
      warn: {
        bg: "#FDF2DF",
        border: "transparent",
        text: "#944A07",
      },
      danger: {
        bg: "#FDECEE",
        border: "transparent",
        text: "#B41D2B",
      },
      ok: {
        bg: "#E8F6EC",
        border: "transparent",
        text: "#156233",
      },
      neutral: {
        bg: "#ECEFF4",
        border: "transparent",
        text: "#49505C",
      },
      source: {
        claude: { fg: "#944A07", wash: "transparent" },
        slack: { fg: "#9E2A7B", wash: "transparent" },
        github: { fg: "#232832", wash: "transparent" },
        jira: { fg: "#0F62FE", wash: "transparent" },
        sentry: { fg: "#B41D2B", wash: "transparent" },
        gmail: { fg: "#A84316", wash: "transparent" },
        manual: { fg: "#156233", wash: "transparent" },
      },
    },
    radius: {
      card: "16px",
      control: "10px",
      pill: "999px",
    },
    shadow: {
      card: "none",
      popover: "0 10px 30px rgba(17, 19, 23, 0.12)",
      floatingBar: "0 4px 12px rgba(17, 19, 23, 0.10)",
    },
  },
};

export const SAMPLE_THEME_LIST: SampleThemeConfig[] = [
  SAMPLE_THEMES["nordic-paper"],
  SAMPLE_THEMES["graphite-quiet"],
  SAMPLE_THEMES["editorial-ledger"],
];

export function resolveThemeIdFromLocation(
  value?: string | null,
): SampleThemeId {
  if (!value) return "graphite-quiet";
  const normalized = value.toLowerCase().trim();
  if (normalized === "1" || normalized === "nordic-paper") {
    return "nordic-paper";
  }
  if (normalized === "3" || normalized === "editorial-ledger") {
    return "editorial-ledger";
  }
  return "graphite-quiet";
}
