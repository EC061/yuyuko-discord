# Documentation

Detailed guides for running, configuring, forking, and developing **WoWS Stats Police (水表警察)**.

| Guide | What it covers |
| --- | --- |
| [Architecture](architecture.md) | System components, SQLite WAL + Honker queues, EventBus/WebSockets, Playwright renderer, live radar & replay pipelines, and desktop client internals |
| [Configuration](configuration.md) | Every environment variable from `src/wows_bot/config.py` and `docker-compose.yml`, grouped by subsystem with required markers |
| [Deployment](deployment.md) | Self-hosting with Docker Compose, nginx/Caddy reverse proxy configs, backups, upgrades, `/healthz`, GitHub Actions SSH deploy, and optional API-only staging |
| [Desktop Client](desktop-client.md) | Building the Tauri 2 Windows app, `WOWS_DEFAULT_SERVER_URL`, in-app server URL switching, updater signing keys, and Windows CI secrets |
| [Development](development.md) | Local Python/Node/Rust setup, test commands, `dev` → `main` branch model, additive schema migrations, `wows-constants`, and CI workflows |
| [Security](security.md) | Account approval & admin trust model, verification boundaries, secrets hygiene, and reporting vulnerabilities |

Looking for the quick start? Return to the [README](../README.md).
