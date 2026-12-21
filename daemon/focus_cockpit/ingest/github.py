"""GitHub PR action & review request poller via `gh api graphql`."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Callable
from typing import Any

from focus_cockpit.config import ProfileConfig
from focus_cockpit.correlator import (
    _extract_jira_key,
    auto_resolve_completed_workstreams,
)
from focus_cockpit.db import Database, utc_now_iso
from focus_cockpit.ingest.mcp_config import (
    MCPGatewayClient,
    compute_content_hash,
    notify_raw_event,
)
from focus_cockpit.models import (
    EventSource,
    ItemCategory,
    ItemStatus,
    RawEventRecord,
    SourceHealthDTO,
    SourceHealthStatus,
)

logger = logging.getLogger(__name__)

GITHUB_PR_URL_RE = re.compile(
    r"https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/pull/(\d+)"
)
_PR_META_CACHE_TTL_S = 120.0
_PR_META_CACHE: dict[tuple[str, str, int, str], tuple[float, dict[str, Any] | None]] = {}


def clear_pr_metadata_cache() -> None:
    """Clear the in-memory `gh pr view` metadata TTL cache (used by tests)."""
    _PR_META_CACHE.clear()


def extract_github_pr_refs(text: str) -> list[dict[str, Any]]:
    """Extract deduplicated GitHub pull request references from arbitrary text."""
    if not text:
        return []
    seen: set[tuple[str, str, int]] = set()
    refs: list[dict[str, Any]] = []
    for match in GITHUB_PR_URL_RE.finditer(text):
        owner, repo, num_str = match.group(1), match.group(2), match.group(3)
        number = int(num_str)
        key = (owner.lower(), repo.lower(), number)
        if key in seen:
            continue
        seen.add(key)
        refs.append(
            {
                "owner": owner,
                "repo": repo,
                "number": number,
                "url": f"https://github.com/{owner}/{repo}/pull/{number}",
            }
        )
    return refs


async def fetch_github_pr_metadata(
    owner: str,
    repo: str,
    number: int,
    *,
    github_login: str = "",
    bot_reviewers: list[str] | None = None,
    host: str = "github.com",
) -> dict[str, Any] | None:
    """Fetch PR state, Jira key, branch, title, and user approval via `gh pr view`."""
    login = github_login.strip()
    cache_key = (owner.lower(), repo.lower(), int(number), login.lower())
    now_mono = time.monotonic()
    cached = _PR_META_CACHE.get(cache_key)
    if cached is not None:
        ts, value = cached
        ttl = _PR_META_CACHE_TTL_S if value is not None else 30.0
        if now_mono - ts < ttl:
            return value

    try:
        proc = await asyncio.create_subprocess_exec(
            "gh",
            "pr",
            "view",
            str(number),
            "--repo",
            f"{owner}/{repo}",
            "--json",
            "number,title,url,state,headRefName,body,author,reviewDecision,reviewRequests,reviews,mergedAt",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=8.0)
    except (FileNotFoundError, TimeoutError, OSError):
        _PR_META_CACHE[cache_key] = (now_mono, None)
        return None

    if proc.returncode != 0 or not stdout:
        _PR_META_CACHE[cache_key] = (now_mono, None)
        return None

    try:
        data = json.loads(stdout.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        _PR_META_CACHE[cache_key] = (now_mono, None)
        return None

    if not isinstance(data, dict):
        _PR_META_CACHE[cache_key] = (now_mono, None)
        return None

    title = str(data.get("title") or "").strip()
    branch = str(data.get("headRefName") or "").strip() or None
    body = str(data.get("body") or "")
    url = str(data.get("url") or f"https://{host}/{owner}/{repo}/pull/{number}")
    state = str(data.get("state") or "OPEN").strip().upper()
    review_decision = str(data.get("reviewDecision") or "").strip().upper() or None
    author_obj = data.get("author") if isinstance(data.get("author"), dict) else {}
    author_login = str(author_obj.get("login") or "").strip()
    login_lower = login.lower()
    is_author = bool(login_lower and author_login.lower() == login_lower)

    bot_logins = (
        {b.strip().lower() for b in bot_reviewers if b.strip()}
        if bot_reviewers is not None
        else {"devin-ai-integration", "copilot-pull-request-reviewer"}
    )
    latest_review_by_user: dict[str, str] = {}
    approved_by_me = False
    for rev in data.get("reviews") or []:
        if not isinstance(rev, dict):
            continue
        rev_author = rev.get("author") if isinstance(rev.get("author"), dict) else {}
        rev_login = str(rev_author.get("login") or "").strip().lower()
        rev_state = str(rev.get("state") or "").strip().upper()
        if not rev_login:
            continue
        if login_lower and rev_login == login_lower and rev_state == "APPROVED":
            approved_by_me = True
        is_bot = rev_login.endswith("[bot]") or rev_login in bot_logins
        if not is_bot and rev_state and rev_state != "COMMENTED":
            latest_review_by_user[rev_login] = rev_state

    approved_by_any = (review_decision == "APPROVED") or any(
        st == "APPROVED" for st in latest_review_by_user.values()
    )
    requested_for_me = bool(
        login_lower
        and any(
            isinstance(req, dict)
            and str(req.get("login") or "").strip().lower() == login_lower
            for req in (data.get("reviewRequests") or [])
        )
    )

    jira_key = (
        _extract_jira_key(branch)
        or _extract_jira_key(title)
        or _extract_jira_key(body)
    )
    meta: dict[str, Any] = {
        "owner": owner,
        "repo": repo,
        "number": int(data.get("number") or number),
        "url": url,
        "title": title,
        "branch": branch,
        "state": state,
        "review_decision": review_decision,
        "author_login": author_login,
        "is_author": is_author,
        "approved_by_me": approved_by_me,
        "approved_by_any": approved_by_any,
        "requested_for_me": requested_for_me,
        "is_closed_or_merged": state in {"MERGED", "CLOSED"},
        "jira_key": jira_key,
    }
    _PR_META_CACHE[cache_key] = (now_mono, meta)
    return meta


def is_pr_review_satisfied(meta: dict[str, Any]) -> bool:
    """Return True if a PR no longer needs review (merged/closed, approved by user, or approved by another human without an open request for user)."""
    if meta.get("is_closed_or_merged"):
        return True
    if meta.get("approved_by_me"):
        return True
    if meta.get("approved_by_any") and not meta.get("requested_for_me"):
        return True
    return False

GITHUB_GRAPHQL_QUERY = """
query FocusCockpitPRs {
  viewer {
    login
    pullRequests(states: OPEN, first: 30, orderBy: {field: UPDATED_AT, direction: DESC}) {
      nodes {
        number
        title
        url
        updatedAt
        headRefName
        reviewDecision
        repository { nameWithOwner }
        statusCheckRollup {
          state
          contexts(first: 25) {
            nodes {
              __typename
              ... on CheckRun { name status conclusion }
              ... on StatusContext { context state }
            }
          }
        }
        reviewThreads(first: 50) {
          nodes { isResolved }
        }
      }
    }
    mergedPullRequests: pullRequests(states: MERGED, first: 15, orderBy: {field: UPDATED_AT, direction: DESC}) {
      nodes {
        number
        title
        url
        mergedAt
        updatedAt
        headRefName
        repository { nameWithOwner }
      }
    }
  }
  reviewRequests: search(query: "is:pr is:open review-requested:@me", type: ISSUE, first: 30) {
    nodes {
      ... on PullRequest {
        number
        title
        url
        updatedAt
        headRefName
        additions
        deletions
        changedFiles
        author { login }
        repository { nameWithOwner }
      }
    }
  }
}
""".strip()


def _extract_failing_checks(rollup: dict[str, Any] | None) -> list[str]:
    if not isinstance(rollup, dict):
        return []
    failing: list[str] = []
    contexts = (rollup.get("contexts") or {}).get("nodes") or []
    for ctx in contexts:
        if not isinstance(ctx, dict):
            continue
        typename = ctx.get("__typename")
        if typename == "CheckRun" or "conclusion" in ctx:
            conclusion = str(ctx.get("conclusion") or "").upper()
            if conclusion in ("FAILURE", "ERROR", "TIMED_OUT", "CANCELLED"):
                failing.append(str(ctx.get("name") or "check"))
        else:
            state = str(ctx.get("state") or "").upper()
            if state in ("FAILURE", "ERROR"):
                failing.append(str(ctx.get("context") or "status"))

    rollup_state = str(rollup.get("state") or "").upper()
    if rollup_state in ("FAILURE", "ERROR") and not failing:
        failing.append(f"rollup:{rollup_state}")
    return failing


def parse_github_graphql_response(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Parse `gh api graphql` JSON into normalized raw event descriptors."""
    events: list[dict[str, Any]] = []
    payload_data = data.get("data") if isinstance(data.get("data"), dict) else data
    if not isinstance(payload_data, dict):
        return events

    viewer = payload_data.get("viewer") or {}
    authored_nodes = ((viewer.get("pullRequests") or {}).get("nodes")) or []
    for pr in authored_nodes:
        if not isinstance(pr, dict):
            continue
        repo = str(((pr.get("repository") or {}).get("nameWithOwner")) or "")
        number = pr.get("number")
        if not repo or number is None:
            continue

        failing_checks = _extract_failing_checks(pr.get("statusCheckRollup"))
        review_decision = str(pr.get("reviewDecision") or "").upper()
        threads = ((pr.get("reviewThreads") or {}).get("nodes")) or []
        unresolved_threads = sum(
            1 for t in threads if isinstance(t, dict) and not t.get("isResolved", False)
        )

        needs_action = (
            bool(failing_checks)
            or review_decision == "CHANGES_REQUESTED"
            or unresolved_threads > 0
        )
        if not needs_action:
            continue

        events.append(
            {
                "external_ref": f"pr-action:{repo}#{number}",
                "deep_link": pr.get("url"),
                "payload": {
                    "category_hint": "PR_ACTION",
                    "repo": repo,
                    "number": number,
                    "title": str(pr.get("title") or ""),
                    "url": pr.get("url"),
                    "branch": pr.get("headRefName"),
                    "review_decision": review_decision or None,
                    "failing_checks": failing_checks,
                    "unresolved_thread_count": unresolved_threads,
                    "updated_at": pr.get("updatedAt"),
                },
            }
        )

    review_nodes = ((payload_data.get("reviewRequests") or {}).get("nodes")) or []
    for pr in review_nodes:
        if not isinstance(pr, dict):
            continue
        repo = str(((pr.get("repository") or {}).get("nameWithOwner")) or "")
        number = pr.get("number")
        if not repo or number is None:
            continue

        author = str(((pr.get("author") or {}).get("login")) or "")
        events.append(
            {
                "external_ref": f"pr-review:{repo}#{number}",
                "deep_link": pr.get("url"),
                "payload": {
                    "category_hint": "PR_REVIEW_REQUEST",
                    "repo": repo,
                    "number": number,
                    "title": str(pr.get("title") or ""),
                    "url": pr.get("url"),
                    "branch": pr.get("headRefName"),
                    "author": author,
                    "additions": int(pr.get("additions") or 0),
                    "deletions": int(pr.get("deletions") or 0),
                    "changed_files": int(pr.get("changedFiles") or 0),
                    "updated_at": pr.get("updatedAt"),
                },
            }
        )

    return events


def parse_github_merged_prs(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract recently merged authored PR descriptors from `gh api graphql` JSON."""
    payload_data = data.get("data") if isinstance(data.get("data"), dict) else data
    if not isinstance(payload_data, dict):
        return []
    viewer = payload_data.get("viewer") or {}
    merged_nodes = ((viewer.get("mergedPullRequests") or {}).get("nodes")) or []
    merged: list[dict[str, Any]] = []
    for pr in merged_nodes:
        if not isinstance(pr, dict):
            continue
        repo = str(((pr.get("repository") or {}).get("nameWithOwner")) or "")
        number = pr.get("number")
        url = pr.get("url")
        if not repo or number is None or not url:
            continue
        merged.append(
            {
                "repo": repo,
                "number": number,
                "title": str(pr.get("title") or ""),
                "url": str(url),
                "branch": pr.get("headRefName"),
                "merged_at": pr.get("mergedAt") or pr.get("updatedAt"),
            }
        )
    return merged


async def poll_github(
    db: Database,
    profile: ProfileConfig,
    mcp_client: MCPGatewayClient | None = None,
    on_raw_event: Callable[[RawEventRecord], Any] | None = None,
) -> SourceHealthDTO:
    """Poll GitHub via `gh api graphql` for PR actions and review requests."""
    del mcp_client
    now = utc_now_iso()
    gh_host = (profile.github.host or "github.com").strip()
    cmd = ["gh", "api", "graphql"]
    if gh_host and gh_host.lower() != "github.com":
        cmd.extend(["--hostname", gh_host])
    cmd.extend(["-f", f"query={GITHUB_GRAPHQL_QUERY}"])

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=20.0)
    except FileNotFoundError:
        return SourceHealthDTO(
            name="github",
            status=SourceHealthStatus.unconfigured,
            detail="gh CLI not installed",
            last_sync_at=now,
        )
    except TimeoutError:
        return SourceHealthDTO(
            name="github",
            status=SourceHealthStatus.degraded,
            detail="gh api graphql timed out",
            last_sync_at=now,
        )
    except Exception as exc:
        return SourceHealthDTO(
            name="github",
            status=SourceHealthStatus.error,
            detail=str(exc)[:200],
            last_sync_at=now,
        )

    if proc.returncode != 0:
        err_text = stderr.decode("utf-8", errors="replace").strip()
        low_err = err_text.lower()
        status = (
            SourceHealthStatus.unconfigured
            if ("auth" in low_err or "login" in low_err or "token" in low_err)
            else SourceHealthStatus.degraded
        )
        return SourceHealthDTO(
            name="github",
            status=status,
            detail=err_text[:200] or f"gh exited with {proc.returncode}",
            last_sync_at=now,
        )

    try:
        data = json.loads(stdout.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        return SourceHealthDTO(
            name="github",
            status=SourceHealthStatus.degraded,
            detail=f"Invalid JSON from gh: {exc}",
            last_sync_at=now,
        )

    events = parse_github_graphql_response(data)
    changed_count = 0
    for item in events:
        payload = item["payload"]
        content_hash = compute_content_hash(payload)
        record, changed = db.upsert_raw_event(
            source=EventSource.github,
            external_ref=item["external_ref"],
            deep_link=item.get("deep_link"),
            content_hash=content_hash,
            payload=payload,
            ingested_at=now,
        )
        if changed:
            changed_count += 1
            await notify_raw_event(on_raw_event, record)

    # Reconcile recently merged authored PRs against existing active workstreams only.
    merged_prs = parse_github_merged_prs(data)
    if merged_prs:
        active_workstreams = db.list_workstreams(include_resolved=False)
        open_items = db.list_attention_items(
            statuses=[ItemStatus.active, ItemStatus.held, ItemStatus.snoozed, ItemStatus.waiting_reply]
        )
        for pr in merged_prs:
            pr_url = pr["url"]
            branch = pr.get("branch")
            title = pr.get("title") or ""
            repo = pr["repo"]
            number = pr["number"]
            jira_key = _extract_jira_key(branch) or _extract_jira_key(title)

            for ws in active_workstreams:
                url_match = bool(ws.pr_url and ws.pr_url.rstrip("/") == pr_url.rstrip("/"))
                key_match = bool(jira_key and ws.jira_key and ws.jira_key.upper() == jira_key.upper())
                if not (url_match or key_match):
                    continue
                patch_kwargs: dict[str, Any] = {"pr_status": "MERGED"}
                if not ws.pr_url:
                    patch_kwargs["pr_url"] = pr_url
                if branch and not ws.git_branch:
                    patch_kwargs["git_branch"] = branch
                db.update_workstream(ws.id, **patch_kwargs)

            ref_targets = {f"github:pr-action:{repo}#{number}", f"github:{repo}#{number}"}
            for item in open_items:
                if item.category == ItemCategory.PR_ACTION and item.raw_event_id in ref_targets:
                    db.update_item_status(item.id, ItemStatus.resolved, resolved_at=now)

        auto_resolve_completed_workstreams(db)

    return SourceHealthDTO(
        name="github",
        status=SourceHealthStatus.ok,
        detail=f"Synced {len(events)} PR items ({changed_count} new/updated)",
        last_sync_at=now,
    )
