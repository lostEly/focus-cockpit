"""Read-only Jira MCP poller with watermark tracking and Atlassian Rovo v2 support."""

from __future__ import annotations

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
from focus_cockpit.models import (
    EventSource,
    RawEventRecord,
    SourceHealthDTO,
    SourceHealthStatus,
)

logger = logging.getLogger(__name__)

_JIRA_WATERMARK_KEY = "jira_last_watermark"
_ATLASSIAN_CLOUD_ID_KEY = "atlassian_cloud_id"
_ATLASSIAN_SITE_URL_KEY = "atlassian_site_url"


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


def _escape_jql_string(value: str) -> str:
    """Escape backslashes and double quotes for safe JQL string interpolation."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _build_jql(
    profile: ProfileConfig,
    watermark: str | None,
    *,
    days: int | None = None,
) -> str:
    if profile.jira.current_sprint_only:
        if days is not None:
            return (
                "assignee = currentUser() AND sprint in openSprints() "
                "AND statusCategory != Done ORDER BY updated DESC"
            )
        jql = (
            '((assignee = currentUser() AND sprint in openSprints() AND statusCategory != Done)'
            ' OR (labels = "blocker" AND sprint in openSprints() AND statusCategory != Done))'
        )
        if watermark:
            jql = f'{jql} AND updated >= "{_escape_jql_string(watermark)}"'
        return f"{jql} ORDER BY updated DESC"

    if days is not None:
        return f"assignee = currentUser() AND updated >= -{int(days)}d ORDER BY updated DESC"

    clauses = [
        "(assignee = currentUser() AND statusCategory != Done)",
        '(labels = "blocker" AND sprint in openSprints())',
    ]
    jira_user = profile.user_handles.jira_user.strip()
    if jira_user:
        clauses.append(f'comment ~ "{_escape_jql_string(jira_user)}"')
    jql = f"({' OR '.join(clauses)})"
    if watermark:
        jql = f'{jql} AND updated >= "{_escape_jql_string(watermark)}"'
    return f"{jql} ORDER BY updated DESC"


def _extract_issue_fields(issue: dict[str, Any], site_url: str | None = None) -> dict[str, Any]:
    fields = issue.get("fields") if isinstance(issue.get("fields"), dict) else {}
    key = str(issue.get("key") or issue.get("id") or "")
    summary = str(fields.get("summary") or issue.get("summary") or issue.get("title") or "")
    status_obj = fields.get("status") if isinstance(fields.get("status"), dict) else {}
    status = str(status_obj.get("name") or issue.get("status") or "")
    priority_obj = fields.get("priority") if isinstance(fields.get("priority"), dict) else {}
    priority = str(priority_obj.get("name") or issue.get("priority") or "")
    labels = list(fields.get("labels") or issue.get("labels") or [])
    updated = str(fields.get("updated") or issue.get("updated") or issue.get("updated_at") or "")

    raw_url = issue.get("url") or issue.get("browse_url") or issue.get("self")
    url: str | None = str(raw_url) if raw_url else None
    if key and site_url and (not url or "/rest/api/" in url):
        url = f"{site_url.rstrip('/')}/browse/{key}"

    comments_raw = issue.get("comments")
    if isinstance(comments_raw, dict):
        comments = extract_records(comments_raw, keys=("comments",))
    elif isinstance(comments_raw, list):
        comments = [c for c in comments_raw if isinstance(c, dict)]
    else:
        field_comments = fields.get("comment")
        comments = extract_records(field_comments, keys=("comments",)) if field_comments else []

    project_obj = fields.get("project") if isinstance(fields.get("project"), dict) else {}
    project_key = str(project_obj.get("key") or "")

    return {
        "key": key,
        "summary": summary,
        "status": status,
        "priority": priority,
        "labels": labels,
        "updated": updated,
        "url": url,
        "project_key": project_key,
        "comments": comments,
    }


async def _resolve_atlassian_cloud(
    db: Database,
    tools: list[str],
    call_tool: Callable[[str, dict[str, Any]], Any],
) -> tuple[str | None, str | None]:
    cached_id = db.get_app_state(_ATLASSIAN_CLOUD_ID_KEY)
    cached_url = db.get_app_state(_ATLASSIAN_SITE_URL_KEY)
    if cached_id:
        return cached_id, cached_url

    res_tool = _pick_tool(tools, ("atlassian-rovo-v2-get-accessible-atlassian-resources", "accessible-atlassian-resources"))
    if not res_tool:
        return None, None

    res = await call_tool(res_tool, {})
    resources = extract_records(res, keys=("resources",))
    if not resources:
        return None, None

    first = resources[0]
    cloud_id = str(first.get("cloudId") or first.get("id") or "").strip() or None
    site_url = str(first.get("url") or "").strip() or None
    if cloud_id:
        db.set_app_state(_ATLASSIAN_CLOUD_ID_KEY, cloud_id)
    if site_url:
        db.set_app_state(_ATLASSIAN_SITE_URL_KEY, site_url)
    return cloud_id, site_url


async def _run_jira_sync(
    db: Database,
    profile: ProfileConfig,
    *,
    tools: list[str],
    call_tool: Callable[[str, dict[str, Any]], Any],
    days: int | None = None,
    max_results: int = 30,
    on_raw_event: Callable[[RawEventRecord], Any] | None = None,
    now: str,
) -> SourceHealthDTO:
    search_tool = _pick_tool(
        tools,
        (
            "atlassian-rovo-v2-search-jira-issues-using-jql",
            "search-jira-issues-using-jql",
            "jira_search_issues",
            "search_issues",
            "jira_search",
            "search_jira_issues",
            "list_issues",
        ),
    )
    if not search_tool:
        return SourceHealthDTO(
            name="jira",
            status=SourceHealthStatus.degraded,
            detail="Jira MCP server lacks read-only search tool",
            last_sync_at=now,
        )

    is_rovo_v2 = "rovo-v2" in search_tool.lower() or "using-jql" in search_tool.lower()
    cloud_id: str | None = None
    site_url: str | None = None
    if is_rovo_v2:
        cloud_id, site_url = await _resolve_atlassian_cloud(db, tools, call_tool)
        if not cloud_id:
            return SourceHealthDTO(
                name="jira",
                status=SourceHealthStatus.degraded,
                detail="Could not discover Atlassian cloudId",
                last_sync_at=now,
            )

    watermark = None if days is not None else db.get_app_state(_JIRA_WATERMARK_KEY)
    jql = _build_jql(profile, watermark, days=days)
    args: dict[str, Any] = {"jql": jql, "maxResults": max_results}
    if cloud_id:
        args["cloudId"] = cloud_id

    res = await call_tool(search_tool, args)
    issues = extract_records(res, keys=("issues",))

    jira_user = profile.user_handles.jira_user.strip().lower()
    max_updated = db.get_app_state(_JIRA_WATERMARK_KEY) or ""
    changed_count = 0
    ingested = 0

    for raw_issue in issues:
        info = _extract_issue_fields(raw_issue, site_url=site_url)
        key = info["key"]
        if not key:
            continue

        updated = info["updated"]
        if updated and updated > max_updated:
            max_updated = updated

        mention_comments: list[dict[str, str]] = []
        for comment in info["comments"]:
            body = str(comment.get("body") or comment.get("text") or "")
            created = str(comment.get("created") or comment.get("updated") or "")
            if watermark and created and created < watermark:
                continue
            if not jira_user or jira_user in body.lower():
                author = comment.get("author")
                author_name = (
                    str(author.get("displayName") or author.get("emailAddress") or "")
                    if isinstance(author, dict)
                    else str(author or "")
                )
                mention_comments.append(
                    {"author": author_name, "created": created, "body": body[:500]}
                )

        payload = {
            "key": key,
            "summary": info["summary"],
            "status": info["status"],
            "priority": info["priority"],
            "labels": info["labels"],
            "project_key": info["project_key"],
            "updated": updated,
            "url": info["url"],
            "is_blocker": any("blocker" in str(lbl).lower() for lbl in info["labels"])
            or info["priority"].lower() in ("highest", "blocker", "critical"),
            "mention_comments": mention_comments,
        }
        content_hash = compute_content_hash(payload)
        record, changed = db.upsert_raw_event(
            source=EventSource.jira,
            external_ref=key,
            deep_link=info["url"],
            content_hash=content_hash,
            payload=payload,
            ingested_at=now,
        )
        ingested += 1
        if changed:
            changed_count += 1
            await notify_raw_event(on_raw_event, record)

    if max_updated and days is None:
        db.set_app_state(_JIRA_WATERMARK_KEY, max_updated)

    return SourceHealthDTO(
        name="jira",
        status=SourceHealthStatus.ok,
        detail=f"Synced {ingested} tickets ({changed_count} new/updated)",
        last_sync_at=now,
    )


async def poll_jira(
    db: Database,
    profile: ProfileConfig,
    mcp_client: MCPGatewayClient | None = None,
    on_raw_event: Callable[[RawEventRecord], Any] | None = None,
    *,
    days: int | None = None,
    max_results: int = 30,
) -> SourceHealthDTO:
    """Poll Jira MCP server for assigned tickets, sprint blockers, and mentions."""
    now = utc_now_iso()
    if mcp_client is None:
        return SourceHealthDTO(
            name="jira",
            status=SourceHealthStatus.unconfigured,
            detail="No MCP gateway configured",
            last_sync_at=now,
        )

    server = mcp_client.find_server(["jira", "atlassian"])
    if server is None:
        return SourceHealthDTO(
            name="jira",
            status=SourceHealthStatus.unconfigured,
            detail="No Jira MCP server configured",
            last_sync_at=now,
        )

    if hasattr(mcp_client, "open_read_only_session"):
        try:
            async with mcp_client.open_read_only_session(server) as session:
                tools = await session.list_tools()
                if not tools:
                    return SourceHealthDTO(
                        name="jira",
                        status=SourceHealthStatus.degraded,
                        detail=f"Jira MCP server '{server.name}' returned no tools",
                        last_sync_at=now,
                    )
                return await _run_jira_sync(
                    db,
                    profile,
                    tools=tools,
                    call_tool=session.call_read_only_tool,
                    days=days,
                    max_results=max_results,
                    on_raw_event=on_raw_event,
                    now=now,
                )
        except Exception as exc:
            logger.warning("Jira MCP session failed on '%s': %s", server.name, exc)
            return SourceHealthDTO(
                name="jira",
                status=SourceHealthStatus.degraded,
                detail=f"Jira MCP error: {exc}",
                last_sync_at=now,
            )

    tools = await mcp_client.list_tools(server)
    if not tools:
        return SourceHealthDTO(
            name="jira",
            status=SourceHealthStatus.degraded,
            detail=f"Jira MCP server '{server.name}' returned no tools",
            last_sync_at=now,
        )

    return await _run_jira_sync(
        db,
        profile,
        tools=tools,
        call_tool=lambda tool, args: mcp_client.call_read_only_tool(server, tool, args),
        days=days,
        max_results=max_results,
        on_raw_event=on_raw_event,
        now=now,
    )
