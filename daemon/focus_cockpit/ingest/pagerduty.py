"""Read-only PagerDuty on-duty resolver (manual override, REST API, or iCal feed)."""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from focus_cockpit.config import ProfileConfig
from focus_cockpit.db import Database, utc_now_iso

ON_DUTY_OVERRIDE_KEY = "on_duty_override"
ON_DUTY_CACHE_KEY = "on_duty_cache_json"
_CACHE_TTL_SECONDS = 300


class OnDutyStatus(BaseModel):
    on_duty: bool = False
    source: Literal["manual", "pagerduty_api", "pagerduty_ical", "unconfigured"] = "unconfigured"
    detail: str = ""
    schedule_name: str | None = None
    until: str | None = None
    checked_at: str = ""


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _parse_ics_datetime(raw: str) -> datetime | None:
    text = raw.strip()
    # Date-only format YYYYMMDD
    if re.fullmatch(r"\d{8}", text):
        try:
            return datetime.strptime(text, "%Y%m%d").replace(tzinfo=UTC)
        except ValueError:
            return None
    # UTC datetime YYYYMMDDTHHMMSSZ
    if re.fullmatch(r"\d{8}T\d{6}Z", text):
        try:
            return datetime.strptime(text, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        except ValueError:
            return None
    # Floating datetime YYYYMMDDTHHMMSS (treat as UTC fallback)
    if re.fullmatch(r"\d{8}T\d{6}", text):
        try:
            return datetime.strptime(text, "%Y%m%dT%H%M%S").replace(tzinfo=UTC)
        except ValueError:
            return None
    return _parse_iso_utc(text)


def _matches_user(text: str, user_email: str, display_name: str) -> bool:
    low = text.strip().lower()
    if not low:
        return False
    email_low = user_email.strip().lower()
    if email_low and email_low in low:
        return True
    name_low = display_name.strip().lower()
    if name_low and name_low in low:
        return True
    if name_low:
        parts = [p for p in name_low.split() if len(p) >= 3]
        if len(parts) >= 2 and all(p in low for p in parts):
            return True
    return False


def parse_pagerduty_oncalls_response(
    data: dict[str, Any],
    *,
    user_email: str,
    display_name: str = "",
    now: datetime | None = None,
) -> OnDutyStatus:
    """Parse PagerDuty `/oncalls` JSON response for an active shift matching the user."""
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    checked_at = now_utc.isoformat().replace("+00:00", "Z")
    oncalls = data.get("oncalls") if isinstance(data, dict) else None
    if not isinstance(oncalls, list):
        return OnDutyStatus(
            on_duty=False,
            source="pagerduty_api",
            detail="No on-call entries returned by PagerDuty",
            checked_at=checked_at,
        )

    for entry in oncalls:
        if not isinstance(entry, dict):
            continue
        start = _parse_iso_utc(entry.get("start"))
        end = _parse_iso_utc(entry.get("end"))
        if start is not None and now_utc < start:
            continue
        if end is not None and now_utc >= end:
            continue

        user_obj = entry.get("user") if isinstance(entry.get("user"), dict) else {}
        haystack = " ".join(
            str(v)
            for v in (
                user_obj.get("email") or "",
                user_obj.get("name") or "",
                user_obj.get("summary") or "",
            )
        )
        if _matches_user(haystack, user_email, display_name):
            sched = entry.get("schedule") if isinstance(entry.get("schedule"), dict) else {}
            sched_name = str(sched.get("summary") or sched.get("name") or "").strip() or None
            until = end.isoformat().replace("+00:00", "Z") if end else None
            detail = f"On duty ({sched_name})" if sched_name else "On duty (PagerDuty API)"
            return OnDutyStatus(
                on_duty=True,
                source="pagerduty_api",
                detail=detail,
                schedule_name=sched_name,
                until=until,
                checked_at=checked_at,
            )

    return OnDutyStatus(
        on_duty=False,
        source="pagerduty_api",
        detail="Off duty (PagerDuty schedule)",
        checked_at=checked_at,
    )


def _unfold_ics_lines(ics_text: str) -> list[str]:
    unfolded: list[str] = []
    for raw_line in ics_text.replace("\r\n", "\n").split("\n"):
        if raw_line.startswith((" ", "\t")) and unfolded:
            unfolded[-1] += raw_line[1:]
        else:
            unfolded.append(raw_line)
    return unfolded


def parse_pagerduty_ical(
    ics_text: str,
    *,
    user_email: str,
    display_name: str = "",
    now: datetime | None = None,
) -> OnDutyStatus:
    """Parse a PagerDuty WebCal/iCal `.ics` schedule feed for an active shift."""
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    checked_at = now_utc.isoformat().replace("+00:00", "Z")

    in_event = False
    event: dict[str, str] = {}
    events: list[dict[str, str]] = []
    for line in _unfold_ics_lines(ics_text):
        if line == "BEGIN:VEVENT":
            in_event = True
            event = {}
        elif line == "END:VEVENT" and in_event:
            events.append(event)
            in_event = False
        elif in_event and ":" in line:
            key_part, val = line.split(":", 1)
            key = key_part.split(";", 1)[0].upper()
            if key in {"DTSTART", "DTEND", "SUMMARY", "DESCRIPTION", "ATTENDEE"}:
                if key in event:
                    event[key] += " " + val.strip()
                else:
                    event[key] = val.strip()

    for ev in events:
        start = _parse_ics_datetime(ev.get("DTSTART", ""))
        end = _parse_ics_datetime(ev.get("DTEND", ""))
        if start is None or end is None:
            continue
        if not (start <= now_utc < end):
            continue

        haystack = " ".join(
            [ev.get("SUMMARY", ""), ev.get("DESCRIPTION", ""), ev.get("ATTENDEE", "")]
        )
        # Personal PagerDuty iCal feeds list only your shifts; team feeds include names/emails.
        summary = ev.get("SUMMARY", "").strip()
        is_personal_oncall = (
            "on call" in summary.lower()
            or "on-call" in summary.lower()
            or "on duty" in summary.lower()
        )
        if _matches_user(haystack, user_email, display_name) or (
            is_personal_oncall and not ev.get("ATTENDEE") and not user_email
        ):
            return OnDutyStatus(
                on_duty=True,
                source="pagerduty_ical",
                detail=f"On duty ({summary})" if summary else "On duty (PagerDuty iCal)",
                schedule_name=summary or None,
                until=end.isoformat().replace("+00:00", "Z"),
                checked_at=checked_at,
            )

    return OnDutyStatus(
        on_duty=False,
        source="pagerduty_ical",
        detail="Off duty (PagerDuty iCal)",
        checked_at=checked_at,
    )


def get_cached_on_duty_status(db: Database, profile: ProfileConfig) -> tuple[OnDutyStatus, Literal["auto", "on", "off"]]:
    """Read current on-duty override + cached PagerDuty status synchronously for snapshots."""
    override_raw = (db.get_app_state(ON_DUTY_OVERRIDE_KEY) or "auto").strip().lower()
    override: Literal["auto", "on", "off"]
    if override_raw in {"on", "off"}:
        override = override_raw  # type: ignore[assignment]
        return (
            OnDutyStatus(
                on_duty=(override == "on"),
                source="manual",
                detail="Manually set On Duty" if override == "on" else "Manually set Off Duty",
                checked_at=utc_now_iso(),
            ),
            override,
        )

    cached_raw = db.get_app_state(ON_DUTY_CACHE_KEY)
    if cached_raw:
        try:
            return OnDutyStatus.model_validate(json.loads(cached_raw)), "auto"
        except (json.JSONDecodeError, ValueError):
            pass

    if (
        os.environ.get(profile.pagerduty.api_token_env)
        or profile.pagerduty.ical_url.strip()
        or os.environ.get(profile.pagerduty.ical_url_env, "").strip()
    ):
        return (
            OnDutyStatus(
                on_duty=False,
                source="pagerduty_api" if os.environ.get(profile.pagerduty.api_token_env) else "pagerduty_ical",
                detail="Pending PagerDuty schedule check",
                checked_at="",
            ),
            "auto",
        )

    return (
        OnDutyStatus(
            on_duty=False,
            source="unconfigured",
            detail="No PagerDuty API token or iCal feed configured (use On Duty toggle to override)",
            checked_at="",
        ),
        "auto",
    )


def _save_cache(db: Database, status: OnDutyStatus) -> None:
    db.set_app_state(ON_DUTY_CACHE_KEY, status.model_dump_json())


def _is_cache_fresh(db: Database, now_utc: datetime) -> OnDutyStatus | None:
    raw = db.get_app_state(ON_DUTY_CACHE_KEY)
    if not raw:
        return None
    try:
        cached = OnDutyStatus.model_validate(json.loads(raw))
    except (json.JSONDecodeError, ValueError):
        return None
    checked = _parse_iso_utc(cached.checked_at)
    if checked is None:
        return None
    if (now_utc - checked) < timedelta(seconds=_CACHE_TTL_SECONDS):
        return cached
    return None


async def resolve_on_duty(
    db: Database,
    profile: ProfileConfig,
    *,
    now: datetime | None = None,
    force_refresh: bool = False,
) -> OnDutyStatus:
    """Resolve whether the user is currently on duty (manual override -> API -> iCal)."""
    now_utc = (now or datetime.now(UTC)).astimezone(UTC)
    override_raw = (db.get_app_state(ON_DUTY_OVERRIDE_KEY) or "auto").strip().lower()
    if override_raw == "on":
        return OnDutyStatus(
            on_duty=True,
            source="manual",
            detail="Manually set On Duty",
            checked_at=now_utc.isoformat().replace("+00:00", "Z"),
        )
    if override_raw == "off":
        return OnDutyStatus(
            on_duty=False,
            source="manual",
            detail="Manually set Off Duty",
            checked_at=now_utc.isoformat().replace("+00:00", "Z"),
        )

    if not force_refresh:
        cached = _is_cache_fresh(db, now_utc)
        if cached is not None:
            return cached

    pd = profile.pagerduty
    user_email = (pd.user_email or profile.user_handles.email or "").strip()
    display_name = profile.user_handles.slack_display.strip()
    token = os.environ.get(pd.api_token_env, "").strip()

    if token:
        host = "api.eu.pagerduty.com" if pd.region == "eu" else "api.pagerduty.com"
        params: list[tuple[str, str]] = [("include[]", "users"), ("limit", "100")]
        for sched_id in pd.schedule_ids:
            sid = sched_id.strip()
            if sid:
                params.append(("schedule_ids[]", sid))
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    f"https://{host}/oncalls",
                    params=params,
                    headers={
                        "Authorization": f"Token token={token}",
                        "Accept": "application/vnd.pagerduty+json;version=2",
                    },
                )
                resp.raise_for_status()
                status = parse_pagerduty_oncalls_response(
                    resp.json(),
                    user_email=user_email,
                    display_name=display_name,
                    now=now_utc,
                )
        except Exception as exc:
            err_type = type(exc).__name__
            status = OnDutyStatus(
                on_duty=False,
                source="pagerduty_api",
                detail=f"PagerDuty API error ({err_type}): check API token, region, or connectivity",
                checked_at=now_utc.isoformat().replace("+00:00", "Z"),
            )
        _save_cache(db, status)
        return status

    ical_url = pd.ical_url.strip() or os.environ.get(pd.ical_url_env, "").strip()
    if ical_url:
        if ical_url.startswith("webcal://"):
            ical_url = "https://" + ical_url[len("webcal://") :]
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                resp = await client.get(ical_url)
                resp.raise_for_status()
                status = parse_pagerduty_ical(
                    resp.text,
                    user_email=user_email,
                    display_name=display_name,
                    now=now_utc,
                )
        except Exception as exc:
            # Redact raw URL/token from error message before persisting into app_state/UI.
            err_type = type(exc).__name__
            status = OnDutyStatus(
                on_duty=False,
                source="pagerduty_ical",
                detail=f"PagerDuty iCal error ({err_type}): check feed URL or connectivity",
                checked_at=now_utc.isoformat().replace("+00:00", "Z"),
            )
        _save_cache(db, status)
        return status

    status = OnDutyStatus(
        on_duty=False,
        source="unconfigured",
        detail="No PagerDuty API token or iCal feed configured (use On Duty toggle to override)",
        checked_at=now_utc.isoformat().replace("+00:00", "Z"),
    )
    _save_cache(db, status)
    return status
