import type { JumpPayload } from "../types/cockpit";
import { triggerJump } from "./api";

export const OPEN_RADAR_EVENT = "focus-cockpit:open-radar";

export function isTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

export async function setSidebarCollapsed(collapsed: boolean): Promise<void> {
  if (!isTauri()) return;
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke("set_sidebar_collapsed", { collapsed });
}

export async function setAlwaysOnTop(enabled: boolean): Promise<void> {
  if (!isTauri()) return;
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke("set_always_on_top", { enabled });
}

export async function getHudPinned(): Promise<boolean> {
  if (!isTauri()) return true;
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    return await invoke<boolean>("get_hud_pinned");
  } catch {
    return false;
  }
}

export async function setHudPinned(pinned: boolean): Promise<boolean> {
  if (!isTauri()) return pinned;
  const { invoke } = await import("@tauri-apps/api/core");
  return await invoke<boolean>("set_hud_pinned", { pinned });
}

export async function toggleHudPinned(): Promise<boolean> {
  if (!isTauri()) return true;
  const { invoke } = await import("@tauri-apps/api/core");
  return await invoke<boolean>("toggle_hud_pinned");
}

export async function startSidebarDragging(): Promise<void> {
  if (!isTauri()) return;
  try {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    await getCurrentWindow().startDragging();
    return;
  } catch {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("start_sidebar_drag");
  }
}

export async function openRadarWindow(): Promise<void> {
  if (isTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke("open_radar_window");
    return;
  }
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(OPEN_RADAR_EVENT));
  }
}

export async function dockSidebarEdge(edge: "left" | "right"): Promise<void> {
  if (!isTauri()) return;
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke("dock_sidebar_edge", { edge });
}

export async function openDeepLink(opts: JumpPayload): Promise<void> {
  if (
    !opts.deep_link &&
    !opts.terminal_target &&
    !opts.cwd &&
    !opts.session_id &&
    !opts.item_id
  ) {
    return;
  }

  try {
    await triggerJump(opts);
    return;
  } catch {
    // Fall through to native Tauri or browser fallback.
  }

  if (isTauri()) {
    if (opts.terminal_target || opts.cwd) {
      try {
        const { invoke } = await import("@tauri-apps/api/core");
        await invoke("focus_terminal", {
          terminal_target: opts.terminal_target ?? null,
          cwd: opts.cwd ?? null,
        });
        return;
      } catch {
        // Continue to opener fallback if deep_link is present.
      }
    }

    if (opts.deep_link) {
      const { openUrl } = await import("@tauri-apps/plugin-opener");
      await openUrl(opts.deep_link);
      return;
    }
  }

  if (
    typeof window !== "undefined" &&
    opts.deep_link &&
    /^https?:\/\//i.test(opts.deep_link)
  ) {
    window.open(opts.deep_link, "_blank", "noopener,noreferrer");
  }
}

export async function listenTauriEvent<T>(
  event: string,
  handler: (payload: T) => void,
): Promise<() => void> {
  if (!isTauri()) {
    return () => {};
  }
  const { listen } = await import("@tauri-apps/api/event");
  const unlisten = await listen<T>(event, (e) => {
    handler(e.payload);
  });
  return () => {
    unlisten();
  };
}
