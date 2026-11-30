# WoWS Stats Police (水表警察)

Self-hosted World of Warships stats service for **NA / EU / ASIA** combining a native Discord bot, a FastAPI REST/WebSocket backend on SQLite, and a Windows desktop client (Tauri 2 + React).

- **Discord bot (`wws`)**: player/ship/clan stat cards rendered via Playwright Chromium (`zh` and `en`), recent history, ship leaderboards, and automatic solo/division match posting.
- **Live match radar**: watches `tempArenaInfo.json` / `.wowsreplay` locally, enriches all 24 players in two stages, and streams updates over WebSockets with 0–10 predicted ratings.
- **Exact post-game reports**: resolves post-match performance via Wargaming API polling or client-decrypted `.wowsreplay` battle-results packets, shared automatically across squadmates.
- **Unified accounts**: email + password (Argon2id) and Discord OAuth2 (PKCE) with shared WoWS bindings and battle history between Discord and the desktop app.

## Quick Start (Docker Compose)

1. Clone the repository and create your `.env` file:

   ```bash
   git clone https://github.com/EC061/yuyuko-discord.git
   cd yuyuko-discord
   cp .env.example .env
   ```

2. Edit `.env` and fill in the required settings below.

3. Start the server:

   ```bash
   docker compose up -d
   ```

The container binds the HTTP/WebSocket API to `127.0.0.1:${API_HOST_PORT:-18085}`. Place an HTTPS reverse proxy with WebSocket upgrade support in front of it for desktop clients (see [Deployment](docs/deployment.md)).

### Minimum Required Settings

| Variable | When required | Description |
| --- | --- | --- |
| `WG_APPLICATION_ID` | Always | Wargaming Developer API server application ID |
| `DISCORD_BOT_TOKEN` | `DISCORD_ENABLED=true` | Discord bot token (with Message Content Intent enabled) |
| `JWT_SECRET` | `API_ENABLED=true` | Random string of at least 32 characters (`openssl rand -base64 48`) |
| `API_PUBLIC_URL` | `API_ENABLED=true` | Public `https://` origin of your server (no trailing slash) |

Set `ADMIN_USER_IDS` to your Discord user ID(s) to restrict admin commands and unlock the desktop admin panel. See [Configuration](docs/configuration.md) for Discord OAuth2, SMTP email, and all optional settings.

## Connecting the Desktop Client

Prebuilt Windows installers from GitHub Releases can point to any self-hosted server:

1. Open **WoWS Stats Police** and click the server settings control on the login screen (or open **Settings → WoWS Path & Connection** if already signed in).
2. Enter your server's `https://` origin (matching `API_PUBLIC_URL`) and save.
3. Sign in or register an account.

If you fork this repository and want your own preconfigured installer and auto-updates, see [Desktop Client](docs/desktop-client.md).

## Documentation

- [Documentation Index](docs/README.md)
- [Architecture](docs/architecture.md) — components, Honker queues, live radar, replay pipeline, and WebSockets
- [Configuration](docs/configuration.md) — complete environment variable reference
- [Deployment](docs/deployment.md) — Docker Compose, nginx/Caddy reverse proxies, backups, CI deploy, and staging
- [Desktop Client](docs/desktop-client.md) — building, `WOWS_DEFAULT_SERVER_URL`, signing keys, and auto-updates
- [Development](docs/development.md) — local setup, tests, branch model, additive migrations, and CI workflows
- [Security](docs/security.md) — trust model, verification boundaries, secrets, and vulnerability reporting
