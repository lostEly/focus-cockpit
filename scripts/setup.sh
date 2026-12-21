#!/usr/bin/env bash
# Focus Cockpit — Interactive / non-interactive local setup script.
# Sets up Python venv, desktop UI dependencies, ~/.focus-cockpit/profile.yaml,
# local LLM configuration, optional Claude Code hooks, and runs doctor checks.

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NON_INTERACTIVE=0
SKIP_UI=0
SKIP_HOOKS=0
PULL_MODEL=0
LLM_PRESET=""
LLM_MODEL=""
LLM_BASE_URL=""

usage() {
  cat <<'EOF'
Usage: ./scripts/setup.sh [options]

Options:
  -y, --non-interactive       Run without interactive prompts (uses defaults/flags)
      --llm-preset PRESET     Local LLM preset: ollama | lmstudio | mlx | llama_cpp | vllm | disabled
      --llm-model MODEL       Override LLM model name (e.g. qwen3:8b, llama3.2:3b)
      --llm-base-url URL      Override LLM server base URL
      --pull-model            Run `ollama pull <model>` when using ollama preset
      --skip-ui               Skip installing desktop/Node dependencies
      --skip-hooks            Skip installing Claude Code hooks into ~/.claude/settings.json
  -h, --help                  Show this help message
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    -y|--non-interactive) NON_INTERACTIVE=1; shift ;;
    --llm-preset) LLM_PRESET="${2:-}"; shift 2 ;;
    --llm-model) LLM_MODEL="${2:-}"; shift 2 ;;
    --llm-base-url) LLM_BASE_URL="${2:-}"; shift 2 ;;
    --pull-model) PULL_MODEL=1; shift ;;
    --skip-ui) SKIP_UI=1; shift ;;
    --skip-hooks) SKIP_HOOKS=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

info() { printf '\033[36m==>\033[0m %s\n' "$1"; }
warn() { printf '\033[33m[warn]\033[0m %s\n' "$1"; }
err()  { printf '\033[31m[error]\033[0m %s\n' "$1" >&2; }

check_python() {
  if ! command -v python3 >/dev/null 2>&1; then
    err "python3 not found. Please install Python 3.12+."
    exit 1
  fi
  if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)'; then
    err "Python 3.12+ is required (found: $(python3 --version))."
    exit 1
  fi
  info "Python OK: $(python3 --version)"
}

check_node() {
  if [ "$SKIP_UI" -eq 1 ]; then
    return
  fi
  if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
    err "node/npm not found. Install Node.js 20+ or re-run with --skip-ui."
    exit 1
  fi
  if ! node -e 'const major = Number(process.versions.node.split(".")[0]); process.exit(major >= 20 ? 0 : 1);'; then
    err "Node.js 20+ is required (found: $(node -v))."
    exit 1
  fi
  info "Node OK: $(node -v) (npm $(npm -v))"
}

check_optional_tools() {
  for tool in git curl; do
    if command -v "$tool" >/dev/null 2>&1; then
      info "$tool OK"
    else
      warn "$tool not found (recommended for hooks and connector checks)"
    fi
  done

  if command -v gh >/dev/null 2>&1; then
    if gh auth status >/dev/null 2>&1; then
      info "GitHub CLI (gh) authenticated"
    else
      warn "gh installed but not authenticated (optional — run: gh auth login)"
    fi
  else
    warn "gh CLI not found (optional — enables GitHub PR sync)"
  fi

  if command -v claude >/dev/null 2>&1; then
    info "Claude CLI found: $(command -v claude)"
  else
    warn "Claude CLI ('claude') not found (optional — enables read-only prechecks)"
  fi

  if command -v cargo >/dev/null 2>&1; then
    info "Rust/Cargo found: $(cargo --version) (enables native Tauri desktop build)"
  else
    warn "Rust/Cargo not found (optional — required only for 'make tauri' native shell)"
  fi
}

setup_python_env() {
  info "Setting up Python virtualenv in daemon/.venv..."
  if [ ! -d "$ROOT_DIR/daemon/.venv" ]; then
    python3 -m venv "$ROOT_DIR/daemon/.venv"
  fi
  "$ROOT_DIR/daemon/.venv/bin/pip" install --upgrade pip >/dev/null
  "$ROOT_DIR/daemon/.venv/bin/pip" install -e "$ROOT_DIR/daemon[dev]"
}

setup_ui() {
  if [ "$SKIP_UI" -eq 1 ]; then
    info "Skipping desktop UI dependencies (--skip-ui)"
    return
  fi
  info "Installing desktop UI dependencies..."
  npm --prefix "$ROOT_DIR/desktop" install
}

init_profile() {
  local data_dir="${FOCUS_COCKPIT_DATA_DIR:-$HOME/.focus-cockpit}"
  local profile_path="${FOCUS_COCKPIT_PROFILE:-$data_dir/profile.yaml}"
  mkdir -p "$data_dir"
  chmod 700 "$data_dir" 2>/dev/null || true

  if [ -f "$profile_path" ]; then
    info "Keeping existing profile: $profile_path"
    return
  fi

  cp "$ROOT_DIR/config/profile.example.yaml" "$profile_path"
  chmod 600 "$profile_path" 2>/dev/null || true
  info "Created profile from example: $profile_path"

  # Best-effort auto-fill of github_login and email on fresh profiles only.
  local gh_login=""
  local git_email=""
  if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
    gh_login="$(gh api user --jq .login 2>/dev/null || true)"
  fi
  if command -v git >/dev/null 2>&1; then
    git_email="$(git config --global user.email 2>/dev/null || true)"
  fi
  if [ -n "$gh_login" ] || [ -n "$git_email" ]; then
    PROFILE_PATH="$profile_path" GH_LOGIN="$gh_login" GIT_EMAIL="$git_email" \
      "$ROOT_DIR/daemon/.venv/bin/python" - <<'PY'
import os
from pathlib import Path
from focus_cockpit.config import load_profile, save_profile

p = Path(os.environ["PROFILE_PATH"])
profile = load_profile(p, apply_env=False)
changed = False
if os.environ.get("GH_LOGIN"):
    profile.user_handles.github_login = os.environ["GH_LOGIN"]
    changed = True
if os.environ.get("GIT_EMAIL"):
    profile.user_handles.email = os.environ["GIT_EMAIL"]
    profile.user_handles.jira_user = os.environ["GIT_EMAIL"]
    changed = True
if changed:
    save_profile(profile, p)
    print(f"Auto-populated handles in {p}")
PY
  fi
}

configure_llm() {
  local cli="$ROOT_DIR/daemon/.venv/bin/focus-cockpit"
  local data_dir="${FOCUS_COCKPIT_DATA_DIR:-$HOME/.focus-cockpit}"
  local profile_path="${FOCUS_COCKPIT_PROFILE:-$data_dir/profile.yaml}"

  if [ -z "$LLM_PRESET" ] && [ "$NON_INTERACTIVE" -eq 0 ]; then
    echo ""
    echo "Select local LLM backend:"
    echo "  1) ollama     (default: qwen3:8b at http://127.0.0.1:11434)"
    echo "  2) lmstudio   (OpenAI-compatible at http://127.0.0.1:1234/v1)"
    echo "  3) mlx        (Apple Silicon mlx_lm.server at http://127.0.0.1:8080/v1)"
    echo "  4) llama_cpp  (llama-server at http://127.0.0.1:8080/v1)"
    echo "  5) vllm       (vLLM server at http://127.0.0.1:8000/v1)"
    echo "  6) disabled   (zero-LLM deterministic mode)"
    echo "  7) keep current setting"
    read -r -p "Choice [1-7, default 7]: " choice
    case "${choice:-7}" in
      1) LLM_PRESET="ollama" ;;
      2) LLM_PRESET="lmstudio" ;;
      3) LLM_PRESET="mlx" ;;
      4) LLM_PRESET="llama_cpp" ;;
      5) LLM_PRESET="vllm" ;;
      6) LLM_PRESET="disabled" ;;
      *) LLM_PRESET="" ;;
    esac

    if [ -n "$LLM_PRESET" ] && [ "$LLM_PRESET" != "disabled" ] && [ -z "$LLM_MODEL" ]; then
      read -r -p "Model name (Enter for preset default): " entered_model
      LLM_MODEL="$entered_model"
    fi
  fi

  local args=()
  if [ -n "$LLM_PRESET" ]; then args+=(--preset "$LLM_PRESET"); fi
  if [ -n "$LLM_MODEL" ]; then args+=(--model "$LLM_MODEL"); fi
  if [ -n "$LLM_BASE_URL" ]; then args+=(--base-url "$LLM_BASE_URL"); fi

  if [ "${#args[@]}" -gt 0 ]; then
    "$cli" model set --profile "$profile_path" "${args[@]}"
  fi

  if [ "$PULL_MODEL" -eq 1 ] && command -v ollama >/dev/null 2>&1; then
    local active_provider active_model
    active_provider="$(FOCUS_COCKPIT_PROFILE="$profile_path" "$ROOT_DIR/daemon/.venv/bin/python" -c 'from focus_cockpit.config import load_profile; print(load_profile(apply_env=False).llm.provider)')"
    active_model="$(FOCUS_COCKPIT_PROFILE="$profile_path" "$ROOT_DIR/daemon/.venv/bin/python" -c 'from focus_cockpit.config import load_profile; print(load_profile(apply_env=False).llm.model)')"
    if [ "$active_provider" = "ollama" ] && [ -n "$active_model" ]; then
      info "Pulling Ollama model '$active_model'..."
      ollama pull "$active_model" || warn "Failed to pull '$active_model' (is ollama serve running?)"
    else
      info "Skipping ollama pull (active provider is '$active_provider')"
    fi
  fi
}

setup_hooks() {
  chmod +x "$ROOT_DIR/scripts/claude-hook.sh" 2>/dev/null || true
  if [ "$SKIP_HOOKS" -eq 1 ]; then
    info "Skipping Claude Code hooks (--skip-hooks)"
    return
  fi
  if [ "$NON_INTERACTIVE" -eq 0 ]; then
    read -r -p "Install Focus Cockpit hooks into ~/.claude/settings.json? [y/N]: " ans
    case "${ans:-n}" in
      y|Y|yes|YES) ;;
      *) info "Skipped Claude Code hooks (run 'make install-hooks' later)"; return ;;
    esac
  else
    info "Skipping automatic Claude hook modification in non-interactive mode (run 'make install-hooks' to enable)"
    return
  fi
  "$ROOT_DIR/daemon/.venv/bin/focus-cockpit" install-hooks
}

main() {
  info "Focus Cockpit Setup ($ROOT_DIR)"
  check_python
  check_node
  check_optional_tools
  setup_python_env
  setup_ui
  init_profile
  configure_llm
  setup_hooks

  echo ""
  "$ROOT_DIR/daemon/.venv/bin/focus-cockpit" doctor || true

  echo ""
  info "Setup complete! Next steps:"
  echo "  1. Review ~/.focus-cockpit/profile.yaml (handles, owned_services, local_repos)"
  echo "  2. Switch local models anytime: daemon/.venv/bin/focus-cockpit model set --preset <name> --model <model>"
  echo "  3. Start daemon with demo data: make seed && make daemon"
  echo "  4. Open browser UI:             make ui"
  echo "  5. Or native desktop HUD:       make tauri"
}

main
