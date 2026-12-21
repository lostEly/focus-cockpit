PYTHON := daemon/.venv/bin/python
CLI := daemon/.venv/bin/focus-cockpit
UVICORN := daemon/.venv/bin/uvicorn
NPM := npm --prefix desktop

MACOS_SDK := /Library/Developer/CommandLineTools/SDKs/MacOSX.sdk
TAURI_ENV := PATH="$(HOME)/.cargo/bin:$(PATH)" $(if $(and $(filter undefined,$(origin SDKROOT)),$(wildcard $(MACOS_SDK))),SDKROOT="$(MACOS_SDK)")

.PHONY: help setup install daemon ui tauri tauri-build test test-daemon test-ui seed backfill install-hooks doctor model-check check-leaks

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

setup: ## Run interactive open-source setup script (prereqs, venv, UI, profile, LLM, hooks)
	./scripts/setup.sh

install: ## Install Python daemon and desktop UI dependencies
	python3 -m venv daemon/.venv
	daemon/.venv/bin/pip install -e "daemon[dev]"
	$(NPM) install

daemon: ## Run the local FastAPI + WebSocket daemon on 127.0.0.1:7777
	$(UVICORN) focus_cockpit.api.app:app --app-dir daemon --host 127.0.0.1 --port 7777 --reload

ui: ## Run the React/Vite browser preview (Sidebar + Radar)
	$(NPM) run dev

tauri: ## Launch the native Tauri v2 desktop app (macOS-first, requires Rust/rustup)
	$(TAURI_ENV) $(NPM) run tauri dev

tauri-build: ## Build the native Tauri v2 desktop app bundle (requires Rust/rustup)
	$(TAURI_ENV) $(NPM) run tauri build

test: test-daemon test-ui ## Run all daemon and UI tests

test-daemon: ## Run Python pytest suite
	cd daemon && .venv/bin/pytest -v

test-ui: ## Run desktop TypeScript check and Vitest suite
	$(NPM) run typecheck
	$(NPM) test -- --run

seed: ## Seed realistic demo data into SQLite
	$(PYTHON) -m focus_cockpit.cli seed-demo --clear

backfill: ## Run retrospective backfill from GitHub, Slack, Jira, and Claude
	$(PYTHON) -m focus_cockpit.cli backfill --days 10

install-hooks: ## Install Focus Cockpit Claude Code hooks into ~/.claude/settings.json
	$(PYTHON) -m focus_cockpit.cli install-hooks

doctor: ## Run environment, LLM, CLI, and hook diagnostics
	$(CLI) doctor

model-check: ## Probe the configured local LLM endpoint
	$(CLI) model check

check-leaks: ## Scan repository for hardcoded secrets, personal home paths, or local DB/env files
	./scripts/check_leaks.sh
