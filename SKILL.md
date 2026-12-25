---
name: google-drive
description: >-
  Upload, download, list, and manage files or folders with a personal Google Drive
  account via Google Drive API v3 Desktop OAuth, strictly confined to a single
  configured folder (GDRIVE_ROOT_FOLDER_ID). Use this skill whenever the user asks
  to upload files/folders to Google Drive, download files/folders from Google Drive,
  list Drive contents, create Drive folders, or set up/troubleshoot Google Drive
  OAuth credentials.
---

# Google Drive Skill (Folder-Jailed CLI)

Transfer files and folders with Google Drive API v3 using the bundled Python CLI
[gdrive.py](./scripts/gdrive.py). All operations are **strictly jailed** to the single
Google Drive folder specified by `GDRIVE_ROOT_FOLDER_ID` (from the process environment,
falling back to `~/.config/gdrive-cli/.env`, or legacy `~/.config/antigravity-gdrive/.env`).

## Security & Configuration Model

* **Credentials & Tokens Outside Project Repos:** Stored in `~/.config/gdrive-cli/`
  (or `~/.config/antigravity-gdrive/` if already present, or `GDRIVE_CONFIG_DIR`) as
  `credentials.json`, `token.json`, and optional `.env`. Never place OAuth credentials
  or tokens inside a project workspace.
* **Strict Folder Jail (`GDRIVE_ROOT_FOLDER_ID`):** Every `list`, `info`, `mkdir`, `upload`,
  `download`, and `trash` call verifies Drive `parents` ancestry up to `GDRIVE_ROOT_FOLDER_ID`
  and rejects path traversal (`..`), shortcuts outside the jail, or IDs outside the folder.
* **OAuth Scope Trade-Off:** Default `auth` uses the `full` (`drive`) scope paired with the
  CLI folder jail so it can upload, overwrite, and download pre-existing browser-created
  files inside `GDRIVE_ROOT_FOLDER_ID`. Optional `--scope-preset file` (`drive.file`) or
  `read-write-own` (`drive.file` + `drive.readonly`) are also supported. See
  [OAuth Setup Guide](./references/oauth-setup.md) for details.

## Running the Bundled CLI

Resolve `<skill-dir>` as the directory containing this `SKILL.md`, then invoke the
bundled wrapper script so the skill always uses its own dedicated `.venv` Python across
any workspace or AI CLI:

* **Windows (PowerShell / CMD / subprocess — works even with Restricted ExecutionPolicy):**
  ```powershell
  & "<skill-dir>\scripts\gdrive.cmd" <command> [args...]
  ```
* **macOS / Linux / Git Bash:**
  ```bash
  "<skill-dir>/scripts/gdrive.sh" <command> [args...]
  ```

> **Network / Sandbox Note:** Live Drive API commands and `auth` (which binds a localhost
> OAuth callback reachable from the user's browser and contacts Google APIs) require
> network access and must run with network/unsandboxed permissions enabled in your AI CLI.
> Offline commands (`--help`, `status --offline` when config dir is readable) need no network.

## Workflow Steps

### 1. First-Time Setup Check

Check readiness before transferring files:

```powershell
& "<skill-dir>\scripts\gdrive.cmd" status
```

* If `.venv` is missing or dependencies fail to import, run [setup.ps1](./scripts/setup.ps1)
  (Windows) or [setup.sh](./scripts/setup.sh) (macOS/Linux).
* If `credentials.json` is missing, guide the user through
  [OAuth Setup Guide](./references/oauth-setup.md) to create a free Desktop OAuth client and
  save it to `~/.config/gdrive-cli/credentials.json`.
* If `token.json` is missing or expired (Testing-mode refresh tokens expire after 7 days),
  run `auth` (or `auth --force` to refresh / change `--scope-preset`):
  ```powershell
  & "<skill-dir>\scripts\gdrive.cmd" auth
  ```
* If `GDRIVE_ROOT_FOLDER_ID` is unset, ask the user for their target Drive folder ID/URL
  (or create a dedicated one with `init-root --name "<name>" --save`). See
  [env.example](./resources/env.example).

### 2. List & Inspect Drive Contents

List the root folder or a relative subfolder (use `--json` for structured parsing):

```powershell
& "<skill-dir>\scripts\gdrive.cmd" list
& "<skill-dir>\scripts\gdrive.cmd" list datasets/v1 --recursive --max-depth 3
& "<skill-dir>\scripts\gdrive.cmd" list --query "checkpoint" --recursive --json
& "<skill-dir>\scripts\gdrive.cmd" info datasets/v1/train.zip
```

### 3. Upload Files or Folders

Preview large folder uploads with `--dry-run` first, excluding VCS/cache directories when
appropriate:

```powershell
# Preview folder upload
& "<skill-dir>\scripts\gdrive.cmd" upload .\runs\exp1 models --exclude .git --exclude __pycache__ --dry-run

# Upload single file into root folder (updates existing file in-place by default)
& "<skill-dir>\scripts\gdrive.cmd" upload .\report.pdf .

# Upload folder recursively into remote subfolder 'models/exp1'
& "<skill-dir>\scripts\gdrive.cmd" upload .\runs\exp1 models --exclude .git --exclude __pycache__ --on-conflict update
```

Conflict options (`--on-conflict`): `update` (default, updates in-place keeping File ID),
`skip`, or `duplicate`. Use `--contents-only` to upload a directory's contents directly into
`remote_dir` without creating an extra wrapper folder.

### 4. Download Files or Folders

Download by relative path inside `GDRIVE_ROOT_FOLDER_ID` or by Drive ID (`--id`, still
strictly ancestry-checked):

```powershell
# Download a single file
& "<skill-dir>\scripts\gdrive.cmd" download datasets/v1/train.zip .\data\

# Download an entire folder recursively
& "<skill-dir>\scripts\gdrive.cmd" download models/exp1 .\downloaded_models --on-conflict overwrite

# Download by Drive ID (verified to be inside GDRIVE_ROOT_FOLDER_ID)
& "<skill-dir>\scripts\gdrive.cmd" download --id 1AbCdEfGhIjKlMnOpQr .\out\
```

Google Docs/Sheets/Slides are exported automatically (`--export-format office|pdf|csv|txt`,
default `office`).

### 5. Create Folders or Trash Items

```powershell
& "<skill-dir>\scripts\gdrive.cmd" mkdir datasets/v2/raw
& "<skill-dir>\scripts\gdrive.cmd" trash datasets/old_file.zip --yes
```

`trash` moves items to Google Drive Trash (soft-delete only) and refuses to trash
`GDRIVE_ROOT_FOLDER_ID` itself.

## Validation Steps

After any transfer, verify success before reporting completion:

1. **After `upload`:** Confirm exit code `0` and run `list <remote_dir>` (or inspect `--json`
   output) to confirm expected files, sizes, and Drive IDs appear.
2. **After `download`:** Confirm expected local files exist at the destination with expected
   sizes and no leftover `.gdrive.part` temporary files.
3. **Environment Override:** To temporarily target a different allowed folder for a single
   project/session without editing `.env`, set `GDRIVE_ROOT_FOLDER_ID` in the shell
   environment before invoking the CLI.
