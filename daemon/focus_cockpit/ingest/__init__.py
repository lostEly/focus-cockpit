"""Ingestion modules for Claude Code and external read-only MCP/CLI sources."""

from focus_cockpit.ingest.claude import (
    get_git_diff_stat,
    map_hook_event_to_state,
    process_claude_hook,
    scan_claude_projects,
)
from focus_cockpit.ingest.github import parse_github_graphql_response, poll_github
from focus_cockpit.ingest.gmail import is_bulk_or_newsletter, poll_gmail
from focus_cockpit.ingest.jira import poll_jira
from focus_cockpit.ingest.mcp_config import (
    MCPGatewayClient,
    MCPServerSpec,
    ReadOnlyViolationError,
    is_read_only_tool,
    load_mcp_servers,
)
from focus_cockpit.ingest.scheduler import IngestionScheduler
from focus_cockpit.ingest.sentry import poll_sentry
from focus_cockpit.ingest.slack import build_slack_deep_link, poll_slack

__all__ = [
    "IngestionScheduler",
    "MCPGatewayClient",
    "MCPServerSpec",
    "ReadOnlyViolationError",
    "build_slack_deep_link",
    "get_git_diff_stat",
    "is_bulk_or_newsletter",
    "is_read_only_tool",
    "load_mcp_servers",
    "map_hook_event_to_state",
    "parse_github_graphql_response",
    "poll_github",
    "poll_gmail",
    "poll_jira",
    "poll_sentry",
    "poll_slack",
    "process_claude_hook",
    "scan_claude_projects",
]
