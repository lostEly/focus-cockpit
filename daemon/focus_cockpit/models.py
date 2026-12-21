"""Shared Pydantic v2 wire contract and domain models for Focus Cockpit."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class OperatingMode(StrEnum):
    FOCUS = "FOCUS"
    TRIAGE = "TRIAGE"


class EventSource(StrEnum):
    claude = "claude"
    slack = "slack"
    github = "github"
    jira = "jira"
    sentry = "sentry"
    gmail = "gmail"
    manual = "manual"


class ItemStatus(StrEnum):
    active = "active"
    held = "held"
    snoozed = "snoozed"
    waiting_reply = "waiting_reply"
    resolved = "resolved"
    muted = "muted"


class ItemCategory(StrEnum):
    AGENT_BLOCKED = "AGENT_BLOCKED"
    PROD_INCIDENT = "PROD_INCIDENT"
    DIRECT_ASK = "DIRECT_ASK"
    TEAM_ASK_UNCLAIMED = "TEAM_ASK_UNCLAIMED"
    PR_ACTION = "PR_ACTION"
    PR_REVIEW_REQUEST = "PR_REVIEW_REQUEST"
    PLANNED_TICKET = "PLANNED_TICKET"
    FYI_MUTED = "FYI_MUTED"


class EffortBucket(StrEnum):
    MICRO_2M = "MICRO_2M"
    SHORT_15M = "SHORT_15M"
    DEEP_30M_PLUS = "DEEP_30M_PLUS"


class ClaudeSessionState(StrEnum):
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    WAITING_INPUT = "WAITING_INPUT"
    READY = "READY"
    IDLE = "IDLE"


class PrecheckStatus(StrEnum):
    pending = "pending"
    running = "running"
    completed = "completed"
    failed = "failed"


class SourceHealthStatus(StrEnum):
    ok = "ok"
    degraded = "degraded"
    unconfigured = "unconfigured"
    error = "error"


WorkstreamStatus = Literal["active", "resolved"]
WorkstreamPriorityTier = Literal["critical", "high", "normal", "low"]


class ScoreBreakdown(BaseModel):
    base: float = 0.0
    urgency: float = 0.0
    aging: float = 0.0
    affinity: float = 0.0
    mode: float = 0.0
    total: float = 0.0


class EnrichmentResult(BaseModel):
    requires_my_action: bool
    category: ItemCategory
    effort_bucket: EffortBucket
    urgency: int = Field(ge=0, le=3)
    claimed_or_answered_by_other: bool = False
    resolved_by_me: bool = False
    workstream_key_hint: str | None = None
    imperative_summary: str
    mute_or_rank_reason: str = ""


class PrecheckReference(BaseModel):
    file: str
    line: int | None = None
    note: str | None = None


class PrecheckResult(BaseModel):
    id: str
    item_id: str
    status: PrecheckStatus
    repo_path: str | None = None
    draft_answer: str | None = None
    references: list[PrecheckReference] = Field(default_factory=list)
    error: str | None = None
    created_at: str
    completed_at: str | None = None


class RawEventRecord(BaseModel):
    id: str
    source: EventSource
    external_ref: str
    deep_link: str | None = None
    content_hash: str
    payload: dict[str, Any]
    ingested_at: str


class AttentionItemDTO(BaseModel):
    id: str
    raw_event_id: str
    source: EventSource
    deep_link: str | None = None
    workstream_id: str | None = None
    workstream_title: str | None = None
    status: ItemStatus
    category: ItemCategory
    effort_bucket: EffortBucket
    urgency: int = 0
    imperative_summary: str
    llm_reason: str | None = None
    sender: str | None = None
    channel_or_context: str | None = None
    is_priority_person: bool = False
    priority_override: WorkstreamPriorityTier | None = None
    priority_score: float = 0.0
    score_breakdown: ScoreBreakdown = Field(default_factory=ScoreBreakdown)
    snoozed_until: str | None = None
    created_at: str
    resolved_at: str | None = None
    precheck: PrecheckResult | None = None


class ClaudeSessionDTO(BaseModel):
    session_id: str
    workstream_id: str | None = None
    cwd: str
    repo_name: str | None = None
    git_branch: str | None = None
    state: ClaudeSessionState
    last_summary: str | None = None
    diff_stat: str | None = None
    terminal_target: str | None = None
    updated_at: str


class WorkstreamDTO(BaseModel):
    id: str
    title: str
    jira_key: str | None = None
    jira_status: str | None = None
    repo_path: str | None = None
    git_branch: str | None = None
    pr_url: str | None = None
    pr_status: str | None = None
    breadcrumb: str | None = None
    status: WorkstreamStatus = "active"
    is_pinned_focus: bool = False
    is_stale: bool = False
    uncommitted_diff_stat: str | None = None
    priority_override: WorkstreamPriorityTier | None = None
    priority_score: float = 0.0
    priority_tier: WorkstreamPriorityTier = "normal"
    updated_at: str
    resolved_at: str | None = None
    active_item_count: int = 0
    sessions: list[ClaudeSessionDTO] = Field(default_factory=list)
    items: list[AttentionItemDTO] = Field(default_factory=list)


class ShadowLedgerEntryDTO(BaseModel):
    id: int
    item_id: str | None = None
    source: EventSource
    category: ItemCategory
    summary: str
    deep_link: str | None = None
    completed_at: str


class FeedbackRuleDTO(BaseModel):
    id: str
    item_id: str | None = None
    source: EventSource
    pattern_summary: str
    original_category: ItemCategory
    corrected_category: ItemCategory
    note: str | None = None
    created_at: str


class SourceHealthDTO(BaseModel):
    name: str
    status: SourceHealthStatus
    detail: str = ""
    last_sync_at: str | None = None


class CockpitCounts(BaseModel):
    active: int = 0
    held: int = 0
    muted: int = 0
    snoozed: int = 0
    waiting_reply: int = 0
    blocked_agents: int = 0
    urgent_alerts: int = 0


class CockpitStateSnapshot(BaseModel):
    operating_mode: OperatingMode = OperatingMode.FOCUS
    focus_started_at: str | None = None
    active_focus: WorkstreamDTO | None = None
    claude_sessions: list[ClaudeSessionDTO] = Field(default_factory=list)
    up_next: list[AttentionItemDTO] = Field(default_factory=list)
    held_items: list[AttentionItemDTO] = Field(default_factory=list)
    snoozed_items: list[AttentionItemDTO] = Field(default_factory=list)
    waiting_reply_items: list[AttentionItemDTO] = Field(default_factory=list)
    muted_items: list[AttentionItemDTO] = Field(default_factory=list)
    workstreams: list[WorkstreamDTO] = Field(default_factory=list)
    shadow_ledger: list[ShadowLedgerEntryDTO] = Field(default_factory=list)
    feedback_rules: list[FeedbackRuleDTO] = Field(default_factory=list)
    counts: CockpitCounts = Field(default_factory=CockpitCounts)
    source_health: list[SourceHealthDTO] = Field(default_factory=list)
    priority_people: list[str] = Field(default_factory=list)
    suggested_people: list[str] = Field(default_factory=list)
    on_duty: bool = False
    on_duty_source: str = "unconfigured"
    on_duty_detail: str = ""
    on_duty_override: Literal["auto", "on", "off"] = "auto"
    server_time: str


# --- Request payload models ---


class ModeRequest(BaseModel):
    mode: OperatingMode


class ClaudeIngestRequest(BaseModel):
    session_id: str
    cwd: str
    git_branch: str | None = None
    event: str
    message_tail: str = ""
    tool_name: str | None = None
    terminal_target: str | None = None
    diff_stat: str | None = None
    transcript_path: str | None = None
    timestamp: str | None = None


class ManualIngestRequest(BaseModel):
    text: str = Field(min_length=1)
    deep_link: str | None = None
    workstream_id: str | None = None
    effort_bucket: EffortBucket | None = None
    urgency: int | None = Field(default=None, ge=0, le=3)
    category: ItemCategory | None = None


class SnoozeRequest(BaseModel):
    minutes: int | None = Field(default=None, gt=0)
    until: str | None = None
    preset: Literal["30m", "2h", "tomorrow"] | None = None


class NotNoiseRequest(BaseModel):
    corrected_category: ItemCategory = ItemCategory.DIRECT_ASK
    note: str | None = None
    pattern_summary: str | None = None


class PinWorkstreamRequest(BaseModel):
    pinned: bool = True


class UpdateWorkstreamRequest(BaseModel):
    title: str | None = None
    breadcrumb: str | None = None
    jira_key: str | None = None
    jira_status: str | None = None
    repo_path: str | None = None
    git_branch: str | None = None
    pr_url: str | None = None
    pr_status: str | None = None
    uncommitted_diff_stat: str | None = None
    priority_override: WorkstreamPriorityTier | None = None


class UpdateItemRequest(BaseModel):
    priority_override: WorkstreamPriorityTier | None = None


class JumpRequest(BaseModel):
    target: str | None = None
    item_id: str | None = None
    session_id: str | None = None
    workstream_id: str | None = None
    deep_link: str | None = None
    terminal_target: str | None = None
    prefer_cli: bool = True
    prefer_desktop: bool = False


class PriorityPeopleRequest(BaseModel):
    priority_people: list[str] = Field(default_factory=list)


class OnDutyRequest(BaseModel):
    mode: Literal["auto", "on", "off"]
