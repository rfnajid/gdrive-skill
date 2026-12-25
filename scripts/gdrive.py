#!/usr/bin/env python3
"""
Google Drive API v3 CLI helper with strict folder-jail enforcement.

All file/folder operations (list, info, mkdir, upload, download, trash) are
strictly confined to the folder configured via GDRIVE_ROOT_FOLDER_ID (from
process environment, falling back to ~/.config/gdrive-cli/.env).

Credentials and OAuth tokens are stored outside project repositories in
~/.config/gdrive-cli/ by default (with automatic fallback to legacy
~/.config/antigravity-gdrive/ if present).
"""

from __future__ import annotations

import argparse
import fnmatch
import io
import json
import mimetypes
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# Ensure UTF-8 console output on Windows where default code page may be cp1252.
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

FOLDER_MIME = "application/vnd.google-apps.folder"
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"
CHUNK_SIZE = 8 * 1024 * 1024  # 8 MiB resumable chunks

SCOPE_PRESETS: Dict[str, List[str]] = {
    "full": ["https://www.googleapis.com/auth/drive"],
    "read-write-own": [
        "https://www.googleapis.com/auth/drive.file",
        "https://www.googleapis.com/auth/drive.readonly",
    ],
    "file": ["https://www.googleapis.com/auth/drive.file"],
}

# Google Workspace native export mappings: preset -> {google_mime: (export_mime, extension)}
EXPORT_MAPS: Dict[str, Dict[str, Tuple[str, str]]] = {
    "office": {
        "application/vnd.google-apps.document": (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".docx",
        ),
        "application/vnd.google-apps.spreadsheet": (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".xlsx",
        ),
        "application/vnd.google-apps.presentation": (
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            ".pptx",
        ),
        "application/vnd.google-apps.drawing": ("image/png", ".png"),
        "application/vnd.google-apps.script": (
            "application/vnd.google-apps.script+json",
            ".json",
        ),
    },
    "pdf": {
        "application/vnd.google-apps.document": ("application/pdf", ".pdf"),
        "application/vnd.google-apps.spreadsheet": ("application/pdf", ".pdf"),
        "application/vnd.google-apps.presentation": ("application/pdf", ".pdf"),
        "application/vnd.google-apps.drawing": ("application/pdf", ".pdf"),
    },
    "csv": {
        "application/vnd.google-apps.spreadsheet": ("text/csv", ".csv"),
        "application/vnd.google-apps.document": ("text/plain", ".txt"),
        "application/vnd.google-apps.presentation": ("text/plain", ".txt"),
    },
    "txt": {
        "application/vnd.google-apps.document": ("text/plain", ".txt"),
        "application/vnd.google-apps.spreadsheet": ("text/csv", ".csv"),
        "application/vnd.google-apps.presentation": ("text/plain", ".txt"),
    },
}

DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,200}$")
DRIVE_URL_PATTERNS = [
    re.compile(r"/folders/([A-Za-z0-9_-]{10,200})"),
    re.compile(r"/file/d/([A-Za-z0-9_-]{10,200})"),
    re.compile(r"[?&]id=([A-Za-z0-9_-]{10,200})"),
]
WINDOWS_FORBIDDEN_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class DriveCliError(Exception):
    exit_code = 1


class ConfigError(DriveCliError):
    exit_code = 2


class AuthError(DriveCliError):
    exit_code = 3


class JailViolationError(DriveCliError):
    exit_code = 4


def get_config_dir() -> Path:
    env_dir = os.environ.get("GDRIVE_CONFIG_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    preferred = (Path.home() / ".config" / "gdrive-cli").resolve()
    legacy = (Path.home() / ".config" / "antigravity-gdrive").resolve()
    if preferred.exists():
        return preferred
    if legacy.exists():
        return legacy
    return preferred


def parse_env_file(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            values[key] = val
    return values


def write_env_key(env_path: Path, key: str, value: str) -> None:
    env_path.parent.mkdir(parents=True, exist_ok=True)
    lines: List[str] = []
    replaced = False
    if env_path.is_file():
        for raw in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = raw.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                k = stripped.split("=", 1)[0].strip()
                if k == key:
                    lines.append(f"{key}={value}")
                    replaced = True
                    continue
            lines.append(raw)
    if not replaced:
        lines.append(f"{key}={value}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _harden_file_permissions(env_path)


def _harden_file_permissions(path: Path) -> None:
    if os.name != "nt":
        try:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass


def _harden_dir_permissions(path: Path) -> None:
    if os.name != "nt":
        try:
            os.chmod(path, stat.S_IRWXU)
        except OSError:
            pass


def get_setting(key: str, default: str = "") -> Tuple[str, str]:
    """Return (value, source) checking process env first, then <config_dir>/.env."""
    env_val = os.environ.get(key, "").strip()
    if env_val:
        return env_val, "env"
    env_file = get_config_dir() / ".env"
    file_vals = parse_env_file(env_file)
    file_val = file_vals.get(key, "").strip()
    if file_val:
        return file_val, str(env_file)
    return default, "unset"


def get_credentials_path() -> Path:
    val, _ = get_setting("GDRIVE_CREDENTIALS_FILE")
    if val:
        return Path(val).expanduser().resolve()
    return get_config_dir() / "credentials.json"


def get_token_path() -> Path:
    val, _ = get_setting("GDRIVE_TOKEN_FILE")
    if val:
        return Path(val).expanduser().resolve()
    return get_config_dir() / "token.json"


def extract_drive_id(raw_value: str) -> str:
    """Accept either a bare Drive ID or a Google Drive URL and return the normalized ID."""
    value = raw_value.strip()
    if not value:
        raise ConfigError("Empty Google Drive ID.")
    if value.startswith("id:"):
        value = value[3:].strip()
    if "drive.google.com" in value or "docs.google.com" in value or "://" in value:
        for pat in DRIVE_URL_PATTERNS:
            m = pat.search(value)
            if m:
                return m.group(1)
        raise ConfigError(f"Could not extract a Google Drive folder/file ID from URL: {raw_value}")
    if not DRIVE_ID_RE.match(value):
        raise ConfigError(f"Invalid Google Drive ID format: {raw_value!r}")
    return value


def get_root_folder_id_from_config() -> Tuple[str, str]:
    raw, source = get_setting("GDRIVE_ROOT_FOLDER_ID")
    if not raw:
        env_file = get_config_dir() / ".env"
        raise ConfigError(
            "GDRIVE_ROOT_FOLDER_ID is not configured.\n"
            "This CLI strictly confines all operations to a single configured Google Drive folder.\n"
            "Set it in your environment, e.g.:\n"
            '  PowerShell: $env:GDRIVE_ROOT_FOLDER_ID = "<folder_id_or_url>"\n'
            '  Bash/Zsh  : export GDRIVE_ROOT_FOLDER_ID="<folder_id_or_url>"\n'
            f"Or save a default in {env_file}:\n"
            "  GDRIVE_ROOT_FOLDER_ID=<folder_id_or_url>\n"
            "Or create a new dedicated folder now with:\n"
            '  gdrive.py init-root --name "CLI Drive Workspace" --save'
        )
    return extract_drive_id(raw), source


def normalize_rel_path(rel_path: Optional[str]) -> List[str]:
    """Normalize a Drive path relative to GDRIVE_ROOT_FOLDER_ID and reject path traversal."""
    if rel_path is None:
        return []
    cleaned = rel_path.strip().replace("\\", "/")
    if cleaned in ("", ".", "./", "/"):
        return []
    if cleaned.startswith("/") or re.match(r"^[A-Za-z]:", cleaned):
        raise JailViolationError(
            f"Absolute paths are not allowed ({rel_path!r}). "
            "Use a relative path inside GDRIVE_ROOT_FOLDER_ID (e.g. 'datasets/v1' or '.')."
        )
    parts: List[str] = []
    for seg in cleaned.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            raise JailViolationError(
                f"Path traversal ('..') is forbidden ({rel_path!r}). "
                "All paths must stay inside GDRIVE_ROOT_FOLDER_ID."
            )
        parts.append(seg)
    return parts


def sanitize_local_name(name: str) -> str:
    """Sanitize a Drive filename for safe local filesystem storage."""
    sanitized = WINDOWS_FORBIDDEN_CHARS_RE.sub("_", name).strip()
    sanitized = sanitized.rstrip(". ")
    if sanitized in ("", ".", ".."):
        sanitized = "_unnamed_"
    return sanitized


def escape_drive_query(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def format_size(num_bytes: Optional[int]) -> str:
    if num_bytes is None:
        return "-"
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            return f"{int(size)} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{num_bytes} B"


def _import_google_libs():
    try:
        from google.auth.exceptions import RefreshError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

        return {
            "RefreshError": RefreshError,
            "Request": Request,
            "Credentials": Credentials,
            "InstalledAppFlow": InstalledAppFlow,
            "build": build,
            "HttpError": HttpError,
            "MediaFileUpload": MediaFileUpload,
            "MediaIoBaseDownload": MediaIoBaseDownload,
        }
    except ImportError as exc:
        skill_dir = Path(__file__).resolve().parent.parent
        raise ConfigError(
            f"Missing Google API Python dependencies: {exc}\n"
            f"Run the skill setup script first:\n"
            f"  PowerShell: {skill_dir / 'scripts' / 'setup.ps1'}\n"
            f"  Bash/Zsh  : {skill_dir / 'scripts' / 'setup.sh'}"
        ) from exc


def load_credentials(require_valid: bool = True):
    libs = _import_google_libs()
    Credentials = libs["Credentials"]
    Request = libs["Request"]
    RefreshError = libs["RefreshError"]

    token_path = get_token_path()
    if not token_path.is_file():
        if require_valid:
            raise AuthError(
                f"Not authenticated: token file not found at {token_path}.\n"
                "Run: gdrive.py auth"
            )
        return None

    try:
        token_data = json.loads(token_path.read_text(encoding="utf-8"))
        scopes = token_data.get("scopes") or SCOPE_PRESETS["full"]
        creds = Credentials.from_authorized_user_file(str(token_path), scopes=scopes)
    except Exception as exc:
        raise AuthError(
            f"Failed to read token file {token_path}: {exc}\n"
            "Re-authenticate with: gdrive.py auth --force"
        ) from exc

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(creds.to_json(), encoding="utf-8")
            _harden_file_permissions(token_path)
        except RefreshError as exc:
            raise AuthError(
                f"OAuth token refresh failed ({exc}).\n"
                "Note: Google Cloud OAuth apps in 'Testing' mode expire refresh tokens after 7 days.\n"
                "Re-authenticate with: gdrive.py auth --force"
            ) from exc

    if require_valid and (not creds or not creds.valid):
        raise AuthError(
            f"OAuth credentials in {token_path} are invalid or expired.\n"
            "Re-authenticate with: gdrive.py auth --force"
        )
    return creds


def build_drive_service():
    libs = _import_google_libs()
    creds = load_credentials(require_valid=True)
    return libs["build"]("drive", "v3", credentials=creds, cache_discovery=False)


def get_file_metadata(
    service: Any,
    file_id: str,
    fields: str = "id,name,mimeType,parents,trashed,size,modifiedTime,webViewLink,md5Checksum",
) -> Dict[str, Any]:
    libs = _import_google_libs()
    try:
        return (
            service.files()
            .get(fileId=file_id, fields=fields, supportsAllDrives=True)
            .execute()
        )
    except libs["HttpError"] as exc:
        status = getattr(exc.resp, "status", None)
        if status == 404:
            raise DriveCliError(
                f"Drive item not found or inaccessible with current OAuth scope: {file_id}"
            ) from exc
        if status == 403:
            raise DriveCliError(
                f"Permission denied accessing Drive item {file_id}: {exc}"
            ) from exc
        raise DriveCliError(f"Google Drive API error for {file_id}: {exc}") from exc


def resolve_and_verify_root(service: Any) -> Tuple[Dict[str, Any], str]:
    """Load GDRIVE_ROOT_FOLDER_ID and confirm it is an existing, non-trashed Drive folder."""
    root_id, source = get_root_folder_id_from_config()
    meta = get_file_metadata(
        service, root_id, fields="id,name,mimeType,trashed,webViewLink"
    )
    if meta.get("trashed"):
        raise ConfigError(
            f"Configured GDRIVE_ROOT_FOLDER_ID ({root_id}) is in Trash. "
            "Restore it or point GDRIVE_ROOT_FOLDER_ID to an active folder."
        )
    if meta.get("mimeType") != FOLDER_MIME:
        raise ConfigError(
            f"Configured GDRIVE_ROOT_FOLDER_ID ({root_id}, name={meta.get('name')!r}) "
            f"is not a folder (mimeType={meta.get('mimeType')!r})."
        )
    return meta, source


def assert_within_jail(
    service: Any,
    item_id: str,
    root_id: str,
    *,
    max_depth: int = 64,
    cache: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Verify that `item_id` is `root_id` or a non-trashed descendant of `root_id`.

    Walks upward through `parents` via Drive API v3. Raises JailViolationError
    if `root_id` is not an ancestor or if any node in the chain is trashed.
    """
    meta_cache = cache if cache is not None else {}

    def fetch(fid: str) -> Dict[str, Any]:
        if fid not in meta_cache:
            meta_cache[fid] = get_file_metadata(
                service,
                fid,
                fields="id,name,mimeType,parents,trashed,size,modifiedTime,webViewLink,md5Checksum",
            )
        return meta_cache[fid]

    target_meta = fetch(item_id)
    if target_meta.get("trashed"):
        raise JailViolationError(f"Target item {item_id} is in Trash.")
    if item_id == root_id:
        return target_meta

    visited = {item_id}
    queue: List[Tuple[str, int]] = [
        (parent_id, 1) for parent_id in target_meta.get("parents", [])
    ]

    while queue:
        curr_id, depth = queue.pop(0)
        if curr_id == root_id:
            return target_meta
        if curr_id in visited or depth >= max_depth:
            continue
        visited.add(curr_id)
        try:
            parent_meta = fetch(curr_id)
        except DriveCliError:
            # Parent might be inaccessible (e.g. outside scope); continue checking any other parents.
            continue
        if parent_meta.get("trashed"):
            continue
        for gp in parent_meta.get("parents", []):
            if gp not in visited:
                queue.append((gp, depth + 1))

    raise JailViolationError(
        f"Access denied: Drive item '{target_meta.get('name', item_id)}' ({item_id}) "
        f"is outside the configured GDRIVE_ROOT_FOLDER_ID ({root_id})."
    )


def list_children(
    service: Any,
    parent_id: str,
    *,
    name: Optional[str] = None,
    folders_only: bool = False,
    name_contains: Optional[str] = None,
) -> List[Dict[str, Any]]:
    clauses = [f"'{escape_drive_query(parent_id)}' in parents", "trashed = false"]
    if name is not None:
        clauses.append(f"name = '{escape_drive_query(name)}'")
    if folders_only:
        clauses.append(f"mimeType = '{FOLDER_MIME}'")
    if name_contains:
        clauses.append(f"name contains '{escape_drive_query(name_contains)}'")

    q = " and ".join(clauses)
    items: List[Dict[str, Any]] = []
    page_token: Optional[str] = None
    while True:
        resp = (
            service.files()
            .list(
                q=q,
                spaces="drive",
                fields="nextPageToken, files(id,name,mimeType,size,modifiedTime,parents,webViewLink,md5Checksum)",
                pageSize=200,
                pageToken=page_token,
                orderBy="folder,name",
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            .execute()
        )
        items.extend(resp.get("files", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return items


def resolve_remote_target(
    service: Any,
    root_meta: Dict[str, Any],
    rel_path: Optional[str] = None,
    item_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Resolve either an --id target or a relative path inside GDRIVE_ROOT_FOLDER_ID."""
    root_id = root_meta["id"]
    if item_id:
        fid = extract_drive_id(item_id)
        return assert_within_jail(service, fid, root_id)

    if rel_path and rel_path.strip().startswith("id:"):
        fid = extract_drive_id(rel_path)
        return assert_within_jail(service, fid, root_id)

    segments = normalize_rel_path(rel_path)
    if not segments:
        return root_meta

    curr = root_meta
    for idx, seg in enumerate(segments):
        is_last = idx == len(segments) - 1
        matches = list_children(
            service, curr["id"], name=seg, folders_only=not is_last
        )
        if not matches:
            traversed = "/".join(segments[: idx + 1])
            raise DriveCliError(
                f"Remote path not found inside root folder '{root_meta['name']}': {traversed}"
            )
        if len(matches) > 1:
            if not is_last:
                matches = [m for m in matches if m.get("mimeType") == FOLDER_MIME] or matches
            if len(matches) > 1:
                ids_str = ", ".join(f"{m['id']} ({m['mimeType']})" for m in matches[:5])
                raise DriveCliError(
                    f"Ambiguous remote path segment {seg!r}: multiple matches exist ({ids_str}). "
                    "Use --id <file_or_folder_id> to target a specific item."
                )
        curr = matches[0]
    return curr


def ensure_remote_folder_path(
    service: Any, root_meta: Dict[str, Any], segments: Sequence[str], dry_run: bool = False
) -> Tuple[Dict[str, Any], int]:
    """Ensure nested folder path exists under root_meta. Returns (leaf_folder_meta, created_count)."""
    curr = root_meta
    created = 0
    for seg in segments:
        matches = (
            []
            if curr["id"].startswith("<dry-run:")
            else list_children(service, curr["id"], name=seg, folders_only=True)
        )
        if matches:
            curr = matches[0]
            continue
        if dry_run:
            curr = {"id": f"<dry-run:{seg}>", "name": seg, "mimeType": FOLDER_MIME}
            created += 1
            continue
        body = {
            "name": seg,
            "mimeType": FOLDER_MIME,
            "parents": [curr["id"]],
        }
        curr = (
            service.files()
            .create(
                body=body,
                fields="id,name,mimeType,parents,webViewLink",
                supportsAllDrives=True,
            )
            .execute()
        )
        created += 1
    return curr, created


def _is_excluded(rel_posix: str, name: str, patterns: Sequence[str]) -> bool:
    for pat in patterns:
        if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(rel_posix, pat):
            return True
    return False


def _upload_single_file(
    service: Any,
    local_file: Path,
    parent_id: str,
    remote_name: str,
    on_conflict: str,
    dry_run: bool,
    quiet: bool,
) -> Dict[str, Any]:
    libs = _import_google_libs()
    MediaFileUpload = libs["MediaFileUpload"]

    file_size = local_file.stat().st_size
    existing = (
        []
        if parent_id.startswith("<dry-run:")
        else [
            m
            for m in list_children(service, parent_id, name=remote_name)
            if m.get("mimeType") != FOLDER_MIME
        ]
    )

    if existing and on_conflict == "skip":
        if not quiet:
            print(f"[SKIP] {local_file} -> {remote_name} (already exists: {existing[0]['id']})")
        return {
            "action": "skipped",
            "local_path": str(local_file),
            "name": remote_name,
            "id": existing[0]["id"],
            "bytes": file_size,
        }

    action = "updated" if (existing and on_conflict == "update") else "uploaded"
    if dry_run:
        if not quiet:
            print(f"[DRY-RUN {action.upper()}] {local_file} -> {remote_name} ({format_size(file_size)})")
        return {
            "action": f"dry-run-{action}",
            "local_path": str(local_file),
            "name": remote_name,
            "id": existing[0]["id"] if existing and on_conflict == "update" else None,
            "bytes": file_size,
        }

    mime_type, _ = mimetypes.guess_type(str(local_file))
    mime_type = mime_type or "application/octet-stream"

    # googleapiclient resumable uploads fail on 0-byte files; handle empty files with simple upload.
    if file_size == 0:
        media = MediaFileUpload(str(local_file), mimetype=mime_type, resumable=False)
        if existing and on_conflict == "update":
            result = (
                service.files()
                .update(
                    fileId=existing[0]["id"],
                    media_body=media,
                    fields="id,name,size,webViewLink,md5Checksum",
                    supportsAllDrives=True,
                )
                .execute()
            )
        else:
            body = {"name": remote_name, "parents": [parent_id]}
            result = (
                service.files()
                .create(
                    body=body,
                    media_body=media,
                    fields="id,name,size,webViewLink,md5Checksum",
                    supportsAllDrives=True,
                )
                .execute()
            )
    else:
        media = MediaFileUpload(
            str(local_file), mimetype=mime_type, resumable=True, chunksize=CHUNK_SIZE
        )
        if existing and on_conflict == "update":
            request = service.files().update(
                fileId=existing[0]["id"],
                media_body=media,
                fields="id,name,size,webViewLink,md5Checksum",
                supportsAllDrives=True,
            )
        else:
            body = {"name": remote_name, "parents": [parent_id]}
            request = service.files().create(
                body=body,
                media_body=media,
                fields="id,name,size,webViewLink,md5Checksum",
                supportsAllDrives=True,
            )

        result = None
        last_pct = -1
        while result is None:
            status, result = request.next_chunk()
            if status and not quiet:
                pct = int(status.progress() * 100)
                if pct >= last_pct + 20 or pct == 100:
                    print(f"  uploading {remote_name}: {pct}%", flush=True)
                    last_pct = pct

    if not quiet:
        print(
            f"[{action.upper()}] {local_file} -> {result['name']} "
            f"({format_size(file_size)}, id={result['id']})"
        )
    return {
        "action": action,
        "local_path": str(local_file),
        "name": result["name"],
        "id": result["id"],
        "webViewLink": result.get("webViewLink"),
        "bytes": file_size,
    }


def _download_single_file(
    service: Any,
    item: Dict[str, Any],
    dest_file: Path,
    dest_root: Path,
    export_format: str,
    on_conflict: str,
    dry_run: bool,
    quiet: bool,
) -> Dict[str, Any]:
    libs = _import_google_libs()
    MediaIoBaseDownload = libs["MediaIoBaseDownload"]

    mime = item.get("mimeType", "")
    is_google_native = mime.startswith("application/vnd.google-apps.")
    export_mime: Optional[str] = None

    if mime == SHORTCUT_MIME:
        if not quiet:
            print(f"[SKIP] Shortcut not followed for jail safety: {item['name']} ({item['id']})")
        return {"action": "skipped-shortcut", "id": item["id"], "name": item["name"]}

    if is_google_native:
        fmt_map = EXPORT_MAPS.get(export_format, EXPORT_MAPS["office"])
        if mime not in fmt_map:
            if not quiet:
                print(
                    f"[SKIP] Unsupported Google Workspace file type for export ({mime}): {item['name']}"
                )
            return {
                "action": "skipped-unsupported",
                "id": item["id"],
                "name": item["name"],
                "mimeType": mime,
            }
        export_mime, ext = fmt_map[mime]
        if not dest_file.name.lower().endswith(ext):
            dest_file = dest_file.with_name(dest_file.name + ext)

    # Ensure resolved local path cannot escape dest_root
    resolved_dest = dest_file.resolve()
    resolved_root = dest_root.resolve()
    try:
        resolved_dest.relative_to(resolved_root)
    except ValueError as exc:
        raise JailViolationError(
            f"Refusing to write downloaded file outside destination directory: {resolved_dest}"
        ) from exc

    if resolved_dest.exists() and on_conflict == "skip":
        if not quiet:
            print(f"[SKIP] {item['name']} -> {resolved_dest} (already exists)")
        return {
            "action": "skipped",
            "id": item["id"],
            "name": item["name"],
            "local_path": str(resolved_dest),
        }

    if dry_run:
        if not quiet:
            print(f"[DRY-RUN DOWNLOAD] {item['name']} ({item['id']}) -> {resolved_dest}")
        return {
            "action": "dry-run-downloaded",
            "id": item["id"],
            "name": item["name"],
            "local_path": str(resolved_dest),
        }

    resolved_dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = resolved_dest.with_name(resolved_dest.name + ".gdrive.part")

    try:
        if export_mime:
            request = service.files().export_media(fileId=item["id"], mimeType=export_mime)
        else:
            request = service.files().get_media(fileId=item["id"], supportsAllDrives=True)

        with io.FileIO(tmp_path, "wb") as fh:
            downloader = MediaIoBaseDownload(fh, request, chunksize=CHUNK_SIZE)
            done = False
            last_pct = -1
            while not done:
                status, done = downloader.next_chunk()
                if status and not quiet:
                    pct = int(status.progress() * 100)
                    if pct >= last_pct + 20 or pct == 100:
                        print(f"  downloading {item['name']}: {pct}%", flush=True)
                        last_pct = pct
        os.replace(tmp_path, resolved_dest)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise

    written_bytes = resolved_dest.stat().st_size
    if not quiet:
        print(f"[DOWNLOADED] {item['name']} -> {resolved_dest} ({format_size(written_bytes)})")
    return {
        "action": "downloaded",
        "id": item["id"],
        "name": item["name"],
        "local_path": str(resolved_dest),
        "bytes": written_bytes,
    }


# ---------------------------------------------------------------------------
# Subcommand handlers
# ---------------------------------------------------------------------------


def cmd_auth(args: argparse.Namespace) -> int:
    libs = _import_google_libs()
    InstalledAppFlow = libs["InstalledAppFlow"]

    creds_path = get_credentials_path()
    token_path = get_token_path()

    if not creds_path.is_file():
        skill_dir = Path(__file__).resolve().parent.parent
        raise ConfigError(
            f"OAuth client credentials not found at: {creds_path}\n"
            "Download your Desktop App OAuth client JSON from Google Cloud Console and save it there.\n"
            f"See setup guide: {skill_dir / 'references' / 'oauth-setup.md'}"
        )

    scopes = SCOPE_PRESETS[args.scope_preset]
    if token_path.is_file() and not args.force:
        try:
            existing = load_credentials(require_valid=True)
            existing_scopes = set(existing.scopes or [])
            if set(scopes).issubset(existing_scopes):
                print(
                    f"Already authenticated with valid token at {token_path}\n"
                    f"Granted scopes: {', '.join(sorted(existing_scopes))}\n"
                    "Use --force to re-authenticate or switch scope presets."
                )
                return 0
            print("Existing token has different scopes; launching re-authentication...")
        except AuthError:
            pass

    config_dir = token_path.parent
    config_dir.mkdir(parents=True, exist_ok=True)
    _harden_dir_permissions(config_dir)

    flow = InstalledAppFlow.from_client_secrets_file(str(creds_path), scopes=scopes)
    print(f"Starting OAuth Desktop flow (preset={args.scope_preset})...")
    print(f"Requested scopes: {', '.join(scopes)}")
    creds = flow.run_local_server(
        port=args.port,
        open_browser=not args.no_browser,
        access_type="offline",
        prompt="consent",
    )
    token_path.write_text(creds.to_json(), encoding="utf-8")
    _harden_file_permissions(token_path)

    print(f"Authentication successful! Token saved to: {token_path}")
    print(f"Granted scopes: {', '.join(sorted(creds.scopes or scopes))}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    config_dir = get_config_dir()
    creds_path = get_credentials_path()
    token_path = get_token_path()
    root_raw, root_source = get_setting("GDRIVE_ROOT_FOLDER_ID")

    info: Dict[str, Any] = {
        "config_dir": str(config_dir),
        "credentials_file": str(creds_path),
        "credentials_exists": creds_path.is_file(),
        "token_file": str(token_path),
        "token_exists": token_path.is_file(),
        "token_valid": False,
        "scopes": [],
        "root_folder_id_raw": root_raw or None,
        "root_folder_source": root_source,
        "root_folder_verified": False,
        "root_folder_name": None,
        "root_folder_link": None,
    }

    if token_path.is_file():
        try:
            raw_tok = json.loads(token_path.read_text(encoding="utf-8"))
            info["scopes"] = raw_tok.get("scopes", [])
        except Exception:
            pass

    if not args.offline and token_path.is_file():
        try:
            creds = load_credentials(require_valid=True)
            info["token_valid"] = bool(creds and creds.valid)
            info["scopes"] = sorted(creds.scopes or info["scopes"])
            if root_raw:
                service = build_drive_service()
                root_meta, _ = resolve_and_verify_root(service)
                info["root_folder_verified"] = True
                info["root_folder_id"] = root_meta["id"]
                info["root_folder_name"] = root_meta["name"]
                info["root_folder_link"] = root_meta.get("webViewLink")
        except DriveCliError as exc:
            info["error"] = str(exc)

    if args.json:
        print(json.dumps(info, indent=2))
        return 0

    print(f"Config Dir      : {info['config_dir']}")
    print(f"Credentials JSON: {info['credentials_file']} ({'OK' if info['credentials_exists'] else 'MISSING'})")
    print(f"Token JSON      : {info['token_file']} ({'OK' if info['token_exists'] else 'MISSING'})")
    if info["scopes"]:
        print(f"Token Scopes    : {', '.join(info['scopes'])}")
    if not args.offline and info["token_exists"]:
        print(f"Token Status    : {'VALID' if info['token_valid'] else 'INVALID/EXPIRED'}")
    print(
        f"Root Folder Env : {info['root_folder_id_raw'] or '<UNSET>'} "
        f"(source: {info['root_folder_source']})"
    )
    if info["root_folder_verified"]:
        print(
            f"Root Folder     : {info['root_folder_name']} (id={info['root_folder_id']})"
        )
        if info["root_folder_link"]:
            print(f"Root Link       : {info['root_folder_link']}")
    elif info.get("error"):
        print(f"Check Warning   : {info['error']}")
    return 0


def cmd_init_root(args: argparse.Namespace) -> int:
    service = build_drive_service()
    body: Dict[str, Any] = {
        "name": args.name,
        "mimeType": FOLDER_MIME,
    }
    if args.parent_id:
        body["parents"] = [extract_drive_id(args.parent_id)]

    folder = (
        service.files()
        .create(
            body=body,
            fields="id,name,mimeType,webViewLink",
            supportsAllDrives=True,
        )
        .execute()
    )

    saved_to: Optional[str] = None
    if args.save:
        env_path = get_config_dir() / ".env"
        write_env_key(env_path, "GDRIVE_ROOT_FOLDER_ID", folder["id"])
        saved_to = str(env_path)

    result = {
        "id": folder["id"],
        "name": folder["name"],
        "webViewLink": folder.get("webViewLink"),
        "saved_to": saved_to,
    }
    if args.json:
        print(json.dumps(result, indent=2))
        return 0

    print(f"Created Google Drive folder: {folder['name']}")
    print(f"Folder ID : {folder['id']}")
    if folder.get("webViewLink"):
        print(f"Drive Link: {folder['webViewLink']}")
    if saved_to:
        print(f"Saved GDRIVE_ROOT_FOLDER_ID to: {saved_to}")
    else:
        print("\nSet in environment to use this folder as the jail root:")
        print(f'  PowerShell: $env:GDRIVE_ROOT_FOLDER_ID = "{folder["id"]}"')
        print(f'  Bash/Zsh  : export GDRIVE_ROOT_FOLDER_ID="{folder["id"]}"')
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    service = build_drive_service()
    root_meta, _ = resolve_and_verify_root(service)
    target = resolve_remote_target(service, root_meta, rel_path=args.path, item_id=args.id)

    if target.get("mimeType") != FOLDER_MIME:
        raise DriveCliError(
            f"Target '{target['name']}' ({target['id']}) is a file, not a folder. Use 'info' instead."
        )

    rows: List[Dict[str, Any]] = []

    def walk(folder_id: str, prefix: str, depth: int) -> None:
        children = list_children(service, folder_id, name_contains=args.query if not args.recursive else None)
        for child in children:
            is_dir = child.get("mimeType") == FOLDER_MIME
            rel = f"{prefix}/{child['name']}" if prefix else child["name"]
            if args.query and args.recursive and args.query.lower() not in child["name"].lower():
                pass
            else:
                rows.append(
                    {
                        "type": "dir" if is_dir else "file",
                        "path": rel,
                        "name": child["name"],
                        "id": child["id"],
                        "mimeType": child.get("mimeType"),
                        "size": int(child["size"]) if child.get("size") is not None else None,
                        "modifiedTime": child.get("modifiedTime"),
                        "webViewLink": child.get("webViewLink"),
                    }
                )
            if args.recursive and is_dir and (args.max_depth is None or depth < args.max_depth):
                walk(child["id"], rel, depth + 1)

    walk(target["id"], "", 1)

    if args.json:
        print(
            json.dumps(
                {
                    "root": {"id": root_meta["id"], "name": root_meta["name"]},
                    "target": {"id": target["id"], "name": target["name"]},
                    "count": len(rows),
                    "items": rows,
                },
                indent=2,
            )
        )
        return 0

    print(f"Listing '{target['name']}' (id={target['id']}, jail_root={root_meta['id']}):")
    if not rows:
        print("  (empty)")
        return 0
    for r in rows:
        tag = "[DIR] " if r["type"] == "dir" else "[FILE]"
        sz = format_size(r["size"])
        mod = (r.get("modifiedTime") or "")[:19].replace("T", " ")
        print(f"  {tag} {r['path']}  |  {sz}  |  {mod}  |  id={r['id']}")
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    service = build_drive_service()
    root_meta, _ = resolve_and_verify_root(service)
    target = resolve_remote_target(service, root_meta, rel_path=args.path, item_id=args.id)

    if args.json:
        print(json.dumps(target, indent=2))
        return 0

    for k in ("name", "id", "mimeType", "size", "modifiedTime", "md5Checksum", "webViewLink"):
        if k in target and target[k] is not None:
            val = format_size(int(target[k])) if k == "size" else target[k]
            print(f"{k:14s}: {val}")
    return 0


def cmd_mkdir(args: argparse.Namespace) -> int:
    service = build_drive_service()
    root_meta, _ = resolve_and_verify_root(service)
    segments = normalize_rel_path(args.path)
    if not segments:
        raise ConfigError("Provide a non-empty relative folder path to create inside GDRIVE_ROOT_FOLDER_ID.")

    folder, created = ensure_remote_folder_path(service, root_meta, segments, dry_run=args.dry_run)
    result = {
        "id": folder["id"],
        "name": folder["name"],
        "path": "/".join(segments),
        "created_folders": created,
        "webViewLink": folder.get("webViewLink"),
    }
    if args.json:
        print(json.dumps(result, indent=2))
        return 0
    status = "Created" if created else "Already exists"
    print(f"{status}: /{'/'.join(segments)} (id={folder['id']})")
    return 0


def cmd_upload(args: argparse.Namespace) -> int:
    local_path = Path(args.local_path).expanduser().resolve()
    if not local_path.exists():
        raise ConfigError(f"Local path does not exist: {local_path}")

    service = build_drive_service()
    root_meta, _ = resolve_and_verify_root(service)

    if args.parent_id:
        base_folder = assert_within_jail(service, extract_drive_id(args.parent_id), root_meta["id"])
        if base_folder.get("mimeType") != FOLDER_MIME:
            raise ConfigError(f"--parent-id ({base_folder['id']}) is not a folder.")
    else:
        dest_segments = normalize_rel_path(args.remote_dir)
        base_folder, _ = ensure_remote_folder_path(
            service, root_meta, dest_segments, dry_run=args.dry_run
        )

    results: List[Dict[str, Any]] = []
    excludes = args.exclude or []

    if local_path.is_file():
        remote_name = args.name or local_path.name
        res = _upload_single_file(
            service=service,
            local_file=local_path,
            parent_id=base_folder["id"],
            remote_name=remote_name,
            on_conflict=args.on_conflict,
            dry_run=args.dry_run,
            quiet=args.json,
        )
        results.append(res)
    elif local_path.is_dir():
        top_name = args.name or local_path.name
        if args.contents_only:
            target_root = base_folder
        else:
            target_root, _ = ensure_remote_folder_path(
                service, base_folder, [top_name], dry_run=args.dry_run
            )

        dir_map: Dict[Path, Dict[str, Any]] = {local_path: target_root}
        for current_root, dirnames, filenames in os.walk(local_path):
            curr_path = Path(current_root)
            rel_dir = curr_path.relative_to(local_path)
            rel_dir_posix = "" if rel_dir == Path(".") else rel_dir.as_posix()

            # Prune excluded subdirectories in-place
            kept_dirs: List[str] = []
            for d in sorted(dirnames):
                child_rel = f"{rel_dir_posix}/{d}" if rel_dir_posix else d
                if not _is_excluded(child_rel, d, excludes):
                    kept_dirs.append(d)
            dirnames[:] = kept_dirs

            remote_parent = dir_map[curr_path]
            for d in kept_dirs:
                sub_remote, _ = ensure_remote_folder_path(
                    service, remote_parent, [d], dry_run=args.dry_run
                )
                dir_map[curr_path / d] = sub_remote

            for fname in sorted(filenames):
                child_rel = f"{rel_dir_posix}/{fname}" if rel_dir_posix else fname
                if _is_excluded(child_rel, fname, excludes):
                    continue
                fpath = curr_path / fname
                res = _upload_single_file(
                    service=service,
                    local_file=fpath,
                    parent_id=remote_parent["id"],
                    remote_name=fname,
                    on_conflict=args.on_conflict,
                    dry_run=args.dry_run,
                    quiet=args.json,
                )
                results.append(res)
    else:
        raise ConfigError(f"Unsupported local path type: {local_path}")

    summary = {
        "root_folder_id": root_meta["id"],
        "destination_folder_id": base_folder["id"],
        "total_files": len(results),
        "total_bytes": sum(r.get("bytes", 0) for r in results),
        "uploaded": sum(1 for r in results if r["action"] in ("uploaded", "dry-run-uploaded")),
        "updated": sum(1 for r in results if r["action"] in ("updated", "dry-run-updated")),
        "skipped": sum(1 for r in results if r["action"] == "skipped"),
        "items": results,
    }
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(
            f"\nDone: {summary['uploaded']} uploaded, {summary['updated']} updated, "
            f"{summary['skipped']} skipped ({format_size(summary['total_bytes'])})."
        )
    return 0


def cmd_download(args: argparse.Namespace) -> int:
    service = build_drive_service()
    root_meta, _ = resolve_and_verify_root(service)
    target = resolve_remote_target(service, root_meta, rel_path=args.remote_path, item_id=args.id)

    local_dest = Path(args.local_dest).expanduser().resolve()
    results: List[Dict[str, Any]] = []

    if target.get("mimeType") != FOLDER_MIME:
        # Single file download: if local_dest is an existing dir or ends with separator, place file inside it.
        if local_dest.is_dir() or str(args.local_dest).endswith(("/", "\\")):
            dest_root = local_dest
            dest_file = local_dest / sanitize_local_name(target["name"])
        else:
            dest_root = local_dest.parent
            dest_file = local_dest
        res = _download_single_file(
            service=service,
            item=target,
            dest_file=dest_file,
            dest_root=dest_root,
            export_format=args.export_format,
            on_conflict=args.on_conflict,
            dry_run=args.dry_run,
            quiet=args.json,
        )
        results.append(res)
    else:
        # Folder download recursively
        if args.contents_only:
            out_dir = local_dest
        else:
            out_dir = local_dest / sanitize_local_name(target["name"])
        if not args.dry_run:
            out_dir.mkdir(parents=True, exist_ok=True)

        def walk_download(folder_id: str, curr_local_dir: Path) -> None:
            children = list_children(service, folder_id)
            for child in children:
                safe_name = sanitize_local_name(child["name"])
                if child.get("mimeType") == FOLDER_MIME:
                    sub_dir = curr_local_dir / safe_name
                    if not args.dry_run:
                        sub_dir.mkdir(parents=True, exist_ok=True)
                    walk_download(child["id"], sub_dir)
                else:
                    res = _download_single_file(
                        service=service,
                        item=child,
                        dest_file=curr_local_dir / safe_name,
                        dest_root=out_dir,
                        export_format=args.export_format,
                        on_conflict=args.on_conflict,
                        dry_run=args.dry_run,
                        quiet=args.json,
                    )
                    results.append(res)

        walk_download(target["id"], out_dir)

    summary = {
        "root_folder_id": root_meta["id"],
        "source_id": target["id"],
        "source_name": target["name"],
        "local_dest": str(local_dest),
        "total_files": len(results),
        "downloaded": sum(1 for r in results if r["action"] in ("downloaded", "dry-run-downloaded")),
        "skipped": sum(1 for r in results if r["action"].startswith("skipped")),
        "total_bytes": sum(r.get("bytes", 0) for r in results),
        "items": results,
    }
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(
            f"\nDone: {summary['downloaded']} downloaded, {summary['skipped']} skipped "
            f"({format_size(summary['total_bytes'])})."
        )
    return 0


def cmd_trash(args: argparse.Namespace) -> int:
    if not args.yes:
        raise ConfigError("Refusing to trash item without --yes confirmation flag.")

    service = build_drive_service()
    root_meta, _ = resolve_and_verify_root(service)
    target = resolve_remote_target(service, root_meta, rel_path=args.path, item_id=args.id)

    if target["id"] == root_meta["id"]:
        raise JailViolationError(
            "Refusing to trash GDRIVE_ROOT_FOLDER_ID itself. "
            "Only items inside the configured root folder can be trashed."
        )

    service.files().update(
        fileId=target["id"],
        body={"trashed": True},
        fields="id,name,trashed",
        supportsAllDrives=True,
    ).execute()

    res = {"id": target["id"], "name": target["name"], "trashed": True}
    if args.json:
        print(json.dumps(res, indent=2))
    else:
        print(f"Moved to Google Drive Trash: {target['name']} (id={target['id']})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gdrive.py",
        description=(
            "Google Drive API v3 CLI confined strictly to GDRIVE_ROOT_FOLDER_ID. "
            "Credentials/tokens live in ~/.config/gdrive-cli/ (or GDRIVE_CONFIG_DIR)."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # auth
    p_auth = sub.add_parser("auth", help="Run Desktop OAuth sign-in flow and save token.json")
    p_auth.add_argument(
        "--scope-preset",
        choices=list(SCOPE_PRESETS.keys()),
        default="full",
        help="OAuth scope preset (default: full = drive, paired with strict GDRIVE_ROOT_FOLDER_ID jail)",
    )
    p_auth.add_argument("--force", action="store_true", help="Force re-authentication")
    p_auth.add_argument("--no-browser", action="store_true", help="Print auth URL instead of opening browser")
    p_auth.add_argument("--port", type=int, default=0, help="Localhost callback port (default: 0 = ephemeral)")
    p_auth.set_defaults(func=cmd_auth)

    # status
    p_status = sub.add_parser("status", help="Show config paths, OAuth token status, and verify root folder")
    p_status.add_argument("--offline", action="store_true", help="Skip live API verification")
    p_status.add_argument("--json", action="store_true", help="Output JSON")
    p_status.set_defaults(func=cmd_status)

    # init-root
    p_init = sub.add_parser("init-root", help="Create a new Drive folder to use as GDRIVE_ROOT_FOLDER_ID")
    p_init.add_argument("--name", required=True, help="Name of the new Google Drive folder")
    p_init.add_argument("--parent-id", default="", help="Optional parent Drive folder ID or URL")
    p_init.add_argument(
        "--save",
        action="store_true",
        help="Save GDRIVE_ROOT_FOLDER_ID into <config_dir>/.env",
    )
    p_init.add_argument("--json", action="store_true", help="Output JSON")
    p_init.set_defaults(func=cmd_init_root)

    # list
    p_list = sub.add_parser("list", help="List files/folders inside GDRIVE_ROOT_FOLDER_ID")
    p_list.add_argument("path", nargs="?", default=".", help="Relative path inside root folder (default: .)")
    p_list.add_argument("--id", default="", help="Target Drive folder ID (must be inside root folder)")
    p_list.add_argument("-r", "--recursive", action="store_true", help="List recursively")
    p_list.add_argument("--max-depth", type=int, default=None, help="Max recursion depth")
    p_list.add_argument("--query", default="", help="Filter items whose name contains this substring")
    p_list.add_argument("--json", action="store_true", help="Output JSON")
    p_list.set_defaults(func=cmd_list)

    # info
    p_info = sub.add_parser("info", help="Show metadata for a file/folder inside GDRIVE_ROOT_FOLDER_ID")
    p_info.add_argument("path", nargs="?", default=".", help="Relative path inside root folder")
    p_info.add_argument("--id", default="", help="Target Drive file/folder ID (must be inside root folder)")
    p_info.add_argument("--json", action="store_true", help="Output JSON")
    p_info.set_defaults(func=cmd_info)

    # mkdir
    p_mkdir = sub.add_parser("mkdir", help="Create nested folder(s) inside GDRIVE_ROOT_FOLDER_ID")
    p_mkdir.add_argument("path", help="Relative folder path inside root folder (e.g. datasets/v2)")
    p_mkdir.add_argument("--dry-run", action="store_true", help="Preview without creating folders")
    p_mkdir.add_argument("--json", action="store_true", help="Output JSON")
    p_mkdir.set_defaults(func=cmd_mkdir)

    # upload
    p_up = sub.add_parser("upload", help="Upload a local file or folder into GDRIVE_ROOT_FOLDER_ID")
    p_up.add_argument("local_path", help="Local file or directory path to upload")
    p_up.add_argument(
        "remote_dir",
        nargs="?",
        default=".",
        help="Destination relative folder inside GDRIVE_ROOT_FOLDER_ID (default: .)",
    )
    p_up.add_argument("--parent-id", default="", help="Destination Drive folder ID (must be inside root folder)")
    p_up.add_argument("--name", default="", help="Override uploaded file or top-level folder name")
    p_up.add_argument(
        "--contents-only",
        action="store_true",
        help="When uploading a folder, upload its contents directly into remote_dir without creating the outer folder",
    )
    p_up.add_argument(
        "--on-conflict",
        choices=("update", "skip", "duplicate"),
        default="update",
        help="Behavior when a file with the same name exists (default: update in-place)",
    )
    p_up.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Glob pattern to exclude (repeatable, e.g. --exclude .git --exclude '*.tmp')",
    )
    p_up.add_argument("--dry-run", action="store_true", help="Preview upload actions without uploading")
    p_up.add_argument("--json", action="store_true", help="Output JSON summary")
    p_up.set_defaults(func=cmd_upload)

    # download
    p_dl = sub.add_parser("download", help="Download a file or folder from GDRIVE_ROOT_FOLDER_ID")
    p_dl.add_argument(
        "remote_path",
        nargs="?",
        default=".",
        help="Relative path inside GDRIVE_ROOT_FOLDER_ID (ignored when --id is given)",
    )
    p_dl.add_argument("local_dest", help="Local destination file or directory path")
    p_dl.add_argument("--id", default="", help="Source Drive file/folder ID (must be inside root folder)")
    p_dl.add_argument(
        "--contents-only",
        action="store_true",
        help="When downloading a folder, place its contents directly inside local_dest",
    )
    p_dl.add_argument(
        "--export-format",
        choices=("office", "pdf", "csv", "txt"),
        default="office",
        help="Export format for Google Docs/Sheets/Slides (default: office)",
    )
    p_dl.add_argument(
        "--on-conflict",
        choices=("overwrite", "skip"),
        default="overwrite",
        help="Behavior when a local file already exists (default: overwrite)",
    )
    p_dl.add_argument("--dry-run", action="store_true", help="Preview download actions without downloading")
    p_dl.add_argument("--json", action="store_true", help="Output JSON summary")
    p_dl.set_defaults(func=cmd_download)

    # trash
    p_trash = sub.add_parser("trash", help="Move an item inside GDRIVE_ROOT_FOLDER_ID to Drive Trash")
    p_trash.add_argument("path", nargs="?", default="", help="Relative path inside root folder")
    p_trash.add_argument("--id", default="", help="Target Drive file/folder ID (must be inside root folder)")
    p_trash.add_argument("--yes", action="store_true", help="Confirm moving the item to Trash")
    p_trash.add_argument("--json", action="store_true", help="Output JSON")
    p_trash.set_defaults(func=cmd_trash)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except DriveCliError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
