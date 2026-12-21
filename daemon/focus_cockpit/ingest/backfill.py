"""Retrospective backfill runner and tuning-signal inspector."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from focus_cockpit.config import ProfileConfig
from focus_cockpit.correlator import (
    auto_resolve_completed_workstreams,
    correlate_workstream,
)
from focus_cockpit.db import Database, utc_now_iso
from focus_cockpit.enricher import (
    Enricher,
    classify_deterministic,
    reconcile_slack_pr_items,
)
from focus_cockpit.ingest.claude import scan_claude_projects
from focus_cockpit.ingest.github import poll_github
from focus_cockpit.ingest.jira import poll_jira
from focus_cockpit.ingest.mcp_config import MCPGatewayClient, compute_content_hash
from focus_cockpit.ingest.sentry import poll_sentry
from focus_cockpit.ingest.slack import poll_slack
from focus_cockpit.models import (
    EventSource,
    ItemCategory,
    ItemStatus,
    RawEventRecord,
    SourceHealthDTO,
    SourceHealthStatus,
)
from focus_cockpit.ranker import rank_all

_SUBTEAM_RE = re.compile(r"<!subteam\^[A-Z0-9]+\|(@[^>]+)>")
_GROUP_TAG_RE = re.compile(r"(?<!\w)(@[a-z][a-z0-9._-]{2,32})", re.IGNORECASE)
_JIRA_PREFIX_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,9})-\d+\b")
_IGNORED_PREFIXES = {"UTF", "SHA", "HTTP", "HTTPS", "TLS", "JDK", "JAVA", "ISO", "RFC", "API", "SQL", "AWS", "GCP", "CPU", "RAM", "PDF", "JWT", "OIDC", "OAUTH"}


def _is_vpn_or_gateway_error(detail: str) -> bool:
    low = detail.lower()
    return any(tok in low for tok in ("403", "401", "returned no tools", "timed out", "connection"))


def _is_self_sender(sender: str, profile: ProfileConfig) -> bool:
    low = sender.strip().lower()
    if not low:
        return False
    handles = profile.user_handles
    exact = {
        handles.slack_id.strip().lower(),
        handles.slack_display.strip().lower(),
        handles.github_login.strip().lower(),
        handles.jira_user.strip().lower(),
        handles.email.strip().lower(),
    } - {""}
    if low in exact:
        return True
    first_token = handles.slack_display.strip().split()[0].lower() if handles.slack_display.strip() else ""
    if len(first_token) >= 3 and low.startswith(first_token):
        return True
    return False


async def _run_gh_search_prs(
    *,
    role_flag: str,
    since_date: str,
    limit: int = 15,
    host: str = "github.com",
) -> list[dict[str, Any]]:
    cmd = ["gh", "search", "prs"]
    if host and host.strip().lower() != "github.com":
        cmd.extend(["--hostname", host.strip()])
    cmd.extend(
        [
            role_flag,
            f"--updated=>={since_date}",
            f"--limit={limit}",
            "--json",
            "number,title,url,state,updatedAt,repository",
        ]
    )
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=20.0)
    except (FileNotFoundError, asyncio.TimeoutError, OSError):
        return []

    if proc.returncode != 0 or not stdout:
        return []
    try:
        data = json.loads(stdout.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return []
    return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []


def _add_ledger_once(
    db: Database,
    *,
    source: EventSource,
    category: ItemCategory,
    summary: str,
    deep_link: str | None,
    completed_at: str,
) -> bool:
    existing = db.list_shadow_ledger(limit=500)
    for entry in existing:
        if entry.deep_link and deep_link and entry.deep_link == deep_link and entry.category == category:
            return False
        if entry.summary == summary and entry.source == source and entry.category == category:
            return False
    db.add_shadow_ledger_entry(
        source=source,
        category=category,
        summary=summary,
        deep_link=deep_link,
        item_id=None,
        completed_at=completed_at,
    )
    return True


async def _backfill_github_retrospective(
    db: Database,
    profile: ProfileConfig,
    *,
    since_date: str,
    enrich_fn: Any,
) -> dict[str, int]:
    now = utc_now_iso()
    authored = await _run_gh_search_prs(
        role_flag="--author=@me",
        since_date=since_date,
        limit=15,
        host=profile.github.host,
    )
    reviewed = await _run_gh_search_prs(
        role_flag="--reviewed-by=@me",
        since_date=since_date,
        limit=15,
        host=profile.github.host,
    )

    open_enriched = 0
    ledger_added = 0

    for pr in authored:
        repo_obj = pr.get("repository") or {}
        repo = str(repo_obj.get("nameWithOwner") or repo_obj.get("name") or "")
        number = pr.get("number")
        title = str(pr.get("title") or "").strip()
        url = str(pr.get("url") or "") or None
        state = str(pr.get("state") or "").lower()
        updated_at = str(pr.get("updatedAt") or now)
        if not repo or number is None:
            continue

        correlate_workstream(
            db,
            profile,
            text=f"{repo} PR #{number} {title}",
            repo_path=None,
            pr_url=url,
            title_hint=title[:90] or f"{repo}#{number}",
            pr_status=state.upper() or None,
        )

        if state == "open":
            payload = {
                "kind": "authored_pr",
                "repo": repo,
                "number": number,
                "title": title,
                "url": url,
                "updated_at": updated_at,
                "state": state,
            }
            rec, changed = db.upsert_raw_event(
                source=EventSource.github,
                external_ref=f"{repo}#{number}",
                deep_link=url,
                content_hash=compute_content_hash(payload),
                payload=payload,
                ingested_at=now,
            )
            if changed:
                await enrich_fn(rec, True)
                open_enriched += 1
        elif state == "merged":
            short_repo = repo.split("/")[-1]
            if _add_ledger_once(
                db,
                source=EventSource.github,
                category=ItemCategory.PR_ACTION,
                summary=f"Merged PR {short_repo}#{number}: {title}",
                deep_link=url,
                completed_at=updated_at,
            ):
                ledger_added += 1

    for pr in reviewed:
        repo_obj = pr.get("repository") or {}
        repo = str(repo_obj.get("nameWithOwner") or repo_obj.get("name") or "")
        number = pr.get("number")
        title = str(pr.get("title") or "").strip()
        url = str(pr.get("url") or "") or None
        updated_at = str(pr.get("updatedAt") or now)
        if not repo or number is None:
            continue
        short_repo = repo.split("/")[-1]
        if _add_ledger_once(
            db,
            source=EventSource.github,
            category=ItemCategory.PR_REVIEW_REQUEST,
            summary=f"Reviewed PR {short_repo}#{number}: {title}",
            deep_link=url,
            completed_at=updated_at,
        ):
            ledger_added += 1

    return {
        "authored_fetched": len(authored),
        "reviewed_fetched": len(reviewed),
        "open_enriched": open_enriched,
        "ledger_added": ledger_added,
    }


def collect_tuning_signals(db: Database, profile: ProfileConfig) -> dict[str, Any]:
    """Scan ingested raw_events to surface real team tags, channels, senders, and prefixes."""
    team_tags: Counter[str] = Counter()
    slack_channels: Counter[str] = Counter()
    senders: Counter[str] = Counter()
    jira_prefixes: Counter[str] = Counter()
    repos: Counter[str] = Counter()

    service_tokens = tuple(
        tok
        for svc in profile.owned_services
        for tok in re.split(r"[^a-z0-9]+", svc.lower())
        if len(tok) >= 3
    )
    team_tag_keywords = (
        "team", "squad", "backend", "frontend", "platform", "infra", "ops", "qa", "devops", "oncall", "support", "eng", "dev", *service_tokens
    )

    with db._lock:
        rows = db._conn.execute("SELECT source, payload_json FROM raw_events").fetchall()
    for row in rows:
        source = str(row["source"])
        try:
            payload = json.loads(row["payload_json"])
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue

        text_parts: list[str] = []
        for field in ("text", "summary", "title"):
            val = payload.get(field)
            if isinstance(val, str):
                text_parts.append(val)

        if source == "slack":
            ch = str(payload.get("channel_name") or payload.get("channel_id") or "").strip()
            if ch:
                slack_channels[f"#{ch.lstrip('#')}"] += 1
            user = str(payload.get("user") or "").strip()
            if user and not _is_self_sender(user, profile):
                senders[user] += 1
            for rep in payload.get("replies") or []:
                if not isinstance(rep, dict):
                    continue
                rep_user = str(rep.get("user") or "").strip()
                if rep_user and not _is_self_sender(rep_user, profile):
                    senders[rep_user] += 1
                if isinstance(rep.get("text"), str):
                    text_parts.append(rep["text"])

        if source == "github" and payload.get("repo"):
            repos[str(payload["repo"])] += 1

        if source == "jira":
            pk = str(payload.get("project_key") or "").strip().upper()
            if pk:
                jira_prefixes[pk] += 1

        combined = "\n".join(text_parts)
        for subteam in _SUBTEAM_RE.findall(combined):
            team_tags[subteam.lower()] += 1
        for tag in _GROUP_TAG_RE.findall(combined):
            low = tag.lower()
            if low in {"@here", "@channel", "@everyone"}:
                team_tags[low] += 1
            elif any(tok in low for tok in team_tag_keywords):
                team_tags[low] += 1
        for pref in _JIRA_PREFIX_RE.findall(combined):
            if pref not in _IGNORED_PREFIXES:
                jira_prefixes[pref] += 1

    return {
        "team_tags": [{"tag": k, "count": v} for k, v in team_tags.most_common(15)],
        "slack_channels": [{"channel": k, "count": v} for k, v in slack_channels.most_common(15)],
        "frequent_senders": [{"sender": k, "count": v} for k, v in senders.most_common(15)],
        "jira_prefixes": [{"prefix": k, "count": v} for k, v in jira_prefixes.most_common(15)],
        "github_repos": [{"repo": k, "count": v} for k, v in repos.most_common(15)],
    }


async def run_backfill(
    db: Database,
    profile: ProfileConfig,
    *,
    days: int = 10,
    sources: Sequence[str] = ("github", "slack", "jira", "claude"),
    clear: bool = False,
    mcp_client: MCPGatewayClient | None = None,
) -> dict[str, Any]:
    """Run a retrospective multi-source backfill, enrich via local LLM, and build inspection report."""
    if clear:
        db.clear_all_data()

    since_dt = datetime.now(timezone.utc) - timedelta(days=max(1, days))
    since_date = since_dt.strftime("%Y-%m-%d")

    enricher = Enricher(db, profile)
    client = mcp_client if mcp_client is not None else MCPGatewayClient.from_profile(profile, timeout_seconds=20.0)

    llm_stats: dict[str, Any] = {
        "provider": profile.llm.provider,
        "model": profile.llm.model,
        "calls": 0,
        "total_seconds": 0.0,
        "avg_seconds": 0.0,
        "fallback_matches": 0,
    }

    async def _enrich_with_stats(record: RawEventRecord, changed: bool = True) -> None:
        t0 = time.perf_counter()
        item = await enricher.process_raw_event(record, changed=changed)
        dt = time.perf_counter() - t0
        llm_stats["calls"] += 1
        llm_stats["total_seconds"] = round(llm_stats["total_seconds"] + dt, 3)
        if item is not None:
            fb = classify_deterministic(record, profile, db.list_feedback_rules())
            if item.imperative_summary == fb.imperative_summary and (item.llm_reason or "") == fb.mute_or_rank_reason:
                llm_stats["fallback_matches"] += 1

    health_list: list[SourceHealthDTO] = []
    source_set = {s.strip().lower() for s in sources if s.strip()}

    if "github" in source_set:
        gh_health = await poll_github(db, profile, client, on_raw_event=_enrich_with_stats)
        retro = await _backfill_github_retrospective(
            db, profile, since_date=since_date, enrich_fn=_enrich_with_stats
        )
        detail = (
            f"{gh_health.detail}; retro authored={retro['authored_fetched']}, "
            f"reviewed={retro['reviewed_fetched']}, ledger+={retro['ledger_added']}"
        )
        health_list.append(gh_health.model_copy(update={"detail": detail}))

    if "slack" in source_set:
        extra_queries: list[str] = []
        if profile.user_handles.slack_id:
            extra_queries.append(f"<@{profile.user_handles.slack_id}>")
        if profile.user_handles.slack_display:
            first_name = profile.user_handles.slack_display.split()[0]
            if first_name:
                extra_queries.append(first_name)
        slack_health = await poll_slack(
            db,
            profile,
            client,
            on_raw_event=_enrich_with_stats,
            after_date=since_date,
            limit=12,
            extra_queries=extra_queries,
        )
        if slack_health.status == SourceHealthStatus.degraded and _is_vpn_or_gateway_error(slack_health.detail):
            slack_health = slack_health.model_copy(
                update={"detail": f"{slack_health.detail} (check VPN or MCP gateway connectivity/auth)"}
            )
        health_list.append(slack_health)

    if "jira" in source_set:
        jira_health = await poll_jira(
            db,
            profile,
            client,
            on_raw_event=_enrich_with_stats,
            days=days,
            max_results=20,
        )
        if jira_health.status == SourceHealthStatus.degraded and _is_vpn_or_gateway_error(jira_health.detail):
            jira_health = jira_health.model_copy(
                update={"detail": f"{jira_health.detail} (check VPN or MCP gateway connectivity/auth)"}
            )
        health_list.append(jira_health)

    if "sentry" in source_set:
        sentry_health = await poll_sentry(
            db,
            profile,
            client,
            on_raw_event=_enrich_with_stats,
        )
        health_list.append(sentry_health)

    if "claude" in source_set:
        sessions = scan_claude_projects(
            db,
            Path(profile.claude.projects_dir).expanduser(),
            stale_hook_seconds=profile.claude.stale_hook_seconds,
            active_window_seconds=int(profile.claude.active_window_hours * 3600),
        )
        for sess in sessions:
            ws_id = correlate_workstream(
                db,
                profile,
                text=f"{sess.repo_name} {sess.git_branch or ''} {sess.last_summary or ''}",
                repo_path=sess.cwd,
                git_branch=sess.git_branch,
            )
            if ws_id and sess.workstream_id != ws_id:
                db.upsert_claude_session(
                    session_id=sess.session_id,
                    cwd=sess.cwd,
                    state=sess.state,
                    workstream_id=ws_id,
                    git_branch=sess.git_branch,
                    last_summary=sess.last_summary,
                    diff_stat=sess.diff_stat,
                    terminal_target=sess.terminal_target,
                    updated_at=sess.updated_at,
                )
        health_list.append(
            SourceHealthDTO(
                name="claude",
                status=SourceHealthStatus.ok,
                detail=f"Scanned {len(sessions)} recent session(s)",
                last_sync_at=utc_now_iso(),
            )
        )

    await reconcile_slack_pr_items(db, profile)
    auto_resolve_completed_workstreams(db)
    rank_all(db)

    if llm_stats["calls"] > 0:
        llm_stats["avg_seconds"] = round(llm_stats["total_seconds"] / llm_stats["calls"], 3)

    all_items = db.list_attention_items()
    workstreams = db.list_workstreams()
    sessions = db.list_claude_sessions()
    ledger = db.list_shadow_ledger(limit=200)

    items_preview = [
        {
            "id": it.id,
            "source": it.source.value,
            "status": it.status.value,
            "category": it.category.value,
            "effort_bucket": it.effort_bucket.value,
            "urgency": it.urgency,
            "score": round(it.priority_score, 1),
            "workstream_id": it.workstream_id,
            "sender": it.sender,
            "channel_or_context": it.channel_or_context,
            "imperative_summary": it.imperative_summary,
            "llm_reason": it.llm_reason,
            "deep_link": it.deep_link,
        }
        for it in sorted(all_items, key=lambda x: x.priority_score, reverse=True)
    ]

    workstreams_preview = [
        {
            "id": ws.id,
            "jira_key": ws.jira_key,
            "title": ws.title,
            "repo_path": ws.repo_path,
            "pr_url": ws.pr_url,
            "pr_status": ws.pr_status,
        }
        for ws in workstreams
    ]

    counts = {
        "workstreams": len(workstreams),
        "claude_sessions": len(sessions),
        "items_total": len(all_items),
        "active": sum(1 for it in all_items if it.status == ItemStatus.active),
        "held": sum(1 for it in all_items if it.status == ItemStatus.held),
        "muted": sum(1 for it in all_items if it.status == ItemStatus.muted),
        "resolved": sum(1 for it in all_items if it.status == ItemStatus.resolved),
        "shadow_ledger": len(ledger),
    }

    return {
        "since_date": since_date,
        "days": days,
        "source_health": [h.model_dump(mode="json") for h in health_list],
        "counts": counts,
        "llm_stats": llm_stats,
        "discovered": collect_tuning_signals(db, profile),
        "workstreams_preview": workstreams_preview,
        "items_preview": items_preview,
        "ledger_preview": [
            {
                "source": e.source.value,
                "category": e.category.value,
                "summary": e.summary,
                "completed_at": e.completed_at,
            }
            for e in ledger[:20]
        ],
    }


def format_backfill_report(report: dict[str, Any]) -> str:
    """Format a structured backfill report into a readable CLI summary."""
    lines: list[str] = [
        f"=== Focus Cockpit Backfill (since {report['since_date']}, {report['days']}d) ===",
        "",
        "Source Health:",
    ]
    for h in report["source_health"]:
        lines.append(f"  - {h['name']:<8} [{h['status']}] {h['detail']}")

    c = report["counts"]
    lines.extend(
        [
            "",
            f"Counts: workstreams={c['workstreams']}, sessions={c['claude_sessions']}, "
            f"items={c['items_total']} (active={c['active']}, held={c['held']}, muted={c['muted']}, resolved={c['resolved']}), "
            f"shadow_ledger={c['shadow_ledger']}",
        ]
    )

    llm = report["llm_stats"]
    lines.append(
        f"LLM ({llm['provider']}:{llm['model']}): calls={llm['calls']}, "
        f"total={llm['total_seconds']}s, avg={llm['avg_seconds']}s, "
        f"fallback_matches={llm['fallback_matches']}"
    )

    disc = report["discovered"]
    lines.extend(["", "Tuning Signals (for profile.yaml):"])
    lines.append(
        "  team_tags:        "
        + (", ".join(f"{x['tag']}({x['count']})" for x in disc["team_tags"]) or "none")
    )
    lines.append(
        "  slack_channels:   "
        + (", ".join(f"{x['channel']}({x['count']})" for x in disc["slack_channels"]) or "none")
    )
    lines.append(
        "  frequent_senders: "
        + (", ".join(f"{x['sender']}({x['count']})" for x in disc["frequent_senders"][:10]) or "none")
    )
    lines.append(
        "  jira_prefixes:    "
        + (", ".join(f"{x['prefix']}({x['count']})" for x in disc["jira_prefixes"]) or "none")
    )
    lines.append(
        "  github_repos:     "
        + (", ".join(f"{x['repo']}({x['count']})" for x in disc["github_repos"]) or "none")
    )

    if report["items_preview"]:
        lines.extend(["", "Classified Attention Items:"])
        for it in report["items_preview"]:
            ctx = f" [{it['channel_or_context']}]" if it.get("channel_or_context") else ""
            sender = f" from {it['sender']}" if it.get("sender") else ""
            ws = f" ({it['workstream_id']})" if it.get("workstream_id") else ""
            lines.append(
                f"  - [{it['source']}/{it['status']}] {it['category']} {it['effort_bucket']} "
                f"u={it['urgency']} score={it['score']}{ws}{ctx}{sender}"
            )
            lines.append(f"      Summary: {it['imperative_summary']}")
            if it.get("llm_reason"):
                lines.append(f"      Reason:  {it['llm_reason']}")

    if report["ledger_preview"]:
        lines.extend(["", "Shadow Ledger (top 20):"])
        for e in report["ledger_preview"]:
            lines.append(f"  - [{e['source']}] {e['category']}: {e['summary']}")

    return "\n".join(lines)
