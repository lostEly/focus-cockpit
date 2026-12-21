import type {
  AttentionItemDTO,
  ClaudeSessionDTO,
  ClaudeSessionState,
  ItemStatus,
  WorkstreamDTO,
  WorkstreamPriorityTier,
} from "../types/cockpit";

export const PRIORITY_TIER_ORDER: WorkstreamPriorityTier[] = [
  "critical",
  "high",
  "normal",
  "low",
];

export const PRIORITY_ASC: WorkstreamPriorityTier[] = [
  "low",
  "normal",
  "high",
  "critical",
];

export function stepPriority(
  current: WorkstreamPriorityTier,
  direction: "up" | "down",
): WorkstreamPriorityTier | null {
  const idx = PRIORITY_ASC.indexOf(current);
  if (idx === -1) return null;
  const nextIdx = direction === "up" ? idx + 1 : idx - 1;
  if (nextIdx < 0 || nextIdx >= PRIORITY_ASC.length) return null;
  return PRIORITY_ASC[nextIdx];
}

export const PRIORITY_TIER_RANK: Record<WorkstreamPriorityTier, number> = {
  critical: 0,
  high: 1,
  normal: 2,
  low: 3,
};

export const SIDEBAR_PRIORITY_META: Record<
  WorkstreamPriorityTier,
  {
    label: string;
    dotClass: string;
    labelClass: string;
    borderClass: string;
  }
> = {
  critical: {
    label: "Urgent",
    dotClass: "bg-[#C95B48]",
    labelClass: "text-[#9E3C2B]",
    borderClass: "border-l-[#C95B48]",
  },
  high: {
    label: "High",
    dotClass: "bg-[#DDAF45]",
    labelClass: "text-[#292820]",
    borderClass: "border-l-[#DDAF45]",
  },
  normal: {
    label: "Medium",
    dotClass: "bg-[#5285B8]",
    labelClass: "text-[#292820]",
    borderClass: "border-l-[#5285B8]",
  },
  low: {
    label: "Low priority",
    dotClass: "bg-[#858174]",
    labelClass: "text-[#292820]",
    borderClass: "border-l-[#C9C2B2]",
  },
};

const CODE_REVIEW_STATUSES = new Set([
  "code review",
  "in review",
  "pr review",
  "review",
]);
const IN_PROGRESS_STATUSES = new Set([
  "in progress",
  "in development",
  "development",
  "reopened",
  "blocked",
]);
const TODO_STATUSES = new Set([
  "to do",
  "todo",
  "open",
  "selected for development",
  "ready for dev",
  "ready for development",
  "backlog",
  "triage",
  "sprint candidate",
  "sprint candidates",
]);

const TIER_BASE_SCORE: Record<WorkstreamPriorityTier, number> = {
  critical: 300,
  high: 200,
  normal: 100,
  low: 0,
};

const RELATED_STATUS_ORDER: Partial<Record<ItemStatus, number>> = {
  held: 0,
  waiting_reply: 1,
  snoozed: 2,
};

export function isClaudeReadyItem(item: AttentionItemDTO): boolean {
  return (
    item.source === "claude" && item.raw_event_id.endsWith(":ready")
  );
}

export function deriveWorkstreamPriority(ws: WorkstreamDTO): {
  score: number;
  tier: WorkstreamPriorityTier;
} {
  if (ws.priority_tier && typeof ws.priority_score === "number") {
    return { score: ws.priority_score, tier: ws.priority_tier };
  }

  const activeItems = ws.items.filter((it) => it.status === "active");
  const maxItemScore = activeItems.reduce(
    (max, it) => Math.max(max, it.priority_score),
    0,
  );
  const maxUrgency = activeItems.reduce(
    (max, it) => Math.max(max, it.urgency),
    0,
  );
  const hasIncident = activeItems.some(
    (it) => it.category === "PROD_INCIDENT",
  );
  const hasBlockedAgent =
    ws.sessions.some(
      (s) => s.state === "WAITING_APPROVAL" || s.state === "WAITING_INPUT",
    ) ||
    activeItems.some(
      (it) => it.category === "AGENT_BLOCKED" && !isClaudeReadyItem(it),
    );
  const hasReadyAgent =
    ws.sessions.some((s) => s.state === "READY") ||
    activeItems.some(isClaudeReadyItem);
  const prLow = (ws.pr_status ?? "").trim().toLowerCase();
  const hasPrError =
    prLow.includes("fail") ||
    prLow.includes("error") ||
    prLow.includes("changes") ||
    prLow.includes("conflict");
  const hasPrAction = activeItems.some((it) => it.category === "PR_ACTION");
  const hasOpenPr =
    prLow === "open" ||
    prLow === "pending" ||
    prLow === "approved" ||
    (Boolean(ws.pr_url) && prLow !== "merged" && prLow !== "closed");
  const hasPriorityPerson = activeItems.some((it) => it.is_priority_person);

  const jiraLow = (ws.jira_status ?? "").trim().toLowerCase();
  const isCodeReview = CODE_REVIEW_STATUSES.has(jiraLow);
  const isInProgress = IN_PROGRESS_STATUSES.has(jiraLow);
  const isTodo = TODO_STATUSES.has(jiraLow);

  let tier: WorkstreamPriorityTier;
  if (hasIncident || hasBlockedAgent || hasPrError || maxUrgency >= 3) {
    tier = "critical";
  } else if (
    ws.is_pinned_focus ||
    isCodeReview ||
    isInProgress ||
    hasPrAction ||
    hasOpenPr ||
    hasReadyAgent ||
    hasPriorityPerson ||
    ws.is_stale ||
    (!isTodo && (maxUrgency >= 2 || maxItemScore >= 100))
  ) {
    tier = "high";
  } else if (
    activeItems.length > 0 ||
    isTodo ||
    ws.sessions.some((s) => s.state === "RUNNING")
  ) {
    tier = "normal";
  } else {
    tier = "low";
  }

  if (ws.priority_override) {
    tier = ws.priority_override;
  }

  const stageBonus = isCodeReview ? 30 : isInProgress ? 22 : isTodo ? 0 : 10;
  const openPrBonus = hasOpenPr ? 15 : 0;
  const overrideBonus =
    ws.priority_override === "critical" || ws.priority_override === "high"
      ? 20
      : 0;
  const score =
    TIER_BASE_SCORE[tier] +
    stageBonus +
    openPrBonus +
    overrideBonus +
    (ws.is_pinned_focus ? 40 : 0) +
    (hasIncident ? 25 : 0) +
    (hasBlockedAgent ? 20 : 0) +
    (hasPrError ? 15 : 0) +
    (ws.is_stale ? 10 : 0) +
    Math.min(maxItemScore, 150) * 0.25;

  return { score, tier };
}

export function deriveStandaloneItemPriority(item: AttentionItemDTO): {
  score: number;
  tier: WorkstreamPriorityTier;
} {
  let tier: WorkstreamPriorityTier;
  if (isClaudeReadyItem(item)) {
    tier = "high";
  } else if (
    item.category === "PROD_INCIDENT" ||
    item.category === "AGENT_BLOCKED" ||
    item.urgency >= 3
  ) {
    tier = "critical";
  } else if (
    item.is_priority_person ||
    item.category === "PR_ACTION" ||
    item.urgency >= 2
  ) {
    tier = "high";
  } else if (
    item.category === "DIRECT_ASK" ||
    item.category === "TEAM_ASK_UNCLAIMED" ||
    item.category === "PR_REVIEW_REQUEST" ||
    item.urgency >= 1
  ) {
    tier = "normal";
  } else {
    tier = "low";
  }

  if (item.priority_override) {
    tier = item.priority_override;
  }

  const overrideBonus =
    item.priority_override === "critical" || item.priority_override === "high"
      ? 20
      : 0;
  const score =
    TIER_BASE_SCORE[tier] +
    overrideBonus +
    Math.min(item.priority_score, 200) * 0.5;
  return { score, tier };
}

export function stripLeadingJiraKey(
  title: string,
  jiraKey?: string | null,
): string {
  const trimmed = title.trim();
  if (!jiraKey) return trimmed;
  const key = jiraKey.trim();
  if (!key) return trimmed;
  const escaped = key.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const stripped = trimmed
    .replace(new RegExp(`^${escaped}(?:\\s*[:\\-–—]\\s*|\\s+)`, "i"), "")
    .trim();
  return stripped || trimmed;
}

export interface AttentionTopic {
  id: string;
  workstream?: WorkstreamDTO;
  jiraKey?: string | null;
  title: string;
  priorityTier: WorkstreamPriorityTier;
  priorityScore: number;
  hasPriorityOverride: boolean;
  activeItems: AttentionItemDTO[];
  otherRelatedItems: AttentionItemDTO[];
  relatedSessions: ClaudeSessionDTO[];
  latestCreatedAt: string;
}

const SESSION_STATE_RANK: Record<ClaudeSessionState, number> = {
  WAITING_APPROVAL: 0,
  WAITING_INPUT: 1,
  READY: 2,
  RUNNING: 3,
  IDLE: 4,
};

export interface BuildAttentionTopicsInput {
  up_next: AttentionItemDTO[];
  workstreams?: WorkstreamDTO[];
  held_items?: AttentionItemDTO[];
  snoozed_items?: AttentionItemDTO[];
  waiting_reply_items?: AttentionItemDTO[];
}

function isUrgentItem(item: AttentionItemDTO): boolean {
  return (
    !isClaudeReadyItem(item) &&
    (item.category === "AGENT_BLOCKED" ||
      item.category === "PROD_INCIDENT" ||
      item.urgency >= 3)
  );
}

function sortActiveItems(items: AttentionItemDTO[]): AttentionItemDTO[] {
  return [...items].sort((a, b) => {
    const aUrg = isUrgentItem(a) ? 0 : 1;
    const bUrg = isUrgentItem(b) ? 0 : 1;
    if (aUrg !== bUrg) return aUrg - bUrg;
    if (b.priority_score !== a.priority_score) {
      return b.priority_score - a.priority_score;
    }
    return a.created_at.localeCompare(b.created_at);
  });
}

function sortOtherRelatedItems(items: AttentionItemDTO[]): AttentionItemDTO[] {
  return [...items].sort((a, b) => {
    const aRank = RELATED_STATUS_ORDER[a.status] ?? 99;
    const bRank = RELATED_STATUS_ORDER[b.status] ?? 99;
    if (aRank !== bRank) return aRank - bRank;
    return b.priority_score - a.priority_score;
  });
}

export function buildAttentionTopics(
  input: BuildAttentionTopicsInput | null,
): AttentionTopic[] {
  if (!input || input.up_next.length === 0) return [];

  const workstreamsById = new Map<string, WorkstreamDTO>();
  const relatedByWorkstream = new Map<string, Map<string, AttentionItemDTO>>();

  const addRelated = (item: AttentionItemDTO) => {
    if (!item.workstream_id) return;
    if (item.status === "resolved" || item.status === "muted") return;
    let bucket = relatedByWorkstream.get(item.workstream_id);
    if (!bucket) {
      bucket = new Map<string, AttentionItemDTO>();
      relatedByWorkstream.set(item.workstream_id, bucket);
    }
    if (!bucket.has(item.id)) {
      bucket.set(item.id, item);
    }
  };

  for (const ws of input.workstreams ?? []) {
    workstreamsById.set(ws.id, ws);
    for (const item of ws.items) {
      addRelated(item);
    }
  }

  for (const list of [
    input.held_items,
    input.snoozed_items,
    input.waiting_reply_items,
  ]) {
    for (const item of list ?? []) {
      addRelated(item);
    }
  }

  const groupedActive = new Map<
    string,
    { workstreamId?: string; items: AttentionItemDTO[] }
  >();

  for (const item of input.up_next) {
    const key = item.workstream_id ? item.workstream_id : `item:${item.id}`;
    const existing = groupedActive.get(key);
    if (existing) {
      existing.items.push(item);
    } else {
      groupedActive.set(key, {
        workstreamId: item.workstream_id || undefined,
        items: [item],
      });
    }
  }

  const topics: AttentionTopic[] = [];

  for (const [topicId, group] of groupedActive.entries()) {
    const ws = group.workstreamId
      ? workstreamsById.get(group.workstreamId)
      : undefined;
    const activeItems = sortActiveItems(group.items);
    const activeIds = new Set(activeItems.map((it) => it.id));

    const otherRelatedRaw: AttentionItemDTO[] = [];
    if (group.workstreamId) {
      const bucket = relatedByWorkstream.get(group.workstreamId);
      if (bucket) {
        for (const rel of bucket.values()) {
          if (
            !activeIds.has(rel.id) &&
            rel.status !== "resolved" &&
            rel.status !== "muted"
          ) {
            otherRelatedRaw.push(rel);
          }
        }
      }
    }
    const otherRelatedItems = sortOtherRelatedItems(otherRelatedRaw);

    const relatedSessions = ws
      ? [...ws.sessions]
          .filter((sess) => {
            const prefix = `claude:${sess.session_id}:`;
            return !activeItems.some(
              (it) =>
                it.source === "claude" && it.raw_event_id.startsWith(prefix),
            );
          })
          .sort((a, b) => {
            const rankDiff =
              (SESSION_STATE_RANK[a.state] ?? 9) -
              (SESSION_STATE_RANK[b.state] ?? 9);
            if (rankDiff !== 0) return rankDiff;
            return b.updated_at.localeCompare(a.updated_at);
          })
      : [];

    let priorityTier: WorkstreamPriorityTier;
    let priorityScore: number;
    if (ws) {
      const wsInput =
        !ws.priority_tier && ws.items.length === 0
          ? { ...ws, items: activeItems }
          : ws;
      const derived = deriveWorkstreamPriority(wsInput);
      priorityTier = derived.tier;
      priorityScore = derived.score;
    } else {
      let best = deriveStandaloneItemPriority(activeItems[0]);
      for (let i = 1; i < activeItems.length; i++) {
        const candidate = deriveStandaloneItemPriority(activeItems[i]);
        const tierDiff =
          PRIORITY_TIER_RANK[candidate.tier] - PRIORITY_TIER_RANK[best.tier];
        if (tierDiff < 0 || (tierDiff === 0 && candidate.score > best.score)) {
          best = candidate;
        }
      }
      priorityTier = best.tier;
      priorityScore = best.score;
    }

    const jiraKey = ws?.jira_key ?? null;
    const title = ws
      ? stripLeadingJiraKey(ws.title, ws.jira_key)
      : activeItems[0].workstream_title || activeItems[0].imperative_summary;
    const latestCreatedAt = activeItems.reduce(
      (latest, it) => (it.created_at > latest ? it.created_at : latest),
      activeItems[0].created_at,
    );

    topics.push({
      id: topicId,
      workstream: ws,
      jiraKey,
      title,
      priorityTier,
      priorityScore,
      hasPriorityOverride: ws
        ? Boolean(ws.priority_override)
        : activeItems.some((it) => Boolean(it.priority_override)),
      activeItems,
      otherRelatedItems,
      relatedSessions,
      latestCreatedAt,
    });
  }

  topics.sort((a, b) => {
    const tierDiff =
      PRIORITY_TIER_RANK[a.priorityTier] - PRIORITY_TIER_RANK[b.priorityTier];
    if (tierDiff !== 0) return tierDiff;
    if (b.priorityScore !== a.priorityScore) {
      return b.priorityScore - a.priorityScore;
    }
    return a.latestCreatedAt.localeCompare(b.latestCreatedAt);
  });

  return topics;
}

export interface PartitionedAttentionTopics {
  visibleTierGroups: Array<{
    tier: WorkstreamPriorityTier;
    meta: (typeof SIDEBAR_PRIORITY_META)[WorkstreamPriorityTier];
    topics: AttentionTopic[];
  }>;
  lowPriorityTopics: AttentionTopic[];
  orderedActiveItems: AttentionItemDTO[];
}

export function partitionAttentionTopics(
  topics: AttentionTopic[],
): PartitionedAttentionTopics {
  const visibleTierGroups = (["critical", "high", "normal"] as const)
    .map((tier) => ({
      tier,
      meta: SIDEBAR_PRIORITY_META[tier],
      topics: topics.filter((t) => t.priorityTier === tier),
    }))
    .filter((group) => group.topics.length > 0);

  const lowPriorityTopics = topics.filter((t) => t.priorityTier === "low");

  const orderedActiveItems: AttentionItemDTO[] = [];
  for (const group of visibleTierGroups) {
    for (const topic of group.topics) {
      orderedActiveItems.push(...topic.activeItems);
    }
  }
  for (const topic of lowPriorityTopics) {
    orderedActiveItems.push(...topic.activeItems);
  }

  return {
    visibleTierGroups,
    lowPriorityTopics,
    orderedActiveItems,
  };
}
