import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { RefreshCw, WifiOff } from "lucide-react";
import "./index.css";
import { DAEMON_BASE_URL, useCockpitState } from "./lib/api";
import { OPEN_RADAR_EVENT } from "./lib/tauri";
import { RadarApp, type RadarTab } from "./radar/RadarApp";
import { SamplesGallery } from "./samples/SamplesGallery";
import { SidebarApp } from "./sidebar/SidebarApp";

type ViewMode = "sidebar" | "radar" | "split" | "samples";

function detectViewMode(): ViewMode {
  if (typeof window === "undefined") return "split";
  const hash = window.location.hash.toLowerCase();
  const params = new URLSearchParams(window.location.search);
  const queryView = params.get("view")?.toLowerCase();

  const samplesEnabled =
    import.meta.env.DEV || import.meta.env.VITE_ENABLE_SAMPLES === "true";
  if (samplesEnabled && (hash.startsWith("#/samples") || queryView === "samples")) {
    return "samples";
  }
  if (hash.startsWith("#/sidebar") || queryView === "sidebar") {
    return "sidebar";
  }
  if (hash.startsWith("#/radar") || queryView === "radar") {
    return "radar";
  }
  return "split";
}

function App() {
  const { state, connected, loading, error, refresh, actions } =
    useCockpitState();
  const [viewMode, setViewMode] = useState<ViewMode>(detectViewMode);
  const [activeTab, setActiveTab] = useState<RadarTab>("workstreams");
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  useEffect(() => {
    const syncView = () => setViewMode(detectViewMode());
    window.addEventListener("hashchange", syncView);
    window.addEventListener("popstate", syncView);
    return () => {
      window.removeEventListener("hashchange", syncView);
      window.removeEventListener("popstate", syncView);
    };
  }, []);

  useEffect(() => {
    const handleOpenRadar = () => {
      setActiveTab("workstreams");
    };
    window.addEventListener(OPEN_RADAR_EVENT, handleOpenRadar);
    return () => {
      window.removeEventListener(OPEN_RADAR_EVENT, handleOpenRadar);
    };
  }, []);

  useEffect(() => {
    if (!mobileNavOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMobileNavOpen(false);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mobileNavOpen]);

  const showOfflineBanner = !loading && !connected && (Boolean(error) || !state);

  const handleSeedDemo = () => {
    void actions.seedDemo();
  };

  if (viewMode === "samples") {
    return <SamplesGallery liveState={state} connected={connected} />;
  }

  if (viewMode === "sidebar") {
    return (
      <div className="h-screen w-screen overflow-hidden sticky-pad-bg">
        <SidebarApp
          state={state}
          connected={connected}
          actions={actions}
        />
      </div>
    );
  }

  if (viewMode === "radar") {
    return (
      <div className="flex h-screen w-screen flex-col overflow-hidden sticky-desk-bg">
        {showOfflineBanner ? (
          <OfflineBanner error={error} onRetry={() => void refresh()} />
        ) : null}
        <div className="min-h-0 flex-1">
          <RadarApp
            state={state}
            connected={connected}
            actions={actions}
            onSeedDemo={handleSeedDemo}
            activeTab={activeTab}
            onTabChange={setActiveTab}
          />
        </div>
      </div>
    );
  }

  // Unified Sticky Notepad Workspace Shell: persistent responsive sidebar + full-width Radar
  return (
    <div className="flex h-screen w-full flex-col overflow-hidden sticky-desk-bg">
      {showOfflineBanner ? (
        <OfflineBanner error={error} onRetry={() => void refresh()} />
      ) : null}

      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        {/* Desktop & tablet persistent sidebar */}
        <div className="hidden h-full shrink-0 md:flex">
          <SidebarApp
            variant="workspace"
            activeTab={activeTab}
            onSelectTab={setActiveTab}
            state={state}
            connected={connected}
            actions={actions}
            embedded
          />
        </div>

        {/* Mobile slide-over drawer */}
        {mobileNavOpen ? (
          <div className="fixed inset-0 z-50 flex md:hidden">
            <div
              className="fixed inset-0 bg-[#292820]/35"
              aria-hidden="true"
              onClick={() => setMobileNavOpen(false)}
            />
            <div className="relative z-10 h-full max-w-[85vw]">
              <SidebarApp
                variant="workspace"
                activeTab={activeTab}
                onSelectTab={setActiveTab}
                onCloseMobileDrawer={() => setMobileNavOpen(false)}
                state={state}
                connected={connected}
                actions={actions}
                embedded
              />
            </div>
          </div>
        ) : null}

        {/* Main Workspace */}
        <div className="min-w-0 flex-1 overflow-hidden">
          <RadarApp
            state={state}
            connected={connected}
            actions={actions}
            onSeedDemo={handleSeedDemo}
            activeTab={activeTab}
            onTabChange={setActiveTab}
            onOpenMobileMenu={() => setMobileNavOpen(true)}
          />
        </div>
      </div>
    </div>
  );
}

function OfflineBanner({
  error,
  onRetry,
}: {
  error: string | null;
  onRetry: () => void;
}) {
  return (
    <div
      role="status"
      className="flex shrink-0 items-center justify-between gap-3 border-b-2 border-[#E6CE8D] bg-[#FBF0D2] px-4 py-1.5 text-[12px] text-[#594110]"
    >
      <div className="flex min-w-0 items-center gap-2">
        <WifiOff size={14} strokeWidth={1.75} className="shrink-0" />
        <span className="truncate">
          Daemon offline on <code className="font-mono text-[11.5px]">{DAEMON_BASE_URL}</code>
          {error ? ` — ${error}` : ""}
        </span>
      </div>
      <button
        type="button"
        onClick={onRetry}
        className="inline-flex shrink-0 items-center gap-1.5 rounded-[8px] border border-[#E6CE8D] bg-[#FFFEFA] px-2.5 py-0.5 text-[11.5px] font-semibold text-[#292820] transition-colors hover:bg-[#F3EFE3]"
      >
        <RefreshCw size={11.5} />
        <span>Retry</span>
      </button>
    </div>
  );
}

const rootElement = document.getElementById("root");
if (rootElement) {
  createRoot(rootElement).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}
