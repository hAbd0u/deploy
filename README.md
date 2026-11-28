# Modular Remote Deployment & Incremental File Synchronization Tool

[![Status](https://img.shields.io/badge/Status-Production%20Ready-emerald?style=flat-square)](#1-project-overview)
[![Python](https://img.shields.io/badge/Python-3.10%20%7C%203.12-3776AB?style=flat-square&logo=python&logoColor=white)](#prerequisites)
[![Tests](https://img.shields.io/badge/Tests-38%20Passing%20(100%25)-brightgreen?style=flat-square)](#9-testing)
[![Transport](https://img.shields.io/badge/Transport-rsync%20over%20SSH-blue?style=flat-square)](#3-architecture)
[![Tunneling](https://img.shields.io/badge/Tunneling-Single--TCP%20Reuse-purple?style=flat-square)](#3-architecture)
[![Security](https://img.shields.io/badge/Security-StrictHostKeyChecking-orange?style=flat-square)](#security--resilience-guarantees)

A lightweight, secure, CI/CD-style remote deployment and incremental file synchronization CLI built in Python for deploying multi-project repositories from a local workstation (including Windows 11 PowerShell / Git Bash) to a remote Linux VPS.

Engineered around **checksum-verified `rsync` over SSH**, a **persistent single-TCP SSH tunnel (`use_tunnel`)**, **exponential-backoff retries**, and **atomic multi-target `.env` installation**, the tool provides deterministic, idempotent, and non-destructive code delivery with local SHA-256 manifest tracking and zero plaintext credential storage.

---

## Table of Contents

1. [Project Overview](#1-project-overview)
   - [Purpose & Scope](#purpose--scope)
   - [Key Capabilities](#key-capabilities)
   - [Target Users & Operators](#target-users--operators)
2. [Repository Structure](#2-repository-structure)
   - [Directory Hierarchy](#directory-hierarchy)
   - [Module Responsibilities](#module-responsibilities)
3. [Architecture](#3-architecture)
   - [High-Level Architectural Topology](#high-level-architectural-topology)
   - [System Architecture Diagram](#system-architecture-diagram)
   - [Security & Resilience Guarantees](#security--resilience-guarantees)
4. [End-to-End Sync & Deployment Flow](#4-end-to-end-sync--deployment-flow)
   - [Sync Lifecycle Sequence Diagram](#sync-lifecycle-sequence-diagram)
   - [Detailed Stage Breakdown](#detailed-stage-breakdown)
5. [Setup and Configuration](#5-setup-and-configuration)
   - [Prerequisites](#prerequisites)
   - [Installation](#installation)
   - [SSH Key Setup](#ssh-key-setup)
   - [Configuration (`deploy.yaml`)](#configuration-deployyaml)
6. [CLI Usage & Operations](#6-cli-usage--operations)
   - [Global Options](#global-options)
   - [Command Reference](#command-reference)
   - [Operational Examples](#operational-examples)
7. [File Filtering & Exclusions](#7-file-filtering--exclusions)
   - [Default Baseline Exclusions](#default-baseline-exclusions)
   - [Always Preserved Files](#always-preserved-files)
   - [Remote Deletion Behavior (`--delete`)](#remote-deletion-behavior---delete)
8. [Production Environment File Handling](#8-production-environment-file-handling)
   - [Multi-Target Atomic Installation (`env_targets`)](#multi-target-atomic-installation-env_targets)
9. [Testing](#9-testing)
   - [Running the Test Suite](#running-the-test-suite)
   - [Test Suite Breakdown](#test-suite-breakdown)
10. [VPS Operations & Troubleshooting](#10-vps-operations--troubleshooting)
    - [Manual Docker Compose Operations on VPS](#manual-docker-compose-operations-on-vps)
    - [Troubleshooting Matrix](#troubleshooting-matrix)

---

## 1. Project Overview

### Purpose & Scope

Deploying containerized applications from a Windows 11 development machine to a Linux VPS introduces recurring friction: Windows drive-letter colon collisions in `rsync`/`ssh`, Windows OpenSSH vs. MSYS2/Git OpenSSH key permission mismatches, accidental leaks of local `.env` secrets or `node_modules/`/`.venv/` directories, and cloud edge firewalls throttling rapid sequential SSH connections.

`modular-deploy` eliminates these failure modes by wrapping OpenSSH and `rsync` in a validated, testable Python CLI that normalizes paths, enforces strict host-key and credential hygiene, reuses a single SSH TCP tunnel per command, and tracks every synchronized file in a local SHA-256 manifest.

### Key Capabilities

| Capability | Technical Mechanism | Benefit |
| :--- | :--- | :--- |
| **Cross-Platform Path Normalization** | Converts Windows drive paths (`E:\path`) to MSYS2/POSIX (`/e/path`) via `to_posix_path()` | Eliminates `rsync`/`ssh` colon-parsing errors and handles paths with spaces cleanly. |
| **Incremental Checksum Sync** | `rsync -avz --partial --checksum` paired with `FileFilter` and `.deploy/cache/<project>.excludes` | Transfers only modified or new bytes; repeated syncs are fast and idempotent. |
| **Persistent SSH Tunnel Reuse** | `SSHClient.start_tunnel()` opens one `ssh -N -L 127.0.0.1:<lport>:127.0.0.1:<port>` per CLI run | Routes `check`, `sync`, `rsync`, `env`, and `verify` over **1** external TCP connection, bypassing edge SYN rate limits. |
| **Host-Key Verification Over Tunnel** | Injects `-o HostKeyAlias=<server.host>` with `StrictHostKeyChecking=yes` | Preserves strict host-key validation even when traffic routes through `127.0.0.1:<lport>`. |
| **Transient Error Retries** | `run_with_ssh_retry()` retries `Connection timed out`, `Connection reset by peer`, etc. (`2s`, `4s` backoff) | Recovers automatically from transient network drops while failing fast on auth or host-key errors. |
| **Windows SSH/rsync Alignment** | `get_ssh_executable()` prefers Git's `ssh.exe` alongside `rsync.exe` on Windows | Avoids Windows OpenSSH ACL rejections (`UNKNOWN\UNKNOWN` SIDs) during `rsync` and SSH calls. |
| **Atomic Multi-Target `.env` Deploy** | Streams local `.env-production` via SSH stdin to `<target>.tmp.<uuid>`, `chmod 0600`, `mv -f` | Supports projects needing multiple `.env` files (e.g., `.env` and `frontend/.env`) with optional `.bak` backups. |
| **State Manifests & Recovery** | JSON state files in `.deploy/state/<project>.json` + `LocalLock` concurrency guard | Enables `plan`, `status`, `resume`, and `verify` audits against SHA-256 hashes. |

### Target Users & Operators

- **Full-Stack & Platform Engineers**: Deploying multi-service Docker Compose stacks (`web-app`, `api-service`, etc.) from Windows or Linux workstations.
- **DevOps Operators**: Auditing remote file integrity (`verify`), previewing diffs (`plan`), and maintaining strict `.env` secret isolation.

---

## 2. Repository Structure

### Directory Hierarchy

```text
deploy/
├── deploy/                     # Core Python package (modular-deploy v1.0.0)
│   ├── __init__.py             # Package version metadata
│   ├── __main__.py             # `python -m deploy` entry point
│   ├── cli.py                  # Click CLI commands (check, list, plan, sync, status, resume, verify)
│   ├── config.py               # Pydantic schemas, env interpolation, DEFAULT_EXCLUSIONS
│   ├── env_manager.py          # Atomic multi-target .env-production -> .env installer
│   ├── filter.py               # FileFilter scanner & rsync exclude-file generator
│   ├── manifest.py             # SHA-256 deployment state & LocalLock manager
│   ├── ssh_client.py           # OpenSSH wrapper, single-tunnel manager, retry engine
│   ├── sync_engine.py          # Plan, incremental rsync sync, and remote hash verification
│   └── utils.py                # POSIX path conversion, SHA-256 hashing, secret masking
├── tests/                      # Automated pytest suite (38 unit tests)
│   ├── conftest.py             # Shared fixtures (sample project & config)
│   ├── test_cli.py             # Click CLI command tests
│   ├── test_config.py          # Schema, env interpolation, and env_targets validation
│   ├── test_env_manager.py     # Single & multi-target .env deployment tests
│   ├── test_filter.py          # Exclusion & inclusion filtering tests
│   ├── test_manifest.py        # Manifest lifecycle and LocalLock tests
│   ├── test_ssh_client.py      # SSH options, tunnel lifecycle, and retry tests
│   ├── test_sync.py            # Plan, mocked rsync sync, verify, and idempotency tests
│   └── test_utils.py           # Path conversion, hashing, and secret sanitization tests
├── .deploy/                    # Local runtime state & temporary rsync exclude caches (gitignored)
├── deploy.ps1                  # PowerShell launcher wrapper
├── deploy.sh                   # Bash launcher wrapper
├── deploy.yaml.example         # Annotated configuration template
├── pyproject.toml              # Package metadata, dependencies, and pytest configuration
└── README.md                   # Documentation
```

### Module Responsibilities

| Module | Primary Class / Functions | Responsibility |
| :--- | :--- | :--- |
| `cli.py` | `cli`, `check_cmd`, `plan_cmd`, `sync_cmd`, `verify_cmd` | Parses CLI flags, manages `SSHClient` tunnel lifecycle, and formats terminal output. |
| `config.py` | `ServerConfig`, `ProjectConfig`, `DeploymentConfig`, `load_config` | Validates `deploy.yaml`, interpolates `${VAR:-default}`, and prohibits plaintext secrets. |
| `ssh_client.py` | `SSHClient`, `run_with_ssh_retry`, `is_transient_ssh_error` | Manages `ssh -N -L` tunneling, backoff retries, `HostKeyAlias`, and remote commands. |
| `sync_engine.py` | `SyncEngine` (`plan_project`, `sync_project`, `verify_project`) | Scans files, invokes `rsync`, triggers `.env` deployment, and updates manifests. |
| `env_manager.py` | `EnvironmentManager` (`deploy_env_file`) | Validates `.env-production`, creates remote `.bak` backups, and atomically installs `env_targets`. |
| `filter.py` | `FileFilter` | Applies baseline, global, and per-project exclusions/inclusions; writes `.excludes` files. |
| `manifest.py` | `DeploymentManifest`, `LocalLock` | Tracks per-file SHA-256 hashes, timestamps, and prevents concurrent syncs per project. |
| `utils.py` | `to_posix_path`, `sha256_file`, `format_bytes`, `sanitize_secrets` | Cross-platform path normalization, hashing, byte formatting, and secret redaction. |

---

## 3. Architecture

### High-Level Architectural Topology

1. **CLI & Configuration Layer (`cli.py`, `config.py`)**:
   - Loads and validates `deploy.yaml` with Pydantic v2 models, substituting `${ENV_VAR:-fallback}` values at runtime.
   - Rejects any plaintext `password` or `passphrase` fields in YAML.
2. **SSH Tunnel & Retry Transport Layer (`ssh_client.py`)**:
   - When `use_tunnel: true` (default) and key/agent auth is used, opens a single `ssh -N -L 127.0.0.1:<local_port>:127.0.0.1:<remote_port>` tunnel at command start and closes it in `finally` / `atexit`.
   - All subsequent SSH commands, `rsync` transfers, and `.env` streams connect to `127.0.0.1:<local_port>` with `-o HostKeyAlias=<server.host>`.
3. **Incremental Sync & Filter Layer (`sync_engine.py`, `filter.py`)**:
   - Combines `DEFAULT_EXCLUSIONS`, `global_exclusions`, and project `exclusions` into `.deploy/cache/<project>.excludes`.
   - Executes `rsync -avz --partial --checksum` over the SSH transport.
4. **Atomic Env & Manifest State Layer (`env_manager.py`, `manifest.py`)**:
   - Streams `.env-production` to each target in `env_targets` via temporary files with `chmod 0600` and atomic `mv -f`.
   - Persists file hashes and session status to `.deploy/state/<project>.json`.

### System Architecture Diagram

```mermaid
flowchart LR
    CLI["CLI (cli.py)<br/>check / plan / sync / verify"] --> CFG["Config Loader (config.py)<br/>Pydantic + Env Interpolation"]
    CLI --> TUN["SSH Tunnel Manager (ssh_client.py)<br/>ssh -N -L 127.0.0.1:lport"]
    CLI --> ENG["Sync Engine (sync_engine.py)"]
    ENG --> FLT["File Filter (filter.py)<br/>Exclusions & Cache"]
    ENG --> MAN["Manifest & Lock (manifest.py)<br/>.deploy/state/*.json"]
    ENG --> ENV["Env Manager (env_manager.py)<br/>Atomic 0600 Multi-Target"]
    TUN -->|"Single External TCP Connection"| VPS["Remote Linux VPS<br/>sshd + rsync + /data/apps"]
    ENG -->|"rsync over 127.0.0.1:lport"| TUN
    ENV -->|"stdin stream over 127.0.0.1:lport"| TUN
```

### Security & Resilience Guarantees

| Control | Implementation |
| :--- | :--- |
| **No Plaintext Secrets in YAML** | `AuthenticationConfig` raises `ValidationError` if `password` or `passphrase` keys appear in `deploy.yaml`. |
| **Strict Host Key Checking** | Defaults to `strict_host_key_checking: true` (`StrictHostKeyChecking=yes`), preserved across tunnels via `HostKeyAlias`. |
| **Secret Redaction** | `sanitize_secrets()` strips environment passwords/passphrases from captured `stdout`, `stderr`, and timeout errors. |
| **Non-Destructive Default** | Remote files are never deleted unless `--delete` is explicitly passed and confirmed (or `-y` is given). |
| **Restrictive `.env` Permissions** | Every remote `.env` target is created as `.tmp.<uuid>`, locked with `chmod 0600`, and atomically moved (`mv -f`). |

---

## 4. End-to-End Sync & Deployment Flow

### Sync Lifecycle Sequence Diagram

```mermaid
sequenceDiagram
    autonumber
    actor Op as Operator
    participant CLI as deploy CLI
    participant Tun as SSHClient Tunnel
    participant Sync as SyncEngine
    participant Env as EnvironmentManager
    participant VPS as Remote VPS

    Op->>CLI: python -m deploy sync <project>
    CLI->>Tun: start_tunnel() [1 external TCP connection]
    Tun->>VPS: ssh -N -L 127.0.0.1:lport:127.0.0.1:port
    VPS-->>Tun: Tunnel ready
    CLI->>Sync: sync_project(project)
    Sync->>Sync: Acquire LocalLock & scan FileFilter
    Sync->>VPS: mkdir -p <destination> (via tunnel)
    Sync->>VPS: rsync -avz --partial --checksum (via tunnel)
    opt .env-production exists
        Sync->>Env: deploy_env_file(project)
        loop For each path in env_targets
            Env->>VPS: Backup existing target (if backup_env: true)
            Env->>VPS: Stream to <target>.tmp.<uuid> via SSH stdin
            Env->>VPS: chmod 0600 && mv -f to <target>
        end
    end
    Sync->>Sync: Update .deploy/state/<project>.json
    CLI->>Tun: close_tunnel()
    CLI-->>Op: Completed + file count + env summary
```

### Detailed Stage Breakdown

1. **Tunnel Initialization**: `start_tunnel()` binds an ephemeral localhost port and establishes a single `BatchMode=yes` SSH port-forward to the VPS, retrying transient connection timeouts with backoff (`2s`, `4s`).
2. **Locking & Scanning**: `LocalLock` prevents overlapping syncs for the same project; `FileFilter` scans the local source directory against merged exclusions.
3. **Directory & Incremental Transfer**: `ensure_remote_directory()` guarantees the destination exists, then `rsync` transfers only changed or missing files using POSIX-normalized paths.
4. **Atomic Env Installation**: Each relative path in `env_targets` (default `[".env"]`) is backed up, streamed, `chmod 0600` locked, and atomically renamed.
5. **Manifest Persistence & Teardown**: Local file hashes (`sha256`) and deployment metadata are saved to `.deploy/state/<project>.json`, and the SSH tunnel is closed cleanly.

---

## 5. Setup and Configuration

### Prerequisites

- **Python 3.10+** (Python 3.12 recommended)
- **OpenSSH Client** (`ssh -V`)
- **rsync 3.0+** (on Windows, Git for Windows includes `rsync.exe` and `ssh.exe` under `C:\Program Files\Git\usr\bin`)

### Installation

```powershell
# Install runtime + dev dependencies
pip install click pydantic pyyaml pytest

# Or install editable CLI package (`deploy` command)
pip install -e .
```

### SSH Key Setup

1. Generate an Ed25519 key pair on your workstation (if you don't have one):
   ```powershell
   ssh-keygen -t ed25519 -C "deploy@example.com"
   ```
2. Authorize the public key on the VPS:
   - **Git Bash / Linux**:
     ```bash
     cat ~/.ssh/id_ed25519.pub | ssh -p 22 deploy@your-vps-ip "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
     ```
   - **PowerShell**:
     ```powershell
     type $env:USERPROFILE\.ssh\id_ed25519.pub | ssh deploy@your-vps-ip "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
     ```
3. Verify host key & key-based login:
   ```bash
   ssh -i ~/.ssh/id_ed25519 deploy@your-vps-ip "which rsync"
   ```

### Configuration (`deploy.yaml`)

Copy [deploy.yaml.example](deploy.yaml.example) to `deploy.yaml`:

```powershell
cp deploy.yaml.example deploy.yaml
```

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
    env_targets:
      - ".env"
      - "frontend/.env"
    backup_env: true
    exclusions:
      - "graphify-out/"
      - "research/"
```

#### Configuration Reference

| Key | Default | Description |
| :--- | :--- | :--- |
| `server.host` / `port` / `username` | `—` / `22` / `—` | Remote VPS SSH endpoint (supports `${VAR:-default}` interpolation). |
| `server.connect_timeout` | `15` | SSH connection timeout in seconds (`1`–`300`). |
| `server.strict_host_key_checking` | `true` | Enforces `StrictHostKeyChecking=yes` when `true` (`ask` when `false`). |
| `server.use_tunnel` | `true` | Reuses one `ssh -N -L` tunnel across all operations in a CLI command. |
| `server.known_hosts_file` | `None` | Optional custom `UserKnownHostsFile` path. |
| `server.authentication.method` | `"ssh-key"` | One of `ssh-key`, `agent`, or `password` (via env vars only). |
| `projects[].production_env` | `".env-production"` | Local production env filename inside `source`. |
| `projects[].env_targets` | `[".env"]` | Relative remote destination path(s) where `production_env` is installed. |
| `projects[].backup_env` | `true` | Creates timestamped `.bak` backups on the VPS before overwriting env targets. |
| `projects[].exclusions` / `inclusions` | `[]` | Per-project `rsync` filter rules merged with `DEFAULT_EXCLUSIONS` and `global_exclusions`. |

---

## 6. CLI Usage & Operations

Run commands via `deploy` (editable install), `python -m deploy`, `.\deploy.ps1` (PowerShell), or `./deploy.sh` (Bash).

### Global Options

| Option | Default | Description |
| :--- | :--- | :--- |
| `--config`, `-c PATH` | `deploy.yaml` | Path to the YAML deployment configuration file. |
| `--version` | `—` | Print `modular-deploy` version and exit. |
| `-h`, `--help` | `—` | Show help message and exit. |

### Command Reference

| Command | Arguments & Flags | Purpose |
| :--- | :--- | :--- |
| `check` | `—` | Opens tunnel (if enabled), tests SSH connectivity, and ensures all project remote directories exist. |
| `list` | `—` | Lists configured projects, local source status, remote destination, and `.env-production` availability. |
| `plan` | `<project>` or `--all` | Dry-run scan showing new, modified, and unchanged file counts plus transfer volume. |
| `sync` | `<project>` or `--all`, `--delete`, `-y`/`--yes` | Incrementally syncs files via `rsync`, installs `env_targets`, and updates `.deploy/state/<project>.json`. |
| `status` | `<project>` | Displays last deployment status, UTC timestamp, tracked file count, and any pending/failed files. |
| `resume` | `<project>` | Recovers/continues an interrupted deployment session via incremental sync. |
| `verify` | `<project>` | Audits remote SHA-256 checksums against the local manifest to detect missing or drifted files. |

### Operational Examples

```powershell
# 1. Pre-flight connectivity & remote directory check
.\deploy.ps1 check

# 2. List configured projects
.\deploy.ps1 list

# 3. Preview changes (dry-run)
.\deploy.ps1 plan web-app
.\deploy.ps1 plan --all

# 4. Incremental sync
.\deploy.ps1 sync web-app
.\deploy.ps1 sync --all

# 5. Sync with remote deletion (interactive confirmation, or -y to skip prompt)
.\deploy.ps1 sync web-app --delete
.\deploy.ps1 sync web-app --delete -y

# 6. Check status, resume interrupted sync, or verify remote checksums
.\deploy.ps1 status web-app
.\deploy.ps1 resume web-app
.\deploy.ps1 verify web-app
```

---

## 7. File Filtering & Exclusions

### Default Baseline Exclusions

`DEFAULT_EXCLUSIONS` in [deploy/config.py](deploy/config.py) are always excluded across every project:

| Category | Patterns |
| :--- | :--- |
| **Version Control** | `.git/`, `.github/` |
| **Frontend / Node** | `node_modules/`, `.next/` |
| **Python & Caches** | `__pycache__/`, `*.pyc`, `.pytest_cache/`, `.venv/`, `venv/` |
| **Tests & Coverage** | `test/`, `tests/`, `__tests__/`, `coverage/` |
| **Editor / IDE** | `.idea/`, `.vscode/` |
| **Logs & OS Artifacts** | `*.log`, `.DS_Store`, `Thumbs.db` |
| **Local Dev Secrets** | `.env`, `.env.local`, `.env.development` |

### Always Preserved Files

- `Dockerfile` and `Dockerfile.*`
- `docker-compose.yml` and `docker-compose.*.yml`
- Lockfiles (`package-lock.json`, `poetry.lock`, `requirements.txt`)
- Application source code, database migrations, assets, and configs (plus any paths in `projects[].inclusions`).

### Remote Deletion Behavior (`--delete`)

`deploy sync --delete` passes `--delete` (not `--delete-excluded`) to `rsync`. This removes obsolete tracked files on the VPS while **protecting excluded paths** (such as remote `.env`, `data/`, or logs) from accidental deletion. If you add a new pattern to `exclusions` after files were already uploaded, remove those existing remote directories once over SSH.

---

## 8. Production Environment File Handling

### Multi-Target Atomic Installation (`env_targets`)

`deploy` never auto-generates `.env-production` and never uploads local `.env` files. Instead, when `<source>/.env-production` exists:

1. For each relative path in `projects[].env_targets` (default `[".env"]`), `EnvironmentManager` ensures the remote parent directory exists (e.g., `/opt/apps/web-app/frontend`).
2. If `backup_env: true` and the remote target file exists, it creates a timestamped backup with `0600` permissions: `<target>.bak.YYYYMMDD_HHMMSS`.
3. It streams the local `.env-production` bytes over SSH `stdin` to `<target>.tmp.<uuid>`.
4. It locks permissions (`chmod 0600 <target>.tmp.<uuid>`) and atomically replaces the target (`mv -f`).
5. Any credential values are masked from logs via `sanitize_secrets()`.

---

## 9. Testing

### Running the Test Suite

```powershell
python -m pytest tests/ -v
```

### Test Suite Breakdown

| Test File | Scope | Tests |
| :--- | :--- | :--- |
| [tests/test_cli.py](tests/test_cli.py) | CLI `--version`, `list`, `plan`, `status`, and mocked `check` | 5 |
| [tests/test_config.py](tests/test_config.py) | Plaintext secret rejection, auth config, duplicate/empty projects, env interpolation, `env_targets` validation | 7 |
| [tests/test_env_manager.py](tests/test_env_manager.py) | Missing/empty `.env-production` errors, single & multi-target atomic `.env` deployment | 4 |
| [tests/test_filter.py](tests/test_filter.py) | Baseline exclusions and directory scanning | 2 |
| [tests/test_manifest.py](tests/test_manifest.py) | Manifest session lifecycle and `LocalLock` concurrency guard | 2 |
| [tests/test_ssh_client.py](tests/test_ssh_client.py) | Strict host key options, missing key error, connection test, retry logic, tunnel options & lifecycle | 9 |
| [tests/test_sync.py](tests/test_sync.py) | `plan`, mocked `rsync` sync, `verify`, idempotency, and Windows paths with spaces | 5 |
| [tests/test_utils.py](tests/test_utils.py) | POSIX path conversion, SHA-256 hashing, byte formatting, and secret redaction | 4 |
| **Total** | **Full offline unit & integration suite** | **38** |

---

## 10. VPS Operations & Troubleshooting

### Manual Docker Compose Operations on VPS

Once `deploy sync <project>` completes, SSH into the VPS to build and manage containers manually:

```bash
# 1. Connect to the VPS
ssh -p 22 deploy@your-vps-ip

# 2. Navigate to the synced project directory
cd /opt/apps/web-app

# 3. Inspect, build, and start services
docker compose ps
docker compose build
docker compose up -d

# 4. Follow container logs
docker compose logs -f --tail=100
```

### Troubleshooting Matrix

| Symptom | Cause | Resolution |
| :--- | :--- | :--- |
| `Connection timed out` on the 2nd/3rd rapid SSH or `rsync` call | Cloud edge firewall / NAT throttling rapid TCP SYN bursts to port 22 | Keep `use_tunnel: true` (default) so only 1 external TCP connection is opened; optionally move `sshd` to an alternate port (remember `semanage port -a -t ssh_port_t -p tcp <port>` on SELinux/Rocky). |
| `Bad permissions ... UNKNOWN\UNKNOWN` on `id_ed25519` on Windows | Windows OpenSSH rejects legacy/unrecognized SID ACLs | `deploy` automatically prefers Git's `ssh.exe` when `rsync.exe` is in `Git\usr\bin`; for native Windows `ssh.exe`, clean the key's Windows ACL (`icacls`). |
| `Host key verification failed` after enabling tunnel or changing port | `~/.ssh/known_hosts` lacks the server's host key for `server.host` | Run `ssh -p <port> <user>@<host>` once interactively (or `ssh-keyscan`) to record the host key. |
| Newly excluded folders still exist on the VPS | `rsync --delete` intentionally preserves excluded paths | Remove the old remote directories once over SSH (`rm -rf <dest>/<folder>`), then re-run `sync`. |
