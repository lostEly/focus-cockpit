"""Safe macOS deep-link validation, URL opening, and terminal focus helpers."""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ALLOWED_SCHEMES = {"slack", "http", "https", "jetbrains", "claude"}
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")
_TMUX_TARGET_RE = re.compile(r"^[%$@A-Za-z0-9_.:-]+$")

_APP_NAME_MAP = {
    "iterm": "iTerm2",
    "iterm2": "iTerm2",
    "warp": "Warp",
    "terminal": "Terminal",
    "vscode": "Visual Studio Code",
    "code": "Visual Studio Code",
    "cursor": "Cursor",
    "claude": "Claude",
}
_ALLOWED_APPS = frozenset(_APP_NAME_MAP.values())


def validate_deep_link(url: str) -> bool:
    """Return True only for well-formed URLs with an allowlisted scheme and no control chars."""
    if not url or not isinstance(url, str):
        return False
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        return False
    return bool(parsed.netloc or parsed.path)


def _escape_applescript(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _focus_app_via_applescript(app_name: str, cwd: str | None = None) -> dict[str, Any]:
    if app_name not in _ALLOWED_APPS:
        return {
            "ok": False,
            "action": "reject_app",
            "detail": f"App '{app_name}' is not in the allowed terminal/editor list.",
        }
    escaped_app = _escape_applescript(app_name)
    script = f'tell application "{escaped_app}" to activate'
    if cwd and app_name in {"Terminal", "iTerm2"}:
        if app_name == "Terminal":
            proc = subprocess.run(
                ["open", "-a", "Terminal", "--", cwd],
                check=False,
                capture_output=True,
                text=True,
            )
            if proc.returncode == 0:
                return {"ok": True, "action": "open_terminal_cwd", "detail": f"Opened Terminal at {cwd}"}
            return {"ok": False, "action": "open_terminal_cwd", "detail": proc.stderr.strip() or "open failed"}

    proc = subprocess.run(
        ["osascript", "-e", script],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0:
        return {"ok": True, "action": "focus_app", "detail": f"Activated {app_name}"}
    return {"ok": False, "action": "focus_app", "detail": proc.stderr.strip() or f"Failed to activate {app_name}"}


def find_claude_desktop_session_id(
    cli_session_id: str,
    claude_support_dir: Path | None = None,
) -> str | None:
    """Resolve a Claude CLI session UUID to its Claude Desktop local_<uuid> sessionId."""
    if not cli_session_id or not _SESSION_ID_RE.match(cli_session_id):
        return None
    support_dir = (
        claude_support_dir
        if claude_support_dir is not None
        else Path.home() / "Library" / "Application Support" / "Claude"
    )
    sessions_dir = support_dir / "claude-code-sessions"
    if not sessions_dir.is_dir():
        return None

    def _read_match(path: Path) -> str | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, json.JSONDecodeError):
            return None
        if not isinstance(data, dict):
            return None
        if data.get("cliSessionId") != cli_session_id:
            return None
        desktop_id = str(data.get("sessionId") or "").strip()
        if desktop_id.startswith("local_") and _SESSION_ID_RE.match(desktop_id):
            return desktop_id
        return None

    # Fast path: matching filename local_<cliSessionId>.json
    try:
        for fast_path in sessions_dir.glob(f"*/*/local_{cli_session_id}.json"):
            matched = _read_match(fast_path)
            if matched:
                return matched
    except OSError:
        return None

    # Fallback: scan local_*.json where desktop UUID differs from cliSessionId
    try:
        for candidate in sessions_dir.rglob("local_*.json"):
            matched = _read_match(candidate)
            if matched:
                return matched
    except OSError:
        return None

    return None


def _open_claude_cli_in_terminal(
    session_id: str,
    cwd: str | None = None,
    terminal_target: str | None = None,
) -> dict[str, Any]:
    cmd = (
        f"cd {shlex.quote(cwd)} && claude --resume {shlex.quote(session_id)}"
        if cwd
        else f"claude --resume {shlex.quote(session_id)}"
    )
    escaped_cmd = _escape_applescript(cmd)
    target_app = _APP_NAME_MAP.get((terminal_target or "").strip().lower())
    if target_app == "iTerm2":
        script = (
            'tell application "iTerm2"\n'
            "  activate\n"
            "  set newWindow to (create window with default profile)\n"
            "  tell current session of newWindow\n"
            f'    write text "{escaped_cmd}"\n'
            "  end tell\n"
            "end tell"
        )
    else:
        script = (
            'tell application "Terminal"\n'
            "  activate\n"
            f'  do script "{escaped_cmd}"\n'
            "end tell"
        )

    proc = subprocess.run(
        ["osascript", "-e", script],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode == 0:
        return {
            "ok": True,
            "action": "open_claude_cli",
            "detail": f"Resumed Claude CLI session {session_id}",
        }
    return {
        "ok": False,
        "action": "open_claude_cli",
        "detail": proc.stderr.strip() or f"osascript exited with {proc.returncode}",
    }


def _select_tmux_pane(terminal_target: str) -> dict[str, Any]:
    tmux_ref = terminal_target.split(":", 1)[1].strip()
    if not tmux_ref or not _TMUX_TARGET_RE.match(tmux_ref):
        return {"ok": False, "action": "tmux_focus", "detail": f"Invalid tmux target: {tmux_ref!r}"}
    proc = subprocess.run(
        ["tmux", "select-pane", "-t", tmux_ref],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return {
            "ok": False,
            "action": "tmux_focus",
            "detail": proc.stderr.strip() or f"tmux exited with {proc.returncode}",
        }
    return {"ok": True, "action": "tmux_focus", "detail": f"Selected tmux pane {tmux_ref}"}


def open_claude_session(
    session_id: str,
    *,
    cwd: str | None = None,
    terminal_target: str | None = None,
    prefer_cli: bool = True,
    prefer_desktop: bool = False,
    claude_support_dir: Path | None = None,
) -> dict[str, Any]:
    """Open an existing Claude session in Claude CLI (default) or focus Claude Desktop."""
    sid = (session_id or "").strip()
    if not _SESSION_ID_RE.match(sid):
        return {
            "ok": False,
            "action": "reject_session_id",
            "detail": f"Invalid Claude session_id: {session_id!r}",
        }
    if cwd and any(ord(ch) < 32 or ord(ch) == 127 for ch in cwd):
        return {
            "ok": False,
            "action": "reject_cwd",
            "detail": "Control characters not allowed in cwd",
        }
    if terminal_target and any(ord(ch) < 32 or ord(ch) == 127 for ch in terminal_target):
        return {
            "ok": False,
            "action": "reject_terminal_target",
            "detail": "Control characters not allowed in terminal_target",
        }

    if prefer_desktop:
        desktop_id = find_claude_desktop_session_id(sid, claude_support_dir=claude_support_dir)
        res = _focus_app_via_applescript("Claude")
        if res["ok"]:
            return {
                "ok": True,
                "action": "focus_claude_desktop",
                "detail": f"Activated Claude Desktop for session {desktop_id or sid}",
            }
        return res

    if terminal_target and terminal_target.strip().lower().startswith("tmux:"):
        return _select_tmux_pane(terminal_target.strip())

    if not prefer_cli:
        desktop_id = find_claude_desktop_session_id(sid, claude_support_dir=claude_support_dir)
        if desktop_id is not None:
            # Claude Desktop does not route claude://claude.ai/code/local_<uuid> into the
            # local LocalSessions main view (it opens a disconnected web popup), so activate
            # Claude Desktop cleanly instead.
            res = _focus_app_via_applescript("Claude")
            if res["ok"]:
                return {
                    "ok": True,
                    "action": "focus_claude_desktop",
                    "detail": f"Activated Claude Desktop for session {desktop_id}",
                }
            return res

    return _open_claude_cli_in_terminal(sid, cwd=cwd, terminal_target=terminal_target)


def open_deep_link(
    deep_link: str | None = None,
    terminal_target: str | None = None,
    cwd: str | None = None,
    session_id: str | None = None,
    prefer_cli: bool = True,
    prefer_desktop: bool = False,
) -> dict[str, Any]:
    """Open an allowlisted deep link, Claude session, or focus a macOS terminal/editor without shell interpolation."""
    if deep_link is not None:
        if not validate_deep_link(deep_link):
            return {
                "ok": False,
                "action": "reject_deep_link",
                "detail": f"Disallowed or invalid deep link: {deep_link!r}",
            }
        opener = "xdg-open" if sys.platform.startswith("linux") else "open"
        proc = subprocess.run(
            [opener, deep_link],
            check=False,
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            return {"ok": True, "action": "open_deep_link", "detail": f"Opened {deep_link}"}
        return {
            "ok": False,
            "action": "open_deep_link",
            "detail": proc.stderr.strip() or f"{opener} exited with {proc.returncode}",
        }

    if session_id:
        return open_claude_session(
            session_id,
            cwd=cwd,
            terminal_target=terminal_target,
            prefer_cli=prefer_cli,
            prefer_desktop=prefer_desktop,
        )

    if terminal_target:
        target = terminal_target.strip()
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in target):
            return {
                "ok": False,
                "action": "reject_terminal_target",
                "detail": "Control characters not allowed in terminal_target",
            }
        if target.lower().startswith("tmux:"):
            return _select_tmux_pane(target)

        app_name = _APP_NAME_MAP.get(target.lower())
        if app_name is not None:
            if app_name in {"Visual Studio Code", "Cursor"} and cwd:
                proc = subprocess.run(
                    ["open", "-a", app_name, "--", cwd],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                if proc.returncode == 0:
                    return {"ok": True, "action": "open_editor_cwd", "detail": f"Opened {app_name} at {cwd}"}
                return {"ok": False, "action": "open_editor_cwd", "detail": proc.stderr.strip() or "open failed"}
            return _focus_app_via_applescript(app_name, cwd=cwd)

        return {
            "ok": False,
            "action": "reject_terminal_target",
            "detail": f"Unsupported terminal/editor target: {target!r}",
        }

    if cwd:
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in cwd):
            return {
                "ok": False,
                "action": "reject_cwd",
                "detail": "Control characters not allowed in cwd",
            }
        proc = subprocess.run(
            ["open", "-a", "Terminal", "--", cwd],
            check=False,
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            return {"ok": True, "action": "open_terminal_cwd", "detail": f"Opened Terminal at {cwd}"}
        return {"ok": False, "action": "open_terminal_cwd", "detail": proc.stderr.strip() or "open failed"}

    return {"ok": False, "action": "noop", "detail": "No deep_link, terminal_target, or cwd provided"}
