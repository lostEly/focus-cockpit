"""Read-only Sentry MCP poller with exact query filtering, spike detection, and PagerDuty on-duty gating."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from focus_cockpit.config import ProfileConfig
from focus_cockpit.db import Database, utc_now_iso
from focus_cockpit.ingest.mcp_config import (
    MCPGatewayClient,
    compute_content_hash,
    extract_records,
    is_read_only_tool,
    notify_raw_event,
)
from focus_cockpit.ingest.pagerduty import resolve_on_duty
from focus_cockpit.models import (
    EventSource,
    RawEventRecord,
    SourceHealthDTO,
    SourceHealthStatus,
)

logger = logging.getLogger(__name__)

_SENTRY_COUNTS_STATE_KEY = "sentry_counts_json"


def _pick_tool(tools: list[str], candidates: tuple[str, ...]) -> str | None:
    read_only = [t for t in tools if is_read_only_tool(t)]
    lower_map = {t.lower(): t for t in read_only}
    for cand in candidates:
        if cand in lower_map:
            return lower_map[cand]
    for cand in candidates:
        for low, orig in lower_map.items():
            if cand in low:
                return orig
    return None


def _parse_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _issue_service_name(issue: dict[str, Any]) -> str:
    proj = issue.get("project")
    if isinstance(proj, dict):
        return str(proj.get("slug") or proj.get("name") or "")
    return str(issue.get("service") or issue.get("project_slug") or proj or "")


def _load_prev_counts(db: Database) -> dict[str, int]:
    raw = db.get_app_state(_SENTRY_COUNTS_STATE_KEY)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): _parse_int(v) for k, v in data.items()}


async def _run_sentry_sync(
    db: Database,
    profile: ProfileConfig,
    *,
    tools: list[str],
    call_tool: Callable[[str, dict[str, Any]], Any],
    on_raw_event: Callable[[RawEventRecord], Any] | None = None,
    now: str,
) -> SourceHealthDTO:
    list_tool = _pick_tool(
        tools,
        ("mcp-sentry-prod-search-issues", "list_issues", "search_issues", "sentry_list_issues", "get_issues"),
    )
    if not list_tool:
        return SourceHealthDTO(
            name="sentry",
            status=SourceHealthStatus.degraded,
            detail="Sentry MCP server lacks read-only issue search tool",
            last_sync_at=now,
        )

    is_search_issues_schema = "search-issues" in list_tool.lower() or "search_issues" in list_tool.lower()
    sentry_cfg = profile.sentry
    configured_project = sentry_cfg.project.strip()
    configured_query = (sentry_cfg.query or "is:unresolved").strip()
    owned = [s.strip().lower() for s in profile.owned_services if s.strip()]
    collected: dict[str, dict[str, Any]] = {}

    if configured_project:
        # Explicit Sentry project + query filter (no client-side slug dropping).
        if is_search_issues_schema:
            args: dict[str, Any] = {
                "projectSlugOrId": configured_project,
                "query": configured_query,
                "period": sentry_cfg.period or "14d",
                "sort": sentry_cfg.sort or "date",
                "limit": 25,
            }
            if sentry_cfg.organization.strip():
                args["organizationSlug"] = sentry_cfg.organization.strip()
        else:
            args = {
                "project": configured_project,
                "query": configured_query,
                "limit": 25,
            }
            if sentry_cfg.organization.strip():
                args["organizationSlug"] = sentry_cfg.organization.strip()
        res = await call_tool(list_tool, args)
        for issue in extract_records(res, keys=("issues",)):
            issue_id = str(issue.get("id") or issue.get("shortId") or "")
            if issue_id:
                collected[issue_id] = issue
    elif owned:
        for service in profile.owned_services:
            svc = service.strip()
            if not svc:
                continue
            args = (
                {
                    "projectSlugOrId": svc,
                    "query": configured_query,
                    "period": sentry_cfg.period or "14d",
                    "sort": sentry_cfg.sort or "date",
                    "limit": 25,
                }
                if is_search_issues_schema
                else {"project": svc, "query": configured_query, "limit": 25}
            )
            res = await call_tool(list_tool, args)
            for issue in extract_records(res, keys=("issues",)):
                issue_id = str(issue.get("id") or issue.get("shortId") or "")
                if not issue_id:
                    continue
                issue_svc = _issue_service_name(issue).lower()
                if issue_svc and issue_svc not in owned:
                    continue
                collected[issue_id] = issue
    else:
        args = (
            {
                "query": configured_query,
                "period": sentry_cfg.period or "14d",
                "sort": sentry_cfg.sort or "date",
                "limit": 25,
            }
            if is_search_issues_schema
            else {"query": configured_query, "limit": 25}
        )
        res = await call_tool(list_tool, args)
        for issue in extract_records(res, keys=("issues",)):
            issue_id = str(issue.get("id") or issue.get("shortId") or "")
            if issue_id:
                collected[issue_id] = issue

    prev_counts = _load_prev_counts(db)
    new_counts = dict(prev_counts)
    changed_count = 0

    for issue_id, issue in collected.items():
        count = _parse_int(issue.get("count"))
        prev_count = prev_counts.get(issue_id)
        event_delta = count - prev_count if prev_count is not None else count
        level = str(issue.get("level") or "error").lower()
        is_spike = prev_count is not None and event_delta > 0 and (
            event_delta >= 5 or event_delta >= max(2, int(prev_count * 0.5))
        )

        if level == "fatal" or (is_spike and (event_delta >= 10 or (prev_count and count >= prev_count * 2))):
            urgency_hint = 3
        elif is_spike or level == "error":
            urgency_hint = 2
        else:
            urgency_hint = 1

        new_counts[issue_id] = count
        service_name = _issue_service_name(issue)
        permalink = issue.get("permalink") or issue.get("url")
        payload = {
            "issue_id": issue_id,
            "short_id": issue.get("shortId"),
            "service": service_name,
            "title": str(issue.get("title") or ""),
            "culprit": str(issue.get("culprit") or ""),
            "level": level,
            "status": str(issue.get("status") or "unresolved"),
            "count": count,
            "previous_count": prev_count,
            "event_delta": event_delta,
            "is_spike": is_spike,
            "urgency_hint": urgency_hint,
            "permalink": permalink,
        }
        content_hash = compute_content_hash(payload)
        record, changed = db.upsert_raw_event(
            source=EventSource.sentry,
            external_ref=issue_id,
            deep_link=str(permalink) if permalink else None,
            content_hash=content_hash,
            payload=payload,
            ingested_at=now,
        )
        if changed:
            changed_count += 1
            await notify_raw_event(on_raw_event, record)

    db.set_app_state(_SENTRY_COUNTS_STATE_KEY, json.dumps(new_counts, sort_keys=True))

    return SourceHealthDTO(
        name="sentry",
        status=SourceHealthStatus.ok,
        detail=f"Synced {len(collected)} issues ({changed_count} new/updated)",
        last_sync_at=now,
    )


async def poll_sentry(
    db: Database,
    profile: ProfileConfig,
    mcp_client: MCPGatewayClient | None = None,
    on_raw_event: Callable[[RawEventRecord], Any] | None = None,
) -> SourceHealthDTO:
    """Poll Sentry MCP server for filtered issues, gated by PagerDuty on-duty status when enabled."""
    now = utc_now_iso()

    if profile.sentry.only_when_on_duty:
        duty = await resolve_on_duty(db, profile)
        if not duty.on_duty:
            return SourceHealthDTO(
                name="sentry",
                status=SourceHealthStatus.ok,
                detail=f"Off duty ({duty.detail}) — Sentry alerts suppressed",
                last_sync_at=now,
            )

    if mcp_client is None:
        return SourceHealthDTO(
            name="sentry",
            status=SourceHealthStatus.unconfigured,
            detail="No MCP gateway configured",
            last_sync_at=now,
        )

    server = mcp_client.find_server(["sentry-prod", "sentry"])
    if server is None:
        return SourceHealthDTO(
            name="sentry",
            status=SourceHealthStatus.unconfigured,
            detail="No Sentry MCP server configured",
            last_sync_at=now,
        )

    if hasattr(mcp_client, "open_read_only_session"):
        try:
            async with mcp_client.open_read_only_session(server) as session:
                tools = await session.list_tools()
                if not tools:
                    return SourceHealthDTO(
                        name="sentry",
                        status=SourceHealthStatus.degraded,
                        detail=f"Sentry MCP server '{server.name}' returned no tools",
                        last_sync_at=now,
                    )
                return await _run_sentry_sync(
                    db,
                    profile,
                    tools=tools,
                    call_tool=session.call_read_only_tool,
                    on_raw_event=on_raw_event,
                    now=now,
                )
        except Exception as exc:
            logger.warning("Sentry MCP session failed on '%s': %s", server.name, exc)
            return SourceHealthDTO(
                name="sentry",
                status=SourceHealthStatus.degraded,
                detail=f"Sentry MCP error: {exc}",
                last_sync_at=now,
            )

    tools = await mcp_client.list_tools(server)
    if not tools:
        return SourceHealthDTO(
            name="sentry",
            status=SourceHealthStatus.degraded,
            detail=f"Sentry MCP server '{server.name}' returned no tools",
            last_sync_at=now,
        )

    return await _run_sentry_sync(
        db,
        profile,
        tools=tools,
        call_tool=lambda tool, args: mcp_client.call_read_only_tool(server, tool, args),
        on_raw_event=on_raw_event,
        now=now,
    )
