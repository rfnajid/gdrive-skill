# Google Drive Agent Skill (Universal AI CLI)

A portable, AI-CLI-agnostic [Agent Skill](https://agentskills.io) for uploading, downloading, listing, and managing files/folders with a personal Google Drive account via Google Drive API v3 Desktop OAuth, strictly confined to a single folder configured via `GDRIVE_ROOT_FOLDER_ID`.

Works with **any AI CLI tool** that supports Agent Skills or shell commands:
**Antigravity**, **Claude Code**, **OpenAI Codex CLI**, **Gemini CLI**, **GitHub Copilot CLI**, **Cursor**, **Windsurf**, **OpenCode**, and plain terminals.

## Features

- **Strict folder jail (`GDRIVE_ROOT_FOLDER_ID`):** Every operation (`list`, `info`, `mkdir`, `upload`, `download`, `trash`) walks Google Drive `parents` ancestry to verify the target is inside `GDRIVE_ROOT_FOLDER_ID`, blocking outside IDs, trashed items, `..` traversal, shortcuts, and trashing the root folder itself.
- **Full file & folder support:** Resumable chunked uploads, recursive folder uploads/downloads, `--exclude` glob filters, `--dry-run`, conflict policies (`update`/`skip`/`duplicate`), and automatic export of Google Docs/Sheets/Slides (`office`, `pdf`, `csv`, `txt`).
- **Portable across AI CLIs:** Relative-path wrappers (`scripts/gdrive.ps1`, `scripts/gdrive.cmd`, `scripts/gdrive.sh`) use the skill's own `.venv` with zero hardcoded tool paths.
- **Credentials stored outside project repos:** OAuth client secrets (`credentials.json`), cached tokens (`token.json`), and optional fallback `.env` live in `~/.config/gdrive-cli/` (automatically shared across all AI CLIs on the same machine, with automatic fallback to legacy `~/.config/antigravity-gdrive/` if already present).
- **Free personal account setup:** Uses a Google Cloud Desktop OAuth client in Testing mode (\$0, no billing required).

## Quick Install (Any AI CLI Tool)

### 1. Clone the repository

```bash
git clone <your-repo-url> google-drive-skill
cd google-drive-skill
```

### 2. Run the universal installer

The installer creates the dedicated `.venv` and links (NTFS junction on Windows / symlink on macOS & Linux) the skill into your installed AI CLI tools so all of them share one `.venv` and stay in sync:

**Windows (PowerShell):**
```powershell
# Auto-detect installed AI CLIs (+ universal ~/.agents/skills)
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1

# Or target specific AI CLIs:
powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1 -Targets antigravity,claude,codex,gemini,copilot,cursor,windsurf,opencode,agents
```

**macOS / Linux:**
```bash
# Auto-detect installed AI CLIs (+ universal ~/.agents/skills)
./scripts/install.sh

# Or target specific AI CLIs:
./scripts/install.sh --targets antigravity,claude,codex,gemini,copilot,cursor,windsurf,opencode,agents
```

*(Pass `-Mode copy` / `--mode copy` if you prefer independent copies instead of links.)*

### Supported AI CLI Skill Directories

| Target | Installed Path |
| :--- | :--- |
| `agents` | `~/.agents/skills/google-drive` *(universal cross-agent standard)* |
| `antigravity` | `~/.gemini/config/skills/google-drive` |
| `gemini` | `~/.gemini/skills/google-drive` |
| `claude` | `~/.claude/skills/google-drive` |
| `codex` | `~/.codex/skills/google-drive` |
| `copilot` | `~/.copilot/skills/google-drive` |
| `cursor` | `~/.cursor/skills/google-drive` |
| `windsurf` | `~/.codeium/windsurf/skills/google-drive` |
| `opencode` | `~/.config/opencode/skills/google-drive` |

### 3. Configure OAuth credentials & `GDRIVE_ROOT_FOLDER_ID`

1. Follow [references/oauth-setup.md](./references/oauth-setup.md) to download your free Google Cloud Desktop OAuth client JSON and save it to:
   - Windows: `C:\Users\<YourUser>\.config\gdrive-cli\credentials.json`
   - macOS/Linux: `~/.config/gdrive-cli/credentials.json`
   *(You can reuse the same `credentials.json` across your own personal computers—never commit it to git!)*
2. Set `GDRIVE_ROOT_FOLDER_ID` to your target Google Drive folder ID or URL:
   - In your OS/shell environment (highest priority), **or**
   - In `~/.config/gdrive-cli/.env` (see [resources/env.example](./resources/env.example)).
3. Authenticate and verify:
   ```powershell
   # Windows PowerShell
   .\scripts\gdrive.cmd auth
   .\scripts\gdrive.cmd status

   # macOS / Linux
   ./scripts/gdrive.sh auth
   ./scripts/gdrive.sh status
   ```

## Direct CLI Usage Examples

See [SKILL.md](./SKILL.md) for the full command reference.

```powershell
# List files in root folder
.\scripts\gdrive.cmd list

# Create nested folder inside root folder
.\scripts\gdrive.cmd mkdir datasets/v1

# Upload a folder recursively (excluding .git and caches)
.\scripts\gdrive.cmd upload .\my_folder remote_subdir --exclude .git --exclude __pycache__

# Download a file or folder
.\scripts\gdrive.cmd download remote_subdir/file.zip .\downloads\
```
