"""Background ingestion scheduler and per-source health registry."""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

from focus_cockpit.config import ProfileConfig
from focus_cockpit.db import Database, utc_now_iso
from focus_cockpit.ingest.claude import scan_claude_projects
from focus_cockpit.ingest.github import poll_github
from focus_cockpit.ingest.gmail import poll_gmail
from focus_cockpit.ingest.jira import poll_jira
from focus_cockpit.ingest.mcp_config import MCPGatewayClient
from focus_cockpit.ingest.sentry import poll_sentry
from focus_cockpit.ingest.slack import poll_slack
from focus_cockpit.models import RawEventRecord, SourceHealthDTO, SourceHealthStatus

logger = logging.getLogger(__name__)

SOURCE_ORDER = ("claude", "slack", "github", "sentry", "jira", "gmail")


class IngestionScheduler:
    """Manages per-source async polling loops and tracks SourceHealthDTO state."""

    def __init__(
        self,
        db: Database,
        profile: ProfileConfig,
        *,
        mcp_client: MCPGatewayClient | None = None,
        on_raw_event: Callable[[RawEventRecord], Any] | None = None,
        on_claude_poll: Callable[[], Awaitable[bool]] | None = None,
        projects_dir: Path | None = None,
        source_handlers: dict[str, Callable[[], Awaitable[SourceHealthDTO]]] | None = None,
    ) -> None:
        self.db = db
        self.profile = profile
        self.mcp_client = mcp_client
        self.on_raw_event = on_raw_event
        self.on_claude_poll = on_claude_poll
        self.projects_dir = projects_dir
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._stop_event = asyncio.Event()
        self._health: dict[str, SourceHealthDTO] = {
            name: SourceHealthDTO(
                name=name,
                status=SourceHealthStatus.unconfigured,
                detail="Not yet synced",
            )
            for name in SOURCE_ORDER
        }
        self._handlers: dict[str, Callable[[], Awaitable[SourceHealthDTO]]] = (
            dict(source_handlers)
            if source_handlers is not None
            else self._build_default_handlers()
        )
        self._has_custom_handlers = source_handlers is not None
        self._intervals: dict[str, int] = {
            "claude": max(1, profile.polling.claude_watcher_s),
            "slack": max(1, profile.polling.slack_s),
            "github": max(1, profile.polling.github_s),
            "sentry": max(1, profile.polling.sentry_s),
            "jira": max(1, profile.polling.jira_s),
            "gmail": max(1, profile.polling.gmail_s),
        }

    def _build_default_handlers(self) -> dict[str, Callable[[], Awaitable[SourceHealthDTO]]]:
        async def _poll_claude() -> SourceHealthDTO:
            now = utc_now_iso()
            emitted_events: list[RawEventRecord] = []
            proj_dir = (
                self.projects_dir
                if self.projects_dir is not None
                else Path(self.profile.claude.projects_dir).expanduser()
            )
            sessions = await asyncio.to_thread(
                scan_claude_projects,
                self.db,
                proj_dir,
                stale_hook_seconds=self.profile.claude.stale_hook_seconds,
                active_window_seconds=int(self.profile.claude.active_window_hours * 3600),
                on_event=emitted_events.append,
            )
            if self.on_raw_event is not None:
                for ev in emitted_events:
                    res = self.on_raw_event(ev)
                    if inspect.isawaitable(res):
                        await res
            if self.on_claude_poll is not None:
                try:
                    await self.on_claude_poll()
                except Exception:
                    logger.exception("Claude topic reconciliation hook failed")
            return SourceHealthDTO(
                name="claude",
                status=SourceHealthStatus.ok,
                detail=f"Fallback scan updated {len(sessions)} sessions",
                last_sync_at=now,
            )

        return {
            "claude": _poll_claude,
            "slack": lambda: poll_slack(
                self.db, self.profile, self.mcp_client, self.on_raw_event
            ),
            "github": lambda: poll_github(
                self.db, self.profile, self.mcp_client, self.on_raw_event
            ),
            "sentry": lambda: poll_sentry(
                self.db, self.profile, self.mcp_client, self.on_raw_event
            ),
            "jira": lambda: poll_jira(
                self.db, self.profile, self.mcp_client, self.on_raw_event
            ),
            "gmail": lambda: poll_gmail(
                self.db, self.profile, self.mcp_client, self.on_raw_event
            ),
        }

    def _is_source_enabled(self, source: str) -> bool:
        if self._has_custom_handlers:
            return True
        return bool(getattr(self.profile.sources, source, True))

    async def _run_source_once(self, source: str) -> SourceHealthDTO:
        if not self._is_source_enabled(source):
            dto = SourceHealthDTO(
                name=source,
                status=SourceHealthStatus.unconfigured,
                detail="Disabled in profile.yaml",
                last_sync_at=utc_now_iso(),
            )
            self._health[source] = dto
            return dto

        handler = self._handlers.get(source)
        if handler is None:
            dto = SourceHealthDTO(
                name=source,
                status=SourceHealthStatus.unconfigured,
                detail=f"Unknown source '{source}'",
                last_sync_at=utc_now_iso(),
            )
            self._health[source] = dto
            return dto

        try:
            dto = await handler()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Ingestion source '%s' failed", source)
            dto = SourceHealthDTO(
                name=source,
                status=SourceHealthStatus.error,
                detail=f"{type(exc).__name__}: {exc}"[:240],
                last_sync_at=utc_now_iso(),
            )

        self._health[source] = dto
        return dto

    async def _loop(self, source: str, interval_s: int) -> None:
        while not self._stop_event.is_set():
            await self._run_source_once(source)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval_s)
            except TimeoutError:
                continue

    def start(self) -> None:
        """Start background polling tasks if not already running."""
        if self._tasks:
            return
        self._stop_event.clear()
        for source in SOURCE_ORDER:
            if not self._is_source_enabled(source):
                self._health[source] = SourceHealthDTO(
                    name=source,
                    status=SourceHealthStatus.unconfigured,
                    detail="Disabled in profile.yaml",
                )
                continue
            interval = self._intervals.get(source, 60)
            self._tasks[source] = asyncio.create_task(
                self._loop(source, interval),
                name=f"ingest-{source}",
            )

    async def stop(self) -> None:
        """Stop all background polling tasks cleanly."""
        self._stop_event.set()
        tasks = list(self._tasks.values())
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def trigger_sync(
        self,
        sources: Sequence[str] | None = None,
    ) -> list[SourceHealthDTO]:
        """Run specified sources (or all sources) immediately and return their health."""
        targets = list(sources) if sources else list(SOURCE_ORDER)
        results = await asyncio.gather(
            *(self._run_source_once(src) for src in targets),
            return_exceptions=False,
        )
        return list(results)

    def get_source_health(self) -> list[SourceHealthDTO]:
        """Return current health snapshots for all managed sources."""
        return [self._health[name] for name in SOURCE_ORDER if name in self._health]
