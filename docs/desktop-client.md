# Desktop Client Guide

The Windows desktop client (`desktop/`) is a **Tauri 2 + React + TypeScript** application with a Rust core for OS keyring token storage (`auth_vault.rs`), WoWS installation detection and replay watching (`wows.rs`), `.wowsreplay` decryption (`replay_results.rs`), and signed in-app auto-updates.

See also: [Architecture](architecture.md) · [Deployment](deployment.md) · [Development](development.md)

## Pointing the App at Your Own Server (In-App Setting)

You do **not** have to rebuild the desktop client to use your own backend. Any prebuilt installer can connect to a self-hosted server:

1. **Before signing in**: on the login screen, click the server URL configuration control, enter your server's `https://` origin (e.g., `https://stats.example.com`), and save. The client fetches `/api/v1/meta` immediately to verify connectivity and registration mode.
2. **After signing in**: open **Settings → WoWS Path & Connection**, update **Server URL**, and click **Save & Sign Out**. Switching servers revokes the old server's refresh token, clears cached tokens, and persists the new origin in the Windows Credential Manager.

**Allowed URL rules** (enforced in `desktop/src-tauri/src/auth_vault.rs`):
- Production servers must use clean `https://` origins (no paths, query strings, or credentials in the URL).
- Plain `http://` is permitted **only** for `http://127.0.0.1` and `http://localhost` during local development.

---

## Building Locally (Windows)

### Prerequisites

- **Windows 10/11 (x64)** with Microsoft Edge WebView2 Runtime (the NSIS installer also bundles the WebView2 download bootstrapper)
- **Visual Studio Build Tools** with the *Desktop development with C++* workload (MSVC linker & Windows SDK)
- **Node.js 22+** (e.g. via `nvm-windows` or `fnm`)
- **Rust toolchain** matching `desktop/src-tauri/rust-toolchain.toml` (`rustup` automatically selects the pinned version)

### Build Commands

```powershell
cd desktop
npm ci

# Run frontend tests and production typecheck/bundle
npm test
npm run build

# Run Rust unit tests
cd src-tauri
cargo test
cd ..

# Build the Windows NSIS installer (.exe)
$env:WOWS_DEFAULT_SERVER_URL = "https://stats.example.com"
npx tauri build --bundles nsis
```

The installer is written to `desktop/src-tauri/target/release/bundle/nsis/`.

### Build-Time Environment Variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `WOWS_DEFAULT_SERVER_URL` | `http://127.0.0.1:8080` | Baked into the Rust binary via `option_env!` as the initial server URL when no custom URL is saved in the OS Credential Manager. |
| `WOWS_KEYRING_SERVICE` | `com.ec061.wowsstatspolice` | Windows Credential Manager service key. CI overrides this to `com.ec061.wowsstatspolice.dev` for side-by-side Dev installs so prod and dev tokens never collide. |

---

## Auto-Updater & Forking for Your Own Releases

The desktop app uses `@tauri-apps/plugin-updater` (`tauri_plugin_updater`). At runtime (`desktop/src/lib/updater.ts`), it checks the configured `latest.json` endpoint 3 seconds after startup and every 10 minutes thereafter, verifies the minisign signature (`requireSignedVersion: true`), and installs updates quietly via NSIS (`installMode: "quiet"`).

**If you fork this repository and publish your own Windows releases, you MUST replace the upstream updater endpoint and public signing key.** Otherwise your users will receive updates from (or fail signature checks against) the upstream repository.

### 1. Generate Your Own Tauri Signing Key Pair

From `desktop/`:

```bash
npx tauri signer generate -w ~/.tauri/wows-stats-police.key
```

This creates:
- A **private key** (`~/.tauri/wows-stats-police.key`) — keep strictly secret; store in GitHub Actions secrets.
- A **public key** (`~/.tauri/wows-stats-police.key.pub`) — safe to commit and store in `tauri.conf.json` / `TAURI_UPDATER_PUBKEY`.

### 2. Update `desktop/src-tauri/tauri.conf.json`

Edit `desktop/src-tauri/tauri.conf.json` in your fork:

```json
{
  "productName": "WoWS Stats Police",
  "identifier": "com.yourorg.wowsstatspolice",
  "plugins": {
    "updater": {
      "pubkey": "<paste contents of your .key.pub file>",
      "requireSignedVersion": true,
      "endpoints": [
        "https://github.com/<your-user>/<your-repo>/releases/latest/download/latest.json"
      ],
      "windows": {
        "installMode": "quiet"
      }
    }
  }
}
```

> **Note:** Changing `identifier` changes the Windows app data / window-state directory and avoids colliding with upstream installations if both are installed on the same machine.

### 3. Configure GitHub Actions Secrets & Variables

`.github/workflows/build-windows-client.yml` handles three build modes:
- **Push to `main`** (or manual `workflow_dispatch` on `main`): runs frontend & Rust tests, auto-increments the semantic version (or uses a bumped `desktop/package.json` version), signs the NSIS installer, and publishes a GitHub Release (`vX.Y.Z`) with `latest.json`.
- **Push to `dev`** (when `desktop/` or the workflow changed): builds a signed **side-by-side Dev pre-release** under the rolling `desktop-dev` release tag (`WoWS Stats Police Dev`, separate identifier and keyring service) with its own `latest.json`.
- **Manual unsigned build** (`workflow_dispatch` with `publish_release=false`): produces an unsigned Dev installer as a workflow artifact only.

Configure these in **Settings → Secrets and variables → Actions** on your fork:

| Name | Type | Required for | Description |
| --- | --- | --- | --- |
| `TAURI_SIGNING_PRIVATE_KEY` | **Secret** | Signed `main` releases (and `dev` during rollover) | Full contents of the production private signing key file. |
| `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` | **Secret** | Signed `main` releases (if encrypted) | Password used when generating the production signing key (leave empty if generated without a password). |
| `TAURI_UPDATER_PUBKEY` | **Variable** (or Secret) | Signed `main` releases | Base64 public key from the production `.key.pub`. Injected into `tauri.conf.json` during `main` release builds. |
| `TAURI_DEV_SIGNING_PRIVATE_KEY` | **Secret** | Signed `dev` pre-releases (`DEV_SIGNING_STAGE=done`) | Separate private signing key used exclusively for `desktop-dev` builds. |
| `TAURI_DEV_SIGNING_PRIVATE_KEY_PASSWORD` | **Secret** | Signed `dev` pre-releases (if encrypted) | Password for `TAURI_DEV_SIGNING_PRIVATE_KEY`. |
| `TAURI_DEV_UPDATER_PUBKEY` | **Variable** | Signed `dev` pre-releases (`transition` / `done`) | Base64 public key matching `TAURI_DEV_SIGNING_PRIVATE_KEY`. Embedded into `dev` builds when `DEV_SIGNING_STAGE` is `transition` or `done`. |
| `DEV_SIGNING_STAGE` | **Variable** | Dev signing key rollover | Controls the two-step rollover in `release-dev`: `transition` or `done` (see below). |
| `WOWS_DEFAULT_SERVER_URL` | **Variable** | `main` & manual builds | Default `https://` backend URL baked into production Windows installers (e.g. `https://stats.example.com`). |

#### Dev Signing Key Rollover (`DEV_SIGNING_STAGE`)

To isolate `dev` builds from the production release signing key without breaking auto-updates for already-installed dev clients, `release-dev` uses a two-step rollover controlled by repository variable `DEV_SIGNING_STAGE`:

1. **`transition`**: `release-dev` still signs the update artifacts with the release key (`TAURI_SIGNING_PRIVATE_KEY`), while embedding the new dev public key (`TAURI_DEV_UPDATER_PUBKEY`) in `tauri.conf.json`. Existing dev installs verify this bridge update against the old release pubkey and install a build that now trusts the dev key.
2. **`done`**: `release-dev` both embeds `TAURI_DEV_UPDATER_PUBKEY` and signs artifacts with `TAURI_DEV_SIGNING_PRIVATE_KEY` / `TAURI_DEV_SIGNING_PRIVATE_KEY_PASSWORD`.

When `DEV_SIGNING_STAGE` is unset (or any other value), `release-dev` falls back to `TAURI_UPDATER_PUBKEY` and `TAURI_SIGNING_PRIVATE_KEY`. Once `done` is proven, a follow-up removes the release-key reference from `dev` jobs entirely; `release-windows` on `main` always uses the production release key.

**Fork note for `dev` builds:** `.github/workflows/build-windows-client.yml` currently hardcodes `https://wows-dev.edwardcheng.net` for `dev`-branch builds and `com.ec061.wowsstatspolice.dev` as the dev identifier/keyring service. Update those strings in your fork's workflow if you deploy your own staging server and dev installers.
