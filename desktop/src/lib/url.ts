const SAFE_LINK_PROTOCOLS = new Set([
  "http:",
  "https:",
  "slack:",
  "jetbrains:",
  "claude:",
  "terminal:",
]);

/**
 * Validate external/deep-link URLs before placing them in <a href>.
 * Prevents javascript:/data:/vbscript: execution when links are clicked directly.
 */
export function safeHref(url?: string | null): string | undefined {
  if (!url || typeof url !== "string") return undefined;
  const trimmed = url.trim();
  if (!trimmed) return undefined;
  try {
    const parsed = new URL(trimmed);
    return SAFE_LINK_PROTOCOLS.has(parsed.protocol.toLowerCase())
      ? trimmed
      : undefined;
  } catch {
    return undefined;
  }
}
