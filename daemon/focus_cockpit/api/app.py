"""FastAPI HTTP + WebSocket API for Focus Cockpit."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from focus_cockpit.api.demo import seed_demo_data
from focus_cockpit.config import (
    DEFAULT_CORS_ORIGINS,
    ProfileConfig,
    ensure_data_dir,
    get_db_path,
    get_profile_path,
    load_profile,
    save_profile,
)
from focus_cockpit.correlator import (
    auto_resolve_completed_workstreams,
    cleanup_muted_only_repo_workstreams,
    compute_is_stale,
    parse_iso_utc,
)
from focus_cockpit.db import Database, utc_now_iso
from focus_cockpit.deep_link import open_deep_link, validate_deep_link
from focus_cockpit.enricher import (
    Enricher,
    is_priority_person,
    reconcile_claude_session_topics,
    reconcile_slack_pr_items,
    reconcile_slack_topics_with_llm,
    repair_stale_topic_links,
)
from focus_cockpit.ingest.claude import process_claude_hook
from focus_cockpit.ingest.mcp_config import MCPGatewayClient
from focus_cockpit.ingest.pagerduty import (
    ON_DUTY_OVERRIDE_KEY,
    get_cached_on_duty_status,
    resolve_on_duty,
)
from focus_cockpit.ingest.scheduler import SOURCE_ORDER, IngestionScheduler
from focus_cockpit.models import (
    AttentionItemDTO,
    ClaudeIngestRequest,
    ClaudeSessionState,
    CockpitCounts,
    CockpitStateSnapshot,
    EventSource,
    ItemCategory,
    ItemStatus,
    JumpRequest,
    ManualIngestRequest,
    ModeRequest,
    NotNoiseRequest,
    OnDutyRequest,
    OperatingMode,
    PinWorkstreamRequest,
    PrecheckResult,
    PriorityPeopleRequest,
    RawEventRecord,
    SnoozeRequest,
    SourceHealthDTO,
    SourceHealthStatus,
    UpdateItemRequest,
    UpdateWorkstreamRequest,
    WorkstreamDTO,
)
from focus_cockpit.llm import probe_llm
from focus_cockpit.precheck import PrecheckRunner
from focus_cockpit.ranker import compute_workstream_priority, rank_all

logger = logging.getLogger(__name__)

_API_VERSION = "0.1.0"
_ALLOWED_ORIGINS = list(DEFAULT_CORS_ORIGINS)


def _is_origin_allowed(origin: str | None, allowed_origins: list[str], port: int) -> bool:
    """Allow native/CLI clients (no Origin) and explicitly allowlisted localhost/Tauri origins."""
    if not origin:
        return True
    if origin in allowed_origins:
        return True
    return origin in {
        f"http://127.0.0.1:{port}",
        f"http://localhost:{port}",
    }


class _JumpPayload(JumpRequest):
    cwd: str | None = None


class ConnectionManager:
    """Tracks active /ws/state WebSocket connections and broadcasts snapshots safely."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections.add(websocket)

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections.discard(websocket)

    async def broadcast_snapshot(self, snapshot: CockpitStateSnapshot) -> None:
        message = {
            "type": "state_update",
            "data": snapshot.model_dump(mode="json"),
        }
        async with self._lock:
            targets = list(self._connections)
        if not targets:
            return

        dead: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)

        if dead:
            async with self._lock:
                for ws in dead:
                    self._connections.discard(ws)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:36] or uuid.uuid4().hex[:8]


def _default_source_health() -> list[SourceHealthDTO]:
    return [
        SourceHealthDTO(
            name=name,
            status=SourceHealthStatus.unconfigured,
            detail="Background sync idle",
        )
        for name in SOURCE_ORDER
    ]


def _get_operating_mode(db: Database) -> OperatingMode:
    raw = db.get_app_state("operating_mode", OperatingMode.FOCUS.value)
    try:
        return OperatingMode(raw)
    except ValueError:
        return OperatingMode.FOCUS


def _attach_precheck(
    item: AttentionItemDTO,
    prechecks: dict[str, PrecheckResult],
) -> AttentionItemDTO:
    precheck = prechecks.get(item.id)
    if precheck is None:
        return item
    return item.model_copy(update={"precheck": precheck})


def _compute_snoozed_until(req: SnoozeRequest, tomorrow_hour: int = 9) -> str:
    now_utc = datetime.now(UTC)
    if req.until:
        parsed = parse_iso_utc(req.until)
        if parsed is None:
            raise HTTPException(status_code=400, detail=f"Invalid 'until' ISO timestamp: {req.until!r}")
        return parsed.isoformat().replace("+00:00", "Z")
    if req.minutes is not None:
        return (now_utc + timedelta(minutes=req.minutes)).isoformat().replace("+00:00", "Z")
    if req.preset == "2h":
        return (now_utc + timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    if req.preset == "tomorrow":
        hour = max(0, min(23, int(tomorrow_hour)))
        local_now = datetime.now().astimezone()
        tomorrow_start = datetime.combine(
            local_now.date() + timedelta(days=1),
            time(hour=hour, minute=0),
            tzinfo=local_now.tzinfo,
        )
        return tomorrow_start.astimezone(UTC).isoformat().replace("+00:00", "Z")
    return (now_utc + timedelta(minutes=30)).isoformat().replace("+00:00", "Z")


_KNOWN_BOT_SENDERS = {
    "jira",
    "pagerduty",
    "pagerduty eu",
    "google calendar",
    "assist",
    "github actions",
    "claude code",
    "sentry",
    "github",
    "slackbot",
    "dependabot",
    "renovate",
}

_RAW_SLACK_ID_RE = re.compile(r"^U[A-Z0-9]{8,}$")


def _normalize_people_list(values: list[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in values:
        item = raw.strip()
        if not item:
            continue
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(item)
    return cleaned


def _compute_suggested_people(
    all_items: list[AttentionItemDTO],
    profile: ProfileConfig,
    limit: int = 15,
) -> list[str]:
    existing_lower = {p.strip().lower() for p in profile.priority_people if p.strip()}
    self_tokens = {
        profile.user_handles.slack_id.strip().lower(),
        profile.user_handles.slack_display.strip().lower(),
        profile.user_handles.github_login.strip().lower(),
        profile.user_handles.jira_user.strip().lower(),
        profile.user_handles.email.strip().lower(),
    } - {""}
    first_name = (
        profile.user_handles.slack_display.strip().split()[0].lower()
        if profile.user_handles.slack_display.strip()
        else ""
    )

    bot_senders = _KNOWN_BOT_SENDERS | {
        b.strip().lower() for b in profile.filters.bot_senders if b.strip()
    }
    counts: dict[str, tuple[str, int]] = {}
    for item in all_items:
        sender = (item.sender or "").strip()
        if not sender:
            continue
        low = sender.lower()
        if low in existing_lower or low in bot_senders or low in self_tokens:
            continue
        if first_name and len(first_name) >= 3 and low.startswith(first_name):
            continue
        if _RAW_SLACK_ID_RE.match(sender):
            continue
        prev = counts.get(low)
        counts[low] = (sender if prev is None else prev[0], (prev[1] if prev else 0) + 1)

    ranked = sorted(counts.values(), key=lambda pair: (-pair[1], pair[0].lower()))
    return [name for name, _ in ranked[:limit]]


def build_state_snapshot(
    db: Database,
    profile: ProfileConfig,
    scheduler: IngestionScheduler | None = None,
) -> CockpitStateSnapshot:
    """Assemble the complete CockpitStateSnapshot DTO from SQLite and scheduler state."""
    _ = profile
    now_utc = datetime.now(UTC)
    mode = _get_operating_mode(db)
    rank_all(db, mode=mode, now=now_utc)

    prechecks = db.list_latest_prechecks()
    all_items = [_attach_precheck(item, prechecks) for item in db.list_attention_items()]
    sessions = db.list_claude_sessions()
    raw_workstreams = db.list_workstreams(include_resolved=False)

    up_next = sorted(
        (it for it in all_items if it.status == ItemStatus.active),
        key=lambda it: (-it.priority_score, it.created_at),
    )
    held_items = sorted(
        (it for it in all_items if it.status == ItemStatus.held),
        key=lambda it: (-it.priority_score, it.created_at),
    )
    snoozed_items = [it for it in all_items if it.status == ItemStatus.snoozed]
    waiting_reply_items = [it for it in all_items if it.status == ItemStatus.waiting_reply]
    muted_items = [it for it in all_items if it.status == ItemStatus.muted]

    enriched_workstreams: list[WorkstreamDTO] = []
    for ws in raw_workstreams:
        ws_sessions = [s for s in sessions if s.workstream_id == ws.id]
        ws_items = [
            it
            for it in all_items
            if it.workstream_id == ws.id
            and it.status not in {ItemStatus.resolved, ItemStatus.muted}
        ]
        active_count = sum(1 for it in ws_items if it.status == ItemStatus.active)
        is_stale = compute_is_stale(
            ws,
            ws_sessions,
            stale_hours=profile.triage.stale_hours,
            now=now_utc,
        )
        ws_with_stale = ws.model_copy(update={"is_stale": is_stale})
        ws_score, ws_tier = compute_workstream_priority(ws_with_stale, ws_items, ws_sessions)
        enriched_workstreams.append(
            ws.model_copy(
                update={
                    "is_stale": is_stale,
                    "priority_score": ws_score,
                    "priority_tier": ws_tier,
                    "active_item_count": active_count,
                    "sessions": ws_sessions,
                    "items": ws_items,
                }
            )
        )

    enriched_workstreams.sort(key=lambda w: w.updated_at, reverse=True)
    enriched_workstreams.sort(key=lambda w: -w.priority_score)

    active_focus = next((ws for ws in enriched_workstreams if ws.is_pinned_focus), None)

    blocked_agents = sum(
        1
        for sess in sessions
        if sess.state
        in {
            ClaudeSessionState.WAITING_APPROVAL,
            ClaudeSessionState.WAITING_INPUT,
            ClaudeSessionState.READY,
        }
    )
    urgent_alerts = sum(
        1
        for it in up_next
        if it.category == ItemCategory.PROD_INCIDENT or it.urgency >= 3
    )

    counts = CockpitCounts(
        active=len(up_next),
        held=len(held_items),
        muted=len(muted_items),
        snoozed=len(snoozed_items),
        waiting_reply=len(waiting_reply_items),
        blocked_agents=blocked_agents,
        urgent_alerts=urgent_alerts,
    )

    source_health = (
        scheduler.get_source_health() if scheduler is not None else _default_source_health()
    )
    duty_status, duty_override = get_cached_on_duty_status(db, profile)

    return CockpitStateSnapshot(
        operating_mode=mode,
        focus_started_at=db.get_app_state("focus_started_at"),
        active_focus=active_focus,
        claude_sessions=sessions,
        up_next=up_next,
        held_items=held_items,
        snoozed_items=snoozed_items,
        waiting_reply_items=waiting_reply_items,
        muted_items=muted_items,
        workstreams=enriched_workstreams,
        shadow_ledger=db.list_shadow_ledger(limit=200),
        feedback_rules=db.list_feedback_rules(),
        counts=counts,
        source_health=source_health,
        priority_people=list(profile.priority_people),
        suggested_people=_compute_suggested_people(all_items, profile),
        on_duty=duty_status.on_duty,
        on_duty_source=duty_status.source,
        on_duty_detail=duty_status.detail,
        on_duty_override=duty_override,
        server_time=now_utc.isoformat().replace("+00:00", "Z"),
    )


def create_app(
    db_path: Path | None = None,
    profile: ProfileConfig | None = None,
    profile_path: Path | None = None,
    start_background_tasks: bool = True,
) -> FastAPI:
    """Create and configure a Focus Cockpit FastAPI application instance."""
    ensure_data_dir()
    resolved_profile_path = Path(profile_path).expanduser() if profile_path is not None else get_profile_path()
    resolved_profile = profile if profile is not None else load_profile(resolved_profile_path)
    resolved_db_path = Path(db_path) if db_path is not None else get_db_path()

    db = Database(resolved_db_path)
    cleanup_muted_only_repo_workstreams(db)
    auto_resolve_completed_workstreams(db)
    enricher = Enricher(db, resolved_profile)
    manager = ConnectionManager()
    mcp_client = MCPGatewayClient.from_profile(resolved_profile)

    scheduler_holder: list[IngestionScheduler | None] = [None]
    background_tasks: set[asyncio.Task[Any]] = set()

    def _snapshot() -> CockpitStateSnapshot:
        return build_state_snapshot(db, resolved_profile, scheduler_holder[0])

    async def _broadcast() -> CockpitStateSnapshot:
        snap = _snapshot()
        await manager.broadcast_snapshot(snap)
        return snap

    def _track_task(coro: Any) -> None:
        try:
            task = asyncio.create_task(coro)
        except RuntimeError:
            return
        background_tasks.add(task)
        task.add_done_callback(background_tasks.discard)

    def _on_raw_event(event: RawEventRecord) -> None:
        async def _handle() -> None:
            try:
                await enricher.process_raw_event(event, changed=True)
                await _broadcast()
            except Exception:
                logger.exception("Failed to enrich raw event %s", event.id)

        _track_task(_handle())

    async def _on_claude_poll() -> bool:
        try:
            changed = await reconcile_claude_session_topics(
                db,
                resolved_profile,
                enricher,
                max_sessions=3,
            )
            if changed:
                await _broadcast()
                return True
        except Exception:
            logger.exception("Claude topic reconciliation failed")
        return False

    scheduler = IngestionScheduler(
        db,
        resolved_profile,
        mcp_client=mcp_client,
        on_raw_event=_on_raw_event,
        on_claude_poll=_on_claude_poll,
    )
    scheduler_holder[0] = scheduler

    precheck_runner = PrecheckRunner(
        db,
        resolved_profile,
        on_update=_broadcast,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        ranker_task: asyncio.Task[None] | None = None
        if start_background_tasks:
            scheduler.start()

            async def _startup_reconcile() -> None:
                total_changed = 0
                try:
                    total_changed += repair_stale_topic_links(db)
                except Exception:
                    logger.exception("Startup stale topic link repair failed")
                try:
                    total_changed += await reconcile_slack_pr_items(db, resolved_profile)
                except Exception:
                    logger.exception("Startup Slack PR reconciliation failed")
                try:
                    total_changed += await reconcile_slack_topics_with_llm(
                        db, resolved_profile, enricher
                    )
                except Exception:
                    logger.exception("Startup Slack topic reconciliation failed")
                try:
                    total_changed += await reconcile_claude_session_topics(
                        db, resolved_profile, enricher
                    )
                except Exception:
                    logger.exception("Startup Claude topic reconciliation failed")
                if total_changed:
                    await _broadcast()

            _track_task(_startup_reconcile())
            interval = max(1, resolved_profile.polling.ranker_s)

            async def _ranker_loop() -> None:
                while True:
                    await asyncio.sleep(interval)
                    try:
                        await _broadcast()
                    except Exception:
                        logger.exception("Ranker broadcast tick failed")

            ranker_task = asyncio.create_task(_ranker_loop(), name="ranker-broadcast")

        try:
            yield
        finally:
            if ranker_task is not None:
                ranker_task.cancel()
                with suppress(asyncio.CancelledError):
                    await ranker_task
            if start_background_tasks:
                await scheduler.stop()
            for task in list(background_tasks):
                task.cancel()
            if background_tasks:
                await asyncio.gather(*background_tasks, return_exceptions=True)
            db.close()

    api = FastAPI(
        title="Focus Cockpit Daemon",
        version=_API_VERSION,
        lifespan=lifespan,
    )
    allowed_origins = list(resolved_profile.server.cors_origins) or list(_ALLOWED_ORIGINS)
    api.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    # Expose internals on app.state for tests & diagnostics.
    api.state.db = db
    api.state.profile = resolved_profile
    api.state.enricher = enricher
    api.state.manager = manager
    api.state.scheduler = scheduler
    api.state.precheck_runner = precheck_runner

    @api.get("/api/health")
    async def get_health(check_llm: bool = Query(default=False)) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": "ok",
            "version": _API_VERSION,
            "llm": f"{resolved_profile.llm.provider}:{resolved_profile.llm.model}",
            "llm_provider": resolved_profile.llm.provider,
            "llm_model": resolved_profile.llm.model,
            "llm_preset": resolved_profile.llm.preset,
            "db": str(db.path),
            "server_time": utc_now_iso(),
        }
        if check_llm:
            payload["llm_status"] = await probe_llm(resolved_profile.llm)
        return payload

    @api.get("/api/state", response_model=CockpitStateSnapshot)
    async def get_state() -> CockpitStateSnapshot:
        return _snapshot()

    @api.websocket("/ws/state")
    async def ws_state(websocket: WebSocket) -> None:
        origin = websocket.headers.get("origin")
        if not _is_origin_allowed(origin, allowed_origins, resolved_profile.server.port):
            await websocket.close(code=1008)
            return
        await manager.connect(websocket)
        try:
            initial = _snapshot()
            await websocket.send_json(
                {
                    "type": "state_update",
                    "data": initial.model_dump(mode="json"),
                }
            )
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await manager.disconnect(websocket)

    @api.post("/api/mode", response_model=CockpitStateSnapshot)
    async def set_mode(req: ModeRequest) -> CockpitStateSnapshot:
        db.set_app_state("operating_mode", req.mode.value)
        if req.mode == OperatingMode.FOCUS and not db.get_app_state("focus_started_at"):
            db.set_app_state("focus_started_at", utc_now_iso())
        return await _broadcast()

    @api.post("/api/ingest/claude", response_model=CockpitStateSnapshot)
    async def ingest_claude(req: ClaudeIngestRequest) -> CockpitStateSnapshot:
        session, raw_event = process_claude_hook(db, req)
        if raw_event is not None:
            await enricher.process_raw_event(raw_event, changed=True)
        if session.workstream_id is None:
            sid = session.session_id

            async def _match_session() -> None:
                try:
                    changed = await reconcile_claude_session_topics(
                        db,
                        resolved_profile,
                        enricher,
                        session_ids=[sid],
                        max_sessions=1,
                    )
                    if changed:
                        await _broadcast()
                except Exception:
                    logger.exception("Async Claude session topic match failed for %s", sid)

            _track_task(_match_session())
        return await _broadcast()

    @api.post("/api/ingest/manual", response_model=CockpitStateSnapshot)
    async def ingest_manual(req: ManualIngestRequest) -> CockpitStateSnapshot:
        now = utc_now_iso()
        external_ref = f"manual-{uuid.uuid4().hex[:12]}"
        payload: dict[str, Any] = {
            "text": req.text,
            "workstream_id": req.workstream_id,
        }
        if req.effort_bucket is not None:
            payload["effort_bucket"] = req.effort_bucket.value
        if req.urgency is not None:
            payload["urgency"] = req.urgency
        if req.category is not None:
            payload["category"] = req.category.value

        content_hash = hashlib.sha256(
            f"{external_ref}|{req.text}".encode("utf-8")
        ).hexdigest()
        raw_event, changed = db.upsert_raw_event(
            source=EventSource.manual,
            external_ref=external_ref,
            deep_link=req.deep_link,
            payload=payload,
            content_hash=content_hash,
            ingested_at=now,
        )
        await enricher.process_raw_event(raw_event, changed=changed)
        return await _broadcast()

    @api.post("/api/items/{item_id}/resolve", response_model=CockpitStateSnapshot)
    async def resolve_item(item_id: str) -> CockpitStateSnapshot:
        item = db.get_attention_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail=f"Item not found: {item_id}")

        resolved_at = utc_now_iso()
        updated = db.update_item_status(
            item_id,
            ItemStatus.resolved,
            resolved_at=resolved_at,
        )
        if updated is not None:
            if updated.source == EventSource.claude:
                raw = db.get_raw_event(updated.raw_event_id)
                session_id = str(raw.payload.get("session_id") or "") if raw is not None else ""
                if session_id:
                    sess = db.get_claude_session(session_id)
                    if sess is not None and sess.state in {
                        ClaudeSessionState.READY,
                        ClaudeSessionState.WAITING_INPUT,
                        ClaudeSessionState.WAITING_APPROVAL,
                    }:
                        db.upsert_claude_session(
                            session_id=sess.session_id,
                            cwd=sess.cwd,
                            state=ClaudeSessionState.IDLE,
                            workstream_id=sess.workstream_id,
                            git_branch=sess.git_branch,
                            last_summary=sess.last_summary,
                            diff_stat=sess.diff_stat,
                            terminal_target=sess.terminal_target,
                            updated_at=resolved_at,
                        )
            db.add_shadow_ledger_entry(
                item_id=updated.id,
                source=updated.source,
                category=updated.category,
                summary=updated.imperative_summary,
                deep_link=updated.deep_link,
                completed_at=resolved_at,
            )
        return await _broadcast()

    @api.post("/api/items/{item_id}/snooze", response_model=CockpitStateSnapshot)
    async def snooze_item(
        item_id: str,
        req: SnoozeRequest = Body(default_factory=SnoozeRequest),
    ) -> CockpitStateSnapshot:
        item = db.get_attention_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail=f"Item not found: {item_id}")

        until = _compute_snoozed_until(req, tomorrow_hour=resolved_profile.triage.tomorrow_hour)
        db.update_item_status(item_id, ItemStatus.snoozed, snoozed_until=until)
        return await _broadcast()

    @api.post("/api/items/{item_id}/waiting", response_model=CockpitStateSnapshot)
    async def mark_waiting(item_id: str) -> CockpitStateSnapshot:
        item = db.get_attention_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail=f"Item not found: {item_id}")

        db.update_item_status(item_id, ItemStatus.waiting_reply)
        return await _broadcast()

    @api.post("/api/items/{item_id}/reopen", response_model=CockpitStateSnapshot)
    async def reopen_item(item_id: str) -> CockpitStateSnapshot:
        item = db.get_attention_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail=f"Item not found: {item_id}")

        db.update_item_status(
            item_id,
            ItemStatus.active,
            snoozed_until=None,
            resolved_at=None,
        )
        return await _broadcast()

    @api.post("/api/items/{item_id}/not-noise", response_model=CockpitStateSnapshot)
    async def mark_not_noise(
        item_id: str,
        req: NotNoiseRequest = Body(default_factory=NotNoiseRequest),
    ) -> CockpitStateSnapshot:
        item = db.get_attention_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail=f"Item not found: {item_id}")

        original_category = item.category
        corrected_category = req.corrected_category
        db.update_item_status(
            item_id,
            ItemStatus.active,
            category=corrected_category,
            snoozed_until=None,
            resolved_at=None,
            llm_reason=req.note or f"Promoted from {original_category.value} (not noise).",
        )
        db.add_feedback_rule(
            item_id=item.id,
            source=item.source,
            pattern_summary=req.pattern_summary or item.imperative_summary,
            original_category=original_category,
            corrected_category=corrected_category,
            note=req.note,
        )
        return await _broadcast()

    @api.post("/api/items/{item_id}/pin-focus", response_model=CockpitStateSnapshot)
    async def pin_item_focus(item_id: str) -> CockpitStateSnapshot:
        item = db.get_attention_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail=f"Item not found: {item_id}")

        if item.workstream_id and db.get_workstream(item.workstream_id) is not None:
            db.pin_workstream(item.workstream_id, pinned=True)
        else:
            ws_id = f"ws:focus:{_slugify(item.imperative_summary)}"
            db.upsert_workstream(
                workstream_id=ws_id,
                title=item.imperative_summary[:120],
                breadcrumb=item.imperative_summary,
                is_pinned_focus=True,
                updated_at=utc_now_iso(),
            )
            db.link_item_workstream(item.id, ws_id)

        db.set_app_state("focus_started_at", utc_now_iso())
        return await _broadcast()

    @api.post("/api/items/{item_id}/precheck", response_model=CockpitStateSnapshot)
    async def start_item_precheck(item_id: str) -> CockpitStateSnapshot:
        item = db.get_attention_item(item_id)
        if item is None:
            raise HTTPException(status_code=404, detail=f"Item not found: {item_id}")

        await precheck_runner.start_precheck(item_id)
        return await _broadcast()

    @api.patch("/api/items/{item_id}", response_model=CockpitStateSnapshot)
    async def patch_item(
        item_id: str,
        req: UpdateItemRequest,
    ) -> CockpitStateSnapshot:
        if "priority_override" in req.model_fields_set:
            updated = db.update_item_priority_override(item_id, req.priority_override)
        else:
            updated = db.get_attention_item(item_id)
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Item not found: {item_id}")
        return await _broadcast()

    @api.post("/api/workstreams/{workstream_id}/pin", response_model=CockpitStateSnapshot)
    async def pin_workstream(
        workstream_id: str,
        req: PinWorkstreamRequest = Body(default_factory=PinWorkstreamRequest),
    ) -> CockpitStateSnapshot:
        ws = db.pin_workstream(workstream_id, pinned=req.pinned)
        if ws is None:
            raise HTTPException(status_code=404, detail=f"Workstream not found: {workstream_id}")
        if req.pinned:
            db.set_app_state("focus_started_at", utc_now_iso())
        return await _broadcast()

    @api.post("/api/workstreams/{workstream_id}/resolve", response_model=CockpitStateSnapshot)
    async def resolve_workstream(workstream_id: str) -> CockpitStateSnapshot:
        ws = db.resolve_workstream(workstream_id)
        if ws is None:
            raise HTTPException(status_code=404, detail=f"Workstream not found: {workstream_id}")
        return await _broadcast()

    @api.post("/api/workstreams/{workstream_id}/reopen", response_model=CockpitStateSnapshot)
    async def reopen_workstream(workstream_id: str) -> CockpitStateSnapshot:
        ws = db.reopen_workstream(workstream_id)
        if ws is None:
            raise HTTPException(status_code=404, detail=f"Workstream not found: {workstream_id}")
        return await _broadcast()

    @api.patch("/api/workstreams/{workstream_id}", response_model=CockpitStateSnapshot)
    async def patch_workstream(
        workstream_id: str,
        req: UpdateWorkstreamRequest,
    ) -> CockpitStateSnapshot:
        kwargs: dict[str, Any] = {}
        for field in (
            "title",
            "breadcrumb",
            "jira_key",
            "jira_status",
            "repo_path",
            "git_branch",
            "pr_url",
            "pr_status",
            "uncommitted_diff_stat",
            "priority_override",
        ):
            if field in req.model_fields_set:
                kwargs[field] = getattr(req, field)

        ws = db.update_workstream(workstream_id, **kwargs)
        if ws is None:
            raise HTTPException(status_code=404, detail=f"Workstream not found: {workstream_id}")
        return await _broadcast()

    @api.post("/api/sessions/{session_id}/complete", response_model=CockpitStateSnapshot)
    async def complete_session(session_id: str) -> CockpitStateSnapshot:
        completed_at = utc_now_iso()
        updated = db.complete_claude_session(session_id, completed_at=completed_at)
        if updated is None:
            raise HTTPException(status_code=404, detail=f"Claude session not found: {session_id}")
        repo_prefix = f" ({updated.repo_name})" if updated.repo_name else ""
        summary_tail = updated.last_summary or updated.git_branch or updated.session_id
        db.add_shadow_ledger_entry(
            item_id=None,
            source=EventSource.claude,
            category=ItemCategory.AGENT_BLOCKED,
            summary=f"Completed Claude session{repo_prefix}: {summary_tail}",
            deep_link=None,
            completed_at=completed_at,
        )
        return await _broadcast()

    @api.delete("/api/sessions/{session_id}", response_model=CockpitStateSnapshot)
    async def dismiss_session(session_id: str) -> CockpitStateSnapshot:
        dismissed = db.dismiss_claude_session(session_id)
        if not dismissed:
            raise HTTPException(status_code=404, detail=f"Claude session not found: {session_id}")
        return await _broadcast()

    @api.post("/api/jump")
    async def jump_to_target(req: _JumpPayload) -> dict[str, Any]:
        deep_link = req.deep_link
        terminal_target = req.terminal_target
        cwd = req.cwd
        session_id = req.session_id

        if req.item_id:
            item = db.get_attention_item(req.item_id)
            if item is not None:
                if not deep_link:
                    deep_link = item.deep_link
                if item.source == EventSource.claude and not session_id:
                    raw = db.get_raw_event(item.raw_event_id)
                    if raw is not None and raw.payload.get("session_id"):
                        session_id = str(raw.payload["session_id"]).strip()
                    elif item.raw_event_id.startswith("claude:"):
                        parts = item.raw_event_id.split(":", 2)
                        if len(parts) >= 2 and parts[1]:
                            session_id = parts[1]
        if session_id:
            session = db.get_claude_session(session_id)
            if session is not None:
                if not terminal_target:
                    terminal_target = session.terminal_target
                if not cwd:
                    cwd = session.cwd
        if req.workstream_id:
            ws = db.get_workstream(req.workstream_id)
            if ws is not None:
                if not deep_link and ws.pr_url:
                    deep_link = ws.pr_url
                if not cwd and ws.repo_path:
                    cwd = ws.repo_path
        if req.target and not deep_link and not terminal_target and not session_id:
            if validate_deep_link(req.target):
                deep_link = req.target
            else:
                terminal_target = req.target

        return open_deep_link(
            deep_link=deep_link,
            terminal_target=terminal_target,
            cwd=cwd,
            session_id=session_id,
            prefer_cli=req.prefer_cli,
            prefer_desktop=req.prefer_desktop,
        )

    @api.get("/api/search")
    async def search_cockpit(q: str = Query(default="")) -> dict[str, Any]:
        if not q.strip():
            return {"items": [], "ledger": []}
        return db.search_fts(q)

    async def _delete_feedback_rule(rule_id: str) -> CockpitStateSnapshot:
        deleted = db.delete_feedback_rule(rule_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Feedback rule not found: {rule_id}")
        return await _broadcast()

    @api.delete("/api/feedback-rules/{rule_id}", response_model=CockpitStateSnapshot)
    async def delete_feedback_rule_route(rule_id: str) -> CockpitStateSnapshot:
        return await _delete_feedback_rule(rule_id)

    @api.delete("/api/feedback/{rule_id}", response_model=CockpitStateSnapshot)
    async def delete_feedback_rule_alias(rule_id: str) -> CockpitStateSnapshot:
        return await _delete_feedback_rule(rule_id)

    @api.post("/api/sync", response_model=CockpitStateSnapshot)
    async def sync_sources(
        body: dict[str, Any] | None = Body(default=None),
    ) -> CockpitStateSnapshot:
        sources: list[str] | None = None
        if isinstance(body, dict):
            single = body.get("source")
            many = body.get("sources")
            if isinstance(single, str) and single.strip():
                sources = [single.strip()]
            elif isinstance(many, list):
                sources = [str(s).strip() for s in many if str(s).strip()]

        await scheduler.trigger_sync(sources=sources)
        try:
            repair_stale_topic_links(db)
        except Exception:
            logger.exception("Sync stale topic link repair failed")
        if not sources or any(s in {"slack", "github"} for s in sources):
            try:
                await reconcile_slack_pr_items(db, resolved_profile)
            except Exception:
                logger.exception("Sync Slack PR reconciliation failed")
        if not sources or "slack" in sources:
            try:
                await reconcile_slack_topics_with_llm(db, resolved_profile, enricher)
            except Exception:
                logger.exception("Sync Slack topic reconciliation failed")
        if not sources or "claude" in sources:
            try:
                await reconcile_claude_session_topics(db, resolved_profile, enricher)
            except Exception:
                logger.exception("Sync Claude topic reconciliation failed")
        return await _broadcast()

    @api.get("/api/profile/priority-people")
    async def get_priority_people() -> dict[str, list[str]]:
        snap = _snapshot()
        return {
            "priority_people": snap.priority_people,
            "suggested_people": snap.suggested_people,
        }

    async def _set_priority_people(req: PriorityPeopleRequest) -> CockpitStateSnapshot:
        cleaned = _normalize_people_list(req.priority_people)
        resolved_profile.priority_people = cleaned
        save_profile(resolved_profile, resolved_profile_path)
        db.recompute_priority_people(lambda sender: is_priority_person(sender, resolved_profile))
        return await _broadcast()

    @api.put("/api/profile/priority-people", response_model=CockpitStateSnapshot)
    async def put_priority_people(req: PriorityPeopleRequest) -> CockpitStateSnapshot:
        return await _set_priority_people(req)

    @api.post("/api/profile/priority-people", response_model=CockpitStateSnapshot)
    async def post_priority_people(req: PriorityPeopleRequest) -> CockpitStateSnapshot:
        return await _set_priority_people(req)

    @api.put("/api/profile/on-duty", response_model=CockpitStateSnapshot)
    async def put_on_duty(req: OnDutyRequest) -> CockpitStateSnapshot:
        db.set_app_state(ON_DUTY_OVERRIDE_KEY, req.mode)
        status = await resolve_on_duty(db, resolved_profile, force_refresh=True)
        if not status.on_duty and resolved_profile.sentry.only_when_on_duty:
            for item in db.list_attention_items(statuses=[ItemStatus.active, ItemStatus.held]):
                if item.source == EventSource.sentry:
                    db.update_item_status(
                        item.id,
                        ItemStatus.muted,
                        llm_reason="Off duty (PagerDuty) — Sentry alert suppressed.",
                    )
        return await _broadcast()

    @api.post("/api/demo/seed", response_model=CockpitStateSnapshot)
    async def demo_seed() -> CockpitStateSnapshot:
        seed_demo_data(db, resolved_profile, clear=False)
        return await _broadcast()

    @api.post("/api/demo/reset", response_model=CockpitStateSnapshot)
    async def demo_reset() -> CockpitStateSnapshot:
        db.clear_all_data()
        db.set_app_state("operating_mode", OperatingMode.FOCUS.value)
        return await _broadcast()

    return api


app = create_app()
