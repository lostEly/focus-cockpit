# Contributing to Focus Cockpit

Thanks for your interest in contributing! Focus Cockpit is a local-first tool built with Python (FastAPI + SQLite + MCP SDK), React/TypeScript/Vite, and Tauri v2 (Rust).

## Development Setup

```bash
./scripts/setup.sh
```

Or manually:

```bash
make install
make seed
make daemon   # terminal 1
make ui       # terminal 2
```

See [`REQUIREMENTS.md`](REQUIREMENTS.md) for toolchain versions and optional dependencies.

## Running Checks

```bash
make test         # Python pytest suite + TypeScript typecheck + Vitest suite
make check-leaks  # Scan for secrets, personal home paths, and forbidden local files
make doctor       # Check local environment, LLM endpoint, CLIs, and hooks
```

If you modify Rust code under `desktop/src-tauri/`:

```bash
cargo check --manifest-path desktop/src-tauri/Cargo.toml
```

If you modify frontend build config or components:

```bash
npm --prefix desktop run build
```

## Privacy & Anonymization Rules (Required)

Because Focus Cockpit integrates with workplace Slack, Jira, GitHub, Sentry, and Gmail:

- **Never commit real names, emails, company domains, Slack user/channel IDs, Jira ticket keys, Sentry issue IDs, PR URLs, or local home paths (`/Users/<your-name>/...`).**
- Use fictional placeholder identities in tests and docs: `acme`, `example.com`, `Alex Dev`, `Sam Taylor`, `Dana Rivera`, `Jordan Lee`, `PAY-101`, `#team-backend`, `U01ALEXDEV1`, `C01BACKEND1`, `/Users/dev/...`.
- Always run `make check-leaks` before opening a pull request.

## Pull Request Checklist

- [ ] `make test` passes with zero errors and no new warnings
- [ ] `make check-leaks` passes cleanly
- [ ] New configuration fields are documented in `config/profile.example.yaml` and `.env.example` (if env-overridable)
- [ ] Any new connector or capability respects the read-only guarantee and is reflected in `README.md`
- [ ] Test fixtures use strictly fictional/anonymized data
