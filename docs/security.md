# Security

This document explains the trust model, authentication and authorization controls, what the server does and does not verify, which secrets must stay private, and how to report vulnerabilities.

See also: [Configuration](configuration.md) · [Deployment](deployment.md) · [Desktop Client](desktop-client.md)

## Trust Model

### Account Approval (`REGISTRATION_MODE`)

Desktop/API accounts (`app_accounts`) default to **fail-closed** (`is_approved = 0`). Access to stats, bindings, live radar, and WebSocket streams requires an active, approved account (`get_approved_account`):

- **`REGISTRATION_MODE=guild_or_invite` (default)**:
  - Email registrations start unapproved unless the user supplies a valid, non-expired, non-revoked invite code (`wws invite` or `/api/v1/admin/invites`), or an admin manually approves them (`wws approve` or the desktop Admin panel).
  - Discord OAuth2 logins automatically grant approval if the Discord user is in `DEFAULT_GUILD_ID` (verified server-side against Discord's `/users/@me/guilds`) or listed in `ADMIN_USER_IDS`.
- **`REGISTRATION_MODE=open`**:
  - Newly registered accounts are approved automatically. If SMTP is configured (`SMTP_HOST` + `SMTP_FROM`), email accounts still must verify their email address before signing in.

### Admin Authorization (`ADMIN_USER_IDS`)

- **Desktop / HTTP API**: admin status (`get_admin_account`) is evaluated **dynamically** on every request strictly from `ADMIN_USER_IDS` against the account's linked `discord_user_id`. Admin privilege is never sticky in the database—removing a Discord ID from `ADMIN_USER_IDS` revokes admin access immediately on restart. Admins cannot modify or delete other admins via admin endpoints.
- **Discord bot**: when `ADMIN_USER_IDS` is non-empty, **only** those Discord user IDs are treated as bot admins (Discord server owners and guild administrators do not bypass it). When `ADMIN_USER_IDS` is empty, Discord bot admin commands fall back to guild owner / `administrator` / `manage_guild` / `manage_channels` permissions.

### Account Bindings & Identity Sync

- Every `AppAccount` resolves a `binding_owner_id`:
  - If linked to Discord: `discord_user_id` (shared directly with `user_bindings` and `user_preferences` used by the Discord bot).
  - If email-only: `app:<account_id>`.
- Linking Discord on an existing email account transfers/merges desktop bindings under the Discord ID so bot and desktop stay synchronized. Unlinking Discord leaves Discord bot data intact under the Discord ID.

### Authentication & Session Controls

- **Passwords**: hashed with Argon2id (`m=19 MiB, t=2, p=1`) behind a concurrency semaphore (`2`) to protect container memory against login-flood DoS; dummy hashes run on unknown emails to reduce timing enumeration. Minimum password length is 10 characters.
- **Tokens**: short-lived HS256 JWT access tokens (`JWT_SECRET` ≥ 32 chars, `kid` checked against `JWT_KID`, `token_version` and session family checked against SQLite on every request) paired with opaque rotating refresh tokens stored as SHA-256 hashes in `app_sessions`. Reuse of a rotated refresh token invalidates the session family.
- **Discord OAuth2**: uses PKCE (S256) with a registered HTTPS server callback (`/api/v1/auth/discord/callback`) that redirects to a loopback listener on `127.0.0.1:<port>`. No database mutations happen in `/callback`; login or account linking commits only in `/api/v1/auth/discord/exchange` after PKCE verification (and matching Bearer token verification for `link`).
- **WebSockets**: authenticated via a first-frame single-use ticket (`POST /api/v1/ws/ticket`, 45 s TTL) rather than tokens in query strings. Active sockets revalidate account/session state against SQLite every 30 seconds and before forwarding events, and disconnect immediately (`4401`) on `account.revoked` / `session.revoked`.
- **Desktop client storage**: access and refresh tokens live in the Rust `AuthVault` (backed by Windows Credential Manager / OS keyring) and are stripped from responses returned to the WebView. Credentialed HTTP calls disable redirects, enforce `https://` for remote origins, and reject UNC/device paths when reading game directories or replays.

---

## What Is and Isn't Verified

### Verified by the System

- **User credentials & session revocation**: passwords, JWT signatures/`kid`/`tv`, refresh-token rotation & reuse, and live WebSocket revocation.
- **Discord identity & guild membership**: fetched server-side using the OAuth2 access token; the OAuth client secret never leaves the server.
- **Replay battle results (`POST /api/v1/radar/matches/{id}/replay-results`)**:
  - Layout sanity: every player row matches the resolved build's index bounds and name type, and per-type damage sums to total damage (±1) for at least 80% of players.
  - Roster & uploader integrity: the replay roster must match the live match's `roster_key`, and `accountDBID` must appear in the roster and match the match owner's `is_self` nickname.
- **Playwright card rendering**: JavaScript is disabled in Chromium and all network requests are aborted except HTTPS `GET` image requests to official Wargaming CDN host suffixes (`ALLOWED_WG_ICON_SUFFIXES`), preventing SSRF from template/data inputs.
- **Desktop updater packages**: verified with minisign signatures (`requireSignedVersion: true`) against the embedded public key.
- **Client IP headers**: Uvicorn trusts `X-Forwarded-For` / `X-Forwarded-Proto` only from `API_FORWARDED_ALLOW_IPS`.

### Not Verified / Trust Boundaries

- **WoWS account ownership**: binding a WoWS nickname (`wws bind` or `POST /api/v1/bindings`) verifies only that the player exists in Wargaming's API; Wargaming's OpenID login is not used, so any approved user can bind any public WoWS account.
- **Live radar payloads (`tempArenaInfo.json`)**: the server accepts roster payloads from approved users (bounded by `RADAR_QUOTA_PER_HOUR`, default 30/hour) without cryptographic proof from Wargaming that the match is currently running.
- **Replay packet authenticity**: the Blowfish key used by WoWS `.wowsreplay` files is public; the server validates structural consistency and roster/uploader match, not a Wargaming cryptographic signature on the replay file. Only approved users can upload replay results (20/hour rate limit).
- **Upstream external APIs**: responses from Wargaming API / Vortex, WoWS Numbers PR, Yuyuko public ship rank, and `padtrack/wows-constants` are trusted external data sources (treated as untrusted for HTML escaping in Jinja2 templates, which enable autoescaping).
- **In-memory rate limiting**: rate-limit buckets are stored in process memory, so they reset on container restart and are not shared across multiple API processes (such as a separate staging replica).

---

### Wargaming OpenID Port Authorization (`WG_OPENID_ENABLED`)

- **Encrypted permanent retention**: When a user opts in via Desktop (`auth_wg_openid`) or Discord DM (`wws wgauth` + in-Discord `wws wgauth confirm <CODE>`), the server rotates the URL-delivered WG `access_token` via `POST /wot/auth/prolongate/` before encrypting the rotated token and private port snapshot at rest with AES-256-GCM (`WG_TOKEN_KEYS` keyring with explicit AAD bound to row ID, realm, and account ID). Tokens are refreshed every ~6 hours via a background keep-alive loop until the user revokes them.
- **No proxy/app token logging**: Callback routes (`/api/v1/wg-auth/callback/{state}`) never log query parameters and must have `access_log off;` (or query-string stripping) configured in the reverse proxy (see [Deployment](deployment.md)).
- **Shared-DB prod/staging isolation**: Each deployment scopes its WG OpenID authorizations and encrypted snapshots by `WG_AUTH_ORIGIN` (`prod` uses `wg_authorizations`/`wg_private_snapshots`, while non-prod origins such as `staging` use dedicated `wg_origin_authorizations`/`wg_origin_private_snapshots` tables). Staging deployments MUST set `WG_AUTH_ORIGIN=staging`, `WG_AUTH_MAINTENANCE_ENABLED=false`, and their own `WG_TOKEN_KEYS` keyring (`stg-k1:...`); prod and staging can remain authorized simultaneously on the shared SQLite DB without overwriting, revoking, or showing `undecryptable` rows to each other.
- **Private port & wallet isolation**: Private port snapshots (`private.port`, `private.gold`, `private.credits`, `private.free_xp`) are strictly caller-owned (`owner_key` check). Public Discord cards (`wws snow`, `wws santa`) only read the caller's own private port on self-queries (note: invoking `wws snow`/`wws santa` in a guild channel shares your ship counts/pool progress in that channel; invoke in DM for private viewing) and NEVER render private wallet balances.
- **Keyring backup**: Store `WG_TOKEN_KEYS` separately from `/data/wows_bot.db` backups so a database backup alone cannot decrypt WG tokens.

---

## Secrets to Keep Private

Never commit these values to Git, post them in issues, or bake them into client builds:

- **Backend `.env` secrets**: `DISCORD_BOT_TOKEN`, `WG_APPLICATION_ID`, `JWT_SECRET`, `WG_TOKEN_KEYS`, `DISCORD_OAUTH_CLIENT_SECRET`, `SMTP_PASSWORD`.
- **Database backups (`/data/wows_bot.db`)**: contain user emails, Argon2id password hashes, refresh-token hashes, and audit logs. Encrypt backups stored off-host and restrict file permissions.
- **CI / release secrets**:
  - `TAURI_SIGNING_PRIVATE_KEY` / `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` (and `TAURI_DEV_SIGNING_PRIVATE_KEY` / `TAURI_DEV_SIGNING_PRIVATE_KEY_PASSWORD` for the `dev` channel) — anyone holding a private key can sign malicious desktop updates accepted by clients trusting that key.
  - `VPS_DEPLOY_KEY_PROD` (in the `production` environment) and `VPS_DEPLOY_KEY_STAGING` — grant restricted deploy access to the corresponding Compose stack via `wowsdeploy`.

Loguru is configured with `diagnose=False, backtrace=False`, and `httpx` / `httpcore` loggers are clamped to `WARNING` so Wargaming `application_id` query parameters and tokens are not written to stderr logs.

---

## Reporting Security Issues

If you discover a security vulnerability in this repository:

1. **Do not open a public GitHub issue** with exploit details.
2. Use GitHub's **Security → Advisories → Report a vulnerability** flow on `EC061/yuyuko-discord` (if enabled), or contact the repository maintainer privately with:
   - a description of the issue and affected component/endpoint,
   - minimal reproduction steps or proof of concept,
   - any suggested mitigation or patch.

If you run a self-hosted fork, apply upstream security fixes promptly and rotate `JWT_SECRET` (with a new `JWT_KID`) if you ever suspect credential exposure.
