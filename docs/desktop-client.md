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
- **Push to `dev`** (when `desktop/` or the workflow changed) or **manual `workflow_dispatch` on `dev`**: builds a signed **side-by-side Dev pre-release** under the rolling `desktop-dev` release tag (`WoWS Stats Police Dev`, separate identifier and keyring service) with its own `latest.json`. Dev versions use `<next-base>-dev.<n>` (for example `0.0.7-dev.0`, `0.0.7-dev.1`, …), where `<n>` is incremented from the currently published `desktop-dev` `latest.json` and restarts at `0` for each new base version.
- **Manual unsigned build** (`workflow_dispatch` with `publish_release=false`): produces an unsigned Dev installer as a workflow artifact only.

Configure `main` signing keys in **Settings → Environments → `production`** and `dev` signing keys (plus shared variables) at the repository level in **Settings → Secrets and variables → Actions**:

| Name | Type | Scope | Required for | Description |
| --- | --- | --- | --- | --- |
| `TAURI_SIGNING_PRIVATE_KEY` | **Secret** | `production` environment | Signed `main` releases | Full contents of the production private signing key file. |
| `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` | **Secret** | `production` environment | Signed `main` releases (if encrypted) | Password used when generating the production signing key (leave empty if generated without a password). |
| `TAURI_UPDATER_PUBKEY` | **Variable** | `production` environment | Signed `main` releases | Base64 public key from the production `.key.pub`. Injected into `tauri.conf.json` during `main` release builds. |
| `TAURI_DEV_SIGNING_PRIVATE_KEY` | **Secret** | Repository | Signed `dev` pre-releases | Separate private signing key used exclusively for `desktop-dev` builds. |
| `TAURI_DEV_SIGNING_PRIVATE_KEY_PASSWORD` | **Secret** | Repository | Signed `dev` pre-releases (if encrypted) | Password for `TAURI_DEV_SIGNING_PRIVATE_KEY`. |
| `TAURI_DEV_UPDATER_PUBKEY` | **Variable** | Repository | Signed `dev` pre-releases | Base64 public key matching `TAURI_DEV_SIGNING_PRIVATE_KEY`. Embedded into `dev` builds. |
| `WOWS_DEFAULT_SERVER_URL` | **Variable** | Repository | `main` & manual builds | Default `https://` backend URL baked into production Windows installers (e.g. `https://stats.example.com`). |

The `main` channel's signing secrets (`TAURI_SIGNING_PRIVATE_KEY` / `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`) and pubkey variable (`TAURI_UPDATER_PUBKEY`) belong in the `production` GitHub environment. The `dev` channel uses the repository-level secrets (`TAURI_DEV_SIGNING_PRIVATE_KEY` / `TAURI_DEV_SIGNING_PRIVATE_KEY_PASSWORD`) and variable (`TAURI_DEV_UPDATER_PUBKEY`).

### Rotating a signing key

The workflow embeds the public key from the channel's pubkey variable and signs the update bundle with the channel's private key secret separately, so rotating a signing key requires no workflow edits:

1. **Generate the new keypair and update the pubkey variable:** generate a new Tauri signing keypair (see Step 1 above), keep an offline backup of the private key and its password (never store them only in GitHub), and set the channel's pubkey variable (`TAURI_UPDATER_PUBKEY` in the `production` environment for `main`, or repo-level `TAURI_DEV_UPDATER_PUBKEY` for `dev`) to the new public key.
2. **Ship one bridge build:** build and publish one release on that channel. It is still signed with the old private key—so already-installed clients verify and accept it—while embedding the new public key for future updates.
3. **Swap the signing secret:** once clients have updated to that build, replace the channel's signing private key secret (and password secret, if used) with the new key (`TAURI_SIGNING_PRIVATE_KEY` / `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` in `production` for `main`, or repo-level `TAURI_DEV_SIGNING_PRIVATE_KEY` / `TAURI_DEV_SIGNING_PRIVATE_KEY_PASSWORD` for `dev`).
4. **Ship the next build:** the next build is signed with the new private key and verified against the new public key embedded in step 2.

A `dev` build can be started manually without pushing changes to `desktop/`:

```bash
gh workflow run build-windows-client.yml --ref dev
```

**Fork note for `dev` builds:** `.github/workflows/build-windows-client.yml` currently hardcodes `https://wows-dev.edwardcheng.net` for `dev`-branch builds and `com.ec061.wowsstatspolice.dev` as the dev identifier/keyring service. Update those strings in your fork's workflow if you deploy your own staging server and dev installers.
