export type OperatingMode = "FOCUS" | "TRIAGE";

export type EventSource =
  | "claude"
  | "slack"
  | "github"
  | "jira"
  | "sentry"
  | "gmail"
  | "manual";

export type ItemStatus =
  | "active"
  | "held"
  | "snoozed"
  | "waiting_reply"
  | "resolved"
  | "muted";

export type ItemCategory =
  | "AGENT_BLOCKED"
  | "PROD_INCIDENT"
  | "DIRECT_ASK"
  | "TEAM_ASK_UNCLAIMED"
  | "PR_ACTION"
  | "PR_REVIEW_REQUEST"
  | "PLANNED_TICKET"
  | "FYI_MUTED";

export type EffortBucket = "MICRO_2M" | "SHORT_15M" | "DEEP_30M_PLUS";

export type ClaudeSessionState =
  | "RUNNING"
  | "WAITING_APPROVAL"
  | "WAITING_INPUT"
  | "READY"
  | "IDLE";

export type PrecheckStatus = "pending" | "running" | "completed" | "failed";

export type SourceHealthStatus = "ok" | "degraded" | "unconfigured" | "error";

export type WorkstreamPriorityTier = "critical" | "high" | "normal" | "low";

export interface ScoreBreakdown {
  base: number;
  urgency: number;
  aging: number;
  affinity: number;
  mode: number;
  total: number;
}

export interface PrecheckReference {
  file: string;
  line?: number | null;
  note?: string | null;
}

export interface PrecheckResult {
  id: string;
  item_id: string;
  status: PrecheckStatus;
  repo_path?: string | null;
  draft_answer?: string | null;
  references: PrecheckReference[];
  error?: string | null;
  created_at: string;
  completed_at?: string | null;
}

export interface AttentionItemDTO {
  id: string;
  raw_event_id: string;
  source: EventSource;
  deep_link?: string | null;
  workstream_id?: string | null;
  workstream_title?: string | null;
  status: ItemStatus;
  category: ItemCategory;
  effort_bucket: EffortBucket;
  urgency: number;
  imperative_summary: string;
  llm_reason?: string | null;
  sender?: string | null;
  channel_or_context?: string | null;
  is_priority_person: boolean;
  priority_override?: WorkstreamPriorityTier | null;
  priority_score: number;
  score_breakdown?: ScoreBreakdown | null;
  snoozed_until?: string | null;
  created_at: string;
  resolved_at?: string | null;
  precheck?: PrecheckResult | null;
}

export interface ClaudeSessionDTO {
  session_id: string;
  workstream_id?: string | null;
  cwd: string;
  repo_name: string;
  git_branch?: string | null;
  state: ClaudeSessionState;
  last_summary?: string | null;
  diff_stat?: string | null;
  terminal_target?: string | null;
  updated_at: string;
}

export interface WorkstreamDTO {
  id: string;
  title: string;
  jira_key?: string | null;
  jira_status?: string | null;
  repo_path?: string | null;
  git_branch?: string | null;
  pr_url?: string | null;
  pr_status?: string | null;
  breadcrumb?: string | null;
  status?: "active" | "resolved";
  is_pinned_focus: boolean;
  is_stale: boolean;
  uncommitted_diff_stat?: string | null;
  priority_override?: WorkstreamPriorityTier | null;
  priority_score?: number;
  priority_tier?: WorkstreamPriorityTier;
  updated_at: string;
  resolved_at?: string | null;
  active_item_count: number;
  sessions: ClaudeSessionDTO[];
  items: AttentionItemDTO[];
}

export interface ShadowLedgerEntryDTO {
  id: number;
  item_id?: string | null;
  source: EventSource;
  category: ItemCategory;
  summary: string;
  deep_link?: string | null;
  completed_at: string;
}

export interface FeedbackRuleDTO {
  id: string;
  item_id?: string | null;
  source: EventSource;
  pattern_summary: string;
  original_category: ItemCategory;
  corrected_category: ItemCategory;
  note?: string | null;
  created_at: string;
}

export interface SourceHealthDTO {
  name: string;
  status: SourceHealthStatus;
  detail: string;
  last_sync_at?: string | null;
}

export interface CockpitCounts {
  active: number;
  held: number;
  muted: number;
  snoozed: number;
  waiting_reply: number;
  blocked_agents: number;
  urgent_alerts: number;
}

export interface CockpitStateSnapshot {
  operating_mode: OperatingMode;
  focus_started_at?: string | null;
  active_focus?: WorkstreamDTO | null;
  claude_sessions: ClaudeSessionDTO[];
  up_next: AttentionItemDTO[];
  held_items: AttentionItemDTO[];
  snoozed_items: AttentionItemDTO[];
  waiting_reply_items: AttentionItemDTO[];
  muted_items: AttentionItemDTO[];
  workstreams: WorkstreamDTO[];
  shadow_ledger: ShadowLedgerEntryDTO[];
  feedback_rules: FeedbackRuleDTO[];
  counts: CockpitCounts;
  source_health: SourceHealthDTO[];
  priority_people?: string[];
  suggested_people?: string[];
  on_duty?: boolean;
  on_duty_source?: string;
  on_duty_detail?: string;
  on_duty_override?: "auto" | "on" | "off";
  server_time: string;
}

export interface SearchResponse {
  items: AttentionItemDTO[];
  ledger: ShadowLedgerEntryDTO[];
}

export type SnoozePreset = "30m" | "2h" | "tomorrow";

export interface HealthResponse {
  status: string;
  version?: string;
  llm?: string;
  db?: string;
  [key: string]: unknown;
}

export interface ManualIngestPayload {
  text: string;
  source?: EventSource;
  deep_link?: string | null;
  workstream_id?: string | null;
  sender?: string | null;
  channel_or_context?: string | null;
  urgency?: number;
  effort_bucket?: EffortBucket;
}

export interface JumpPayload {
  item_id?: string | null;
  session_id?: string | null;
  deep_link?: string | null;
  terminal_target?: string | null;
  cwd?: string | null;
  prefer_cli?: boolean;
  prefer_desktop?: boolean;
}

export interface WorkstreamPatchPayload {
  title?: string;
  breadcrumb?: string | null;
  priority_override?: WorkstreamPriorityTier | null;
}

export interface ItemPatchPayload {
  priority_override?: WorkstreamPriorityTier | null;
}

export interface CockpitActions {
  setMode: (mode: OperatingMode) => Promise<void>;
  ingestManual: (payload: ManualIngestPayload | string) => Promise<void>;
  resolveItem: (itemId: string) => Promise<void>;
  snoozeItem: (itemId: string, preset: SnoozePreset) => Promise<void>;
  markWaitingItem: (itemId: string) => Promise<void>;
  reopenItem: (itemId: string) => Promise<void>;
  markNotNoise: (itemId: string, note?: string) => Promise<void>;
  pinItemFocus: (itemId: string) => Promise<void>;
  triggerPrecheck: (itemId: string) => Promise<void>;
  pinWorkstream: (workstreamId: string) => Promise<void>;
  resolveWorkstream: (workstreamId: string) => Promise<void>;
  updateWorkstream: (
    workstreamId: string,
    patch: WorkstreamPatchPayload,
  ) => Promise<void>;
  updateItem: (itemId: string, patch: ItemPatchPayload) => Promise<void>;
  completeSession: (sessionId: string) => Promise<void>;
  dismissSession: (sessionId: string) => Promise<void>;
  triggerJump: (payload: JumpPayload) => Promise<void>;
  search: (query: string) => Promise<SearchResponse>;
  deleteFeedbackRule: (ruleId: string) => Promise<void>;
  setPriorityPeople: (people: string[]) => Promise<void>;
  setOnDutyMode: (mode: "auto" | "on" | "off") => Promise<void>;
  triggerSync: (source?: string) => Promise<void>;
  seedDemo: () => Promise<void>;
  resetDemo: () => Promise<void>;
}
