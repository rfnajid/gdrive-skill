# Google Drive API v3 Desktop OAuth Setup Guide (Free Personal Account)

This guide explains how to set up free Google Drive API v3 access for a personal Google (`@gmail.com`) account using a Desktop OAuth client, with credentials stored outside all project repositories.

---

## 1. Cost & Quota Summary

* **Cost:** Free (\$0). Creating a Google Cloud project, enabling the Google Drive API, and running Desktop OAuth in **Testing** mode requires **no billing account** and **no credit card**.
* **Storage & Rate Limits:** Uses your personal Google Drive storage quota (15 GB free tier or your Google One plan) and Google Drive API's standard generous per-user rate limits.

---

## 2. OAuth Scope Trade-Off & Folder Jail Model

Google Drive's Desktop OAuth API does **not** have a native server-side scope for "full access to one pre-existing folder ID." Choose the model that matches your security/convenience needs:

| Preset (`--scope-preset`) | Google OAuth Scope(s) | What Google Allows | How This CLI Confines Access |
| :--- | :--- | :--- | :--- |
| **`full`** *(default)* | `https://www.googleapis.com/auth/drive` | Full read/write/update on your Drive at the token level | **Strict CLI root-folder jail:** Every command requires `GDRIVE_ROOT_FOLDER_ID` and walks Google Drive `parents` chains to block any file/folder outside that folder (works with **any** pre-existing folder you create in Drive UI). |
| **`read-write-own`** | `drive.file` + `drive.readonly` | Read/download any file; write/modify only files created by this CLI | Same strict CLI jail to `GDRIVE_ROOT_FOLDER_ID`; browser-uploaded files inside that folder can be downloaded, while only CLI-uploaded files can be modified/trashed. |
| **`file`** | `https://www.googleapis.com/auth/drive.file` | **Google-enforced** access only to files/folders created by this CLI | Strictest token-level isolation. Create your root folder via `gdrive init-root --name "My Folder" --save`; browser-created folders/files are invisible to the token. |

> **Security Note:** Because `full` (`drive`) grants broad access at the OAuth token level, treat `~/.config/gdrive-cli/token.json` and `credentials.json` as sensitive secrets and **never** copy or commit them into any workspace or git repository.

---

## 3. Google Cloud Console Setup (One-Time)

1. Go to [Google Cloud Console](https://console.cloud.google.com/) and sign in with your personal Google account.
2. **Create a project:**
   * Open https://console.cloud.google.com/projectcreate -> name it (e.g., `cli-gdrive`) -> **Create**, then select it in the top project switcher.
3. **Enable Google Drive API:**
   * Open https://console.cloud.google.com/apis/library/drive.googleapis.com -> click **Enable**.
4. **Configure OAuth Consent Screen (Google Auth Platform):**
   * Open https://console.cloud.google.com/auth/overview -> click **Get Started**:
     * **App name:** e.g., `CLI GDrive`
     * **User support email:** your Gmail address
     * **Audience:** select **External** (required for personal `@gmail.com` accounts)
     * **Contact information:** your Gmail address
   * Finish creation. Keep **Publishing status** set to **Testing** (do *not* publish for public verification — Testing mode is free and supports restricted scopes like `drive` without Google security review).
5. **Add Yourself as a Test User (Required in Testing Mode):**
   * Open https://console.cloud.google.com/auth/audience.
   * Under **Test users**, click **+ Add users**, enter your exact personal Gmail address, and click **Save**.
   * *(Without this step, sign-in will fail with `Error 403: access_denied`.)*
6. **Create Desktop OAuth Client ID:**
   * Open https://console.cloud.google.com/auth/clients -> click **+ Create Client**.
   * **Application type:** **Desktop app**
   * **Name:** e.g., `Desktop CLI`
   * Click **Create**.
7. **Download & Store Credentials Outside Project Repos:**
   * Click **Download JSON** on the created Desktop client.
   * Move and rename the downloaded file to:
     * **Windows:** `C:\Users\<YourUser>\.config\gdrive-cli\credentials.json`
     * **macOS/Linux:** `~/.config/gdrive-cli/credentials.json`
   *(Note: If you already set up `~/.config/antigravity-gdrive/`, the CLI detects and reuses it automatically, or you can override the path with `GDRIVE_CONFIG_DIR`.)*

---

## 4. Configure Target Folder (`GDRIVE_ROOT_FOLDER_ID`)

All CLI commands require `GDRIVE_ROOT_FOLDER_ID` to identify the single Drive folder the tool is allowed to access.

### Option A: Use an Existing Folder in Google Drive (with default `full` scope)
1. Open [Google Drive](https://drive.google.com/) and open or create your dedicated folder (e.g., `CLI Agent`).
2. Copy the folder URL or the folder ID from the URL bar:
   ```text
   https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUvWxYz
                                          ^^^^^^^^^^^^^^^^^^^^^^^^^^^
                                          This is your folder ID
   ```
   *(The CLI accepts either the bare folder ID or the full folder URL.)*
3. Configure `GDRIVE_ROOT_FOLDER_ID` in either:
   * **Process environment (highest priority — great for per-project or per-shell overrides):**
     * PowerShell: `$env:GDRIVE_ROOT_FOLDER_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz"`
     * Persistent Windows User Env: `[Environment]::SetEnvironmentVariable("GDRIVE_ROOT_FOLDER_ID", "1AbCdEfGhIjKlMnOpQrStUvWxYz", "User")`
     * Bash/Zsh: `export GDRIVE_ROOT_FOLDER_ID="1AbCdEfGhIjKlMnOpQrStUvWxYz"`
   * **Global fallback file (`~/.config/gdrive-cli/.env`):**
     ```ini
     GDRIVE_ROOT_FOLDER_ID=1AbCdEfGhIjKlMnOpQrStUvWxYz
     ```

### Option B: Create a New Folder via the CLI (works with both `full` and `file` scopes)
After authenticating (`auth`), run:
```powershell
.\scripts\gdrive.cmd init-root --name "CLI Drive Workspace" --save
```
This creates the folder and saves `GDRIVE_ROOT_FOLDER_ID=<new_id>` to your config `.env`.

---

## 5. Authenticate & Verify

1. **Authenticate (opens browser for Google sign-in):**
   ```powershell
   # Windows PowerShell
   .\scripts\gdrive.cmd auth

   # macOS / Linux
   ./scripts/gdrive.sh auth
   ```
   * When Google shows the *"Google hasn't verified this app"* warning (normal for personal Testing-mode apps), click **Continue** and approve the requested permission.
   * Your OAuth token is saved to `token.json` inside your config directory.
2. **Verify configuration and root folder access:**
   ```powershell
   .\scripts\gdrive.cmd status
   ```

---

## 6. Troubleshooting

* **7-day token expiry (`invalid_grant` / `Token has been expired or revoked`):**
  Google Cloud OAuth apps in **Testing** status expire refresh tokens after 7 days. Simply re-run `gdrive.ps1 auth --force` (or `./scripts/gdrive.sh auth --force`).
* **`Error 403: access_denied` during login:**
  Your Google account is missing from **Test users** in Google Cloud Console -> Google Auth Platform -> Audience.
* **Headless / browser didn't open:**
  Run `auth --no-browser` and open the printed authorization URL manually in your browser.
* **`Access denied ... outside the configured GDRIVE_ROOT_FOLDER_ID`:**
  The CLI's folder jail blocked an attempt to read, list, upload to, download from, or trash an item outside `GDRIVE_ROOT_FOLDER_ID`. Double-check your target path/ID or update `GDRIVE_ROOT_FOLDER_ID`.
