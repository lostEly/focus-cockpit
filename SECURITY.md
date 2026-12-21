# Security Policy

## Local-First Security Model

Focus Cockpit is designed to operate **100% locally** with zero cloud telemetry and zero write side effects against external tools:

1. **Loopback Binding & Origin Validation**
   - The daemon binds to `127.0.0.1:7777` by default.
   - HTTP CORS and WebSocket `/ws/state` enforce an explicit `Origin` allowlist (`server.cors_origins` in `profile.yaml`, defaulting to localhost Vite/dev ports and `tauri://localhost`). Wildcard `*` CORS is disabled.
   - Clients without an `Origin` header (native apps, CLI, Claude Code hooks) are allowed.
   - Configure extra origins only if you explicitly understand the local trust boundary.

2. **Hard Read-Only MCP Guard**
   - All MCP tool invocations pass through `is_read_only_tool()` in `daemon/focus_cockpit/ingest/mcp_config.py`.
   - Any tool name containing mutating verbs (e.g., `post`, `send`, `create`, `update`, `delete`, `merge`, `transition`, `reply`, `comment`, `approve`, `trigger`, `execute`, `run`, `resolve`, `acknowledge`, `deploy`, `publish`, `invite`, `revoke`) raises `ReadOnlyViolationError` before calling the server.
   - `profile.yaml` supports `${ENV_VAR}` expansion in MCP `env` and `headers` fields so secrets stay in environment variables rather than YAML files.

3. **Safe Local Pre-Checks & Deep Links**
   - Background pre-checks run Claude CLI with `--allowedTools Read,Grep,Glob` (no file writes or shell tool execution).
   - Deep-link opening allowlists URL schemes (`slack`, `http`, `https`, `jetbrains`, `claude`), rejects control characters, passes `--` before directory arguments to `open`, and restricts AppleScript app activation to an explicit allowlist of terminal/editor apps.
   - Frontend `<a href>` attributes pass through `safeHref()` to block `javascript:` and `data:` URIs.

4. **Secrets & File Permissions**
   - `~/.focus-cockpit/` is created with owner-only permissions (`0o700`), and `profile.yaml` is saved with `0o600`.
   - Secrets (`PAGERDUTY_API_TOKEN`, `PAGERDUTY_ICAL_URL`, optional `FOCUS_COCKPIT_LLM_API_KEY` or custom `llm.api_key_env`) should be provided via environment variables, never committed to Git or pasted into `profile.yaml`.
   - PagerDuty iCal error messages redact the request URL so embedded feed tokens are not exposed in UI state or logs.

5. **No External Font / Telemetry Requests**
   - The frontend makes zero third-party requests (no Google Fonts CDN, no analytics SDKs).

## Known Limitations

- The local HTTP API does not yet require a per-session bearer token. Do **not** bind `server.host` to `0.0.0.0` or expose port `7777` on a network interface without an authenticated reverse proxy.
- `mcp_config.py`'s read-only guard is blocklist-based; verify that any MCP servers you configure expose only tools you trust.
- `precheck.py` passes ingested external message text into the `claude -p` prompt; `--allowedTools Read,Grep,Glob` limits side effects to read-only repo inspection.

## Reporting a Vulnerability

If you discover a security vulnerability in Focus Cockpit, please open a **private security advisory** on the repository hosting platform (do not post exploit details in public issues) and include:

- Affected component and file/line reference
- Steps to reproduce or proof of concept
- Expected vs. actual behavior and potential impact
