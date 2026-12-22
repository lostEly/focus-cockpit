#!/usr/bin/env bash
# Focus Cockpit — Non-blocking Claude Code hook script.
# Reads hook JSON payload from stdin, enriches with git branch & terminal target,
# and POSTs asynchronously to the local Focus Cockpit daemon. ALWAYS exits 0.

set +e

if [ -t 0 ]; then
  exit 0
fi

# Prefer python3 to parse stdin directly (avoids ARG_MAX limits) and read server port from profile.yaml.
if command -v python3 >/dev/null 2>&1; then
  IFS= read -r -d '' PY_CODE <<'PY'
import json
import os
import re
import subprocess
import sys

raw = sys.stdin.read()
if not raw.strip():
    sys.exit(0)
try:
    data = json.loads(raw)
except Exception:
    sys.exit(0)
if not isinstance(data, dict):
    sys.exit(0)

session_id = str(data.get("session_id") or "").strip()
cwd = str(data.get("cwd") or os.getcwd()).strip()
event = str(data.get("hook_event_name") or data.get("event") or "").strip()
if not session_id or not event:
    sys.exit(0)

base_url = os.environ.get("FOCUS_COCKPIT_URL", "").strip()
if not base_url:
    profile_path = os.path.expanduser(
        os.environ.get("FOCUS_COCKPIT_PROFILE", "~/.focus-cockpit/profile.yaml")
    )
    host = "127.0.0.1"
    port = "7777"
    if os.path.isfile(profile_path):
        try:
            text = open(profile_path, encoding="utf-8").read()
            m_server = re.search(r"(?ms)^server:\s*\n((?:[ \t]+.*\n?)*)", text)
            if m_server:
                block = m_server.group(1)
                m_host = re.search(r'^\s+host:\s*["\']?([^"\'\s#]+)', block, re.M)
                m_port = re.search(r"^\s+port:\s*(\d+)", block, re.M)
                if m_host:
                    host = m_host.group(1)
                if m_port:
                    port = m_port.group(1)
        except Exception:
            pass
    base_url = f"http://{host}:{port}"

git_branch = None
if cwd and os.path.isdir(cwd):
    try:
        proc = subprocess.run(
            ["git", "-C", cwd, "branch", "--show-current"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            git_branch = proc.stdout.strip()
    except Exception:
        pass

message_parts = []
if data.get("message"):
    message_parts.append(str(data["message"]))
if data.get("prompt"):
    message_parts.append(str(data["prompt"]))
if data.get("last_assistant_message") and not message_parts:
    message_parts.append(str(data["last_assistant_message"]))
if data.get("tool_name") and not message_parts:
    message_parts.append(f"Tool: {data['tool_name']}")
message_tail = "\n".join(message_parts)[-1000:]

terminal_target = (
    os.environ.get("TMUX_PANE")
    or os.environ.get("TERM_PROGRAM")
    or None
)

payload = {
    "session_id": session_id,
    "cwd": cwd,
    "git_branch": git_branch,
    "event": event,
    "message_tail": message_tail,
    "tool_name": data.get("tool_name"),
    "terminal_target": terminal_target,
    "transcript_path": data.get("transcript_path"),
}
print(base_url.rstrip("/") + "/api/ingest/claude")
print(json.dumps(payload, ensure_ascii=False))
PY
  RESOLVED="$(python3 -c "$PY_CODE" 2>/dev/null || true)"
  if [ -n "$RESOLVED" ] && command -v curl >/dev/null 2>&1; then
    HOOK_URL="$(printf '%s\n' "$RESOLVED" | head -n 1)"
    PAYLOAD="$(printf '%s\n' "$RESOLVED" | tail -n +2)"
    if [ -n "$HOOK_URL" ] && [ -n "$PAYLOAD" ]; then
      (
        curl -s --max-time 2 \
          -H "Content-Type: application/json" \
          -d "$PAYLOAD" \
          "$HOOK_URL" >/dev/null 2>&1 || true
      ) </dev/null >/dev/null 2>&1 &
    fi
  fi
elif command -v jq >/dev/null 2>&1 && command -v curl >/dev/null 2>&1; then
  HOOK_URL="${FOCUS_COCKPIT_URL:-http://127.0.0.1:7777}"
  HOOK_URL="${HOOK_URL%/}/api/ingest/claude"
  RAW_INPUT="$(cat 2>/dev/null || true)"
  if [ -n "$RAW_INPUT" ]; then
    CWD="$(printf '%s' "$RAW_INPUT" | jq -r '.cwd // ""' 2>/dev/null || true)"
    GIT_BRANCH=""
    if [ -n "$CWD" ] && [ -d "$CWD" ]; then
      GIT_BRANCH="$(git -C "$CWD" branch --show-current 2>/dev/null || true)"
    fi
    TERM_TARGET="${TMUX_PANE:-${TERM_PROGRAM:-}}"
    PAYLOAD="$(printf '%s' "$RAW_INPUT" | jq -c \
      --arg git_branch "$GIT_BRANCH" \
      --arg terminal_target "$TERM_TARGET" \
      '{
        session_id: (.session_id // ""),
        cwd: (.cwd // ""),
        git_branch: (if $git_branch == "" then null else $git_branch end),
        event: (.hook_event_name // .event // ""),
        message_tail: ((.message // .prompt // .last_assistant_message // "") | tostring | .[-1000:]),
        tool_name: (.tool_name // null),
        terminal_target: (if $terminal_target == "" then null else $terminal_target end),
        transcript_path: (.transcript_path // null)
      }' 2>/dev/null || true)"
    if [ -n "$PAYLOAD" ]; then
      (
        curl -s --max-time 2 \
          -H "Content-Type: application/json" \
          -d "$PAYLOAD" \
          "$HOOK_URL" >/dev/null 2>&1 || true
      ) </dev/null >/dev/null 2>&1 &
    fi
  fi
fi

exit 0
