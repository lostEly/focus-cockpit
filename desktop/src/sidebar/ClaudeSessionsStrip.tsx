import { useState } from "react";
import { AppWindow, Check, GitBranch, Trash2 } from "lucide-react";
import { openDeepLink } from "../lib/tauri";
import type {
  ClaudeSessionDTO,
  ClaudeSessionState,
  WorkstreamDTO,
} from "../types/cockpit";

interface StateVisual {
  dotClass: string;
  pillLabel: string | null;
  pillClass: string;
}

const STATE_VISUAL: Record<ClaudeSessionState, StateVisual> = {
  WAITING_APPROVAL: {
    dotClass: "bg-[#DDAF45] animate-agent-pulse",
    pillLabel: "APPROVE",
    pillClass: "border-[#E6CE8D] bg-[#F6E6BD] text-[#594110]",
  },
  WAITING_INPUT: {
    dotClass: "bg-[#5285B8] animate-agent-pulse",
    pillLabel: "INPUT",
    pillClass: "border-[#BBD2E8] bg-[#E3EEF8] text-[#2D5B8A]",
  },
  READY: {
    dotClass: "bg-[#79A989]",
    pillLabel: "READY",
    pillClass: "border-[#B5D5BF] bg-[#DCEEE1] text-[#2B5A3B]",
  },
  RUNNING: {
    dotClass: "bg-[#79A989]",
    pillLabel: "RUN",
    pillClass: "border-[#B5D5BF] bg-[#DCEEE1] text-[#2B5A3B]",
  },
  IDLE: {
    dotClass: "bg-[#DDAF45]",
    pillLabel: null,
    pillClass: "",
  },
};

const GENERIC_BRANCHES = new Set(["main", "master", "dev", "develop", "head"]);
const JIRA_KEY_RE = /\b([A-Z][A-Z0-9]+-\d+)\b/;

function extractJiraKey(
  summary?: string | null,
  branch?: string | null,
): string | null {
  const fromSummary = summary ? JIRA_KEY_RE.exec(summary)?.[1] : null;
  if (fromSummary) return fromSummary;
  const fromBranch = branch ? JIRA_KEY_RE.exec(branch)?.[1] : null;
  return fromBranch ?? null;
}

function buildTooltip(session: ClaudeSessionDTO): string {
  const parts: string[] = [];
  if (session.last_summary) parts.push(session.last_summary);
  if (session.git_branch) parts.push(`Branch: ${session.git_branch}`);
  parts.push(`Dir: ${session.cwd}`);
  return parts.join("\n");
}

function stateRank(state: ClaudeSessionState): number {
  if (state === "WAITING_APPROVAL") return 0;
  if (state === "WAITING_INPUT") return 1;
  if (state === "READY") return 2;
  if (state === "RUNNING") return 3;
  return 4;
}

export interface ClaudeSessionsStripProps {
  sessions: ClaudeSessionDTO[];
  workstreams?: WorkstreamDTO[];
  onCompleteSession?: (sessionId: string) => Promise<void>;
  onDismissSession?: (sessionId: string) => Promise<void>;
}

export function ClaudeSessionsStrip({
  sessions,
  workstreams = [],
  onCompleteSession,
  onDismissSession,
}: ClaudeSessionsStripProps) {
  const [busySessionId, setBusySessionId] = useState<string | null>(null);

  const runSessionAction = async (
    sessionId: string,
    fn: (id: string) => Promise<void>,
  ) => {
    if (busySessionId === sessionId) return;
    setBusySessionId(sessionId);
    try {
      await fn(sessionId);
    } catch {
      // Error surfaced by parent hook state.
    } finally {
      setBusySessionId((curr) => (curr === sessionId ? null : curr));
    }
  };
  const blockedCount = sessions.filter(
    (s) => s.state === "WAITING_APPROVAL" || s.state === "WAITING_INPUT",
  ).length;
  const readyCount = sessions.filter((s) => s.state === "READY").length;
  const runningCount = sessions.filter((s) => s.state === "RUNNING").length;

  const needsInput = sessions
    .filter(
      (s) =>
        s.state === "WAITING_APPROVAL" ||
        s.state === "WAITING_INPUT" ||
        s.state === "READY",
    )
    .sort((a, b) => stateRank(a.state) - stateRank(b.state));

  const workstreamById = new Map(workstreams.map((ws) => [ws.id, ws]));

  return (
    <section
      aria-label="Claude agent sessions"
      className="shrink-0 sticky-divider-b bg-[#F5E9C2]/40"
    >
      <div className="flex items-center justify-between gap-2 px-3 py-2">
        <div className="flex items-baseline gap-1.5">
          <span className="text-[13.5px] font-bold text-[#292820]">
            Agents
          </span>
          <span className="text-[11.5px] text-[#858174]">needs input</span>
        </div>

        <div className="flex items-center gap-2 text-[11.5px] tabular-nums">
          {blockedCount > 0 && (
            <span className="inline-flex items-center gap-1 font-semibold text-[#594110]">
              <span className="h-1.5 w-1.5 rounded-full bg-[#DDAF45] animate-agent-pulse" />
              {blockedCount} wait
            </span>
          )}
          {readyCount > 0 && (
            <span className="inline-flex items-center gap-1 font-semibold text-[#235C36]">
              <span className="h-1.5 w-1.5 rounded-full bg-[#79A989]" />
              {readyCount} ready
            </span>
          )}
          {runningCount > 0 && (
            <span className="inline-flex items-center gap-1 font-semibold text-[#235C36]">
              <span className="h-1.5 w-1.5 rounded-full bg-[#79A989]" />
              {runningCount} run
            </span>
          )}
          {blockedCount === 0 && readyCount === 0 && runningCount === 0 && (
            <span className="font-semibold text-[#292820]">0</span>
          )}
        </div>
      </div>

      {needsInput.length === 0 ? (
        <div className="px-3 pb-2.5 text-[12px] text-[#858174]">
          No agents waiting for input
        </div>
      ) : (
        <ul className="max-h-[180px] overflow-y-auto px-2 pb-2.5 space-y-1.5">
          {needsInput.map((session) => {
            const visual = STATE_VISUAL[session.state] ?? STATE_VISUAL.WAITING_INPUT;
            const linkedWs = session.workstream_id
              ? workstreamById.get(session.workstream_id)
              : undefined;
            const ticketKey =
              linkedWs?.jira_key ??
              extractJiraKey(session.last_summary, session.git_branch);
            const displayTitle =
              session.last_summary ||
              linkedWs?.title ||
              session.git_branch ||
              session.repo_name;
            const showBranch =
              Boolean(session.git_branch) &&
              !GENERIC_BRANCHES.has(session.git_branch!.trim().toLowerCase()) &&
              session.git_branch !== ticketKey;

            return (
              <li key={session.session_id} className="group relative">
                <button
                  type="button"
                  title={buildTooltip(session)}
                  onClick={() => {
                    void openDeepLink({
                      session_id: session.session_id,
                      terminal_target: session.terminal_target,
                      cwd: session.cwd,
                    });
                  }}
                  className="flex w-full flex-col gap-0.5 rounded-[12px] sticky-note-card px-2.5 py-2 text-left transition-colors hover:bg-[#FFFEFA]"
                >
                  <div className="flex items-start justify-between gap-2 min-w-0">
                    <div className="flex items-start gap-2 min-w-0">
                      <span
                        className={`mt-1.5 h-2 w-2 rounded-full shrink-0 ${visual.dotClass}`}
                        aria-hidden="true"
                      />
                      <span className="min-w-0 truncate text-[12.5px] font-semibold leading-snug text-[#292820] transition-colors group-hover:text-[#5285B8]">
                        {displayTitle}
                      </span>
                    </div>

                    {visual.pillLabel ? (
                      <span
                        className={`shrink-0 rounded-full border px-1.5 py-0.5 text-[9.5px] font-semibold leading-none ${visual.pillClass}`}
                      >
                        {visual.pillLabel}
                      </span>
                    ) : null}
                  </div>

                  <div className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5 pl-4 min-w-0 text-[10.5px] text-[#858174] tabular-nums">
                    {ticketKey ? (
                      <span className="font-semibold text-[#5285B8]">
                        {ticketKey}
                      </span>
                    ) : null}
                    {ticketKey && session.repo_name ? (
                      <span aria-hidden="true">·</span>
                    ) : null}
                    {session.repo_name ? (
                      <span className="text-[#858174]">
                        {session.repo_name}
                      </span>
                    ) : null}
                    {showBranch ? (
                      <>
                        <span aria-hidden="true">·</span>
                        <span className="inline-flex items-center gap-0.5 min-w-0 max-w-[110px]">
                          <GitBranch
                            size={9.5}
                            strokeWidth={1.75}
                            className="shrink-0"
                            aria-hidden="true"
                          />
                          <span className="truncate font-mono">
                            {session.git_branch}
                          </span>
                        </span>
                      </>
                    ) : null}
                    {session.diff_stat ? (
                      <span className="ml-auto shrink-0 font-mono text-[10px] text-[#858174]">
                        {session.diff_stat}
                      </span>
                    ) : null}
                  </div>
                </button>

                <div className="absolute right-1.5 bottom-1.5 hidden items-center gap-0.5 rounded-[8px] border border-[#E8E1D2] bg-[#FFFEFA] p-0.5 shadow-sm group-hover:flex group-focus-within:flex">
                  {onCompleteSession ? (
                    <button
                      type="button"
                      disabled={busySessionId === session.session_id}
                      aria-label={`Complete session ${displayTitle}`}
                      title="Mark session complete"
                      onClick={(e) => {
                        e.stopPropagation();
                        void runSessionAction(
                          session.session_id,
                          onCompleteSession,
                        );
                      }}
                      className="inline-flex h-5 w-5 items-center justify-center rounded-[5px] text-[#858174] hover:bg-[#DCEEE1] hover:text-[#235C36] disabled:opacity-40"
                    >
                      <Check size={10.5} strokeWidth={2.1} aria-hidden="true" />
                    </button>
                  ) : null}
                  <button
                    type="button"
                    aria-label={`Focus Claude Desktop for ${displayTitle}`}
                    title="Focus Claude Desktop"
                    onClick={() =>
                      void openDeepLink({
                        session_id: session.session_id,
                        cwd: session.cwd,
                        prefer_desktop: true,
                      })
                    }
                    className="inline-flex h-5 w-5 items-center justify-center rounded-[5px] text-[#858174] hover:bg-[#E3EEF8] hover:text-[#2D5B8A]"
                  >
                    <AppWindow size={10.5} strokeWidth={1.9} aria-hidden="true" />
                  </button>
                  {onDismissSession ? (
                    <button
                      type="button"
                      disabled={busySessionId === session.session_id}
                      aria-label={`Remove session ${displayTitle}`}
                      title="Remove irrelevant session"
                      onClick={(e) => {
                        e.stopPropagation();
                        void runSessionAction(
                          session.session_id,
                          onDismissSession,
                        );
                      }}
                      className="inline-flex h-5 w-5 items-center justify-center rounded-[5px] text-[#858174] hover:bg-[#FCEAE6] hover:text-[#9E3C2B] disabled:opacity-40"
                    >
                      <Trash2 size={10.5} strokeWidth={1.9} aria-hidden="true" />
                    </button>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
