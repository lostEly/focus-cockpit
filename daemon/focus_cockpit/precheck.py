"""Read-only background pre-check runner invoking Claude CLI."""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from focus_cockpit.config import ProfileConfig
from focus_cockpit.db import Database, utc_now_iso
from focus_cockpit.models import (
    AttentionItemDTO,
    PrecheckReference,
    PrecheckResult,
    PrecheckStatus,
    WorkstreamDTO,
)

PRECHECK_TIMEOUT_SECONDS = 120.0
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.IGNORECASE | re.DOTALL)


def _contains_term(haystack_lower: str, term: str) -> bool:
    cleaned = term.strip().lower()
    if not cleaned:
        return False
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(cleaned)}(?![a-z0-9])", haystack_lower))


def resolve_repo_path(
    item: AttentionItemDTO,
    workstream: WorkstreamDTO | None,
    profile: ProfileConfig,
) -> str | None:
    """Resolve the local repository path for an item's pre-check."""
    if workstream is not None and workstream.repo_path:
        return os.path.normpath(os.path.expanduser(workstream.repo_path))

    haystack = " ".join(
        filter(
            None,
            [
                item.channel_or_context,
                item.imperative_summary,
                workstream.title if workstream else None,
            ],
        )
    ).lower()

    for repo in profile.local_repos:
        if _contains_term(haystack, repo.name) or (
            repo.service and _contains_term(haystack, repo.service)
        ):
            return os.path.normpath(os.path.expanduser(repo.path))

    return None


def _parse_json_candidate(text: str) -> dict[str, Any] | None:
    stripped = text.strip()
    fence = _CODE_FENCE_RE.search(stripped)
    if fence:
        stripped = fence.group(1).strip()
    try:
        obj = json.loads(stripped)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        pass
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(stripped[start : end + 1])
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            pass
    return None


def _parse_references(raw_refs: Any) -> list[PrecheckReference]:
    if not isinstance(raw_refs, list):
        return []
    parsed: list[PrecheckReference] = []
    for entry in raw_refs:
        if not isinstance(entry, dict):
            continue
        file_val = entry.get("file")
        if not isinstance(file_val, str) or not file_val.strip():
            continue
        line_val = entry.get("line")
        line_num = int(line_val) if isinstance(line_val, int) and line_val >= 0 else None
        note_val = entry.get("note")
        note = str(note_val) if isinstance(note_val, str) else None
        parsed.append(PrecheckReference(file=file_val.strip(), line=line_num, note=note))
    return parsed


def _parse_claude_output(stdout_text: str) -> tuple[str, list[PrecheckReference]]:
    """Extract draft_answer and references from Claude CLI JSON output."""
    outer = _parse_json_candidate(stdout_text)
    if outer is None:
        return stdout_text.strip(), []

    if "draft_answer" in outer:
        return str(outer.get("draft_answer") or "").strip(), _parse_references(outer.get("references"))

    result_field = outer.get("result")
    if isinstance(result_field, str):
        inner = _parse_json_candidate(result_field)
        if inner is not None and "draft_answer" in inner:
            return str(inner.get("draft_answer") or "").strip(), _parse_references(inner.get("references"))
        return result_field.strip(), []

    return stdout_text.strip(), []


class PrecheckRunner:
    """Runs asynchronous read-only Claude CLI pre-checks against local repositories."""

    def __init__(
        self,
        db: Database,
        profile: ProfileConfig,
        on_update: Callable[[], Awaitable[None] | None] | None = None,
    ) -> None:
        self.db = db
        self.profile = profile
        self.on_update = on_update
        self._tasks: set[asyncio.Task[None]] = set()

    async def _notify(self) -> None:
        if self.on_update is None:
            return
        res = self.on_update()
        if inspect.isawaitable(res):
            await res

    def _build_prompt(self, item: AttentionItemDTO, raw_text: str) -> str:
        return (
            "You are performing a strictly read-only code investigation to draft a helpful answer "
            "for the following engineering request. Do not modify any files or run shell commands.\n\n"
            f"Source: {item.source.value}\n"
            f"Sender: {item.sender or 'unknown'}\n"
            f"Context: {item.channel_or_context or 'n/a'}\n"
            f"Summary: {item.imperative_summary}\n"
            f"Details:\n{raw_text}\n\n"
            "Respond ONLY with a JSON object:\n"
            '{"draft_answer": "<concise answer you can send>", '
            '"references": [{"file": "<relative path>", "line": <int or null>, "note": "<why relevant>"}]}'
        )

    async def start_precheck(self, item_id: str) -> PrecheckResult:
        """Create a pending pre-check record and launch the background runner task."""
        item = self.db.get_attention_item(item_id)
        workstream = (
            self.db.get_workstream(item.workstream_id)
            if (item is not None and item.workstream_id)
            else None
        )
        repo_path = resolve_repo_path(item, workstream, self.profile) if item is not None else None

        result = self.db.create_precheck_result(
            item_id=item_id,
            status=PrecheckStatus.pending,
            repo_path=repo_path,
        )
        await self._notify()

        task = asyncio.create_task(self._run_precheck(result.id, item_id, repo_path))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return result

    async def _run_precheck(
        self,
        precheck_id: str,
        item_id: str,
        repo_path: str | None,
    ) -> None:
        self.db.update_precheck_result(precheck_id, status=PrecheckStatus.running)
        await self._notify()

        item = self.db.get_attention_item(item_id)
        if item is None:
            self.db.update_precheck_result(
                precheck_id,
                status=PrecheckStatus.failed,
                error=f"Attention item not found: {item_id}",
                completed_at=utc_now_iso(),
            )
            await self._notify()
            return

        if not repo_path or not Path(repo_path).is_dir():
            self.db.update_precheck_result(
                precheck_id,
                status=PrecheckStatus.failed,
                error=f"Repository path not found or not configured: {repo_path or 'none'}",
                completed_at=utc_now_iso(),
            )
            await self._notify()
            return

        claude_bin = shutil.which(self.profile.precheck.binary or "claude")
        if not claude_bin:
            self.db.update_precheck_result(
                precheck_id,
                status=PrecheckStatus.failed,
                error=f"Claude CLI ('{self.profile.precheck.binary}') not found on PATH.",
                completed_at=utc_now_iso(),
            )
            await self._notify()
            return

        raw_event = self.db.get_raw_event(item.raw_event_id)
        raw_text = ""
        if raw_event is not None:
            for key in ("text", "body", "description", "message", "message_tail"):
                val = raw_event.payload.get(key)
                if isinstance(val, str) and val.strip():
                    raw_text = val.strip()
                    break

        prompt = self._build_prompt(item, raw_text or item.imperative_summary)
        proc: asyncio.subprocess.Process | None = None

        timeout_s = float(self.profile.precheck.timeout_seconds or PRECHECK_TIMEOUT_SECONDS)
        allowed_tools = ",".join(self.profile.precheck.allowed_tools or ["Read", "Grep", "Glob"])
        try:
            proc = await asyncio.create_subprocess_exec(
                claude_bin,
                "-p",
                prompt,
                "--allowedTools",
                allowed_tools,
                "--output-format",
                "json",
                cwd=repo_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(),
                timeout=timeout_s,
            )
        except TimeoutError:
            if proc is not None and proc.returncode is None:
                proc.kill()
                await proc.wait()
            self.db.update_precheck_result(
                precheck_id,
                status=PrecheckStatus.failed,
                error=f"Pre-check timed out after {int(timeout_s)}s.",
                completed_at=utc_now_iso(),
            )
            await self._notify()
            return
        except OSError as exc:
            self.db.update_precheck_result(
                precheck_id,
                status=PrecheckStatus.failed,
                error=f"Failed to launch Claude CLI: {exc}",
                completed_at=utc_now_iso(),
            )
            await self._notify()
            return

        stdout_text = stdout_bytes.decode("utf-8", errors="replace").strip()
        stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()

        if proc.returncode != 0:
            detail = stderr_text or stdout_text or f"exit code {proc.returncode}"
            self.db.update_precheck_result(
                precheck_id,
                status=PrecheckStatus.failed,
                error=f"Claude CLI failed ({proc.returncode}): {detail[:500]}",
                completed_at=utc_now_iso(),
            )
            await self._notify()
            return

        draft_answer, references = _parse_claude_output(stdout_text)
        self.db.update_precheck_result(
            precheck_id,
            status=PrecheckStatus.completed,
            draft_answer=draft_answer,
            references=references,
            error=None,
            completed_at=utc_now_iso(),
        )
        await self._notify()
