"""Read-only Gmail MCP poller with bulk/newsletter filtering."""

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

_BULK_KEYWORDS = ("unsubscribe", "noreply", "no-reply", "newsletter")
_ESCALATION_KEYWORDS = (
    "sentry",
    "github",
    "incident",
    "outage",
    "sev0",
    "sev1",
    "p0",
    "p1",
    "escalation",
    "escalate",
    "alert",
    "prod down",
    "production down",
    "pull request",
    "changes requested",
)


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


def _headers_dict(msg: dict[str, Any]) -> dict[str, str]:
    raw_headers = msg.get("headers")
    if isinstance(raw_headers, dict):
        return {str(k).lower(): str(v) for k, v in raw_headers.items()}
    if isinstance(raw_headers, list):
        out: dict[str, str] = {}
        for item in raw_headers:
            if isinstance(item, dict) and item.get("name"):
                out[str(item["name"]).lower()] = str(item.get("value") or "")
        return out
    return {}


def is_bulk_or_newsletter(msg: dict[str, Any]) -> bool:
    """Return True for automated bulk/newsletter mail unless it matches escalations."""
    sender = str(msg.get("from") or msg.get("sender") or "")
    subject = str(msg.get("subject") or "")
    body = str(msg.get("snippet") or msg.get("body") or "")
    headers = _headers_dict(msg)

    combined = f"{sender}\n{subject}\n{body}".lower()
    if any(keyword in combined for keyword in _ESCALATION_KEYWORDS):
        return False

    if "list-unsubscribe" in headers:
        return True
    precedence = headers.get("precedence", "").lower()
    if precedence in ("bulk", "list"):
        return True
    auto_submitted = headers.get("auto-submitted", "").lower()
    if auto_submitted and auto_submitted != "no":
        return True

    return any(keyword in combined for keyword in _BULK_KEYWORDS)


async def _sync_gmail_with_call(
    db: Database,
    profile: ProfileConfig,
    *,
    tools: list[str],
    call_tool: Callable[[str, dict[str, Any]], Any],
    on_raw_event: Callable[[RawEventRecord], Any] | None = None,
    now: str,
) -> SourceHealthDTO:
    search_tool = _pick_tool(
        tools,
        (
            "gmail_search_threads",
            "search_threads",
            "list_threads",
            "search_emails",
            "search_messages",
            "list_messages",
        ),
    )
    if not search_tool:
        return SourceHealthDTO(
            name="gmail",
            status=SourceHealthStatus.degraded,
            detail="Gmail MCP server lacks read-only thread search tool",
            last_sync_at=now,
        )

    gmail_cfg = profile.gmail
    res = await call_tool(
        search_tool,
        {"query": gmail_cfg.query, "maxResults": gmail_cfg.max_results},
    )
    messages = extract_records(res, keys=("threads", "messages", "emails"))

    ingested = 0
    filtered = 0
    changed_count = 0

    for msg in messages:
        thread_id = str(msg.get("threadId") or msg.get("thread_id") or msg.get("id") or "")
        if not thread_id:
            continue
        if is_bulk_or_newsletter(msg):
            filtered += 1
            continue

        deep_link = (
            msg.get("url")
            or f"https://mail.google.com/mail/u/{gmail_cfg.account_index}/#inbox/{thread_id}"
        )
        payload = {
            "thread_id": thread_id,
            "from": str(msg.get("from") or msg.get("sender") or ""),
            "subject": str(msg.get("subject") or ""),
            "snippet": str(msg.get("snippet") or msg.get("body") or "")[:1000],
            "date": str(msg.get("date") or msg.get("internalDate") or ""),
            "labels": list(msg.get("labels") or msg.get("labelIds") or []),
            "url": deep_link,
        }
        content_hash = compute_content_hash(payload)
        record, changed = db.upsert_raw_event(
            source=EventSource.gmail,
            external_ref=thread_id,
            deep_link=str(deep_link),
            content_hash=content_hash,
            payload=payload,
            ingested_at=now,
        )
        ingested += 1
        if changed:
            changed_count += 1
            await notify_raw_event(on_raw_event, record)

    return SourceHealthDTO(
        name="gmail",
        status=SourceHealthStatus.ok,
        detail=f"Synced {ingested} threads ({changed_count} new/updated, {filtered} bulk filtered)",
        last_sync_at=now,
    )


async def poll_gmail(
    db: Database,
    profile: ProfileConfig,
    mcp_client: MCPGatewayClient | None = None,
    on_raw_event: Callable[[RawEventRecord], Any] | None = None,
) -> SourceHealthDTO:
    """Poll Gmail MCP server for unread primary/direct threads, filtering bulk mail."""
    now = utc_now_iso()
    if mcp_client is None:
        return SourceHealthDTO(
            name="gmail",
            status=SourceHealthStatus.unconfigured,
            detail="No MCP gateway configured",
            last_sync_at=now,
        )

    server = mcp_client.find_server(["gmail", "google-mail", "mail", "email"])
    if server is None:
        return SourceHealthDTO(
            name="gmail",
            status=SourceHealthStatus.unconfigured,
            detail="No Gmail MCP server configured",
            last_sync_at=now,
        )

    if hasattr(mcp_client, "open_read_only_session"):
        try:
            async with mcp_client.open_read_only_session(server) as session:
                tools = await session.list_tools()
                if not tools:
                    return SourceHealthDTO(
                        name="gmail",
                        status=SourceHealthStatus.degraded,
                        detail=f"Gmail MCP server '{server.name}' returned no tools",
                        last_sync_at=now,
                    )
                return await _sync_gmail_with_call(
                    db,
                    profile,
                    tools=tools,
                    call_tool=session.call_read_only_tool,
                    on_raw_event=on_raw_event,
                    now=now,
                )
        except Exception as exc:
            logger.warning("Gmail MCP session failed on '%s': %s", server.name, exc)
            return SourceHealthDTO(
                name="gmail",
                status=SourceHealthStatus.degraded,
                detail=f"Gmail MCP error: {exc}",
                last_sync_at=now,
            )

    tools = await mcp_client.list_tools(server)
    if not tools:
        return SourceHealthDTO(
            name="gmail",
            status=SourceHealthStatus.degraded,
            detail=f"Gmail MCP server '{server.name}' returned no tools",
            last_sync_at=now,
        )

    return await _sync_gmail_with_call(
        db,
        profile,
        tools=tools,
        call_tool=lambda tool, args: mcp_client.call_read_only_tool(server, tool, args),
        on_raw_event=on_raw_event,
        now=now,
    )
