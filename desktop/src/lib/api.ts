import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  CockpitActions,
  CockpitStateSnapshot,
  HealthResponse,
  ItemPatchPayload,
  JumpPayload,
  ManualIngestPayload,
  OperatingMode,
  SearchResponse,
  SnoozePreset,
  WorkstreamPatchPayload,
} from "../types/cockpit";

const RAW_BASE_URL =
  import.meta.env.VITE_DAEMON_URL || "http://127.0.0.1:7777";

export const DAEMON_BASE_URL = RAW_BASE_URL.replace(/\/+$/, "");

function deriveWsUrl(baseUrl: string): string {
  const wsBase = baseUrl.startsWith("https://")
    ? `wss://${baseUrl.slice("https://".length)}`
    : baseUrl.startsWith("http://")
      ? `ws://${baseUrl.slice("http://".length)}`
      : `ws://${baseUrl}`;
  return `${wsBase}/ws/state`;
}

export class DaemonApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(`Daemon request failed (${status}): ${detail}`);
    this.name = "DaemonApiError";
    this.status = status;
    this.detail = detail;
  }
}

async function apiFetch<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(`${DAEMON_BASE_URL}${path}`, {
    ...options,
    headers,
  });

  if (!response.ok) {
    let detail = response.statusText || "Unknown error";
    try {
      const contentType = response.headers.get("content-type") ?? "";
      if (contentType.includes("application/json")) {
        const body = (await response.json()) as {
          detail?: string;
          error?: string;
          message?: string;
        };
        detail = body.detail || body.error || body.message || detail;
      } else {
        const text = await response.text();
        if (text) detail = text;
      }
    } catch {
      // Keep statusText fallback when error body cannot be parsed.
    }
    throw new DaemonApiError(response.status, detail);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const contentType = response.headers.get("content-type") ?? "";
  if (!contentType.includes("application/json")) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

function isStateSnapshot(value: unknown): value is CockpitStateSnapshot {
  if (!value || typeof value !== "object") return false;
  const candidate = value as Record<string, unknown>;
  return (
    (candidate.operating_mode === "FOCUS" ||
      candidate.operating_mode === "TRIAGE") &&
    Array.isArray(candidate.up_next) &&
    Array.isArray(candidate.claude_sessions) &&
    Array.isArray(candidate.workstreams)
  );
}

export async function fetchHealth(): Promise<HealthResponse> {
  return apiFetch<HealthResponse>("/api/health");
}

export async function fetchState(): Promise<CockpitStateSnapshot> {
  return apiFetch<CockpitStateSnapshot>("/api/state");
}

export async function setOperatingMode(
  mode: OperatingMode,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch("/api/mode", {
    method: "POST",
    body: JSON.stringify({ mode }),
  });
}

export async function ingestManual(
  payload: ManualIngestPayload | string,
): Promise<CockpitStateSnapshot | unknown> {
  const body: ManualIngestPayload =
    typeof payload === "string" ? { text: payload } : payload;
  return apiFetch("/api/ingest/manual", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function resolveItem(
  itemId: string,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch(`/api/items/${encodeURIComponent(itemId)}/resolve`, {
    method: "POST",
  });
}

export async function snoozeItem(
  itemId: string,
  preset: SnoozePreset,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch(`/api/items/${encodeURIComponent(itemId)}/snooze`, {
    method: "POST",
    body: JSON.stringify({ preset }),
  });
}

export async function markWaitingItem(
  itemId: string,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch(`/api/items/${encodeURIComponent(itemId)}/waiting`, {
    method: "POST",
  });
}

export async function reopenItem(
  itemId: string,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch(`/api/items/${encodeURIComponent(itemId)}/reopen`, {
    method: "POST",
  });
}

export async function markNotNoise(
  itemId: string,
  note?: string,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch(`/api/items/${encodeURIComponent(itemId)}/not-noise`, {
    method: "POST",
    body: JSON.stringify(note ? { note } : {}),
  });
}

export async function pinItemFocus(
  itemId: string,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch(`/api/items/${encodeURIComponent(itemId)}/pin-focus`, {
    method: "POST",
  });
}

export async function triggerPrecheck(
  itemId: string,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch(`/api/items/${encodeURIComponent(itemId)}/precheck`, {
    method: "POST",
  });
}

export async function pinWorkstream(
  workstreamId: string,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch(
    `/api/workstreams/${encodeURIComponent(workstreamId)}/pin`,
    { method: "POST" },
  );
}

export async function resolveWorkstream(
  workstreamId: string,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch(
    `/api/workstreams/${encodeURIComponent(workstreamId)}/resolve`,
    { method: "POST" },
  );
}

export async function updateWorkstream(
  workstreamId: string,
  patch: WorkstreamPatchPayload,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch(`/api/workstreams/${encodeURIComponent(workstreamId)}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

export async function updateItem(
  itemId: string,
  patch: ItemPatchPayload,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch(`/api/items/${encodeURIComponent(itemId)}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
}

export async function completeSession(
  sessionId: string,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}/complete`, {
    method: "POST",
  });
}

export async function dismissSession(
  sessionId: string,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
}

export async function triggerJump(payload: JumpPayload): Promise<unknown> {
  return apiFetch("/api/jump", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function searchCockpit(query: string): Promise<SearchResponse> {
  const params = new URLSearchParams({ q: query });
  return apiFetch<SearchResponse>(`/api/search?${params.toString()}`);
}

export async function deleteFeedbackRule(
  ruleId: string,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch(`/api/feedback/${encodeURIComponent(ruleId)}`, {
    method: "DELETE",
  });
}

export async function updatePriorityPeople(
  priority_people: string[],
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch("/api/profile/priority-people", {
    method: "PUT",
    body: JSON.stringify({ priority_people }),
  });
}

export async function updateOnDutyMode(
  mode: "auto" | "on" | "off",
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch("/api/profile/on-duty", {
    method: "PUT",
    body: JSON.stringify({ mode }),
  });
}

export async function triggerSync(
  source?: string,
): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch("/api/sync", {
    method: "POST",
    body: JSON.stringify(source ? { source } : {}),
  });
}

export async function seedDemo(): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch("/api/demo/seed", { method: "POST" });
}

export async function resetDemo(): Promise<CockpitStateSnapshot | unknown> {
  return apiFetch("/api/demo/reset", { method: "POST" });
}

export function formatRelativeAge(isoDate?: string | null): string {
  if (!isoDate) return "";
  const timestamp = Date.parse(isoDate);
  if (Number.isNaN(timestamp)) return "";

  const diffSeconds = Math.floor((Date.now() - timestamp) / 1000);
  if (diffSeconds < 60) return "now";

  const diffMinutes = Math.floor(diffSeconds / 60);
  if (diffMinutes < 60) return `${diffMinutes}m`;

  const diffHours = Math.floor(diffMinutes / 60);
  if (diffHours < 24) return `${diffHours}h`;

  const diffDays = Math.floor(diffHours / 24);
  if (diffDays < 30) return `${diffDays}d`;

  const diffMonths = Math.floor(diffDays / 30);
  if (diffMonths < 12) return `${diffMonths}mo`;

  const diffYears = Math.floor(diffDays / 365);
  return `${diffYears}y`;
}

export interface UseCockpitStateResult {
  state: CockpitStateSnapshot | null;
  connected: boolean;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  actions: CockpitActions;
}

const WS_INITIAL_BACKOFF_MS = 500;
const WS_MAX_BACKOFF_MS = 5000;

export function useCockpitState(): UseCockpitStateResult {
  const [state, setState] = useState<CockpitStateSnapshot | null>(null);
  const [connected, setConnected] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const mountedRef = useRef(true);
  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const backoffRef = useRef(WS_INITIAL_BACKOFF_MS);

  const applySnapshot = useCallback((snapshot: CockpitStateSnapshot) => {
    if (!mountedRef.current) return;
    setState(snapshot);
    setError(null);
    setLoading(false);
  }, []);

  const refresh = useCallback(async () => {
    try {
      const snapshot = await fetchState();
      applySnapshot(snapshot);
    } catch (err) {
      if (!mountedRef.current) return;
      setError(
        err instanceof Error ? err.message : "Failed to load cockpit state",
      );
      setLoading(false);
    }
  }, [applySnapshot]);

  const runMutation = useCallback(
    async (fn: () => Promise<unknown>) => {
      try {
        const result = await fn();
        if (isStateSnapshot(result)) {
          applySnapshot(result);
        } else {
          await refresh();
        }
      } catch (err) {
        if (mountedRef.current) {
          setError(err instanceof Error ? err.message : "Action failed");
        }
        throw err;
      }
    },
    [applySnapshot, refresh],
  );

  useEffect(() => {
    mountedRef.current = true;
    void refresh();

    const wsUrl = deriveWsUrl(DAEMON_BASE_URL);

    const scheduleReconnect = () => {
      if (!mountedRef.current) return;
      if (reconnectTimerRef.current !== null) return;
      const delay = backoffRef.current;
      backoffRef.current = Math.min(delay * 2, WS_MAX_BACKOFF_MS);
      reconnectTimerRef.current = setTimeout(() => {
        reconnectTimerRef.current = null;
        connect();
      }, delay);
    };

    const connect = () => {
      if (!mountedRef.current) return;
      if (typeof WebSocket === "undefined") return;

      try {
        const socket = new WebSocket(wsUrl);
        wsRef.current = socket;

        socket.onopen = () => {
          if (!mountedRef.current) {
            socket.close();
            return;
          }
          backoffRef.current = WS_INITIAL_BACKOFF_MS;
          setConnected(true);
          setError(null);
        };

        socket.onmessage = (event) => {
          if (!mountedRef.current) return;
          try {
            const payload = JSON.parse(String(event.data)) as {
              type?: string;
              data?: unknown;
            };
            if (
              payload.type === "state_update" &&
              isStateSnapshot(payload.data)
            ) {
              applySnapshot(payload.data);
            }
          } catch {
            // Ignore malformed WebSocket frames.
          }
        };

        socket.onerror = () => {
          if (!mountedRef.current) return;
          setConnected(false);
        };

        socket.onclose = () => {
          if (wsRef.current === socket) {
            wsRef.current = null;
          }
          if (!mountedRef.current) return;
          setConnected(false);
          scheduleReconnect();
        };
      } catch {
        setConnected(false);
        scheduleReconnect();
      }
    };

    connect();

    return () => {
      mountedRef.current = false;
      if (reconnectTimerRef.current !== null) {
        clearTimeout(reconnectTimerRef.current);
        reconnectTimerRef.current = null;
      }
      if (wsRef.current) {
        wsRef.current.onopen = null;
        wsRef.current.onmessage = null;
        wsRef.current.onerror = null;
        wsRef.current.onclose = null;
        wsRef.current.close();
        wsRef.current = null;
      }
    };
  }, [applySnapshot, refresh]);

  const actions = useMemo<CockpitActions>(
    () => ({
      setMode: (mode) => runMutation(() => setOperatingMode(mode)),
      ingestManual: (payload) => runMutation(() => ingestManual(payload)),
      resolveItem: (itemId) => runMutation(() => resolveItem(itemId)),
      snoozeItem: (itemId, preset) =>
        runMutation(() => snoozeItem(itemId, preset)),
      markWaitingItem: (itemId) => runMutation(() => markWaitingItem(itemId)),
      reopenItem: (itemId) => runMutation(() => reopenItem(itemId)),
      markNotNoise: (itemId, note) =>
        runMutation(() => markNotNoise(itemId, note)),
      pinItemFocus: (itemId) => runMutation(() => pinItemFocus(itemId)),
      triggerPrecheck: (itemId) => runMutation(() => triggerPrecheck(itemId)),
      pinWorkstream: (workstreamId) =>
        runMutation(() => pinWorkstream(workstreamId)),
      resolveWorkstream: (workstreamId) =>
        runMutation(() => resolveWorkstream(workstreamId)),
      updateWorkstream: (workstreamId, patch) =>
        runMutation(() => updateWorkstream(workstreamId, patch)),
      updateItem: (itemId, patch) =>
        runMutation(() => updateItem(itemId, patch)),
      completeSession: (sessionId) =>
        runMutation(() => completeSession(sessionId)),
      dismissSession: (sessionId) =>
        runMutation(() => dismissSession(sessionId)),
      triggerJump: async (payload) => {
        await triggerJump(payload);
      },
      search: (query) => searchCockpit(query),
      deleteFeedbackRule: (ruleId) =>
        runMutation(() => deleteFeedbackRule(ruleId)),
      setPriorityPeople: (people) =>
        runMutation(() => updatePriorityPeople(people)),
      setOnDutyMode: (mode) => runMutation(() => updateOnDutyMode(mode)),
      triggerSync: (source) => runMutation(() => triggerSync(source)),
      seedDemo: () => runMutation(() => seedDemo()),
      resetDemo: () => runMutation(() => resetDemo()),
    }),
    [runMutation],
  );

  return { state, connected, loading, error, refresh, actions };
}
