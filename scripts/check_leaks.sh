#!/usr/bin/env bash
# Focus Cockpit — Generic public-repository leak check.
# Scans source, config, docs, and tests for common secrets, personal home paths,
# and forbidden local files without hardcoding any private identifiers.

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

FOUND=0

check_forbidden_files() {
  local hits
  hits="$(find . \
    -not -path './.git/*' \
    -not -path './daemon/.venv/*' \
    -not -path './desktop/node_modules/*' \
    -not -path './desktop/src-tauri/target/*' \
    \( -name '.DS_Store' -o -name '.env' -o -name '.env.local' -o -name '*.db' -o -name '*.db-wal' -o -name '*.db-shm' -o -name '*.sqlite' -o -name '*.sqlite3' -o -name 'profile.yaml' -o -name '*.pem' -o -name '*.key' \) \
    -print)"
  if [ -n "$hits" ]; then
    echo "[FAIL] Forbidden local files present in workspace:"
    echo "$hits"
    FOUND=1
  fi
}

check_content_patterns() {
  python3 - <<'PY'
import pathlib, re, sys

skip_dirs = {
    ".git",
    ".venv",
    "node_modules",
    "target",
    "dist",
    ".pytest_cache",
    "__pycache__",
}
skip_exts = {".png", ".jpg", ".jpeg", ".ico", ".icns", ".lock", ".pyc", ".woff2"}

patterns = [
    ("OpenAI/Anthropic-style key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("Slack webhook URL", re.compile(r"https://hooks\.slack\.com/services/[A-Za-z0-9/_-]+")),
    ("GitHub token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("Atlassian token", re.compile(r"\bATATT[A-Za-z0-9_-]{20,}\b")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private key block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("Personal macOS home path", re.compile(r"/Users/(?!dev\b|<|\$|\*)[A-Za-z0-9._-]{2,}/")),
    ("Personal Linux home path", re.compile(r"/home/(?!dev\b|<|\$|\*|user\b)[A-Za-z0-9._-]{2,}/")),
]

issues = []
for path in sorted(pathlib.Path(".").rglob("*")):
    if not path.is_file():
        continue
    if any(part in skip_dirs for part in path.parts):
        continue
    if path.suffix.lower() in skip_exts:
        continue
    if path.as_posix() == "scripts/check_leaks.sh":
        continue
    try:
        content = path.read_text(encoding="utf-8")
    except Exception:
        continue
    for lineno, line in enumerate(content.splitlines(), 1):
        for label, rx in patterns:
            m = rx.search(line)
            if m:
                issues.append(f"{path}:{lineno}: [{label}] {m.group(0)[:60]}")

if issues:
    print("[FAIL] Potential secret or personal path leaks detected:")
    for item in issues:
        print(" ", item)
    sys.exit(1)
PY
}

check_forbidden_files
if ! check_content_patterns; then
  FOUND=1
fi

if [ "$FOUND" -ne 0 ]; then
  echo ""
  echo "Leak check FAILED."
  exit 1
fi

echo "[OK] No forbidden files, secrets, or personal home paths detected."
