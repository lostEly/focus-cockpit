"""MCP server config discovery, hard read-only guard, and thin mcp 2.4.0 client."""

from __future__ import annotations

import hashlib
import inspect
import json
import logging
import os
import re
import sys
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from mcp.client import ClientSession
from mcp.client.sse import sse_client
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from pydantic import BaseModel, Field

from focus_cockpit.config import ProfileConfig

logger = logging.getLogger(__name__)


class ReadOnlyViolationError(PermissionError):
    """Raised when code attempts to invoke a non-read-only MCP tool."""


class MCPServerSpec(BaseModel):
    name: str
    transport: Literal["stdio", "sse", "http"] = "stdio"
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)


_BLOCKED_EXACT_TOKENS = frozenset(
    {
        "post",
        "send",
        "create",
        "update",
        "delete",
        "remove",
        "edit",
        "write",
        "transition",
        "comment",
        "reply",
        "assign",
        "close",
        "merge",
        "archive",
        "mute",
        "react",
        "add",
        "set",
        "put",
        "patch",
        "modify",
        "trigger",
        "execute",
        "run",
        "ack",
        "acknowledge",
        "resolve",
        "approve",
        "reject",
        "deploy",
        "publish",
        "invite",
        "kick",
        "revoke",
    }
)

_BLOCKED_SUBSTRINGS = (
    "add_",
    "set_",
    "put_",
    "patch_",
    "post_",
    "send_",
    "create_",
    "update_",
    "delete_",
    "remove_",
    "edit_",
    "write_",
    "transition_",
    "comment_",
    "reply_",
    "assign_",
    "close_",
    "merge_",
    "archive_",
    "mute_",
    "react_",
    "modify_",
)

_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")
_CAMEL_SPLIT_RE = re.compile(r"([a-z0-9])([A-Z])")


def is_read_only_tool(tool_name: str) -> bool:
    """Return True only if tool_name does not contain mutating verbs or prefixes."""
    if not tool_name or not tool_name.strip():
        return False

    camel_spaced = _CAMEL_SPLIT_RE.sub(r"\1_\2", tool_name.strip())
    normalized = camel_spaced.lower()

    if any(prefix in normalized for prefix in _BLOCKED_SUBSTRINGS):
        return False

    tokens = [tok for tok in _TOKEN_SPLIT_RE.split(normalized) if tok]
    if not tokens:
        return False

    for token in tokens:
        if token in _BLOCKED_EXACT_TOKENS:
            return False
        if token.startswith("react") and token in {"react", "reaction", "reactions"}:
            return False

    return True


def compute_content_hash(payload: dict[str, Any]) -> str:
    """Compute deterministic SHA-256 hash over a JSON-serializable payload dict."""
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def extract_records(data: Any, *, keys: Sequence[str] = ()) -> list[dict[str, Any]]:
    """Extract a list of dicts from varied MCP JSON response envelopes."""
    if data is None:
        return []
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        search_keys = (*keys, "messages", "matches", "items", "issues", "threads", "results", "data")
        for key in search_keys:
            val = data.get(key)
            if isinstance(val, list):
                return [item for item in val if isinstance(item, dict)]
            if isinstance(val, dict):
                nested = extract_records(val, keys=keys)
                if nested:
                    return nested
    return []


async def notify_raw_event(callback: Callable[[Any], Any] | None, record: Any) -> None:
    """Invoke a sync or async raw-event callback safely."""
    if callback is None:
        return
    result = callback(record)
    if inspect.isawaitable(result):
        await result


_ENV_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand_env_vars(value: str) -> str:
    """Expand ${ENV_VAR} placeholders using current process environment."""
    return _ENV_VAR_RE.sub(lambda m: os.environ.get(m.group(1), m.group(0)), value)


def _parse_server_entry(name: str, entry: Any) -> MCPServerSpec | None:
    if not isinstance(entry, dict):
        return None

    raw_type = str(entry.get("type") or entry.get("transport") or "").strip().lower()
    url = entry.get("url")
    command = entry.get("command")

    transport: Literal["stdio", "sse", "http"]
    if raw_type == "sse":
        transport = "sse"
    elif raw_type in ("http", "streamable_http", "streamable-http"):
        transport = "http"
    elif raw_type == "stdio":
        transport = "stdio"
    elif url:
        transport = "sse" if "/sse" in str(url).lower() else "http"
    else:
        transport = "stdio"

    if transport == "stdio" and not command:
        return None
    if transport in ("sse", "http") and not url:
        return None

    raw_args = entry.get("args") or []
    args = [_expand_env_vars(str(a)) for a in raw_args] if isinstance(raw_args, list) else []

    raw_env = entry.get("env") or {}
    env = (
        {str(k): _expand_env_vars(str(v)) for k, v in raw_env.items()}
        if isinstance(raw_env, dict)
        else {}
    )

    raw_headers = entry.get("headers") or {}
    headers = (
        {str(k): _expand_env_vars(str(v)) for k, v in raw_headers.items()}
        if isinstance(raw_headers, dict)
        else {}
    )

    return MCPServerSpec(
        name=name,
        transport=transport,
        command=str(command) if command else None,
        args=args,
        env=env,
        url=_expand_env_vars(str(url)) if url else None,
        headers=headers,
    )


def _load_servers_from_json_file(path: Path) -> dict[str, MCPServerSpec]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.debug("Skipping malformed/unreadable MCP config %s: %s", path, exc)
        return {}

    if not isinstance(data, dict):
        return {}

    raw_servers = data.get("mcpServers")
    if not isinstance(raw_servers, dict):
        raw_servers = data.get("servers")
    if not isinstance(raw_servers, dict):
        return {}

    parsed: dict[str, MCPServerSpec] = {}
    for name, entry in raw_servers.items():
        spec = _parse_server_entry(str(name), entry)
        if spec is not None:
            parsed[spec.name] = spec
    return parsed


def default_mcp_config_paths() -> list[Path]:
    """Return standard Claude MCP config locations across macOS, Linux, and Windows."""
    home = Path.home()
    paths = [
        home / ".claude.json",
        home / ".claude" / "settings.json",
    ]
    if sys.platform == "darwin":
        paths.append(home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json")
    elif sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            paths.append(Path(appdata) / "Claude" / "claude_desktop_config.json")
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME")
        base = Path(xdg) if xdg else (home / ".config")
        paths.append(base / "Claude" / "claude_desktop_config.json")
    return paths


def load_mcp_servers(
    profile: ProfileConfig,
    *,
    extra_paths: Sequence[Path] | None = None,
    use_default_paths: bool = True,
) -> dict[str, MCPServerSpec]:
    """Discover and merge MCP server specs from Claude configs and profile overrides."""
    paths: list[Path] = []
    if use_default_paths:
        paths.extend(default_mcp_config_paths())
    for raw_path in profile.mcp.config_paths:
        paths.append(Path(raw_path).expanduser())
    if extra_paths:
        paths.extend(Path(p).expanduser() for p in extra_paths)

    servers: dict[str, MCPServerSpec] = {}
    for cfg_path in paths:
        servers.update(_load_servers_from_json_file(cfg_path))

    for name, entry in profile.mcp.servers.items():
        spec = _parse_server_entry(str(name), entry)
        if spec is not None:
            servers[spec.name] = spec

    return servers


def _unpack_call_tool_result(result: Any) -> Any:
    is_error = bool(getattr(result, "is_error", getattr(result, "isError", False)))
    structured = getattr(result, "structured_content", getattr(result, "structuredContent", None))
    if is_error:
        logger.warning("MCP tool returned error result")
        return None
    if structured is not None:
        return structured

    content = getattr(result, "content", None) or []
    texts: list[str] = []
    for block in content:
        text = getattr(block, "text", None)
        if text is None and isinstance(block, dict):
            text = block.get("text")
        if text is not None:
            texts.append(str(text))

    if not texts:
        return None
    joined = "\n".join(texts).strip()
    if not joined:
        return None
    try:
        return json.loads(joined)
    except json.JSONDecodeError:
        return joined


class ReadOnlyMCPSession:
    """Wrapper around an initialized MCP ClientSession enforcing read-only tool guards."""

    def __init__(self, server: MCPServerSpec, session: ClientSession, timeout_seconds: float) -> None:
        self.server = server
        self._session = session
        self.timeout_seconds = timeout_seconds

    async def list_tools(self) -> list[str]:
        res = await self._session.list_tools()
        return [tool.name for tool in (getattr(res, "tools", None) or [])]

    async def call_read_only_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> Any:
        if not is_read_only_tool(tool_name):
            raise ReadOnlyViolationError(
                f"Blocked non-read-only MCP tool call: '{tool_name}' on server '{self.server.name}'"
            )
        try:
            result = await self._session.call_tool(
                tool_name,
                arguments or {},
                read_timeout_seconds=self.timeout_seconds,
            )
            return _unpack_call_tool_result(result)
        except ReadOnlyViolationError:
            raise
        except Exception as exc:
            logger.warning(
                "Read-only MCP tool call '%s' failed on server '%s': %s",
                tool_name,
                self.server.name,
                exc,
            )
            return None


class MCPGatewayClient:
    """Thin async read-only gateway over the official mcp 2.4.0 Python SDK."""

    def __init__(
        self,
        servers: dict[str, MCPServerSpec],
        *,
        timeout_seconds: float = 15.0,
    ) -> None:
        self.servers = dict(servers)
        self.timeout_seconds = timeout_seconds

    @classmethod
    def from_profile(
        cls,
        profile: ProfileConfig,
        *,
        timeout_seconds: float = 15.0,
        use_default_paths: bool = True,
    ) -> MCPGatewayClient:
        return cls(
            load_mcp_servers(profile, use_default_paths=use_default_paths),
            timeout_seconds=timeout_seconds,
        )

    def find_server(self, keywords: Sequence[str]) -> MCPServerSpec | None:
        """Find the first configured MCP server matching any keyword."""
        lower_keywords = [k.lower() for k in keywords if k]
        for spec in self.servers.values():
            name_lower = spec.name.lower()
            if any(kw in name_lower for kw in lower_keywords):
                return spec
        for spec in self.servers.values():
            haystack = " ".join(
                [spec.command or "", *spec.args, spec.url or ""]
            ).lower()
            if any(kw in haystack for kw in lower_keywords):
                return spec
        return None

    @asynccontextmanager
    async def open_read_only_session(
        self,
        server: MCPServerSpec,
    ) -> AsyncIterator[ReadOnlyMCPSession]:
        """Open a single reusable read-only MCP session (avoids spawning per-call subprocesses)."""
        if server.transport == "stdio":
            if not server.command:
                raise ValueError(f"stdio MCP server '{server.name}' missing command")
            params = StdioServerParameters(
                command=server.command,
                args=server.args,
                env=server.env or None,
            )
            async with stdio_client(params) as (read_stream, write_stream):
                async with ClientSession(
                    read_stream,
                    write_stream,
                    read_timeout_seconds=self.timeout_seconds,
                ) as session:
                    await session.initialize()
                    yield ReadOnlyMCPSession(server, session, self.timeout_seconds)
            return

        if server.transport == "sse":
            if not server.url:
                raise ValueError(f"sse MCP server '{server.name}' missing url")
            async with sse_client(
                server.url,
                headers=server.headers or None,
                timeout=self.timeout_seconds,
            ) as (read_stream, write_stream):
                async with ClientSession(
                    read_stream,
                    write_stream,
                    read_timeout_seconds=self.timeout_seconds,
                ) as session:
                    await session.initialize()
                    yield ReadOnlyMCPSession(server, session, self.timeout_seconds)
            return

        if server.transport == "http":
            if not server.url:
                raise ValueError(f"http MCP server '{server.name}' missing url")
            async with create_mcp_http_client(headers=server.headers or None) as http_client:
                async with streamable_http_client(
                    server.url,
                    http_client=http_client,
                ) as (read_stream, write_stream):
                    async with ClientSession(
                        read_stream,
                        write_stream,
                        read_timeout_seconds=self.timeout_seconds,
                    ) as session:
                        await session.initialize()
                        yield ReadOnlyMCPSession(server, session, self.timeout_seconds)
            return

        raise ValueError(f"Unsupported MCP transport: {server.transport}")

    async def _run_with_session(
        self,
        server: MCPServerSpec,
        action: Callable[[ClientSession], Any],
    ) -> Any:
        if server.transport == "stdio":
            if not server.command:
                raise ValueError(f"stdio MCP server '{server.name}' missing command")
            params = StdioServerParameters(
                command=server.command,
                args=server.args,
                env=server.env or None,
            )
            async with stdio_client(params) as (read_stream, write_stream):
                async with ClientSession(
                    read_stream,
                    write_stream,
                    read_timeout_seconds=self.timeout_seconds,
                ) as session:
                    await session.initialize()
                    return await action(session)

        if server.transport == "sse":
            if not server.url:
                raise ValueError(f"sse MCP server '{server.name}' missing url")
            async with sse_client(
                server.url,
                headers=server.headers or None,
                timeout=self.timeout_seconds,
            ) as (read_stream, write_stream):
                async with ClientSession(
                    read_stream,
                    write_stream,
                    read_timeout_seconds=self.timeout_seconds,
                ) as session:
                    await session.initialize()
                    return await action(session)

        if server.transport == "http":
            if not server.url:
                raise ValueError(f"http MCP server '{server.name}' missing url")
            async with create_mcp_http_client(headers=server.headers or None) as http_client:
                async with streamable_http_client(
                    server.url,
                    http_client=http_client,
                ) as (read_stream, write_stream):
                    async with ClientSession(
                        read_stream,
                        write_stream,
                        read_timeout_seconds=self.timeout_seconds,
                    ) as session:
                        await session.initialize()
                        return await action(session)

        raise ValueError(f"Unsupported MCP transport: {server.transport}")

    async def list_tools(self, server: MCPServerSpec) -> list[str]:
        """List tool names exposed by a server, returning [] if unreachable."""
        try:
            async def _fetch(session: ClientSession) -> list[str]:
                res = await session.list_tools()
                return [tool.name for tool in (getattr(res, "tools", None) or [])]

            return await self._run_with_session(server, _fetch)
        except Exception as exc:
            logger.warning("Failed to list tools from MCP server '%s': %s", server.name, exc)
            return []

    async def call_read_only_tool(
        self,
        server: MCPServerSpec,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
    ) -> Any:
        """Invoke a tool ONLY if it passes the hard read-only guard."""
        if not is_read_only_tool(tool_name):
            raise ReadOnlyViolationError(
                f"Blocked non-read-only MCP tool call: '{tool_name}' on server '{server.name}'"
            )

        try:
            async def _call(session: ClientSession) -> Any:
                result = await session.call_tool(
                    tool_name,
                    arguments or {},
                    read_timeout_seconds=self.timeout_seconds,
                )
                return _unpack_call_tool_result(result)

            return await self._run_with_session(server, _call)
        except ReadOnlyViolationError:
            raise
        except Exception as exc:
            logger.warning(
                "Read-only MCP tool call '%s' failed on server '%s': %s",
                tool_name,
                server.name,
                exc,
            )
            return None
