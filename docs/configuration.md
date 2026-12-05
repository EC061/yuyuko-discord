# Configuration Reference

All backend settings are loaded from environment variables (or a `.env` file in the working directory) by `Settings` in `src/wows_bot/config.py`. Docker Compose also uses four wrapper variables in `docker-compose.yml`.

See also: [Deployment](deployment.md) · [Desktop Client](desktop-client.md) · [Security](security.md)

## Required Settings by Feature

At startup, the backend requires **at least one** of the Discord bot (`DISCORD_ENABLED=true` + `DISCORD_BOT_TOKEN`) or the HTTP/WS API (`API_ENABLED=true`) to be enabled.

| Feature | Required Variables |
| --- | --- |
| **Always (Wargaming stats)** | `WG_APPLICATION_ID` |
| **Discord Bot** (`DISCORD_ENABLED=true`) | `DISCORD_BOT_TOKEN` |
| **Desktop / HTTP API** (`API_ENABLED=true`) | `JWT_SECRET` (≥ 32 chars), `API_PUBLIC_URL` (public `https://` origin) |
| **Discord OAuth2 Login** *(optional)* | `DISCORD_OAUTH_CLIENT_ID`, `DISCORD_OAUTH_CLIENT_SECRET` (plus `API_PUBLIC_URL` or `DISCORD_OAUTH_REDIRECT_URI`) |
| **Email Verification & Reset** *(optional)* | `SMTP_HOST`, `SMTP_FROM` (plus `SMTP_USER` / `SMTP_PASSWORD` if your SMTP relay requires authentication) |

> **Note:** `src/wows_bot/config.py` defaults `API_ENABLED` to `false`, while `docker-compose.yml` defaults `API_ENABLED` to `true`. When using Docker Compose, you must set `JWT_SECRET` (or explicitly set `API_ENABLED=false` for a Discord-bot-only deployment).

---

## Core & Wargaming API

| Variable | Default | Required | Description |
| --- | --- | --- | --- |
| `WG_APPLICATION_ID` | `""` | **Yes** | Wargaming Developer API Server application ID (covers NA, EU, and ASIA). Register at [developers.wargaming.net](https://developers.wargaming.net/). |
| `WG_OPENID_ENABLED` | `false` | No | Enable read-only Wargaming OpenID private-port auth (`POST /wot/auth/login/` with `nofollow=1`) for exact Snowflakes & Santa Pool data. |
| `WG_TOKEN_KEYS` | `""` | If `WG_OPENID_ENABLED=true` | Comma-separated `<kid>:<base64url-32-bytes>` AES-256-GCM keyring (use separate key IDs like `prod-k1:...` and `stg-k1:...` per environment). |
| `WG_AUTH_ORIGIN` | `prod` | No | Environment tag (`prod` or `staging`) isolating tokens when staging shares production's SQLite database. |
| `WG_AUTH_MAINTENANCE_ENABLED` | *(auto)* | No | Run the 6-hour token keep-alive loop. When unset/empty, defaults to `WG_AUTH_ORIGIN == "prod" and WORKERS_ENABLED`. |
| `WG_AUTH_TOKEN_TTL_DAYS` | `14` | No | Token lifetime (1–14 days) requested on login and prolongation. |
| `WG_AUTH_LOGOUT_CALLBACK_TOKEN` | `false` | No | Optionally call `wot/auth/logout` on the initial URL-delivered token after rotating it via `prolongate`. |
| `WG_PORT_CACHE_SECONDS` | `600` | No | Private port snapshot cache TTL in seconds (30–86400). |
| `WG_AUTH_REDIRECT_BASE` | `""` | No | Optional `https://` origin override for `/api/v1/wg-auth/callback/{state}`; defaults to `API_PUBLIC_URL`. |
| `DISCORD_ENABLED` | `true` | No | Enable or disable the `discord.py` gateway bot. Set `false` for API-only deployments or staging replicas. |
| `WORKERS_ENABLED` | `true` | No | Enable or disable Honker queue consumers, periodic polling, reference sync, and heartbeat writes. Set `false` on API-only replicas sharing another instance's SQLite DB. |
| `LOG_LEVEL` | `INFO` | No | Loguru log level (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`; case-insensitive). |

## Discord Bot

| Variable | Default | Required | Description |
| --- | --- | --- | --- |
| `DISCORD_BOT_TOKEN` | `""` | **Discord bot** | Bot token from the Discord Developer Portal. Requires the **Message Content Intent** to be enabled. |
| `DEFAULT_GUILD_ID` | `None` *(unset)* | No | Default Discord server (guild) ID. Used both to seed the default auto-post channel (with `DEFAULT_AUTO_POST_CHANNEL_ID`) and to check guild membership for automatic approval during Discord OAuth2 login. |
| `DEFAULT_AUTO_POST_CHANNEL_ID` | `None` *(unset)* | No | Default Discord channel ID seeded as `auto_post_channel_id` for `DEFAULT_GUILD_ID` on first start. Admins can rebind at any time with `wws channel`. |
| `RESTRICT_TO_BOUND_CHANNEL` | `true` | No | When `true`, commands inside a guild that has a bound channel are only accepted in that channel (admins may still run `wws channel` from another channel to rebind). |
| `ADMIN_USER_IDS` | `""` | Recommended | Comma-separated Discord user IDs granted admin privileges. When set, **only** these users are bot admins (Discord guild owner/admin permissions do not bypass it), and desktop API admin access is evaluated strictly from this list. |
| `COMMAND_PREFIX` | `wws` | No | Text command prefix in Discord channels (case-insensitive). |
| `DEFAULT_LANGUAGE` | `zh` | No | Default language (`zh` or `en`) for cards, bot replies, and API responses when no user/guild override exists. |
| `DEFAULT_REALM` | `na` | No | Default WoWS realm (`na`, `eu`, or `asia`) used for encyclopedia sync and fallback queries. |
| `COMMAND_COOLDOWN_SECONDS` | `3.0` | No | Per-user cooldown (seconds) between Discord bot commands. |

## Embedded Desktop API & Reverse Proxy

| Variable | Default | Required | Description |
| --- | --- | --- | --- |
| `API_ENABLED` | `false` *(Compose: `true`)* | **API / Desktop** | Enable the FastAPI HTTP & WebSocket server. |
| `API_HOST` | `0.0.0.0` | No | Bind address inside the process/container. Keep `0.0.0.0` inside Docker while publishing only to `127.0.0.1` on the host. |
| `API_PORT` | `8080` | No | Internal listen port for Uvicorn. |
| `API_PUBLIC_URL` | `http://127.0.0.1:8080` | **API / Desktop** | Public `https://` origin (no trailing slash) used to construct email verification links and the default Discord OAuth2 callback URL. |
| `API_CORS_ORIGINS` | `tauri://localhost,http://tauri.localhost,http://localhost:1420,http://127.0.0.1:1420` | No | Comma-separated allowed CORS origins for the desktop WebView and local Vite dev server. |
| `API_FORWARDED_ALLOW_IPS` | `127.0.0.1,172.16.0.0/12` | No | Comma-separated IP addresses or CIDRs trusted by Uvicorn for `X-Forwarded-For` and `X-Forwarded-Proto`. Must include your reverse proxy's source IP so per-IP rate limiting sees real client IPs. |

## Authentication, Sessions & Quotas

| Variable | Default | Required | Description |
| --- | --- | --- | --- |
| `JWT_SECRET` | `""` | **API / Desktop** | Signing secret for HS256 access tokens. Must be at least 32 characters and not start with `replace_with_` when `API_ENABLED=true` (startup fails otherwise). |
| `JWT_KID` | `v1` | No | JWT header `kid` (Key ID). Changing `JWT_KID` alongside `JWT_SECRET` invalidates previously issued access tokens cleanly. |
| `ACCESS_TOKEN_TTL_SECONDS` | `900` | No | Lifetime of short-lived JWT access tokens in seconds (default 15 minutes). |
| `REFRESH_TOKEN_TTL_DAYS` | `30` | No | Lifetime of rotating refresh-token sessions in days. |
| `REGISTRATION_MODE` | `guild_or_invite` | No | Account approval policy: `guild_or_invite` (accounts require guild membership via Discord OAuth, an invite code, or manual admin approval) or `open` (new accounts are auto-approved). |
| `RADAR_QUOTA_PER_HOUR` | `30` | No | Maximum `/api/v1/radar/ingest` requests per user per hour. |
| `RENDER_API_COOLDOWN_SECONDS` | `5.0` | No | Per-user cooldown (seconds) for on-demand PNG card rendering via the HTTP API. |

## Discord OAuth2 (Optional — Desktop Login & Account Linking)

Both `DISCORD_OAUTH_CLIENT_ID` and `DISCORD_OAUTH_CLIENT_SECRET` must be set to enable Discord sign-in/linking on the desktop client. Register `<API_PUBLIC_URL>/api/v1/auth/discord/callback` (or your custom `DISCORD_OAUTH_REDIRECT_URI`) as a redirect URI in the Discord Developer Portal.

| Variable | Default | Required | Description |
| --- | --- | --- | --- |
| `DISCORD_OAUTH_CLIENT_ID` | `""` | **OAuth2** | Discord application OAuth2 client ID. |
| `DISCORD_OAUTH_CLIENT_SECRET` | `""` | **OAuth2** | Discord application OAuth2 client secret (exchanged server-side only; never shipped in the desktop app). |
| `DISCORD_OAUTH_REDIRECT_URI` | `""` | No | Optional explicit OAuth2 callback URL override. Defaults to `<API_PUBLIC_URL>/api/v1/auth/discord/callback`. |

## SMTP Email (Optional — Verification & Password Reset)

SMTP is enabled when **both** `SMTP_HOST` and `SMTP_FROM` are non-empty. When SMTP is disabled, newly registered email accounts are marked verified automatically and password-reset emails are skipped.

| Variable | Default | Required | Description |
| --- | --- | --- | --- |
| `SMTP_HOST` | `""` | **Email** | SMTP server hostname. |
| `SMTP_PORT` | `587` | No | SMTP server port (`587` for STARTTLS, `465` for implicit TLS). |
| `SMTP_USER` | `""` | If auth required | SMTP username (optional for unauthenticated relays). |
| `SMTP_PASSWORD` | `""` | If auth required | SMTP password. |
| `SMTP_FROM` | `""` | **Email** | `From` header value (e.g., `WoWS Stats Police <noreply@example.com>`). |
| `SMTP_USE_TLS` | `false` | No | Use implicit TLS (SMTPS, typically port 465). Overrides `SMTP_STARTTLS` when `true`. |
| `SMTP_STARTTLS` | `true` | No | Upgrade connection with STARTTLS (typically port 587). Ignored when `SMTP_USE_TLS=true`. |

## Storage & Honker Queue

| Variable | Default | Required | Description |
| --- | --- | --- | --- |
| `DATA_DIR` | `/data` | No | Writable directory for persistent state, including the default SQLite DB and cached `wows_constants` JSON files (`<DATA_DIR>/wows_constants`). |
| `DB_PATH` | `None` *(resolves to `<DATA_DIR>/wows_bot.db`)* | No | Explicit path to the SQLite WAL database file. |
| `HONKER_WATCH_INTERVAL_MS` | `25` | No | Honker queue watcher poll interval in milliseconds. |
| `COMPACT_HISTORY` | `false` | No | Compress and deduplicate new history. Enable after updating every container that shares the database. |

## Polling & Division Coalescing

| Variable | Default | Required | Description |
| --- | --- | --- | --- |
| `POLL_INTERVAL_SECONDS` | `60` | No | Interval (seconds, minimum enforced 15) between periodic WG `/account/info/` polls of tracked players. |
| `SQUAD_RECHECK_DELAY_SECONDS` | `12` | No | Delay (seconds) before running `fast_squad_recheck` to pull in division mates after a tracked player finishes a battle. |
| `SQUAD_FINALIZE_DELAY_SECONDS` | `90` | No | Delay (seconds) before finalizing a collecting match group and rendering the Discord battle card. |
| `SQUAD_TIME_TOLERANCE_SECONDS` | `20` | No | Maximum `battle_time` difference (seconds) to group tracked players into the same division match. |

## Playwright Card Rendering

| Variable | Default | Required | Description |
| --- | --- | --- | --- |
| `RENDER_CONCURRENCY` | `2` | No | Maximum simultaneous Playwright page renders (semaphore limit). Keep low on memory-constrained hosts. |
| `RENDER_IMAGE_FORMAT` | `png` | No | Output image format (`png` or `jpeg`). |
| `RENDER_TIMEOUT_SECONDS` | `30.0` | No | Timeout (seconds) for rendering a single HTML card in Chromium. |

## Optional Public Data Sources

No API keys are required for these endpoints.

| Variable | Default | Required | Description |
| --- | --- | --- | --- |
| `ENABLE_YUYUKO_SHIP_RANK` | `true` | No | Enable global ship leaderboard lookups via the public Yuyuko v3 API (`wws ship.rank`), falling back to local DB rankings if disabled or unreachable. |
| `YUYUKO_API_BASE` | `https://v3-api.wows.shinoaki.com` | No | Base URL for Yuyuko public ship leaderboard queries. |
| `WOWS_NUMBERS_PR_URL` | `https://api.wows-numbers.com/personal/rating/expected/json/` | No | Source URL for WoWS Numbers PR expected-value coefficients (falls back to `templates/pr_expected_fallback.json` if unreachable). |

## Docker Compose Wrapper Variables

These variables are read by `docker-compose.yml` only (not by `src/wows_bot/config.py`):

| Variable | Default | Description |
| --- | --- | --- |
| `IMAGE` | `ghcr.io/ec061/yuyuko-discord` | Container image repository (point to your fork's GHCR package if self-building). |
| `IMAGE_TAG` | `latest` | Image tag (`latest` for `main`, `dev` for staging, or a pinned `sha-<commit>` / `vX.Y.Z` tag). |
| `CONTAINER_NAME` | `wows-discord-bot` | Docker container name. |
| `API_HOST_PORT` | `18085` | Host loopback (`127.0.0.1`) port forwarded to container port `8080`. |
