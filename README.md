# Modular Remote Deployment & Incremental File Synchronization Tool

A lightweight, secure CI/CD-style deployment and synchronization system built in Python for developers deploying from a local development machine (including Windows 11 PowerShell/CMD) to a remote Linux VPS.

It synchronizes project source code incrementally using **rsync over SSH**, maintains local and remote SHA-256 manifests, manages atomic `.env-production` to `.env` transfers with restrictive `0600` permissions, and prepares remote hosts for manual Docker service orchestration.

---

## Key Features

- **Cross-Platform Path Conversion**: Seamlessly handles Windows drive letters (`E:\path` -> `/e/path`) and paths with spaces to eliminate rsync/SSH colon collisions.
- **Incremental & Checksum-Based**: Uses `rsync -avz --checksum --partial` to transfer only modified or new bytes. Repeated syncs are fully idempotent.
- **Deployment State & Manifest**: Tracks file hashes and deployment states across runs (`.deploy/state/<project>.json`).
- **Resilient Interruption Recovery**: Safely resumes partially interrupted uploads without re-uploading completed files.
- **Persistent SSH Tunnel Reuse**: Opens a single local port-forward tunnel (`ssh -N -L`) per command (`check`, `sync`, `verify`) when `use_tunnel: true` (default), routing all SSH and `rsync` operations over one external TCP connection while preserving `StrictHostKeyChecking` via `HostKeyAlias`.
- **Transient Error Retries & Windows Compatibility**: Automatically retries transient SSH/`rsync` network errors with exponential backoff (`2s`, `4s`) and prefers Git's `ssh.exe` alongside `rsync.exe` on Windows to avoid MSYS2/OpenSSH ACL mismatches.
- **Safe Environment Mapping**: Automatically copies local `.env-production` to remote `.env`, creates timestamped backups of existing `.env` files, and applies `chmod 0600`. Local `.env` and `.env.local` files are strictly excluded from upload.
- **Non-Destructive by Default**: Never deletes remote files unless explicitly requested via `--delete` with user confirmation.
- **Strict Host Key & Credential Safety**: Never disables SSH host key checking; credentials are only loaded via environment variables or SSH agent.

---

## Prerequisites & Installation

### 1. Requirements
- **Python 3.10+** (Python 3.12 recommended)
- **OpenSSH Client** (native in Windows 10/11: `ssh -V`)
- **rsync** (`rsync 3.0+`)

### 2. Quick Setup
Install the Python dependencies in your virtual environment:

```powershell
# Using pip
pip install click pydantic pyyaml pytest

# Or install editable CLI package
pip install -e .
```

---

## Configuration (`deploy.yaml`)

Copy `deploy.yaml.example` to `deploy.yaml`:

```powershell
cp deploy.yaml.example deploy.yaml
```

Example configuration structure:

```yaml
server:
  host: "${DEPLOY_HOST:-your-vps-ip}"
  port: 22
  username: "${DEPLOY_USER:-deploy}"
  connect_timeout: 15
  strict_host_key_checking: true
  use_tunnel: true
  # known_hosts_file: "~/.ssh/known_hosts"
  authentication:
    method: "ssh-key"  # Options: ssh-key, agent, password
    private_key: "~/.ssh/id_ed25519"
    passphrase_env: "DEPLOY_SSH_PASSPHRASE"
    password_env: "DEPLOY_SSH_PASSWORD"

global_exclusions:
  - "*.tmp"
  - "*.swp"
  - ".idea/"
  - ".vscode/"

projects:
  - name: "web-app"
    source: "C:/projects/my workspace/web-app"
    destination: "/opt/apps/web-app"
    production_env: ".env-production"
    backup_env: true
    exclusions:
      - "graphify-out/"
      - "research/"

  - name: "api-service"
    source: "C:/projects/my workspace/api-service"
    destination: "/opt/apps/api-service"
    production_env: ".env-production"
    backup_env: true
    exclusions:
      - "graphify-out/"
      - "data/"
      - "research/"
```

### SSH Key Setup
1. Generate an Ed25519 key pair on your local workstation if you haven't already:
   ```powershell
   ssh-keygen -t ed25519 -C "deploy@example.com"
   ```
2. Copy the public key to your VPS:
   ```powershell
   type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh deploy@your-vps-ip "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
   ```
3. Test your SSH connection:
   ```powershell
   ssh -i ~/.ssh/id_ed25519 deploy@your-vps-ip
   ```

---

## CLI Usage & Operations

You can run commands using `deploy`, `python -m deploy`, or the provided launchers (`.\deploy.ps1` for PowerShell or `./deploy.sh` for Bash).

Global options:
- `--config, -c PATH`: Path to deployment YAML configuration file (default: `deploy.yaml`).
- `--version`: Show the CLI version and exit.
- `-h, --help`: Show command help.

### 1. Pre-Flight Connectivity Check
Validates SSH connection, authentication, and ensures remote project directories exist (`mkdir -p`):
```powershell
.\deploy.ps1 check
```

### 2. List Configured Projects
Displays local sources, remote destinations, and production environment file availability:
```powershell
.\deploy.ps1 list
```

### 3. Plan Deployment (Dry-Run Preview)
Inspects source files, excludes caches/secrets, and displays exactly which files will be transferred and total bytes:
```powershell
# Plan a single project
.\deploy.ps1 plan web-app

# Plan all configured projects
.\deploy.ps1 plan --all
```

### 4. Incremental File Synchronization
Uploads new or modified files over rsync with checksum verification:
```powershell
# Sync a single project
.\deploy.ps1 sync web-app

# Sync all projects
.\deploy.ps1 sync --all

# Sync with remote deletion (removes obsolete remote files with confirmation)
.\deploy.ps1 sync web-app --delete

# Non-interactive confirmation with --delete
.\deploy.ps1 sync web-app --delete -y
```

### 5. Deployment State & History
Displays the status of the last deployment, timestamp, tracked file count, and any pending files:
```powershell
.\deploy.ps1 status web-app
```

### 6. Resume Interrupted Deployment
Recovers an interrupted deployment session, validating already-transferred files and uploading the remaining files:
```powershell
.\deploy.ps1 resume web-app
```

### 7. Integrity Audit & Verification
Calculates remote checksums and verifies them against the local manifest:
```powershell
.\deploy.ps1 verify web-app
```

---

## File Filtering & Exclusions

The tool automatically applies default exclusions across all projects:
- Version control: `.git/`, `.github/`
- Node dependencies: `node_modules/`
- Next.js / frontend builds: `.next/`
- Python caches & venvs: `__pycache__/`, `*.pyc`, `.pytest_cache/`, `.venv/`, `venv/`
- Test suites & coverage: `test/`, `tests/`, `__tests__/`, `coverage/`
- Logs & OS files: `*.log`, `.DS_Store`, `Thumbs.db`
- Editor / IDE files: `.idea/`, `.vscode/`
- Local development secrets: `.env`, `.env.local`, `.env.development`

Projects can also define per-project `exclusions` and `inclusions` in `deploy.yaml`.

Always included:
- `Dockerfile` and `Dockerfile.*`
- `docker-compose.yml` and `docker-compose.*.yml`
- Lockfiles (`package-lock.json`, `poetry.lock`, `requirements.txt`)
- Application source code, migrations, assets, and configs.

---

## Production Environment File Handling

When deploying a project:
1. The tool searches for local `<source>/.env-production`.
2. For each configured `env_targets` path (default: `[".env"]`), it ensures the remote parent directory exists and, if `backup_env: true` and the target already exists, creates a timestamped backup (`<target>.bak.YYYYMMDD_HHMMSS`).
3. The content is streamed to a temporary file (`<target>.tmp.<uuid>`).
4. Permissions are strictly set: `chmod 0600 <target>.tmp.<uuid>`.
5. The temporary file is atomically moved (`mv -f`) to `<destination>/<target>`.
6. File contents are masked from console outputs and logs.

---

## Manual Docker Operations on VPS

Once files are synchronized, connect to your VPS to build and start services manually:

```bash
# 1. SSH into the server
ssh deploy@your-vps-ip

# 2. Navigate to the project directory
cd /opt/apps/web-app

# 3. Inspect status
docker compose ps

# 4. Build or update containers
docker compose build

# 5. Start services in the background
docker compose up -d

# 6. Check logs
docker compose logs -f --tail=100
```

---

## Running Automated Tests

Run the full pytest test suite (36 tests covering config, filters, ssh, manifest, sync, env, and CLI):

```powershell
python -m pytest tests/ -v
```

