# wows-discord-bot & 水表警察 Desktop Client

Self-hosted World of Warships stats & auto-posting bot for **Discord** (API v10) + **Windows Desktop Stats Client & Live Match Radar**, targeting **NA / EU / ASIA**.

> **Internal Use Notice (Windows Desktop Releases):** The prebuilt Windows `.exe` installer distributed via GitHub Releases points to an **internal guild-only backend** by default (`REGISTRATION_MODE=guild_or_invite`). External users should deploy their own backend with [`docker-compose.yml`](./docker-compose.yml) and enter their own **Server URL** on the desktop login screen.

Built with:
- **Python 3.12 + `uv` + FastAPI/WebSocket + Native `discord.py`** (single container, single SQLite WAL DB)
- **SQLite (WAL mode)** + **[`russellromney/honker`](https://github.com/russellromney/honker)** for atomic transactional outbox queues & delayed post-game jobs
- **Official Wargaming Developer API** (priority-lane rate limiter + batch exact search/clan lookup) + **WG Vortex Encyclopedia (`zh_sg`)** for uncensored Simplified Chinese ship names (`萨摩`, `大和`, `岛风`)
- **Playwright Chromium** + owned Chinese/English porcelain stat cards (`zh` default, `en` supported)
- **Tauri v2 + React + TypeScript Windows Client (`desktop/`)**:
  - Unified **Email + Password (Argon2id + SMTP verification/reset)** & **Discord OAuth2 (PKCE loopback)** account system — linking or logging in with Discord automatically syncs with all existing Discord bot bindings & history
  - **Live In-Game Match Radar** (`tempArenaInfo.json` & `.wowsreplay` watcher) modeled after 海猴雷达 with mirrored 12v12 rosters, team averages, sorted WR/Rating & KDE charts, copyable `上等马/下等马/隐藏马` tactical callouts, non-clashing player highlights, and **0–10 Predicted Performance**
  - **Post-Game Summary** via server-side 30-minute Honker resolution job with **0–10 Actual Performance** (Premium-XP invariant), attribution coverage display, MVP & `Δ` highlights
  - **Full Discord Bot Parity** (Overview, Ship Stats, Recent, Cursor Battle Feed + Personal Follows, Ship Rank, Clan, Random Roll)
  - **Light & Dark Modes + Curated Themes** and **In-App Auto-Updates** with automatic version incrementing in CI

---

## Discord Commands

| Command | Description |
|---|---|
| `wws bind <na\|eu\|asia> <nickname>` | Bind WoWS account & enable tracking |
| `wws me` / `wws <realm> <nickname>` | Render player overview card |
| `wws ship <ship_name>` | Render single-ship stats card |
| `wws recent [days]` | Render local recent performance card (default 7d) |
| `wws last` / `wws recents` | Render latest single-game or combined division match card |
| `wws track on\|off` | Enable/disable auto battle posting in the current channel |
| `wws channel` | Set current channel as default battle report channel |
| `wws ship.rank <realm> <ship_name>` | Ship leaderboard (Yuyuko public global + local fallback) |
| `wws clan <realm> <TAG>` | Render clan overview card |
| `wws roll [tier] [dd\|ca\|bb\|cv\|ss]` | Random ship picker |
| `wws lang <zh\|en>` | Switch language (`zh` default) |
| `wws approve <email>` | *(Admin)* Approve a pending desktop account |
| `wws invite [max_uses]` | *(Admin)* Generate a desktop registration invite code |
| `wws help` | Show command help |

---

## Self-Hosting / 1Panel Deployment (Oracle Cloud ARM / x86_64)

1. In **1Panel → Containers → Compose → Create Compose**, paste [`docker-compose.yml`](./docker-compose.yml).
2. Configure environment variables (see [`.env.example`](./.env.example)), including:
   - `DISCORD_BOT_TOKEN`, `WG_APPLICATION_ID`, `DEFAULT_GUILD_ID`, `DEFAULT_AUTO_POST_CHANNEL_ID`, `ADMIN_USER_IDS`
   - `API_ENABLED=true`, `API_PUBLIC_URL=https://stats.yourdomain.com`, `JWT_SECRET=<32+ random chars>`
   - `REGISTRATION_MODE=guild_or_invite` (default; set `open` if running a public instance)
   - `DISCORD_OAUTH_CLIENT_ID`, `DISCORD_OAUTH_CLIENT_SECRET` (register `https://stats.yourdomain.com/api/v1/auth/discord/callback` in Discord Developer Portal)
   - `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` (for email verification & password reset)
3. In **1Panel → Websites**, create an HTTPS reverse proxy to `http://127.0.0.1:8080` with **WebSocket Upgrade** headers enabled (`Upgrade` / `Connection` for `/api/v1/ws`).
4. Start the Compose stack.

### Automated CI/CD
- **Backend (`build-and-deploy.yml`)**: Runs `ruff` + `pytest`, builds native `linux/amd64` + `linux/arm64` GHCR images, and deploys via SSH to 1Panel (`main` → production `:latest`, `dev` → staging `:dev`).
- **Windows Client (`build-windows-client.yml`)**: Automatically increments the release version (`patch`/`minor`/`major`), syncs `package.json` / `tauri.conf.json` / `Cargo.toml`, runs `vitest` + `cargo test`, builds the Windows NSIS installer (with WebView2 bootstrapper), signs updater artifacts when `TAURI_SIGNING_PRIVATE_KEY` & `TAURI_UPDATER_PUBKEY` are configured, and publishes a GitHub Release with `latest.json` for in-app auto-updates.

### Staging Server
- **URL**: `https://wows-dev.edwardcheng.net` — auto-deployed on every push to `dev` via `build-and-deploy.yml`.
- **Architecture (API-only replica on shared DB)**: Staging mounts and shares the production SQLite WAL database so prod and staging data stay consistent. Production handles all background work while staging serves HTTP/WebSocket API requests only (`DISCORD_ENABLED=false`, `WORKERS_ENABLED=false`). Jobs enqueued by staging API routes into the shared Honker queues are consumed by production's workers.
- **Schema compatibility policy**: Migrations must be additive and backward-compatible because production and staging share one database; older code logs a warning when opening a newer `PRAGMA user_version` and continues without migrating.
- **1Panel setup**: Create the staging Compose project manually in **1Panel → Containers → Compose** named `wows-gamevox-bot-staging` (using the `:dev` image, `DISCORD_ENABLED=false`, `WORKERS_ENABLED=false`, and mounting production's data directory). `deploy-staging` pulls and restarts that project on every `dev` push (and skips with a warning if the project does not exist yet).
- **Dev desktop client**: `dev` Windows builds default to `https://wows-dev.edwardcheng.net`.
