# Development Guide

This guide covers local setup, running test suites, the branching and release model, database migration rules, replay-constants maintenance, and CI workflows.

See also: [Architecture](architecture.md) · [Configuration](configuration.md) · [Deployment](deployment.md) · [Desktop Client](desktop-client.md)

## Local Development Setup

### Backend (Python 3.12 + `uv`)

1. Install [`uv`](https://docs.astral.sh/uv/) and Python 3.12:

   ```bash
   uv python install 3.12
   uv sync --frozen --dev
   ```

2. Install Playwright's headless Chromium (needed for card rendering):

   ```bash
   uv run playwright install chromium
   ```

3. Copy `.env.example` to `.env`, set `WG_APPLICATION_ID`, `JWT_SECRET`, and (for local runs) `DATA_DIR=./data` and `DB_PATH=./data/wows_bot.db`.

4. Start the backend locally:

   ```bash
   uv run wows-bot
   ```

### Desktop Frontend (Node via `nvm`)

Install Node 22+ (via `nvm`):

```bash
nvm install 22
nvm use 22
cd desktop
npm ci
npm run dev
```

The Vite dev server listens on `http://127.0.0.1:1420`, which is already included in the backend's default `API_CORS_ORIGINS`.

### Desktop Rust Core (`rustup`)

The pinned Rust toolchain version lives in `desktop/src-tauri/rust-toolchain.toml` (currently `1.100.1`). `rustup` installs and selects it automatically when running `cargo` inside `desktop/src-tauri/`:

```bash
cd desktop/src-tauri
cargo test
```

To run the full Tauri desktop app in development mode on Windows:

```powershell
cd desktop
npx tauri dev
```

---

## Running Tests & Linters

| Component | Command | Notes |
| --- | --- | --- |
| **Backend unit & integration tests** | `uv run pytest -q` | Uses `pytest-asyncio` and `respx` (no live WG or Discord credentials required) |
| **Backend linter** | `uv run ruff check src tests` | Configured in `pyproject.toml` (`line-length = 100`, target Python 3.12) |
| **Desktop frontend tests** | `cd desktop && npm test` | Vitest + Testing Library + jsdom |
| **Desktop frontend typecheck & build** | `cd desktop && npm run build` | Runs `tsc && vite build` |
| **Desktop Rust tests** | `cd desktop/src-tauri && cargo test` | Includes synthetic `.wowsreplay` Blowfish/zlib round-trip tests; set `WOWS_REPLAY_SAMPLE=/path/to/file.wowsreplay` with `-- --ignored` to test a real replay |

### Lockfile & Toolchain Sync Invariants

CI enforces two version-sync checks:
- **`Dockerfile` vs `uv.lock`**: `ARG PLAYWRIGHT_VERSION=...` in `Dockerfile` must match the `playwright` version locked in `uv.lock` (checked in `ci-backend.yml` and at Docker build time).
- **`rust-toolchain.toml` vs workflows**: `channel` in `desktop/src-tauri/rust-toolchain.toml` must match `env.RUST_TOOLCHAIN` in `.github/workflows/ci-desktop-rust.yml` and `.github/workflows/build-windows-client.yml`.

---

## Branch & Release Model

- **`dev`** is the integration branch:
  - All feature, bugfix, and documentation pull requests target `dev`.
  - Pushing to `dev` builds and pushes the `:dev` multi-arch Docker image, deploys the staging API-only replica (when `VPS_*` secrets are configured), and—if `desktop/` changed—updates the rolling `desktop-dev` Windows pre-release.
- **`main`** is the production branch:
  - Accumulated work on `dev` is promoted to `main` in batched release PRs.
  - Pushing to `main` builds and pushes `:latest`, deploys production via SSH, and builds + publishes a versioned signed Windows release (`vX.Y.Z`) with `latest.json`.

---

## Key Engineering Rules

### Shared Production/Staging DB & Additive Migrations (`src/wows_bot/db/schema.py`)

Production (`:latest`) and staging (`:dev`) can mount the **same SQLite WAL file** simultaneously (staging runs with `WORKERS_ENABLED=false`, `DISCORD_ENABLED=false`). Because staging may apply a newer schema migration before production is promoted:

1. **Migrations must be additive and backward-compatible**:
   - Allowed: adding new tables (`CREATE TABLE IF NOT EXISTS`), new indexes, or new nullable/defaulted columns (`ALTER TABLE ... ADD COLUMN ...`).
   - Avoid: dropping columns, renaming columns in-place, or tightening `NOT NULL` / `CHECK` constraints that older running code writes against.
2. **Version bumping**: increment `SCHEMA_VERSION` and add a new entry to `MIGRATIONS` in `src/wows_bot/db/schema.py`.
3. **Automatic safety net**:
   - Before Honker opens the DB, `DatabaseManager._pre_open_backup_if_needed()` takes a WAL-consistent online SQLite backup (`wows_bot.db.v<old>.<ts>.bak`) whenever an upgrade is pending.
   - If older code opens a database whose `PRAGMA user_version` is higher than its `SCHEMA_VERSION`, it logs a warning and continues running without migrating.

### Replay Results Pipeline & Per-Build Field Constants

World of Warships battle-results packets (`playersPublicInfo`, `commonList`, `privateDataList`) encode per-player statistics as **positional arrays** whose indices can shift between game patches.

- **Client side (`desktop/src-tauri/src/replay_results.rs`)**: decrypts the `.wowsreplay` packet stream (Blowfish-ECB + previous-plaintext XOR chain), decompresses via zlib, locates the results JSON by payload shape (`playersPublicInfo`), and uploads `(client_version, results)` to `POST /api/v1/radar/matches/{match_id}/replay-results`.
- **Server side (`src/wows_bot/services/replay_results.py`)**: extracts the numeric build from `client_version` (e.g. `15,10,0,13533378` → `13533378`) and resolves field indices through `ReplayConstantsStore` in this order:
  1. In-memory cache
  2. Disk cache at `<DATA_DIR>/wows_constants/<build>.json`
  3. Bundled fallback at `src/wows_bot/resources/wows_constants/<build>.json`
  4. Live fetch from [`padtrack/wows-constants`](https://github.com/padtrack/wows-constants) (`data/versions/<build>.json`, or the newest build `<= build` from `manifest.json`), trimmed to `KEEP_KEYS` and cached on disk (with a 10-minute negative cache on failure)
  5. Offline fallback to the newest bundled JSON in `src/wows_bot/resources/wows_constants/`
- **Sanity checks before trusting numbers**:
  - Every player row must be long enough for all mapped indices and have a non-empty string name.
  - Per-category damage breakdown must sum to `damage` (±1) for at least 80% of players (`MAX_MISMATCH_RATIO = 0.2`).
  - `accountDBID` (the uploader) must exist in the parsed roster and match the live match's `is_self` player, and the roster must match `roster_key`.
  - If validation fails (for example, right after a WoWS patch before `padtrack/wows-constants` publishes the new build), the upload returns HTTP `422` and the WG API post-game poller remains authoritative.
- **Updating bundled constants**: periodically add a trimmed JSON for recent game builds into `src/wows_bot/resources/wows_constants/<build>.json` so fresh or offline deployments work out of the box.

---

## CI Workflows (`.github/workflows/`)

| Workflow File | Trigger | What it Runs |
| --- | --- | --- |
| `ci-backend.yml` | PRs to `main` / `dev` (backend paths) | Verifies `Dockerfile` `PLAYWRIGHT_VERSION` matches `uv.lock`, runs `ruff check src tests` and `pytest -v` on `ubuntu-24.04` |
| `ci-desktop-frontend.yml` | PRs to `main` / `dev` (`desktop/` frontend paths) | Runs `npm ci`, `npm test` (Vitest), and `npm run build` (`tsc && vite build`) on `ubuntu-24.04` |
| `ci-desktop-rust.yml` | PRs to `main` / `dev` (`desktop/src-tauri/` paths) | Verifies `RUST_TOOLCHAIN` sync across `rust-toolchain.toml` and workflows, runs `cargo test --release --features tauri/custom-protocol` on `windows-latest` |
| `build-and-deploy.yml` | Push to `main` / `dev`, `v*` tags, manual dispatch | Runs backend lint & tests, builds native `linux/amd64` + `linux/arm64` GHCR images, merges multi-arch manifest, and runs SSH deploy to production (`main`) or staging (`dev`) when `VPS_*` secrets are set |
| `build-windows-client.yml` | Push to `main` / `dev`, manual dispatch | On `main`: tests, bumps version, builds signed NSIS installer & GitHub Release with `latest.json`. On `dev` (when `desktop/` changed): publishes signed side-by-side `desktop-dev` pre-release. Supports manual unsigned test builds |
| `upstream-watch.yml` | Daily cron (`08:00 UTC`) & manual dispatch | Monitors Yuyuko ship-rank API contract, WoWS Numbers PR JSON, new `wows-yuyuko` org repos, and new PyPI `honker` releases; opens deduplicated GitHub issues labeled `upstream-watch` |
