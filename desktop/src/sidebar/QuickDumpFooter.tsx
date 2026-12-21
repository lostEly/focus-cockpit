import {
  forwardRef,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { Check, ChevronRight, Compass, Plus } from "lucide-react";
import { openRadarWindow } from "../lib/tauri";
import type { CockpitCounts } from "../types/cockpit";

export interface QuickDumpFooterProps {
  counts: CockpitCounts;
  onIngestManual: (text: string) => Promise<void>;
  onOpenRadar?: () => void;
  variant?: "hud" | "workspace";
}

export const QuickDumpFooter = forwardRef<
  HTMLInputElement,
  QuickDumpFooterProps
>(function QuickDumpFooter(
  { counts, onIngestManual, onOpenRadar, variant = "hud" },
  ref,
) {
  const [text, setText] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const flashTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (flashTimerRef.current !== null) {
        window.clearTimeout(flashTimerRef.current);
      }
    };
  }, []);

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const trimmed = text.trim();
    if (!trimmed || submitting) return;

    setSubmitting(true);
    setError(null);
    try {
      await onIngestManual(trimmed);
      setText("");
      setConfirmed(true);
      if (flashTimerRef.current !== null) {
        window.clearTimeout(flashTimerRef.current);
      }
      flashTimerRef.current = window.setTimeout(() => {
        setConfirmed(false);
        flashTimerRef.current = null;
      }, 1200);
    } catch {
      setError("Failed to capture");
    } finally {
      setSubmitting(false);
    }
  };

  const handleOpenRadar = () => {
    if (onOpenRadar) {
      onOpenRadar();
      return;
    }
    void openRadarWindow();
  };

  if (variant === "workspace") {
    return (
      <footer className="shrink-0 sticky-divider-t bg-[#FBF7EC] px-3.5 py-3">
        <form onSubmit={(e) => void handleSubmit(e)} className="relative">
          <input
            ref={ref}
            type="text"
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              if (error) setError(null);
            }}
            disabled={submitting}
            placeholder="Quick note…"
            aria-label="Quick dump capture"
            className={`h-10 w-full rounded-full border bg-[#FFFEFA] pl-9 pr-14 text-[13px] text-[#292820] placeholder:text-[#858174] transition-colors focus:outline-none disabled:opacity-50 ${
              error
                ? "border-[#C95B48] focus:border-[#C95B48]"
                : confirmed
                  ? "border-[#79A989]"
                  : "border-[#E8E1D2] focus:border-[#5285B8]/65"
            }`}
          />

          <Plus
            size={16}
            strokeWidth={1.85}
            className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[#858174]"
            aria-hidden="true"
          />

          {confirmed ? (
            <Check
              size={15}
              strokeWidth={2.2}
              className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-[#4E8361]"
              aria-label="Captured"
            />
          ) : (
            <kbd className="pointer-events-none absolute right-2.5 top-1/2 -translate-y-1/2 rounded-[5px] bg-[#F2EDE0] px-1.5 py-0.5 font-mono text-[10px] leading-none text-[#858174]">
              ⌥Space
            </kbd>
          )}

          {error ? (
            <p className="mt-1 text-[11px] text-[#9E3C2B]" role="alert">
              {error}
            </p>
          ) : null}
        </form>
      </footer>
    );
  }

  return (
    <footer className="shrink-0 sticky-divider-t bg-[#F4E7BC]/55 px-3 pt-2.5 pb-3.5 space-y-2">
      <form onSubmit={(e) => void handleSubmit(e)} className="relative">
        <input
          ref={ref}
          type="text"
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            if (error) setError(null);
          }}
          disabled={submitting}
          placeholder="Quick dump… (⌥Space)"
          aria-label="Quick dump capture"
          className={`h-9 w-full rounded-full border bg-[#FFFEFA] pl-9 pr-8 text-[12.5px] text-[#292820] placeholder:text-[#858174] transition-colors focus:outline-none disabled:opacity-50 ${
            error
              ? "border-[#C95B48] focus:border-[#C95B48]"
              : confirmed
                ? "border-[#79A989]"
                : "border-[#E8E1D2] focus:border-[#5285B8]/65"
          }`}
        />

        <Plus
          size={14}
          strokeWidth={1.9}
          className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[#858174]"
          aria-hidden="true"
        />

        {confirmed ? (
          <Check
            size={14}
            strokeWidth={2.2}
            className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-[#4E8361]"
            aria-label="Captured"
          />
        ) : null}

        {error ? (
          <p className="mt-1 text-[10.5px] text-[#9E3C2B]" role="alert">
            {error}
          </p>
        ) : null}
      </form>

      <button
        type="button"
        onClick={handleOpenRadar}
        className="flex h-9 w-full items-center justify-between gap-2 rounded-full border border-[#E8E1D2] bg-[#FFFEFA] px-3 text-[12px] text-[#858174] transition-colors hover:bg-[#F3EFE3] hover:text-[#292820]"
      >
        <span className="inline-flex items-center gap-1.5 min-w-0 text-[12px] tabular-nums">
          <Compass
            size={14}
            strokeWidth={1.85}
            className="shrink-0 text-[#5285B8]"
            aria-hidden="true"
          />
          <span className="font-bold text-[#292820]">Radar</span>
          <span className="text-[#C2BCB0]">·</span>
          <span>{counts.held} held</span>
          <span className="text-[#C2BCB0]">·</span>
          <span>{counts.muted} muted</span>
        </span>
        <ChevronRight
          size={13.5}
          strokeWidth={1.85}
          className="shrink-0 text-[#858174]"
          aria-hidden="true"
        />
      </button>
    </footer>
  );
});
