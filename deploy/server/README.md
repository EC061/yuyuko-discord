# Restricted SSH Deploy Setup (`wowsdeploy`)

This directory contains the server-side script and configuration used by [`.github/workflows/build-and-deploy.yml`](../../.github/workflows/build-and-deploy.yml) to deploy the production and staging Docker Compose stacks over SSH without granting CI a general shell or passwordless `sudo`.

## Why This Design

- **No interactive shell and no general `sudo`**: the dedicated `wowsdeploy` account has a locked password and can only run two exact root-owned commands (`/usr/local/sbin/wows-deploy prod` and `/usr/local/sbin/wows-deploy staging`) via `sudoers`. Every SSH key in `authorized_keys` uses `restrict,command="..."` to disable port/agent/X11 forwarding and PTY allocation and ignore any client-supplied command.
- **Branch/environment blast-radius isolation**: production and staging use separate SSH keypairs. The staging key (`VPS_DEPLOY_KEY_STAGING`) is available to `dev` pushes and is forced to run `wows-deploy staging`, so `dev` pushes can only redeploy staging. The production key (`VPS_DEPLOY_KEY_PROD`) lives inside the GitHub `production` environment and is only accessible to `main` deploys.

## Server Setup Steps

Run the following as `root` (or with `sudo`) on the target VPS.

### 1. Create the `wowsdeploy` user and lock its password

```bash
sudo useradd -m -s /bin/bash wowsdeploy
sudo passwd -l wowsdeploy
```

### 2. Install the deploy script and customize paths

Copy [`wows-deploy`](./wows-deploy) to `/usr/local/sbin/wows-deploy` owned by `root:root` with mode `0755`, then edit the directory and port variables at the top of the script (`PROD_DIR`, `STAGING_DIR`, `LEGACY_DIR`, `STAGING_PORT`) to match your server layout:

```bash
sudo install -o root -g root -m 0755 deploy/server/wows-deploy /usr/local/sbin/wows-deploy
sudo "${EDITOR:-vi}" /usr/local/sbin/wows-deploy
```

### 3. Install and validate the `sudoers` rule

Install [`sudoers.wowsdeploy`](./sudoers.wowsdeploy) at `/etc/sudoers.d/wowsdeploy` with mode `0440` and validate it with `visudo -cf`:

```bash
sudo install -o root -g root -m 0440 deploy/server/sudoers.wowsdeploy /etc/sudoers.d/wowsdeploy
sudo visudo -cf /etc/sudoers.d/wowsdeploy
```

### 4. Generate two SSH keypairs and configure `authorized_keys`

Generate one `ed25519` keypair for production and one for staging (without passphrases):

```bash
ssh-keygen -t ed25519 -N "" -C "github-actions-wows-prod" -f ./wows_prod_ed25519
ssh-keygen -t ed25519 -N "" -C "github-actions-wows-staging" -f ./wows_staging_ed25519
```

Install `~wowsdeploy/.ssh/authorized_keys` based on [`authorized_keys.example`](./authorized_keys.example), replacing `<PUBKEY>` with the corresponding public keys, and enforce strict permissions (`0700` on `.ssh`, `0600` on `authorized_keys`):

```bash
sudo install -d -o wowsdeploy -g wowsdeploy -m 0700 /home/wowsdeploy/.ssh
sudo install -o wowsdeploy -g wowsdeploy -m 0600 deploy/server/authorized_keys.example /home/wowsdeploy/.ssh/authorized_keys
sudo "${EDITOR:-vi}" /home/wowsdeploy/.ssh/authorized_keys
```

### 5. Configure GitHub Actions Secrets and Variables

In your GitHub repository (**Settings → Secrets and variables → Actions**):

- **Repository variables**:
  - `VPS_DEPLOY_USER` = `wowsdeploy`
- **Repository secrets**:
  - `VPS_HOST` — server IP or hostname
  - `VPS_PORT` — SSH port (optional; defaults to `22`)
  - `VPS_KNOWN_HOSTS` — pinned server host key(s) (e.g. from `ssh-keyscan -p <port> <host>`)
  - `VPS_DEPLOY_KEY_STAGING` — private key matching the staging entry in `authorized_keys`
- **`production` environment secret** (**Settings → Environments → `production`**, restricted to `main`):
  - `VPS_DEPLOY_KEY_PROD` — private key matching the prod entry in `authorized_keys`

Delete the temporary local private key files once stored in GitHub Secrets.
