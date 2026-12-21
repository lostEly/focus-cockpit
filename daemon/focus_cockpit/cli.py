"""Command-line interface for Focus Cockpit daemon."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from focus_cockpit.api.demo import seed_demo_data
from focus_cockpit.config import (
    LLM_PRESETS,
    active_env_overrides,
    apply_llm_preset,
    ensure_data_dir,
    get_db_path,
    get_profile_path,
    load_profile,
    save_profile,
)
from focus_cockpit.db import Database
from focus_cockpit.ingest.backfill import format_backfill_report, run_backfill
from focus_cockpit.ingest.mcp_config import load_mcp_servers
from focus_cockpit.llm import probe_llm


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    if args.llm_preset:
        os.environ["FOCUS_COCKPIT_LLM_PRESET"] = args.llm_preset
    if args.llm_provider:
        os.environ["FOCUS_COCKPIT_LLM_PROVIDER"] = args.llm_provider
    if args.llm_model:
        os.environ["FOCUS_COCKPIT_LLM_MODEL"] = args.llm_model
    if args.llm_base_url:
        os.environ["FOCUS_COCKPIT_LLM_BASE_URL"] = args.llm_base_url

    profile = load_profile()
    host = args.host or profile.server.host
    port = args.port if args.port is not None else profile.server.port
    uvicorn.run(
        "focus_cockpit.api.app:app",
        host=host,
        port=port,
        reload=args.reload,
    )
    return 0


def _cmd_model_show(args: argparse.Namespace) -> int:
    profile_path = Path(args.profile).expanduser() if args.profile else get_profile_path()
    profile = load_profile(profile_path)
    llm = profile.llm
    overrides = active_env_overrides()
    llm_overrides = {k: v for k, v in overrides.items() if k.startswith("FOCUS_COCKPIT_LLM_")}
    print(f"Profile:          {profile_path} ({'exists' if profile_path.exists() else 'defaults'})")
    print(f"Preset:           {llm.preset}")
    print(f"Provider:         {llm.provider}")
    print(f"Base URL:         {llm.base_url or '(none)'}")
    print(f"Model:            {llm.model or '(none)'}")
    print(f"API Key Env:      {llm.api_key_env or '(none)'}")
    print(f"Timeout:          {llm.timeout_seconds}s")
    print(f"Temperature:      {llm.temperature}")
    print(f"Max Tokens:       {llm.max_tokens if llm.max_tokens is not None else '(default)'}")
    print(f"JSON Mode:        {llm.json_mode}")
    print(f"Disable Thinking: {llm.disable_thinking}")
    if llm_overrides:
        print("Active env overrides:")
        for key, val in sorted(llm_overrides.items()):
            print(f"  {key}={val}")
    return 0


def _cmd_model_list_presets(_args: argparse.Namespace) -> int:
    print("Available local LLM presets:")
    for name, info in LLM_PRESETS.items():
        url = info["base_url"] or "(no server)"
        model = info["model"] or "(deterministic fallback)"
        print(f"  {name:<10} provider={info['provider']:<18} url={url:<28} model={model}")
        print(f"             {info['description']}")
    return 0


def _cmd_model_set(args: argparse.Namespace) -> int:
    profile_path = Path(args.profile).expanduser() if args.profile else get_profile_path()
    profile = load_profile(profile_path, apply_env=False)
    try:
        updated_llm = apply_llm_preset(
            profile.llm,
            preset=args.preset,
            provider=args.provider,
            base_url=args.base_url,
            model=args.model,
            api_key_env=args.api_key_env,
            timeout_seconds=args.timeout,
            temperature=args.temperature,
            max_tokens=args.max_tokens,
            json_mode=args.json_mode,
            disable_thinking=args.disable_thinking,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    profile.llm = updated_llm
    saved_path = save_profile(profile, profile_path)
    print(
        f"Updated LLM config in {saved_path}: "
        f"preset={updated_llm.preset}, provider={updated_llm.provider}, "
        f"model={updated_llm.model or '(none)'}, base_url={updated_llm.base_url or '(none)'}"
    )
    if args.check:
        result = asyncio.run(probe_llm(updated_llm))
        print(f"Check: [{result['status']}] {result['detail']}")
        return 0 if result["status"] in {"ok", "disabled"} else 1
    return 0


def _cmd_model_check(args: argparse.Namespace) -> int:
    profile_path = Path(args.profile).expanduser() if args.profile else get_profile_path()
    profile = load_profile(profile_path)
    result = asyncio.run(probe_llm(profile.llm))
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"[{result['status']}] {result['detail']}")
        if result.get("models"):
            print(f"Available models: {', '.join(result['models'][:12])}")
    return 0 if result["status"] in {"ok", "disabled"} else 1


def _cmd_doctor(args: argparse.Namespace) -> int:
    profile_path = Path(args.profile).expanduser() if args.profile else get_profile_path()
    db_path = Path(args.db_path).expanduser() if args.db_path else get_db_path()
    checks: list[tuple[str, bool, str]] = []

    py_ok = sys.version_info >= (3, 12)
    checks.append(("Python >= 3.12", py_ok, f"{sys.version.split()[0]}"))

    try:
        profile = load_profile(profile_path)
        detail = f"loaded {profile_path}" if profile_path.exists() else f"using defaults ({profile_path} missing)"
        checks.append(("Profile YAML", True, detail))
    except Exception as exc:
        profile = None
        checks.append(("Profile YAML", False, f"invalid: {exc}"))

    if profile is not None:
        llm_res = asyncio.run(probe_llm(profile.llm))
        llm_ok = llm_res["status"] in {"ok", "disabled"}
        checks.append(("Local LLM", llm_ok, f"[{llm_res['status']}] {llm_res['detail']}"))

        servers = load_mcp_servers(profile)
        checks.append(
            (
                "MCP Servers",
                True,
                f"{len(servers)} discovered ({', '.join(sorted(servers)) or 'none'})",
            )
        )

    db_ok = True
    db_detail = f"{db_path} (not created yet)"
    if db_path.exists():
        try:
            db = Database(db_path)
            ws_count = len(db.list_workstreams(include_resolved=True))
            db.close()
            db_detail = f"{db_path} ({ws_count} workstreams)"
        except Exception as exc:
            db_ok = False
            db_detail = f"error opening {db_path}: {exc}"
    checks.append(("SQLite DB", db_ok, db_detail))

    gh_bin = shutil.which("gh")
    if gh_bin:
        auth = subprocess.run(
            [gh_bin, "auth", "status"],
            capture_output=True,
            text=True,
            check=False,
        )
        checks.append(
            (
                "GitHub CLI (gh)",
                auth.returncode == 0,
                "authenticated" if auth.returncode == 0 else "installed but not logged in (run: gh auth login)",
            )
        )
    else:
        checks.append(("GitHub CLI (gh)", False, "not installed (optional; enables PR sync)"))

    claude_bin = shutil.which(profile.precheck.binary if profile else "claude")
    checks.append(
        (
            "Claude CLI",
            bool(claude_bin),
            claude_bin or "not found on PATH (optional; enables read-only prechecks)",
        )
    )

    settings_path = Path.home() / ".claude" / "settings.json"
    hooks_installed = False
    if settings_path.exists():
        try:
            hooks_installed = "claude-hook.sh" in settings_path.read_text(encoding="utf-8")
        except OSError:
            pass
    checks.append(
        (
            "Claude Hooks",
            hooks_installed,
            f"installed in {settings_path}" if hooks_installed else "not installed (run: focus-cockpit install-hooks)",
        )
    )

    print("Focus Cockpit Doctor")
    print("=" * 40)
    all_ok = True
    for name, ok, detail in checks:
        marker = "OK  " if ok else "WARN"
        if not ok:
            all_ok = False
        print(f"[{marker}] {name:<16} {detail}")

    return 0 if (all_ok or not args.strict) else 1


def _cmd_install_hooks(args: argparse.Namespace) -> int:
    script = _repo_root() / "scripts" / "install_hooks.py"
    if not script.exists():
        print(f"Error: hook installer not found at {script}", file=sys.stderr)
        return 1

    cmd = [sys.executable, str(script)]
    if args.dry_run:
        cmd.append("--dry-run")
    if args.uninstall:
        cmd.append("--uninstall")
    if args.settings_path:
        cmd.extend(["--settings-path", str(args.settings_path)])
    if args.hook_script:
        cmd.extend(["--hook-script", str(args.hook_script)])

    proc = subprocess.run(cmd, check=False)
    return proc.returncode


def _cmd_seed_demo(args: argparse.Namespace) -> int:
    ensure_data_dir()
    profile = load_profile()
    db_path = Path(args.db_path).expanduser() if args.db_path else get_db_path()
    db = Database(db_path)
    try:
        counts = seed_demo_data(db, profile, clear=args.clear)
    finally:
        db.close()

    print(
        f"Seeded demo dataset in {db_path}: "
        f"{counts['workstreams']} workstreams, "
        f"{counts['sessions']} sessions, "
        f"{counts['items']} attention items, "
        f"{counts['ledger']} ledger entries."
    )
    return 0


def _cmd_backfill(args: argparse.Namespace) -> int:
    ensure_data_dir()
    profile = load_profile()
    db_path = Path(args.db_path).expanduser() if args.db_path else get_db_path()
    sources = [s.strip() for s in args.sources.split(",") if s.strip()]
    db = Database(db_path)
    try:
        report = asyncio.run(
            run_backfill(
                db,
                profile,
                days=args.days,
                sources=sources,
                clear=args.clear,
            )
        )
    finally:
        db.close()

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(format_backfill_report(report))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="focus-cockpit",
        description="Local attention & workstream dispatcher daemon.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    serve_parser = subparsers.add_parser("serve", help="Run the FastAPI + WebSocket daemon.")
    serve_parser.add_argument("--host", default=None, help="Bind host (default from profile.yaml or 127.0.0.1)")
    serve_parser.add_argument("--port", type=int, default=None, help="Bind port (default from profile.yaml or 7777)")
    serve_parser.add_argument("--reload", action="store_true", help="Enable auto-reload for development")
    serve_parser.add_argument("--llm-preset", choices=sorted(LLM_PRESETS) + ["custom"], default=None, help="Override LLM preset for this run")
    serve_parser.add_argument("--llm-provider", choices=["ollama", "openai_compatible", "disabled"], default=None, help="Override LLM provider")
    serve_parser.add_argument("--llm-model", default=None, help="Override LLM model name")
    serve_parser.add_argument("--llm-base-url", default=None, help="Override LLM server base URL")
    serve_parser.set_defaults(func=_cmd_serve)

    model_parser = subparsers.add_parser("model", help="Inspect, configure, or check the local LLM backend.")
    model_sub = model_parser.add_subparsers(dest="model_command", required=True)

    model_show = model_sub.add_parser("show", help="Display active LLM configuration and env overrides.")
    model_show.add_argument("--profile", default=None, help="Override profile.yaml path")
    model_show.set_defaults(func=_cmd_model_show)

    model_presets = model_sub.add_parser("list-presets", help="List built-in local LLM presets.")
    model_presets.set_defaults(func=_cmd_model_list_presets)

    model_set = model_sub.add_parser("set", help="Update local LLM configuration in profile.yaml.")
    model_set.add_argument("--profile", default=None, help="Override profile.yaml path")
    model_set.add_argument("--preset", choices=sorted(LLM_PRESETS) + ["custom"], default=None, help="Apply a built-in preset")
    model_set.add_argument("--provider", choices=["ollama", "openai_compatible", "disabled"], default=None)
    model_set.add_argument("--model", default=None)
    model_set.add_argument("--base-url", default=None)
    model_set.add_argument("--api-key-env", default=None, help="Environment variable holding optional Bearer token")
    model_set.add_argument("--timeout", type=float, default=None)
    model_set.add_argument("--temperature", type=float, default=None)
    model_set.add_argument("--max-tokens", type=int, default=None)
    model_set.add_argument("--json-mode", dest="json_mode", action=argparse.BooleanOptionalAction, default=None)
    model_set.add_argument("--disable-thinking", dest="disable_thinking", action=argparse.BooleanOptionalAction, default=None)
    model_set.add_argument("--check", action="store_true", help="Probe endpoint after updating profile.yaml")
    model_set.set_defaults(func=_cmd_model_set)

    model_check = model_sub.add_parser("check", help="Probe the configured LLM endpoint.")
    model_check.add_argument("--profile", default=None, help="Override profile.yaml path")
    model_check.add_argument("--json", action="store_true", help="Output structured JSON")
    model_check.set_defaults(func=_cmd_model_check)

    doctor_parser = subparsers.add_parser("doctor", help="Check prerequisites, local LLM, CLIs, and hooks.")
    doctor_parser.add_argument("--profile", default=None, help="Override profile.yaml path")
    doctor_parser.add_argument("--db-path", default=None, help="Override SQLite database path")
    doctor_parser.add_argument("--strict", action="store_true", help="Exit non-zero if any check warns")
    doctor_parser.set_defaults(func=_cmd_doctor)

    hooks_parser = subparsers.add_parser(
        "install-hooks",
        help="Install or uninstall Claude Code hooks in ~/.claude/settings.json.",
    )
    hooks_parser.add_argument("--dry-run", action="store_true", help="Preview changes without writing")
    hooks_parser.add_argument("--uninstall", action="store_true", help="Remove Focus Cockpit hooks")
    hooks_parser.add_argument("--settings-path", type=Path, default=None, help="Override Claude settings.json path")
    hooks_parser.add_argument("--hook-script", type=Path, default=None, help="Override claude-hook.sh path")
    hooks_parser.set_defaults(func=_cmd_install_hooks)

    seed_parser = subparsers.add_parser("seed-demo", help="Seed realistic demo data into SQLite.")
    seed_parser.add_argument("--db-path", default=None, help="Override SQLite database path")
    seed_parser.add_argument("--clear", action="store_true", help="Clear existing data before seeding")
    seed_parser.set_defaults(func=_cmd_seed_demo)

    backfill_parser = subparsers.add_parser(
        "backfill",
        help="Run retrospective backfill from GitHub, Slack, Jira, and Claude sessions.",
    )
    backfill_parser.add_argument("--days", type=int, default=10, help="Lookback window in days (default: 10)")
    backfill_parser.add_argument(
        "--sources",
        default="github,slack,jira,claude",
        help="Comma-separated sources (default: github,slack,jira,claude)",
    )
    backfill_parser.add_argument("--db-path", default=None, help="Override SQLite database path")
    backfill_parser.add_argument("--clear", action="store_true", help="Clear existing DB data before backfill")
    backfill_parser.add_argument("--json", action="store_true", help="Output structured JSON report")
    backfill_parser.set_defaults(func=_cmd_backfill)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
