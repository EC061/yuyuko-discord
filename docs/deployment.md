# Deployment Guide

WoWS Stats Police ships as a multi-architecture Docker image (`linux/amd64` and `linux/arm64`) published to GitHub Container Registry (GHCR). A single container runs the Discord bot, FastAPI REST/WebSocket API, Playwright Chromium renderer, and Honker background workers against one SQLite WAL database.

See also: [Configuration](configuration.md) · [Architecture](architecture.md) · [Desktop Client](desktop-client.md) · [Security](security.md)

## Docker Compose on Any Linux Host

### Prerequisites

- Docker Engine with Docker Compose v2 (`docker compose`)
- At least 2 GB RAM (the compose file sets `mem_limit: "1536m"` and `shm_size: "512m"` for headless Chromium)
- A domain name and HTTPS reverse proxy if you enable the desktop client API (`API_ENABLED=true`)

### Setup

1. Clone the repository (or copy `docker-compose.yml` and `.env.example` onto your host):

   ```bash
   git clone https://github.com/EC061/yuyuko-discord.git
   cd yuyuko-discord
   cp .env.example .env
   ```

2. Edit `.env` and set at least `WG_APPLICATION_ID`, `DISCORD_BOT_TOKEN` (if `DISCORD_ENABLED=true`), `JWT_SECRET`, and `API_PUBLIC_URL` (if `API_ENABLED=true`). Generate a strong `JWT_SECRET`:

   ```bash
   openssl rand -base64 48
   ```

3. Prepare the data directory. The container runs as non-root user `botuser` (UID `10001`, GID `10001`):

   ```bash
   mkdir -p ./data
   sudo chown -R 10001:10001 ./data
   ```

4. Start the service:

   ```bash
   docker compose up -d
   docker compose logs -f
   ```

`docker-compose.yml` publishes container port `8080` to `127.0.0.1:${API_HOST_PORT:-18085}` so the API is never exposed directly over plain HTTP on public interfaces.

---

## Reverse Proxy Requirements

Desktop clients require `https://` for non-localhost servers. Place a TLS-terminating reverse proxy in front of `127.0.0.1:18085` with:

1. **HTTPS (TLS)** with a valid certificate matching `API_PUBLIC_URL`.
2. **WebSocket upgrade headers** (`Upgrade` and `Connection`) forwarded for `/api/v1/ws`, with generous read timeouts so idle radar connections stay open.
3. **Forwarded headers** (`X-Forwarded-For`, `X-Forwarded-Proto`) and a matching `API_FORWARDED_ALLOW_IPS` in `.env` so Uvicorn trusts your proxy's IP and per-IP rate limits see real client addresses.
   - If the proxy runs on the host network (`127.0.0.1`) or a standard Docker bridge (`172.16.0.0/12`), the default `API_FORWARDED_ALLOW_IPS=127.0.0.1,172.16.0.0/12` already covers it.
   - If the proxy connects from another CIDR or container subnet, add that IP/CIDR to `API_FORWARDED_ALLOW_IPS`.
4. **Request body size ≥ 5 MB** (`client_max_body_size 10m;`) so `.wowsreplay` battle-results JSON uploads (`POST /api/v1/radar/matches/{id}/replay-results`) are not rejected with HTTP 413.

### nginx Example

```nginx
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}

server {
    listen 443 ssl http2;
    server_name stats.example.com;

    ssl_certificate     /etc/letsencrypt/live/stats.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/stats.example.com/privkey.pem;

    client_max_body_size 10m;

    location /api/v1/ws {
        proxy_pass http://127.0.0.1:18085;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }

    # CRITICAL when WG_OPENID_ENABLED=true:
    # Wargaming OpenID redirects return access_token in the query string.
    # Disable access logging on the callback path so tokens never land in proxy logs.
    location ^~ /api/v1/wg-auth/callback/ {
        access_log off;
        proxy_pass http://127.0.0.1:18085;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 30s;
    }

    location / {
        proxy_pass http://127.0.0.1:18085;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 60s;
    }
}
```

### Caddy Example

Caddy handles automatic HTTPS, WebSocket upgrades, and `X-Forwarded-*` headers automatically:

```caddyfile
stats.example.com {
    request_body {
        max_size 10MB
    }
    reverse_proxy 127.0.0.1:18085
}
```

---

## Operations

### Data Volume & Backups

All persistent state lives in `/data` (`./data` on the host):

- `/data/wows_bot.db` (plus `-wal` and `-shm` sidecar files): SQLite WAL database containing bindings, accounts, sessions, match history, live radar matches, replay results, and Honker queues.
- `/data/wows_constants/`: cached per-build field-name JSON files downloaded from `padtrack/wows-constants`.

**Taking safe backups:** Do **not** copy `wows_bot.db` with plain `cp` while the container is running — WAL pages in `-wal` may be missed or inconsistent. Instead, use SQLite's online backup API or stop the container first:

```bash
# Online WAL-consistent backup (requires sqlite3 on the host)
sqlite3 ./data/wows_bot.db ".backup './backups/wows_bot-$(date +%F-%H%M).db'"
```

When a newer version upgrades `SCHEMA_VERSION`, `DatabaseManager` automatically takes a WAL-consistent backup at `/data/wows_bot.db.v<old>.<timestamp>.bak` **before** opening Honker and applying migrations.

> **Wargaming OpenID (`WG_OPENID_ENABLED=true`) Operations:**
> - Store `WG_TOKEN_KEYS` in a separate secret backup outside `/data` so DB backups alone cannot decrypt `wg_authorizations` or `wg_private_snapshots`.
> - If you run a **staging** instance against a shared SQLite database, set `WG_AUTH_ORIGIN=staging` and `WG_AUTH_MAINTENANCE_ENABLED=false` in staging `.env` so staging cannot rotate, overwrite, or revoke production WG tokens.

### Compact player and match history

Deploy the updated image to **every container that shares the database**. A worker running an older build can still delete history on its cleanup schedule. After all containers are updated, set `COMPACT_HISTORY=true` to reduce SQLite growth. The new code reads both storage formats. Older builds cannot read compact rows, even after the flag is turned off.

With the flag enabled, new daily player snapshots store compressed checkpoints or changes from an earlier snapshot in the same UTC month. Radar reports, normalized replay results, and the latest public ship stats cache are compressed. Reports for the same verified arena can share identical public replay facts while keeping each owner's report and private fields separate.

To convert existing rows, take a SQLite backup and run the command against the same mounted data volume with the updated image:

```bash
docker compose exec wows-discord-bot wows-bot --compact-history
```

The command processes small transactions and can be rerun after interruption. Freed SQLite pages are available for new records. To return free pages to the filesystem, run SQLite `VACUUM` during a maintenance window with all database writers stopped and room for a temporary copy.

### Upgrades & Migrations

To upgrade to the latest image without tearing down the network or volume:

```bash
docker compose pull
docker compose up -d --remove-orphans
```

Schema migrations in `src/wows_bot/db/schema.py` run automatically on startup inside SQLite transactions. If you roll back to an older image whose `SCHEMA_VERSION` is behind the database's `PRAGMA user_version`, the backend logs a warning and continues running without migrating (enabled by the additive-migrations policy).

### Health Checks

Two health probes are built in:

1. **HTTP `/healthz` endpoint** (for reverse proxies and uptime monitors):

   ```bash
   curl -fsS http://127.0.0.1:18085/healthz
   ```

   Returns HTTP `200` with JSON status:

   ```json
   {"status": "ok", "db": "ok", "api": "ok", "worker": "ok", "discord": "ok"}
   ```

   `worker` and `discord` report `"ok"`, `"degraded"`, or `"disabled"`. If the SQLite database query fails, `/healthz` returns HTTP `503`.

2. **Docker `HEALTHCHECK`** (`wows-bot --healthcheck`, every 60 s): opens the SQLite database read-only (`mode=ro`), verifies WAL journal mode, and—when `WORKERS_ENABLED=true`—checks that the worker heartbeat in `metadata` was updated within the last 180 seconds.

---

## Automated CI/CD Deploy (`build-and-deploy.yml`)

The bundled `.github/workflows/build-and-deploy.yml` workflow runs on pushes to `main`, `dev`, and `v*` tags:

1. **Test**: runs `ruff check` and `pytest`.
2. **Build**: builds native `linux/amd64` and `linux/arm64` Docker images and pushes a merged multi-arch manifest to `ghcr.io/<owner>/<repo>` with tags:
   - `main` → `:latest`, `:sha-<full>`, `:sha-<short>`
   - `dev` → `:dev`, `:sha-<full>`, `:sha-<short>`
   - `v*` tags → `:<tag>` (retags the existing `sha-<full>` manifest without rebuilding when available)
3. **Restricted SSH Deploy** (`deploy` on `main` in the `production` environment, `deploy-staging` on `dev`): connects via OpenSSH as the restricted `wowsdeploy` user without sending a remote command. The server's `authorized_keys` forces `sudo -n /usr/local/sbin/wows-deploy prod` (prod key) or `sudo -n /usr/local/sbin/wows-deploy staging` (staging key) to pull, restart, and health-check the fixed Compose directory.

### Configuring or Disabling SSH Deploy in a Fork

- **To disable SSH deploy** (while still building your fork's GHCR images): leave the `VPS_*` secrets/variables unset. Both `deploy` and `deploy-staging` detect missing configuration and skip cleanly without failing the workflow.
- **To enable SSH deploy on your own server**:
  1. Set `IMAGE=ghcr.io/<your-github-username>/yuyuko-discord` in your server's `.env` (lowercased).
  2. Follow [deploy/server/README.md](../deploy/server/README.md) to provision the locked `wowsdeploy` user, install the root-owned `/usr/local/sbin/wows-deploy` script (with your Compose paths) and `/etc/sudoers.d/wowsdeploy`, and configure `~wowsdeploy/.ssh/authorized_keys` with separate forced-command keys for `prod` and `staging`.
  3. Configure these GitHub Actions settings in **Settings → Secrets and variables → Actions**:
     - Repository variable `VPS_DEPLOY_USER`: `wowsdeploy`
     - Repository secrets:
       - `VPS_HOST`: server hostname or IP
       - `VPS_PORT`: SSH port (optional; defaults to `22`)
       - `VPS_KNOWN_HOSTS`: output of `ssh-keyscan -p <port> <host>` (strict host key checking is enforced)
       - `VPS_DEPLOY_KEY_STAGING`: private SSH key forced to `wows-deploy staging` (used by `dev`)
     - **`production` environment secret** (**Settings → Environments → `production`**):
       - `VPS_DEPLOY_KEY_PROD`: private SSH key forced to `wows-deploy prod` (used only by `main`)
- **Fork note on hardcoded staging URL**: `.github/workflows/build-windows-client.yml` currently hardcodes `https://wows-dev.edwardcheng.net` for `dev`-branch Windows client builds. Forks that build dev desktop clients should replace that URL in `build-windows-client.yml` with their own staging origin (or a repository variable).

---

## Optional Staging Model (API-Only Replica on Shared DB)

If you want a staging endpoint running the `:dev` branch against real data without running a second Discord bot or duplicating polling traffic, run a second container as an **API-only replica** sharing the production `/data` directory:

```yaml
services:
  wows-discord-bot-staging:
    image: ${IMAGE:-ghcr.io/ec061/yuyuko-discord}:dev
    container_name: wows-discord-bot-staging
    restart: unless-stopped
    init: true
    shm_size: "512m"
    mem_limit: "1536m"
    security_opt:
      - no-new-privileges:true
    ports:
      - "127.0.0.1:18086:8080"
    environment:
      DISCORD_ENABLED: "false"
      WORKERS_ENABLED: "false"
      API_ENABLED: "true"
      API_PUBLIC_URL: https://staging.example.com
      WG_AUTH_ORIGIN: "staging"
      WG_AUTH_MAINTENANCE_ENABLED: "false"
      # Share the same JWT_SECRET, WG_APPLICATION_ID, and OAuth/SMTP settings as production
      # (Use a separate stg-k1:... WG_TOKEN_KEYS keyring for staging!)
      DATA_DIR: /data
      DB_PATH: /data/wows_bot.db
    volumes:
      - /path/to/prod/data:/data
```

### Rules & Trade-Offs

- **Shared workers**: Staging serves HTTP and WebSocket API requests only (`DISCORD_ENABLED=false`, `WORKERS_ENABLED=false`). Background jobs enqueued by staging routes into the shared SQLite Honker queues (for example, `wows_postgame` or `wows_poll`) are picked up and executed by production's workers. This includes AI post-game reviews (`wows_ai_summary`): staging claims the review row and enqueues the job in one transaction, production's worker generates it, and both replicas read the same saved review (reviews are not scoped by `WG_AUTH_ORIGIN`). Staging clients see the result by polling, not by a WebSocket push.
- **Additive migrations only**: Because production (`:latest`) and staging (`:dev`) open the exact same SQLite database simultaneously, all schema migrations in `src/wows_bot/db/schema.py` **must be additive and backward-compatible** (e.g., new tables or nullable/defaulted columns). Never drop or rename columns in place while production still runs older code.
- **Per-process memory trade-offs**:
  - `EventBus` is in-process, so WebSocket clients connected to staging receive events generated inside staging (such as `radar.stage1`, `radar.player_resolved`, `radar.completed`, and replay uploads handled by staging), but do **not** receive push events emitted by production's background workers (`postgame.updated` from `wows_postgame` polling or `feed.new_match`); clients still see updated state on refresh/poll.
  - Rate-limit counters, ephemeral WebSocket tickets, and in-flight OAuth states are stored in process memory, so each replica keeps its own OAuth callback and WebSocket ticket flow (always point staging's `API_PUBLIC_URL` and OAuth redirect URI to staging's own domain).

---

## Example: Maintainer's 1Panel Setup

> This section is a concrete example of one host setup using [1Panel](https://1panel.cn/) on an ARM64 Linux VPS. None of the steps below are required if you use plain Docker Compose + nginx or Caddy.

1. **Production stack**: In **1Panel → Containers → Compose → Create Compose**, paste `docker-compose.yml` (setting `IMAGE=ghcr.io/ec061/yuyuko-discord`, `IMAGE_TAG=latest`, and configuring secrets in 1Panel's environment variables UI). Bind the API to `127.0.0.1:18085`.
2. **Reverse proxy**: In **1Panel → Websites**, create an HTTPS reverse proxy pointing to `http://127.0.0.1:18085` with OpenResty WebSocket upgrade headers enabled for `/api/v1/ws` and `client_max_body_size 10m;`.
3. **Optional staging stack**: Create a second Compose project named `wows-discord-bot-staging` (matching `STAGING_DIR` in `/usr/local/sbin/wows-deploy`) using `IMAGE_TAG=dev`, `DISCORD_ENABLED=false`, `WORKERS_ENABLED=false`, host port `127.0.0.1:18086`, and mounting production's `./data` directory to `/data`. Create a separate HTTPS site proxying to `http://127.0.0.1:18086`.
4. **CI deploy**: Provision the restricted `wowsdeploy` user and `/usr/local/sbin/wows-deploy` script per [deploy/server/README.md](../deploy/server/README.md), pointing `PROD_DIR` and `STAGING_DIR` at the 1Panel Compose directories. Pushes to `main` trigger `wows-deploy prod`; pushes to `dev` trigger `wows-deploy staging` and verify `http://127.0.0.1:18086/healthz`.
