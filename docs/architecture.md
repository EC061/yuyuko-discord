# Architecture

WoWS Stats Police runs as a single Python process (packaging the Discord bot, FastAPI HTTP/WebSocket API, Playwright renderer, and Honker background workers around one SQLite WAL database) paired with a native Windows desktop client built with Tauri 2 and React.

See also: [Configuration](configuration.md) · [Deployment](deployment.md) · [Desktop Client](desktop-client.md) · [Development](development.md)

## System Overview

```mermaid
flowchart LR
    subgraph Desktop["Windows Desktop Client (Tauri 2 + React)"]
        UI["React UI & Charts"]
        Vault["Rust AuthVault (OS Keyring)"]
        Watcher["Rust File Watcher (tempArenaInfo / .wowsreplay)"]
        Parser["Rust Replay Parser (Blowfish + zlib)"]
        Updater["Tauri v2 Auto-Updater"]
    end

    subgraph Server["Python Backend (Single Container)"]
        API["FastAPI + Uvicorn (REST & /api/v1/ws)"]
        Bot["discord.py Bot (API v10)"]
        Bus["In-Process EventBus"]
        Radar["RadarService (Stage 1 & 2 + Replay)"]
        Workers["WorkerRunner (poll / match / render / postgame)"]
        Renderer["CardRenderer (Playwright Chromium)"]
        DB[("SQLite WAL + Honker Queues")]
    end

    subgraph External["External Services"]
        WG["Wargaming API & Vortex"]
        Discord["Discord API & OAuth2"]
        Constants["padtrack/wows-constants"]
        Public["WoWS Numbers PR / Yuyuko Rank"]
        SMTP["SMTP Server"]
    end

    Watcher --> UI
    Parser --> UI
    UI --> Vault
    Vault -->|"HTTPS REST"| API
    UI -->|"WSS /api/v1/ws"| API
    Updater -->|"GitHub Releases latest.json"| External

    API --> Radar
    API --> Bus
    API --> DB
    Radar --> DB
    Radar --> Bus
    Radar --> WG
    Radar --> Constants
    Bot --> DB
    Bot --> Renderer
    Bot --> Discord

    Workers --> DB
    Workers --> Bus
    Workers --> WG
    Workers --> Public
    Workers --> Renderer
    Workers --> Bot
    API --> Discord
    API --> SMTP
```

## Backend Components

The entrypoint is `src/wows_bot/main.py` (`wows-bot` CLI). Independent supervised `asyncio` tasks run the API server (`uvicorn.Server`) and the Discord bot (`WoWSDiscordBot`) so an error in one component never cancels its sibling.

### Discord Bot (`src/wows_bot/bot/discord_bot.py`)

- Built on `discord.py` (Discord API v10) with `guilds`, `guild_messages`, and `message_content` intents.
- Handles prefix commands (`wws` by default), guild/channel binding (`RESTRICT_TO_BOUND_CHANNEL`), per-user cooldowns, and admin commands (`wws approve`, `wws invite`, `wws channel`).
- Shares `QueryService`, `CardRenderer`, `Repository`, and `AccountsRepository` directly with the HTTP API so WoWS bindings, language preferences, and match history stay in sync across Discord and desktop.

### FastAPI REST & WebSocket Server (`src/wows_bot/api/`)

- Factory `create_api_app` mounts three routers under `/api/v1`:
  - `routes_auth.py`: server metadata (`/meta`), email registration/login/verification/password reset, JWT refresh/logout, Discord OAuth2 PKCE flow, single-use WebSocket ticket issuance (`/ws/ticket`), and `/admin/*` management endpoints.
  - `routes_parity.py`: WoWS bindings, language preferences, personal player follows, cursor-paginated battle feed, and Discord-parity stats endpoints (JSON or on-demand rendered PNG).
  - `routes_radar.py`: live match ingest (`/radar/ingest`), owner-scoped match history and detail (`/radar/matches`), daily recap of recorded random or ranked battles (`/radar/recap?mode=random|ranked`, `services/battle_recap.py`), manual post-game trigger (`/radar/matches/{match_id}/finalize`), and replay battle-results upload (`/radar/matches/{match_id}/replay-results`).
- Exposes `/healthz` for reverse-proxy and container health checks.
- Disables OpenAPI/Swagger docs (`docs_url=None, redoc_url=None`) in production.

### SQLite WAL + Honker Queue Model (`src/wows_bot/db/`)

- All relational state and background job queues live in a single SQLite file (`DB_PATH`, default `/data/wows_bot.db`) opened in WAL mode via [`honker`](https://github.com/russellromney/honker) (`max_readers=8`, configurable `HONKER_WATCH_INTERVAL_MS`).
- Because Honker shares the same SQLite database and transactions as application tables, state changes and queue enqueues commit atomically (transactional outbox pattern).
- Four durable Honker queues are created on startup (`DatabaseManager.open()`):

| Queue | Visibility Timeout | Max Attempts | Purpose |
| --- | --- | --- | --- |
| `wows_poll` | 120 s | 6 | `fetch_player_diff` jobs for tracked accounts whose `last_battle_time` advanced or need baseline seeding |
| `wows_match` | 120 s | 6 | `fast_squad_recheck` and delayed `finalize_match_group` jobs for division coalescing |
| `wows_render` | 180 s | 5 | `render_and_post` jobs that render solo/division match cards and deliver them per subscribed Discord channel |
| `wows_postgame` | 90 s | 40 | `poll_postgame` delayed polling jobs for live radar matches (up to a 31-minute horizon) |

### Background Workers (`src/wows_bot/services/worker.py`)

When `WORKERS_ENABLED=true`, `WorkerRunner` supervises:

- **Periodic loops**:
  - `heartbeat` (every 30 s): updates `metadata.heartbeat` for container healthchecks.
  - `periodic-ref-sync` (every 6 h): refreshes WoWS Numbers PR expected values, WG ship encyclopedia (including `zh_sg` Vortex names), and prunes expired sessions and tokens. Player and match history has no age limit. Rating baseline refreshes still use the last 180 days of scores.
  - `periodic-realm-poll` (every `POLL_INTERVAL_SECONDS`, min 15 s): batch-polls WG `/account/info/` across `na`, `eu`, and `asia` for tracked accounts and enqueues `fetch_player_diff` jobs on `wows_poll`.
- **Queue consumers**: `worker-poll`, `worker-match`, `worker-render`, and `worker-postgame`, each wrapped in a crash-restart supervisor (5 s backoff).

### In-Process EventBus & WebSockets (`src/wows_bot/services/events.py`, `src/wows_bot/api/app.py`)

- `EventBus` maintains per-account `EventSubscription` queues with two lanes:
  - A **lossless control lane** (deduplicated `account.revoked` and `session.revoked` events).
  - A **bounded data lane** (`maxlen=128`) for `radar.stage1`, `radar.player_resolved`, `radar.completed`, `postgame.updated`, and `feed.new_match`.
- WebSocket clients connect to `/api/v1/ws` and authenticate with a **first-frame single-use ticket** obtained from `POST /api/v1/ws/ticket` (45 s TTL) — JWTs are never placed in URL query strings.
- The server subscribes to `EventBus` before verifying DB state and sending `auth.ok`, revalidates the account and session family against SQLite every 30 seconds and before forwarding each event, and immediately closes with code `4401` on revocation.

### Playwright Card Renderer (`src/wows_bot/services/renderer.py`)

- Launches a single headless Chromium instance managed by `CardRenderer` with bounded concurrency (`RENDER_CONCURRENCY`, default 2) and automatic relaunch on crash/disconnect.
- Renders Jinja2 HTML templates (`templates/`) to PNG or JPEG (`RENDER_IMAGE_FORMAT`) at 2× device scale factor.
- Hardening: JavaScript is disabled (`java_script_enabled=False`) and a Playwright route filter aborts every network request except HTTPS `GET` image fetches to official Wargaming CDN suffixes (`ALLOWED_WG_ICON_SUFFIXES`).

## Desktop Client (`desktop/`)

- **Rust core (`desktop/src-tauri/src/`)**:
  - `auth_vault.rs`: owns access and refresh tokens exclusively in Rust memory and the OS Credential Manager (`keyring`), serializes 401 refresh rotations, disables HTTP redirects on credentialed calls, and pins requests to session generation and server origin.
  - `wows.rs`: auto-detects WoWS installs (Wargaming Game Center, Steam `libraryfolders.vdf`, common drives), rejects UNC/device paths, runs a `notify` filesystem watcher on `replays/`, and reads `tempArenaInfo.json` and `.wowsreplay` headers with size caps.
  - `replay_results.rs`: decrypts finished `.wowsreplay` packet streams (Blowfish-ECB with previous-plaintext XOR chain) and decompresses them with zlib to extract the server's end-of-battle results JSON (`playersPublicInfo`) by payload shape rather than hardcoded packet type ID.
  - `lib.rs`: registers Tauri commands, persists window geometry (`tauri-plugin-window-state`), and initializes dialog, opener, process, and updater plugins.
- **React + TypeScript UI (`desktop/src/`)**:
  - Connects to `/api/v1/ws` for real-time updates while routing authenticated REST calls through Rust `AuthVault`.
  - Provides Live Radar, Post-Game Spotlight & Reports, Discord-parity stats views (Overview, Ship Stats, Recent, Battle Feed, Ship Rank, Clan, Roll), Settings, Admin panel, theme switcher, and update UI (`src/lib/updater.ts`).
- **Auto-updater**: checks the configured `latest.json` endpoint 3 seconds after launch and every 10 minutes thereafter, verifies cryptographic signatures (`requireSignedVersion: true`), and runs a quiet NSIS update (`installMode: "quiet"`).

## Key Data Flows

### 1. Live Radar Ingest & Two-Stage Enrichment

1. When a battle starts, WoWS writes `replays/tempArenaInfo.json` (and starts streaming a `.wowsreplay`).
2. `ReplayWatcherState` in Rust detects the file, parses the roster (`name`, `ship_id`, `relation`), and notifies the React UI.
3. The UI sends `POST /api/v1/radar/ingest` to `RadarService.ingest_live_match`.
4. **Stage 1 (synchronous, < 1 s)**:
   - Computes idempotency and correlation keys from `(realm, map, match_group, 5-min timestamp bucket, sorted roster)`.
   - Resolves nicknames to WG `account_id`s using `player_name_cache` + one batch `search_accounts_exact_batch` call.
   - Fetches one batch `/account/info/` and one batch `/clans/accountinfo/` call.
   - Saves the initial `live_matches` row (`status = "live"`), publishes `radar.stage1` on `EventBus`, and returns immediately.
5. **Stage 2 (asynchronous background task)**:
   - Fetches per-player ship statistics (4 concurrent tasks through the WG priority rate limiter), bypassing the 15-minute display cache when post-game tracking is enabled so pre-match baselines are exact.
   - Computes Account PR, active-ship stats, class/tier averages, weighted win rate, and 0–10 **Predicted Rating**, streaming `radar.player_resolved` events as each player finishes.
   - Updates `ship_population_baselines`, computes team summaries and highlights, marks the match `post_pending`, publishes `radar.completed`, and enqueues the first `poll_postgame` job on `wows_postgame` (180 s initial delay).
   - Adds a pre-match `win_estimate` to the team summary for random battles (`services/win_estimate.py`): win chance, matchmaking score, own contribution, and a damage goal. It comes from career win rate and PR only, fitted on 124 distinct production battles from five accounts (2026-11-29 to 2026-12-26), is marked preliminary until PR loads, and is frozen as soon as the battle has any result. Matches stored before this field existed get it when they are read.

#### Ranked battles

Ranked battles (`matchGroup` = `ranked`, `services/match_modes.py`) go through the same steps, with these differences:

- **Stage 2** keeps each player's ranked record (`ranked_battles`, `ranked_wr`, `ranked_ship_*`) from the `rank_solo` statistics of the same ship request. Ranked battles in the ship also count towards the predicted rating.
- **Forecast** (`wr1`): strength adds two thirds of how far the ranked record beats what random battles suggest. Two thirds of each team must be known. It was fitted on public profiles (1,090 players, 68,636 battles of ranked season 1032), because no ranked battle had been recorded yet. The slope and the live ship weight are the random-battle values and are provisional: check them once a few hundred ranked battles are stored.
- **Post-game rating** measures against what the same ships do in ranked (`RANKED_EXPECTATION_RATIOS`), for example 0.62 times the spotting for destroyers, and does not scale by battle length again. Classic PR is unchanged.
- **Recap** keeps the modes apart. A lost battle with the single best base XP of the team is a kept star; that needs the replay.

#### Live battle (opt-in, desktop only)

While a battle runs, the game appends plain packets to `replays/temp.wowsreplay`, next to `tempArenaInfo.json`. When **Settings → Live Battle** is on, `useLiveBattle.ts` calls the `read_live_battle` command once a second. `live_battle.rs` reads only the bytes added since the last call and keeps the state of the battle: ships afloat, last known health, who sank whom, divisions, and own damage. It never touches the game process, and knows nothing the client was not sent.

- **No build-specific numbers.** Packet method and property ids change with every game update, so events are recognised by shape and checked against the roster. If the format stops matching, the live view stays empty instead of guessing.
- **Win chance** (`liveWin.ts`) combines the pre-match strengths of the ships still afloat with the difference in ships afloat. It was fitted on 74 production battles with kill timelines: 82% of snapshots pick the winner, against 70% for the pre-match forecast. Health only scales a ship's worth by a fixed judgement, and capture points are not used yet.
- **Mini overlay** is a second always-on-top window (`mini` capability) that draws what the main window sends it. Locking it lets clicks through to the game.
- **After the battle**, `GET /radar/matches/{id}` includes `sinkings` from the stored replay, and the post-game view draws the same model as a curve with turning points.

### 2. Post-Game Resolution (WG API Polling vs. Replay Upload)

Matches can resolve through two complementary paths:

- **WG API polling (`wows_postgame` queue)**:
  - Runs on a stepped cadence (`POSTGAME_POLL_DELAYS`: 180 s, 60 s, 60 s, 75 s …, 90 s) up to a 31-minute horizon (`POSTGAME_HORIZON_SECONDS = 1860`).
  - Batch-checks `/account/info/` for pending players whose `last_battle_time` advanced within `started_at + 300 s`, then queries each player's single active `ship_id` (bypassing cache) to compute exact or diluted deltas and 0–10 **Actual Rating**.
  - Infers match outcome (`win` / `loss` / `draw`) via account-deduplicated quorum voting with positive winner evidence.
  - Clients can trigger an immediate check (or reopen a recent `< 24 h` `partial` match for a 5-minute rescue window) via `POST /api/v1/radar/matches/{match_id}/finalize`.
- **Replay battle-results upload (`POST /api/v1/radar/matches/{match_id}/replay-results`)**:
  - When a battle finishes and WoWS flushes block 2 of the `.wowsreplay`, the Rust client decrypts/decompresses the packet stream and uploads `(client_version, results)` to the backend.
  - `ReplayConstantsStore` resolves positional array indices for that game build (`memory` → `DATA_DIR/wows_constants` disk cache → `padtrack/wows-constants` → bundled JSON in `src/wows_bot/resources/wows_constants/`).
  - `normalize_results` sanity-checks that per-type damage sums to total damage (within mismatch tolerance) and that the uploader is in the roster; `RadarService` further verifies `roster_key` and uploader nickname against the live match.
  - Validated results are stored in `radar_replay_results` keyed by `roster_key` and overwrite every player's post-game stats—including hidden profiles—with exact damage breakdowns, ribbons, accuracy, survival time, and uploader private earnings, publishing `postgame.updated`.

### 3. Shared Squad Reports

- **Desktop radar / replay sharing**: Because `radar_replay_results` is keyed by `roster_key(realm, sorted (name, ship_id))`, when one division member uploads a `.wowsreplay`, `RadarService.ingest_replay_results` merges everyone's private earnings (`merge_results`), looks up all matching `live_matches` rows from the last 6 hours across all owners, applies the exact results to every squadmate's match copy, and pushes `postgame.updated` to each squadmate's WebSocket. Any squadmate whose match polls later also picks up the stored replay results automatically.
- **Discord division auto-posting**: When `PollerService` detects a new battle for a tracked account, it creates or joins a `match_groups` row (`status = 'collecting'`) matching `(realm, battle_type, is_win, battle_time ± SQUAD_TIME_TOLERANCE_SECONDS)` and enqueues `fast_squad_recheck` (`SQUAD_RECHECK_DELAY_SECONDS`) and `finalize_match_group` (`SQUAD_FINALIZE_DELAY_SECONDS`) on `wows_match`. Before finalizing an incomplete division, `WorkerRunner` defers if a related squadmate diff is in flight or performs one final targeted recheck (capped at 150 s age), then enqueues `render_and_post` on `wows_render` to render one combined division card and deliver it with per-channel lease locking (`match_deliveries`).
