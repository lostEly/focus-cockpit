"""Read-only Slack MCP poller with full thread fetch and deep links."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from typing import Any

from focus_cockpit.config import ProfileConfig
from focus_cockpit.db import Database, utc_now_iso
from focus_cockpit.ingest.github import GITHUB_PR_URL_RE
from focus_cockpit.ingest.mcp_config import (
    MCPGatewayClient,
    compute_content_hash,
    extract_records,
    is_read_only_tool,
    notify_raw_event,
)
from focus_cockpit.models import (
    EventSource,
    ItemStatus,
    RawEventRecord,
    SourceHealthDTO,
    SourceHealthStatus,
)

logger = logging.getLogger(__name__)

_SLACK_RESULT_SPLIT_RE = re.compile(r"^### Result \d+ of \d+\s*$", re.MULTILINE)
_SLACK_REPLY_SPLIT_RE = re.compile(r"^--- Reply \d+ of \d+.*---\s*$", re.MULTILINE)
_SLACK_CHANNEL_RE = re.compile(r"^Channel:\s*#?([^\s(]+)\s*\((?:ID:\s*)?([A-Z0-9]+)\)", re.MULTILINE)
_SLACK_FROM_RE = re.compile(r"^From:\s*(.+?)\s*(?:<[^>]+>\s*)?\((?:ID:\s*)?([A-Z0-9]+)\)", re.MULTILINE)
_SLACK_FROM_PLAIN_RE = re.compile(r"^From:\s*(.+)$", re.MULTILINE)
_SLACK_TIME_RE = re.compile(r"^Time:\s*(.+)$", re.MULTILINE)
_SLACK_TS_RE = re.compile(r"^Message[_\s]TS:\s*([0-9.]+)", re.MULTILINE | re.IGNORECASE)
_SLACK_REPLY_COUNT_RE = re.compile(r"^Reply count:\s*(\d+)", re.MULTILINE | re.IGNORECASE)
_SLACK_PERMALINK_RE = re.compile(r"^Permalink:\s*(?:\[[^\]]*\]\()?(https?://[^\s)]+)\)?", re.MULTILINE)
_SLACK_THREAD_TS_URL_RE = re.compile(r"thread_ts=([0-9.]+)")
SLACK_ARCHIVE_URL_RE = re.compile(
    r"(https?://[A-Za-z0-9.-]*slack\.com/archives/([A-Z0-9]+)/p(\d{10})(\d{6})(?:\?[^\s>|)\]]*)?)",
    re.IGNORECASE,
)
_SLACK_REACTIONS_RE = re.compile(r"^(?:>\s*)?Reactions?:\s*(.+)$", re.MULTILINE | re.IGNORECASE)
_SLACK_REACTION_NAME_RE = re.compile(r":?([a-z0-9_+-]+):?(?:\s*\(\d+\))?", re.IGNORECASE)


def extract_slack_archive_refs(text: str | None) -> list[dict[str, str]]:
    """Extract deduplicated Slack archive references ({url, channel_id, thread_ts}) from text."""
    if not text:
        return []
    refs: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for match in SLACK_ARCHIVE_URL_RE.finditer(text):
        url = match.group(1)
        channel_id = match.group(2).upper()
        p_sec = match.group(3)
        p_usec = match.group(4)
        t_match = _SLACK_THREAD_TS_URL_RE.search(url)
        thread_ts = t_match.group(1) if t_match else f"{p_sec}.{p_usec}"
        key = (channel_id, thread_ts)
        if key in seen:
            continue
        seen.add(key)
        refs.append(
            {
                "url": url,
                "channel_id": channel_id,
                "thread_ts": thread_ts,
            }
        )
    return refs


def _extract_reactions_from_block(block: str) -> list[str]:
    """Extract normalized Slack reaction names from markdown `Reactions: name (count)` lines."""
    if not block:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for line_match in _SLACK_REACTIONS_RE.finditer(block):
        raw_list = line_match.group(1)
        for token in raw_list.split(","):
            m = _SLACK_REACTION_NAME_RE.search(token.strip())
            if not m:
                continue
            name = m.group(1).strip().lower()
            if name and name not in seen:
                seen.add(name)
                found.append(name)
    return found


def _normalize_reactions(raw: Any) -> list[str]:
    """Normalize reactions from either string list or Slack JSON object list."""
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for entry in raw:
        name = ""
        if isinstance(entry, str):
            name = entry.strip().strip(":").lower()
        elif isinstance(entry, dict):
            name = str(entry.get("name") or "").strip().strip(":").lower()
        if name and name not in seen:
            seen.add(name)
            out.append(name)
    return out


def _extract_quoted_text(block: str) -> str:
    lines: list[str] = []
    in_text = False
    for line in block.splitlines():
        if line.startswith("Text:"):
            in_text = True
            continue
        if _SLACK_REACTIONS_RE.match(line):
            continue
        if line.startswith("> "):
            lines.append(line[2:])
            in_text = True
        elif line == ">":
            lines.append("")
            in_text = True
        elif in_text and line.startswith("Thread:"):
            break
    return "\n".join(lines).strip()


def build_slack_deep_link(team_id: str, channel_id: str, ts: str) -> str:
    """Build native Slack deep link using dot-stripped message timestamp."""
    ts_nodot = str(ts).replace(".", "")
    return f"slack://channel?team={team_id}&id={channel_id}&message={ts_nodot}"


def parse_slack_markdown_search(markdown_text: str) -> list[dict[str, Any]]:
    """Parse Markdown-formatted Slack MCP search results into normalized dicts."""
    if not markdown_text or "### Result " not in markdown_text:
        return []

    parts = _SLACK_RESULT_SPLIT_RE.split(markdown_text)
    items: list[dict[str, Any]] = []
    for block in parts[1:]:
        ch_match = _SLACK_CHANNEL_RE.search(block)
        from_match = _SLACK_FROM_RE.search(block)
        from_plain = _SLACK_FROM_PLAIN_RE.search(block) if not from_match else None
        time_match = _SLACK_TIME_RE.search(block)
        ts_match = _SLACK_TS_RE.search(block)
        reply_match = _SLACK_REPLY_COUNT_RE.search(block)
        link_match = _SLACK_PERMALINK_RE.search(block)

        channel_name = ch_match.group(1).strip() if ch_match else ""
        channel_id = ch_match.group(2).strip() if ch_match else ""
        user_name = (
            from_match.group(1).strip()
            if from_match
            else (from_plain.group(1).strip() if from_plain else "")
        )
        user_id = from_match.group(2).strip() if from_match else ""
        msg_ts = ts_match.group(1).strip() if ts_match else ""
        permalink = link_match.group(1).strip() if link_match else None
        thread_ts = msg_ts
        if permalink:
            t_match = _SLACK_THREAD_TS_URL_RE.search(permalink)
            if t_match:
                thread_ts = t_match.group(1)

        if not (channel_id and thread_ts):
            continue

        items.append(
            {
                "channel_id": channel_id,
                "channel_name": channel_name,
                "user": user_name or user_id,
                "user_id": user_id,
                "ts": msg_ts,
                "thread_ts": thread_ts,
                "time": time_match.group(1).strip() if time_match else "",
                "reply_count": int(reply_match.group(1)) if reply_match else 0,
                "permalink": permalink,
                "text": _extract_quoted_text(block),
                "reactions": _extract_reactions_from_block(block),
                "is_dm": channel_id.startswith("D"),
            }
        )
    return items


def parse_slack_markdown_thread_with_parent(
    markdown_text: str,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Parse markdown thread response returning (parent_reactions, replies)."""
    if not markdown_text:
        return [], []

    marker = "=== THREAD REPLIES"
    if marker not in markdown_text:
        return _extract_reactions_from_block(markdown_text), []

    header_section, replies_section = markdown_text.split(marker, 1)
    parent_reactions = _extract_reactions_from_block(header_section)
    parts = _SLACK_REPLY_SPLIT_RE.split(replies_section)
    replies: list[dict[str, Any]] = []
    for block in parts[1:]:
        from_match = _SLACK_FROM_RE.search(block)
        from_plain = _SLACK_FROM_PLAIN_RE.search(block) if not from_match else None
        ts_match = _SLACK_TS_RE.search(block)
        user = (
            from_match.group(1).strip()
            if from_match
            else (from_plain.group(1).strip() if from_plain else "")
        )
        user_id = from_match.group(2).strip() if from_match else ""
        replies.append(
            {
                "ts": ts_match.group(1).strip() if ts_match else "",
                "user": user or user_id,
                "user_id": user_id,
                "text": _extract_quoted_text(block),
                "reactions": _extract_reactions_from_block(block),
            }
        )
    return parent_reactions, replies


def parse_slack_markdown_thread_full(markdown_text: str) -> dict[str, Any] | None:
    """Parse corporate `slack-mcp` markdown thread response including parent metadata and replies."""
    if not markdown_text:
        return None

    parent_reactions, replies = parse_slack_markdown_thread_with_parent(markdown_text)
    marker = "=== THREAD REPLIES"
    header_section = markdown_text.split(marker, 1)[0] if marker in markdown_text else markdown_text
    parent_marker = "=== THREAD PARENT MESSAGE ==="
    if parent_marker in header_section:
        parent_section = header_section.split(parent_marker, 1)[1]
    else:
        parent_section = header_section

    ch_match = _SLACK_CHANNEL_RE.search(header_section)
    from_match = _SLACK_FROM_RE.search(parent_section)
    from_plain = _SLACK_FROM_PLAIN_RE.search(parent_section) if not from_match else None
    time_match = _SLACK_TIME_RE.search(parent_section)
    ts_match = _SLACK_TS_RE.search(parent_section)
    reply_match = _SLACK_REPLY_COUNT_RE.search(header_section)
    link_match = _SLACK_PERMALINK_RE.search(header_section)

    channel_name = ch_match.group(1).strip() if ch_match else ""
    channel_id = ch_match.group(2).strip() if ch_match else ""
    user_name = (
        from_match.group(1).strip()
        if from_match
        else (from_plain.group(1).strip() if from_plain else "")
    )
    user_id = from_match.group(2).strip() if from_match else ""
    msg_ts = ts_match.group(1).strip() if ts_match else ""
    permalink = link_match.group(1).strip() if link_match else None
    text = _extract_quoted_text(parent_section)

    if not (msg_ts or text):
        return None

    return {
        "channel_id": channel_id,
        "channel_name": channel_name,
        "user": user_name or user_id,
        "user_id": user_id,
        "ts": msg_ts,
        "thread_ts": msg_ts,
        "time": time_match.group(1).strip() if time_match else "",
        "text": text,
        "permalink": permalink,
        "reactions": parent_reactions,
        "replies": replies,
        "reply_count": len(replies) or (int(reply_match.group(1)) if reply_match else 0),
        "is_dm": channel_id.startswith("D"),
    }


def parse_slack_markdown_thread(markdown_text: str) -> list[dict[str, Any]]:
    """Parse corporate `slack-mcp` markdown thread response into normalized reply dicts."""
    _, replies = parse_slack_markdown_thread_with_parent(markdown_text)
    return replies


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


def _extract_channel_id(msg: dict[str, Any]) -> str:
    channel = msg.get("channel")
    if isinstance(channel, dict):
        return str(channel.get("id") or channel.get("name") or "")
    return str(msg.get("channel_id") or channel or "")


def _extract_channel_name(msg: dict[str, Any]) -> str:
    channel = msg.get("channel")
    if isinstance(channel, dict):
        return str(channel.get("name") or channel.get("id") or "")
    return str(msg.get("channel_name") or msg.get("channel") or "")


def _normalize_reply(reply: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "ts": str(reply.get("ts") or ""),
        "user": str(reply.get("user") or reply.get("username") or reply.get("author") or ""),
        "text": str(reply.get("text") or ""),
    }
    if reply.get("user_id"):
        out["user_id"] = str(reply["user_id"])
    reactions = _normalize_reactions(reply.get("reactions"))
    if reactions:
        out["reactions"] = reactions
    return out


def _build_queries(profile: ProfileConfig, extra_queries: Sequence[str] = ()) -> list[str]:
    queries: list[str] = []
    if profile.user_handles.slack_id:
        queries.append(f"<@{profile.user_handles.slack_id}>")
    if profile.user_handles.slack_display:
        queries.append(f"@{profile.user_handles.slack_display.lstrip('@')}")
    for tag in profile.team_tags:
        clean_tag = tag.strip()
        if not clean_tag:
            continue
        if (
            not clean_tag.startswith("@")
            and not clean_tag.startswith("<")
            and not clean_tag.startswith("is:")
        ):
            clean_tag = f"@{clean_tag}"
        queries.append(clean_tag)
    for extra in extra_queries:
        clean = extra.strip()
        if clean:
            queries.append(clean)
    if not queries:
        queries.append("is:dm OR is:saved")
    return list(dict.fromkeys(queries))


def _is_markdown_search_tool(tool_name: str) -> bool:
    low = tool_name.lower()
    return "search-public-and-private" in low or "search-public" in low


def _is_markdown_thread_tool(tool_name: str) -> bool:
    return "slack-read-thread" in tool_name.lower()


def _extract_search_messages(res: Any) -> list[dict[str, Any]]:
    if isinstance(res, dict) and isinstance(res.get("results"), str):
        return parse_slack_markdown_search(res["results"])
    if isinstance(res, str):
        return parse_slack_markdown_search(res)
    return extract_records(res, keys=("matches", "messages"))


def _extract_thread_data(res: Any) -> tuple[list[str], list[dict[str, Any]]]:
    if isinstance(res, dict) and isinstance(res.get("messages"), str):
        return parse_slack_markdown_thread_with_parent(res["messages"])
    if isinstance(res, str):
        return parse_slack_markdown_thread_with_parent(res)
    records = extract_records(res, keys=("messages", "replies"))
    parent_reactions = _normalize_reactions(records[0].get("reactions")) if records else []
    return parent_reactions, [_normalize_reply(r) for r in records]


async def _run_slack_sync(
    db: Database,
    profile: ProfileConfig,
    *,
    tools: list[str],
    call_tool: Callable[[str, dict[str, Any]], Any],
    after_date: str | None = None,
    limit: int = 15,
    extra_queries: Sequence[str] = (),
    on_raw_event: Callable[[RawEventRecord], Any] | None = None,
    now: str,
) -> SourceHealthDTO:
    search_tool = _pick_tool(
        tools,
        (
            "slack-mcp-slack-search-public-and-private",
            "slack-mcp-slack-search-public",
            "slack_search_messages",
            "search_messages",
            "search_all",
            "search",
        ),
    )
    list_channels_tool = _pick_tool(
        tools,
        ("slack_list_channels", "list_channels", "conversations_list"),
    )
    history_tool = _pick_tool(
        tools,
        ("slack_get_channel_history", "conversations_history", "get_channel_history"),
    )
    replies_tool = _pick_tool(
        tools,
        (
            "slack-mcp-slack-read-thread",
            "slack_get_thread_replies",
            "conversations_replies",
            "get_thread_replies",
            "thread_replies",
        ),
    )

    if not search_tool and not (list_channels_tool and history_tool):
        return SourceHealthDTO(
            name="slack",
            status=SourceHealthStatus.degraded,
            detail="Slack MCP server lacks read-only search/history tools",
            last_sync_at=now,
        )

    candidates: dict[tuple[str, str], dict[str, Any]] = {}
    team_id = ""

    active_ws_keys = [
        ws.jira_key
        for ws in db.list_workstreams(include_resolved=False)
        if ws.jira_key
    ][:8]
    combined_extra_queries = list(dict.fromkeys([*extra_queries, *active_ws_keys]))

    if search_tool:
        for query in _build_queries(profile, combined_extra_queries):
            if _is_markdown_search_tool(search_tool):
                args: dict[str, Any] = {
                    "natural_language_query": query,
                    "limit": limit,
                    "sort": "timestamp",
                    "sort_dir": "desc",
                }
                if after_date:
                    args["after"] = after_date
            else:
                args = {"query": query, "count": limit}

            res = await call_tool(search_tool, args)
            if isinstance(res, dict) and not team_id:
                team_id = str(res.get("team_id") or res.get("team") or "")
            for msg in _extract_search_messages(res):
                ch_id = _extract_channel_id(msg)
                ts = str(msg.get("thread_ts") or msg.get("ts") or "")
                if ch_id and ts:
                    candidates.setdefault((ch_id, ts), msg)
                if not team_id and msg.get("team"):
                    team_id = str(msg["team"])

    if list_channels_tool and history_tool:
        ch_res = await call_tool(list_channels_tool, {"types": "im,mpim", "limit": 20})
        channels = extract_records(ch_res, keys=("channels", "conversations"))
        for ch in channels:
            ch_id = str(ch.get("id") or "")
            if not ch_id:
                continue
            hist_res = await call_tool(history_tool, {"channel_id": ch_id, "limit": 10})
            for msg in extract_records(hist_res, keys=("messages",)):
                ts = str(msg.get("thread_ts") or msg.get("ts") or "")
                if not ts:
                    continue
                enriched = dict(msg)
                enriched.setdefault("channel_id", ch_id)
                enriched.setdefault("channel_name", ch.get("name") or ch_id)
                candidates.setdefault((ch_id, ts), enriched)

    # Follow cross-referenced Slack archive URLs from candidates and existing open/waiting_reply items.
    if replies_tool and _is_markdown_thread_tool(replies_tool):
        archive_refs: list[dict[str, str]] = []
        seen_refs: set[tuple[str, str]] = set()

        def _collect_refs(raw_text: str | None) -> None:
            for ref in extract_slack_archive_refs(raw_text):
                key = (ref["channel_id"], ref["thread_ts"])
                if key in seen_refs or key in candidates:
                    continue
                existing_raw = db.get_raw_event(f"slack:{key[0]}:{key[1]}")
                if existing_raw is not None:
                    ex_ts = str(existing_raw.payload.get("ts") or "")
                    ex_thread_ts = str(existing_raw.payload.get("thread_ts") or "")
                    if not (ex_ts and ex_thread_ts and ex_ts != ex_thread_ts):
                        continue
                seen_refs.add(key)
                archive_refs.append(ref)

        for msg in candidates.values():
            _collect_refs(str(msg.get("text") or ""))

        open_slack_items = db.list_attention_items(
            statuses=[
                ItemStatus.active,
                ItemStatus.held,
                ItemStatus.snoozed,
                ItemStatus.waiting_reply,
            ]
        )
        for item in open_slack_items:
            if item.source != EventSource.slack:
                continue
            raw_ev = db.get_raw_event(item.raw_event_id)
            if raw_ev is None:
                continue
            _collect_refs(str(raw_ev.payload.get("text") or ""))
            for rep in raw_ev.payload.get("replies") or []:
                if isinstance(rep, dict):
                    _collect_refs(str(rep.get("text") or ""))

        for ref in archive_refs[:10]:
            ch_id = ref["channel_id"]
            ref_ts = ref["thread_ts"]
            try:
                rep_res = await call_tool(
                    replies_tool,
                    {"channel_id": ch_id, "message_ts": ref_ts, "limit": 25},
                )
            except Exception as exc:
                logger.warning("Failed to fetch referenced Slack thread %s:%s: %s", ch_id, ref_ts, exc)
                continue
            md_text = ""
            if isinstance(rep_res, dict) and isinstance(rep_res.get("messages"), str):
                md_text = rep_res["messages"]
            elif isinstance(rep_res, str):
                md_text = rep_res
            parsed_full = parse_slack_markdown_thread_full(md_text)
            if parsed_full is None:
                continue
            parsed_full["channel_id"] = parsed_full.get("channel_id") or ch_id
            parsed_full["ts"] = parsed_full.get("ts") or ref_ts
            parsed_full["thread_ts"] = parsed_full.get("thread_ts") or ref_ts
            parsed_full["permalink"] = parsed_full.get("permalink") or ref["url"]
            parsed_full["is_dm"] = parsed_full["channel_id"].startswith("D")
            parsed_full["_prefetched_replies"] = True
            candidates.setdefault((parsed_full["channel_id"], parsed_full["thread_ts"]), parsed_full)

    ingested = 0
    changed_count = 0

    for (channel_id, thread_ts), msg in candidates.items():
        replies: list[dict[str, Any]] = []
        parent_reactions: list[str] = _normalize_reactions(msg.get("reactions"))
        msg_text = str(msg.get("text") or "")
        if msg.get("_prefetched_replies"):
            raw_replies = msg.get("replies") or []
            if isinstance(raw_replies, list):
                replies = [_normalize_reply(r) for r in raw_replies if isinstance(r, dict)]
        else:
            has_pr_url = bool(GITHUB_PR_URL_RE.search(msg_text))
            msg_ts = str(msg.get("ts") or thread_ts)
            is_reply_hit = msg_ts != thread_ts
            should_fetch_thread = bool(replies_tool) and (
                not _is_markdown_thread_tool(replies_tool or "")
                or int(msg.get("reply_count") or 0) > 0
                or has_pr_url
                or is_reply_hit
            )
            if should_fetch_thread and replies_tool:
                if _is_markdown_thread_tool(replies_tool):
                    rep_args: dict[str, Any] = {
                        "channel_id": channel_id,
                        "message_ts": thread_ts,
                        "limit": 25,
                    }
                else:
                    rep_args = {"channel_id": channel_id, "thread_ts": thread_ts}
                rep_res = await call_tool(replies_tool, rep_args)
                if is_reply_hit and _is_markdown_thread_tool(replies_tool):
                    md_text = ""
                    if isinstance(rep_res, dict) and isinstance(rep_res.get("messages"), str):
                        md_text = rep_res["messages"]
                    elif isinstance(rep_res, str):
                        md_text = rep_res
                    parsed_full = parse_slack_markdown_thread_full(md_text)
                    if parsed_full is not None:
                        msg = {
                            **msg,
                            "channel_name": parsed_full.get("channel_name") or msg.get("channel_name"),
                            "user": parsed_full.get("user") or msg.get("user"),
                            "user_id": parsed_full.get("user_id") or msg.get("user_id"),
                            "ts": parsed_full.get("ts") or thread_ts,
                            "thread_ts": parsed_full.get("thread_ts") or thread_ts,
                            "time": parsed_full.get("time") or msg.get("time"),
                            "text": parsed_full.get("text") or msg_text,
                            "permalink": parsed_full.get("permalink") or msg.get("permalink"),
                            "reply_count": parsed_full.get("reply_count") or msg.get("reply_count"),
                        }
                        msg_text = str(msg.get("text") or "")
                        parent_reactions = _normalize_reactions(parsed_full.get("reactions"))
                        replies = [
                            _normalize_reply(r)
                            for r in (parsed_full.get("replies") or [])
                            if isinstance(r, dict)
                        ]
                    else:
                        fetched_reactions, replies = _extract_thread_data(rep_res)
                        for rx in fetched_reactions:
                            if rx not in parent_reactions:
                                parent_reactions.append(rx)
                else:
                    fetched_reactions, replies = _extract_thread_data(rep_res)
                    for rx in fetched_reactions:
                        if rx not in parent_reactions:
                            parent_reactions.append(rx)

        msg_team = str(msg.get("team") or msg.get("team_id") or team_id)
        permalink = msg.get("permalink")
        deep_link = (
            str(permalink)
            if isinstance(permalink, str) and permalink.startswith("http") and not msg_team
            else build_slack_deep_link(msg_team, channel_id, thread_ts)
        )
        payload = {
            "channel_id": channel_id,
            "channel_name": _extract_channel_name(msg),
            "team_id": msg_team,
            "ts": str(msg.get("ts") or thread_ts),
            "thread_ts": thread_ts,
            "user": str(msg.get("user") or msg.get("username") or msg.get("author") or ""),
            "user_id": str(msg.get("user_id") or ""),
            "text": msg_text,
            "permalink": permalink,
            "time": msg.get("time"),
            "is_dm": bool(msg.get("is_im") or msg.get("is_dm")),
            "is_saved": bool(msg.get("is_saved")),
            "reactions": parent_reactions,
            "replies": replies,
            "reply_count": len(replies) or int(msg.get("reply_count") or 0),
        }
        content_hash = compute_content_hash(payload)
        record, changed = db.upsert_raw_event(
            source=EventSource.slack,
            external_ref=f"{channel_id}:{thread_ts}",
            deep_link=deep_link,
            content_hash=content_hash,
            payload=payload,
            ingested_at=now,
        )
        ingested += 1
        if changed:
            changed_count += 1
            await notify_raw_event(on_raw_event, record)

    return SourceHealthDTO(
        name="slack",
        status=SourceHealthStatus.ok,
        detail=f"Synced {ingested} threads ({changed_count} new/updated)",
        last_sync_at=now,
    )


async def poll_slack(
    db: Database,
    profile: ProfileConfig,
    mcp_client: MCPGatewayClient | None = None,
    on_raw_event: Callable[[RawEventRecord], Any] | None = None,
    *,
    after_date: str | None = None,
    limit: int = 15,
    extra_queries: Sequence[str] = (),
) -> SourceHealthDTO:
    """Poll Slack MCP server for mentions, team tags, DMs, saved items, and active threads."""
    now = utc_now_iso()
    if mcp_client is None:
        return SourceHealthDTO(
            name="slack",
            status=SourceHealthStatus.unconfigured,
            detail="No MCP gateway configured",
            last_sync_at=now,
        )

    server = mcp_client.find_server(["slack"])
    if server is None:
        return SourceHealthDTO(
            name="slack",
            status=SourceHealthStatus.unconfigured,
            detail="No Slack MCP server configured",
            last_sync_at=now,
        )

    # Prefer reusing a single session when using a real MCPGatewayClient.
    if hasattr(mcp_client, "open_read_only_session"):
        try:
            async with mcp_client.open_read_only_session(server) as session:
                tools = await session.list_tools()
                if not tools:
                    return SourceHealthDTO(
                        name="slack",
                        status=SourceHealthStatus.degraded,
                        detail=f"Slack MCP server '{server.name}' returned no tools",
                        last_sync_at=now,
                    )
                return await _run_slack_sync(
                    db,
                    profile,
                    tools=tools,
                    call_tool=session.call_read_only_tool,
                    after_date=after_date,
                    limit=limit,
                    extra_queries=extra_queries,
                    on_raw_event=on_raw_event,
                    now=now,
                )
        except Exception as exc:
            logger.warning("Slack MCP session failed on '%s': %s", server.name, exc)
            return SourceHealthDTO(
                name="slack",
                status=SourceHealthStatus.degraded,
                detail=f"Slack MCP error: {exc}",
                last_sync_at=now,
            )

    tools = await mcp_client.list_tools(server)
    if not tools:
        return SourceHealthDTO(
            name="slack",
            status=SourceHealthStatus.degraded,
            detail=f"Slack MCP server '{server.name}' returned no tools",
            last_sync_at=now,
        )

    return await _run_slack_sync(
        db,
        profile,
        tools=tools,
        call_tool=lambda tool, args: mcp_client.call_read_only_tool(server, tool, args),
        after_date=after_date,
        limit=limit,
        extra_queries=extra_queries,
        on_raw_event=on_raw_event,
        now=now,
    )
