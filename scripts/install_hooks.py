#!/usr/bin/env python3
"""Idempotent installer/uninstaller for Focus Cockpit Claude Code hooks."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HOOK_EVENTS = ("UserPromptSubmit", "Notification", "PreToolUse", "Stop", "SessionEnd")
HOOK_BASENAME = "claude-hook.sh"


def _default_hook_script() -> Path:
    return Path(__file__).resolve().parent / HOOK_BASENAME


def _default_settings_path() -> Path:
    return Path.home() / ".claude" / "settings.json"


def _is_focus_cockpit_entry(entry: Any, hook_script_str: str) -> bool:
    if not isinstance(entry, dict):
        return False
    inner_hooks = entry.get("hooks")
    if not isinstance(inner_hooks, list):
        return False
    for hook in inner_hooks:
        if not isinstance(hook, dict):
            continue
        cmd = str(hook.get("command") or "")
        if not cmd:
            continue
        if cmd == hook_script_str or Path(cmd).name == HOOK_BASENAME:
            return True
    return False


def _make_hook_entry(hook_script_str: str) -> dict[str, Any]:
    return {
        "hooks": [
            {
                "type": "command",
                "command": hook_script_str,
            }
        ]
    }


def _load_settings(settings_path: Path) -> dict[str, Any]:
    if not settings_path.exists():
        return {}
    raw = settings_path.read_text(encoding="utf-8").strip()
    if not raw:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {settings_path}, got {type(data).__name__}")
    return data


def _create_backup(settings_path: Path) -> Path:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = settings_path.with_name(f"{settings_path.name}.bak.{ts}")
    counter = 1
    while backup_path.exists():
        backup_path = settings_path.with_name(f"{settings_path.name}.bak.{ts}.{counter}")
        counter += 1
    shutil.copy2(settings_path, backup_path)
    return backup_path


def apply_hooks(
    settings: dict[str, Any],
    hook_script: Path,
    *,
    uninstall: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Return (updated_settings, changed) without mutating input dict."""
    updated = json.loads(json.dumps(settings))
    hooks_section = updated.get("hooks")
    if hooks_section is None:
        hooks_section = {}
    elif not isinstance(hooks_section, dict):
        raise ValueError("Existing 'hooks' field in settings.json must be a JSON object")

    hook_script_str = str(hook_script.expanduser().resolve())
    changed = False

    if uninstall:
        for event in HOOK_EVENTS:
            entries = hooks_section.get(event)
            if not isinstance(entries, list):
                continue
            filtered = [e for e in entries if not _is_focus_cockpit_entry(e, hook_script_str)]
            if len(filtered) != len(entries):
                changed = True
                if filtered:
                    hooks_section[event] = filtered
                else:
                    hooks_section.pop(event, None)
        if hooks_section:
            updated["hooks"] = hooks_section
        elif "hooks" in updated and changed:
            updated.pop("hooks", None)
        return updated, changed

    for event in HOOK_EVENTS:
        entries = hooks_section.get(event)
        if entries is None:
            entries = []
        elif not isinstance(entries, list):
            raise ValueError(f"Existing hooks['{event}'] must be a JSON array")

        if any(_is_focus_cockpit_entry(e, hook_script_str) for e in entries):
            continue

        entries.append(_make_hook_entry(hook_script_str))
        hooks_section[event] = entries
        changed = True

    updated["hooks"] = hooks_section
    return updated, changed


def install_or_uninstall(
    *,
    settings_path: Path,
    hook_script: Path,
    dry_run: bool = False,
    uninstall: bool = False,
) -> tuple[dict[str, Any], bool, Path | None]:
    """Load settings, apply hook change, optionally back up and write."""
    if not uninstall and not dry_run:
        if not hook_script.exists():
            raise FileNotFoundError(f"Hook script not found: {hook_script}")
        mode = hook_script.stat().st_mode
        if not (mode & stat.S_IXUSR):
            os.chmod(hook_script, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    settings = _load_settings(settings_path)
    updated, changed = apply_hooks(settings, hook_script, uninstall=uninstall)
    backup_path: Path | None = None

    if changed and not dry_run:
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        if settings_path.exists():
            backup_path = _create_backup(settings_path)
        settings_path.write_text(
            json.dumps(updated, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    return updated, changed, backup_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Install or uninstall Focus Cockpit hooks in Claude Code settings.json."
    )
    parser.add_argument(
        "--settings-path",
        type=Path,
        default=_default_settings_path(),
        help="Path to Claude settings.json (default: ~/.claude/settings.json)",
    )
    parser.add_argument(
        "--hook-script",
        type=Path,
        default=_default_hook_script(),
        help="Path to claude-hook.sh script",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print resulting JSON without modifying files or creating backups",
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="Remove Focus Cockpit hooks while preserving all other settings",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    settings_path = args.settings_path.expanduser()
    hook_script = args.hook_script.expanduser()

    try:
        updated, changed, backup_path = install_or_uninstall(
            settings_path=settings_path,
            hook_script=hook_script,
            dry_run=args.dry_run,
            uninstall=args.uninstall,
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    action = "uninstall" if args.uninstall else "install"
    if args.dry_run:
        print(f"[dry-run] Would {action} hooks in {settings_path} (changed={changed})")
        print(json.dumps(updated, indent=2, ensure_ascii=False))
    elif not changed:
        print(f"No changes needed ({action}) for {settings_path}")
    else:
        if backup_path is not None:
            print(f"Backup created: {backup_path}")
        print(f"Successfully applied {action} to {settings_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
