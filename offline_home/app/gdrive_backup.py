"""Daily local hot-backup & Google Drive sync for Offline Home Control energy archives,
plus Supervisor integration for `sabeechen/hassio-google-drive-backup`.

Security invariant:
- Google OAuth client secrets & refresh tokens are stored ONLY inside
  `<data_dir>/gdrive_backup_auth.json` with restrictive file permissions (`0o600`),
  never committed to Git and never returned in HTTP API responses.
"""

from __future__ import annotations

import asyncio
import calendar
import json
import logging
import os
import re
import sqlite3
import tarfile
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import aiohttp

from .energy_db import EnergyHistoryDB

logger = logging.getLogger(__name__)

BERLIN_TZ = ZoneInfo("Europe/Berlin")
SABEECHEN_REPO_URL = "https://github.com/sabeechen/hassio-google-drive-backup"
DEFAULT_DRIVE_FOLDER_NAME = "HomeAssistant_Energy_Backup"
DEFAULT_FULL_BACKUP_FOLDER_NAME = "Home Assistant"
GOOGLE_OAUTH_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_DRIVE_FILES_URL = "https://www.googleapis.com/drive/v3/files"
GOOGLE_DRIVE_UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/drive/v3/about?fields=user(emailAddress,displayName)"

FULL_BACKUP_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
WEEKDAY_DE_SHORT = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
_TIME_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_UPLOAD_CHUNK_BYTES = 8 * 1024 * 1024  # 8 MiB (exact multiple of 256 KiB required by Google Drive API)

DEFAULT_HA_BACKUP_CONFIG: dict[str, Any] = {
    "enabled": True,
    "interval": "weekly",
    "weekday": "monday",
    "day_of_month": 1,
    "time": "03:00",
    "max_local_backups": 2,
    "max_drive_backups": 5,
    "drive_folder_name": DEFAULT_FULL_BACKUP_FOLDER_NAME,
}


def sanitize_ha_backup_config(
    raw: dict[str, Any] | None, base: dict[str, Any] | None = None
) -> dict[str, Any]:
    cfg = dict(DEFAULT_HA_BACKUP_CONFIG)
    if isinstance(base, dict):
        cfg.update(base)
    if not isinstance(raw, dict):
        return cfg

    if "enabled" in raw and raw["enabled"] is not None:
        cfg["enabled"] = bool(raw["enabled"])
    if "interval" in raw and raw["interval"] is not None:
        iv = str(raw["interval"]).strip().lower()
        if iv not in ("weekly", "monthly"):
            raise ValueError("Intervall muss 'weekly' oder 'monthly' sein.")
        cfg["interval"] = iv
    if "weekday" in raw and raw["weekday"] is not None:
        wd = str(raw["weekday"]).strip().lower()
        if wd not in FULL_BACKUP_WEEKDAYS:
            raise ValueError(f"Ungültiger Wochentag '{wd}'.")
        cfg["weekday"] = wd
    if "day_of_month" in raw and raw["day_of_month"] is not None:
        dom = int(raw["day_of_month"])
        if not (1 <= dom <= 28):
            raise ValueError("Tag im Monat muss zwischen 1 und 28 liegen.")
        cfg["day_of_month"] = dom
    if "time" in raw and raw["time"] is not None:
        tm = str(raw["time"]).strip()[:5]
        if not _TIME_HHMM_RE.match(tm):
            raise ValueError("Uhrzeit muss im Format HH:MM (00:00–23:59) liegen.")
        cfg["time"] = tm
    if "max_local_backups" in raw and raw["max_local_backups"] is not None:
        ml = int(raw["max_local_backups"])
        if not (1 <= ml <= 20):
            raise ValueError("Lokale Aufbewahrung muss zwischen 1 und 20 liegen.")
        cfg["max_local_backups"] = ml
    if "max_drive_backups" in raw and raw["max_drive_backups"] is not None:
        md = int(raw["max_drive_backups"])
        if not (1 <= md <= 30):
            raise ValueError("Google-Drive-Aufbewahrung muss zwischen 1 und 30 liegen.")
        cfg["max_drive_backups"] = md
    if "drive_folder_name" in raw and raw["drive_folder_name"] is not None:
        fn = str(raw["drive_folder_name"]).strip()
        if fn:
            cfg["drive_folder_name"] = fn[:100]
    return cfg


def compute_next_ha_backup_run(
    cfg: dict[str, Any], now_loc: datetime | None = None
) -> dict[str, Any]:
    if not cfg.get("enabled", True):
        return {"next_run_iso": None, "next_run_label": "Deaktiviert"}

    now_loc = (now_loc or datetime.now(BERLIN_TZ)).astimezone(BERLIN_TZ)
    hh, mm = map(int, str(cfg.get("time") or "03:00").split(":"))
    iv = str(cfg.get("interval") or "weekly").lower()

    if iv == "monthly":
        dom = max(1, min(28, int(cfg.get("day_of_month") or 1)))
        cand = now_loc.replace(day=dom, hour=hh, minute=mm, second=0, microsecond=0)
        if cand <= now_loc:
            y, m = (cand.year + 1, 1) if cand.month == 12 else (cand.year, cand.month + 1)
            cand = cand.replace(year=y, month=m, day=dom)
    else:
        target_wd = FULL_BACKUP_WEEKDAYS.index(
            str(cfg.get("weekday") or "monday").lower()
            if str(cfg.get("weekday") or "").lower() in FULL_BACKUP_WEEKDAYS
            else "monday"
        )
        days_ahead = (target_wd - now_loc.weekday()) % 7
        cand = (now_loc + timedelta(days=days_ahead)).replace(
            hour=hh, minute=mm, second=0, microsecond=0
        )
        if cand <= now_loc:
            cand = cand + timedelta(days=7)

    wd_lbl = WEEKDAY_DE_SHORT[cand.weekday()]
    return {
        "next_run_iso": cand.isoformat(),
        "next_run_label": f"{wd_lbl}, {cand.strftime('%d.%m.%Y · %H:%M')} Uhr",
    }


def _derive_supervisor_root(api_base: str | None) -> str:
    base = (api_base or "http://supervisor/core/api").rstrip("/")
    if base.endswith("/core/api"):
        return base[: -len("/core/api")]
    if base.endswith("/api"):
        return base[: -len("/api")]
    return base


def _chmod_600(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def create_energy_backup_archive(
    db: EnergyHistoryDB,
    backup_root: Path,
    *,
    max_local_snapshots: int = 7,
) -> dict[str, Any]:
    """Create a crash-safe tar.gz archive containing SQLite hot-backup + CSV/TSV exports."""
    now_loc = datetime.now(BERLIN_TZ)
    snap_dir = backup_root / "snapshots"
    snap_dir.mkdir(parents=True, exist_ok=True)
    archive_name = f"energy_backup_{now_loc.strftime('%Y-%m-%d_%H%M%S')}.tar.gz"
    archive_path = snap_dir / archive_name

    manifest = {
        "created_at": now_loc.isoformat(),
        "backup_root": str(backup_root),
        "db_stats": db.stats_overview(),
    }

    with tempfile.TemporaryDirectory(prefix="ohc_backup_") as tmp_s:
        tmp_dir = Path(tmp_s)
        hot_db = tmp_dir / "energy_history.db"
        if db.db_path.is_file():
            with db._lock:
                src_conn = sqlite3.connect(str(db.db_path), timeout=30.0)
                try:
                    dst_conn = sqlite3.connect(str(hot_db))
                    try:
                        src_conn.backup(dst_conn)
                    finally:
                        dst_conn.close()
                finally:
                    src_conn.close()

        manifest_path = tmp_dir / "manifest.json"
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        tmp_archive = snap_dir / f".{archive_name}.tmp"
        added_files: list[str] = []
        with tarfile.open(tmp_archive, "w:gz") as tf:
            if hot_db.is_file():
                tf.add(hot_db, arcname="energy_history.db")
                added_files.append("energy_history.db")
            tf.add(manifest_path, arcname="manifest.json")
            added_files.append("manifest.json")

            for sub_name, glob_pat in (
                ("solarweb", "*.csv"),
                ("vicare", "*.csv"),
                ("vicare", "*.json"),
                ("ha_import", "*.tsv"),
            ):
                sub_dir = backup_root / sub_name
                if not sub_dir.is_dir():
                    continue
                for fpath in sorted(sub_dir.glob(glob_pat)):
                    if not fpath.is_file():
                        continue
                    arc = f"{sub_name}/{fpath.name}"
                    tf.add(fpath, arcname=arc)
                    added_files.append(arc)

        tmp_archive.replace(archive_path)

    # Prune old local snapshots beyond max_local_snapshots
    existing_snaps = sorted(
        snap_dir.glob("energy_backup_*.tar.gz"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old_snap in existing_snaps[max(1, max_local_snapshots) :]:
        try:
            old_snap.unlink()
        except OSError:
            pass

    size_bytes = archive_path.stat().st_size if archive_path.is_file() else 0
    return {
        "archive_path": str(archive_path),
        "archive_name": archive_name,
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 2),
        "file_count": len(added_files),
        "created_at": now_loc.isoformat(),
    }


class GoogleDriveBackupManager:
    """Manages local archive snapshots, Google Drive API v3 uploads, and Supervisor HA backups."""

    def __init__(
        self,
        *,
        data_dir: Path,
        backup_root: Path,
        supervisor_token: str | None = None,
        supervisor_api_base: str = "http://supervisor/core/api",
        folder_name: str = DEFAULT_DRIVE_FOLDER_NAME,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.backup_root = Path(backup_root)
        self.supervisor_token = (supervisor_token or "").strip() or None
        self.supervisor_root = _derive_supervisor_root(supervisor_api_base)
        self.auth_file = self.data_dir / "gdrive_backup_auth.json"
        self.status_file = self.data_dir / "gdrive_backup_status.json"
        self.folder_name = folder_name
        self._run_lock = asyncio.Lock()

    # ── Local Config & Status Persistence ─────────────────────────────────────

    def _read_auth(self) -> dict[str, Any]:
        if not self.auth_file.is_file():
            return {}
        try:
            raw = json.loads(self.auth_file.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _write_auth(self, data: dict[str, Any]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.auth_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        _chmod_600(tmp)
        tmp.replace(self.auth_file)
        _chmod_600(self.auth_file)

    def _read_status(self) -> dict[str, Any]:
        default_status: dict[str, Any] = {
            "last_run_at": None,
            "last_local_archive": None,
            "last_local_size_mb": None,
            "last_drive_upload_at": None,
            "last_drive_file_name": None,
            "last_drive_file_id": None,
            "last_error": None,
            "schedule_time": "03:30",
            "drive_folder_name": self.folder_name,
            "drive_retention_count": 14,
        }
        if not self.status_file.is_file():
            return default_status
        try:
            raw = json.loads(self.status_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                default_status.update(raw)
        except (OSError, json.JSONDecodeError):
            pass
        return default_status

    def _write_status(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self._read_status()
        cur.update(patch)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.status_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.status_file)
        return cur

    def is_drive_configured(self) -> bool:
        a = self._read_auth()
        return bool(a.get("client_id") and a.get("client_secret") and a.get("refresh_token"))

    def disconnect(self) -> None:
        if self.auth_file.is_file():
            try:
                self.auth_file.unlink()
            except OSError:
                pass
        self._write_status({"last_error": None})

    # ── Google OAuth2 Helpers ─────────────────────────────────────────────────

    @staticmethod
    def build_oauth_url(
        client_id: str,
        redirect_uri: str = "urn:ietf:wg:oauth:2.0:oob",
    ) -> str:
        cid = (client_id or "").strip()
        if not cid:
            raise ValueError("Google OAuth Client-ID fehlt.")
        params = {
            "client_id": cid,
            "redirect_uri": redirect_uri.strip() or "urn:ietf:wg:oauth:2.0:oob",
            "response_type": "code",
            "scope": "https://www.googleapis.com/auth/drive.file",
            "access_type": "offline",
            "prompt": "consent",
        }
        return f"{GOOGLE_OAUTH_AUTH_URL}?{urlencode(params)}"

    async def _fetch_access_token(
        self,
        sess: aiohttp.ClientSession,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
    ) -> str:
        async with sess.post(
            GOOGLE_OAUTH_TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=aiohttp.ClientTimeout(total=20),
        ) as resp:
            txt = await resp.text()
            if resp.status != 200:
                raise RuntimeError(f"Google OAuth Token-Refresh fehlgeschlagen (HTTP {resp.status}): {txt[:240]}")
            data = json.loads(txt)
            tok = str(data.get("access_token") or "").strip()
            if not tok:
                raise RuntimeError("Kein access_token von Google erhalten.")
            return tok

    async def _fetch_drive_account_email(
        self, sess: aiohttp.ClientSession, access_token: str
    ) -> str | None:
        try:
            async with sess.get(
                GOOGLE_USERINFO_URL,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
                return str(((data.get("user") or {}).get("emailAddress")) or "").strip() or None
        except Exception:  # noqa: BLE001
            return None

    async def exchange_auth_code(
        self,
        *,
        client_id: str,
        client_secret: str,
        code: str,
        redirect_uri: str = "urn:ietf:wg:oauth:2.0:oob",
        folder_id: str | None = None,
    ) -> dict[str, Any]:
        cid = (client_id or "").strip()
        csec = (client_secret or "").strip()
        acode = (code or "").strip()
        if not (cid and csec and acode):
            raise ValueError("Client-ID, Client-Secret und Auth-Code sind erforderlich.")
        async with aiohttp.ClientSession() as sess:
            async with sess.post(
                GOOGLE_OAUTH_TOKEN_URL,
                data={
                    "client_id": cid,
                    "client_secret": csec,
                    "code": acode,
                    "redirect_uri": (redirect_uri or "urn:ietf:wg:oauth:2.0:oob").strip(),
                    "grant_type": "authorization_code",
                },
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                txt = await resp.text()
                if resp.status != 200:
                    raise RuntimeError(f"Auth-Code-Tausch fehlgeschlagen (HTTP {resp.status}): {txt[:240]}")
                tok_data = json.loads(txt)
            rtok = str(tok_data.get("refresh_token") or "").strip()
            if not rtok:
                raise RuntimeError("Google hat kein refresh_token geliefert (prompt=consent prüfen).")
            at = str(tok_data.get("access_token") or "").strip()
            email = await self._fetch_drive_account_email(sess, at) if at else None
        self._write_auth(
            {
                "client_id": cid,
                "client_secret": csec,
                "refresh_token": rtok,
                "folder_name": self.folder_name,
                "folder_id": (folder_id or "").strip() or None,
                "account_email": email,
            }
        )
        self._write_status({"last_error": None})
        return {"configured": True, "account_email": email, "folder_name": self.folder_name}

    async def save_credentials(
        self,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        folder_id: str | None = None,
    ) -> dict[str, Any]:
        cid = (client_id or "").strip()
        csec = (client_secret or "").strip()
        rtok = (refresh_token or "").strip()
        if not (cid and csec and rtok):
            raise ValueError("Client-ID, Client-Secret und Refresh-Token sind erforderlich.")
        async with aiohttp.ClientSession() as sess:
            at = await self._fetch_access_token(
                sess, client_id=cid, client_secret=csec, refresh_token=rtok
            )
            email = await self._fetch_drive_account_email(sess, at)
        self._write_auth(
            {
                "client_id": cid,
                "client_secret": csec,
                "refresh_token": rtok,
                "folder_name": self.folder_name,
                "folder_id": (folder_id or "").strip() or None,
                "account_email": email,
            }
        )
        self._write_status({"last_error": None})
        return {"configured": True, "account_email": email, "folder_name": self.folder_name}

    # ── Google Drive v3 Upload & Folder Management ────────────────────────────

    async def _ensure_named_drive_folder(
        self,
        sess: aiohttp.ClientSession,
        access_token: str,
        folder_name: str,
        auth: dict[str, Any],
        *,
        auth_key: str = "folder_id",
    ) -> str:
        headers = {"Authorization": f"Bearer {access_token}"}
        saved_fid = str(auth.get(auth_key) or "").strip()
        if saved_fid:
            async with sess.get(
                f"{GOOGLE_DRIVE_FILES_URL}/{saved_fid}",
                params={"fields": "id,name,trashed"},
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status == 200:
                    meta = await resp.json()
                    if not meta.get("trashed") and str(meta.get("name") or "") == folder_name:
                        return str(meta["id"])

        safe_name = folder_name.replace("'", "\\'")
        q = (
            f"name='{safe_name}' and "
            "mimeType='application/vnd.google-apps.folder' and trashed=false"
        )
        async with sess.get(
            GOOGLE_DRIVE_FILES_URL,
            params={
                "q": q,
                "orderBy": "createdTime asc",
                "fields": "files(id,name)",
                "pageSize": 5,
            },
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status == 200:
                files = (await resp.json()).get("files") or []
                if files:
                    fid = str(files[0]["id"])
                    auth[auth_key] = fid
                    self._write_auth(auth)
                    return fid

        async with sess.post(
            GOOGLE_DRIVE_FILES_URL,
            headers={**headers, "Content-Type": "application/json"},
            json={
                "name": folder_name,
                "mimeType": "application/vnd.google-apps.folder",
            },
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            txt = await resp.text()
            if resp.status not in (200, 201):
                raise RuntimeError(f"Drive-Ordner '{folder_name}' konnte nicht angelegt werden (HTTP {resp.status}): {txt[:200]}")
            created = json.loads(txt)
            fid = str(created["id"])
            auth[auth_key] = fid
            self._write_auth(auth)
            return fid

    async def _ensure_drive_folder(
        self, sess: aiohttp.ClientSession, access_token: str, auth: dict[str, Any]
    ) -> str:
        return await self._ensure_named_drive_folder(
            sess, access_token, self.folder_name, auth, auth_key="folder_id"
        )

    async def list_drive_folder_files(
        self,
        folder_name: str,
        *,
        auth_key: str = "full_backup_folder_id",
        name_suffix: str = ".tar",
    ) -> list[dict[str, Any]]:
        auth = self._read_auth()
        cid = str(auth.get("client_id") or "").strip()
        csec = str(auth.get("client_secret") or "").strip()
        rtok = str(auth.get("refresh_token") or "").strip()
        if not (cid and csec and rtok):
            return []
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as sess:
            access_token = await self._fetch_access_token(
                sess, client_id=cid, client_secret=csec, refresh_token=rtok
            )
            folder_id = await self._ensure_named_drive_folder(
                sess, access_token, folder_name, auth, auth_key=auth_key
            )
            async with sess.get(
                GOOGLE_DRIVE_FILES_URL,
                params={
                    "q": f"'{folder_id}' in parents and mimeType!='application/vnd.google-apps.folder' and trashed=false",
                    "orderBy": "createdTime desc",
                    "fields": "files(id,name,size,createdTime)",
                    "pageSize": 50,
                },
                headers={"Authorization": f"Bearer {access_token}"},
            ) as list_resp:
                if list_resp.status != 200:
                    return []
                out: list[dict[str, Any]] = []
                for f in (await list_resp.json()).get("files") or []:
                    nm = str(f.get("name") or "")
                    nm_low = nm.lower()
                    if "emergency_kit" in nm_low:
                        continue
                    if name_suffix and not nm_low.endswith(name_suffix.lower()):
                        continue
                    sz_raw = f.get("size")
                    sz_b = int(sz_raw) if str(sz_raw or "").isdigit() else None
                    out.append(
                        {
                            "id": f.get("id"),
                            "name": nm,
                            "created_at": f.get("createdTime"),
                            "size_bytes": sz_b,
                            "size_mb": round(sz_b / (1024 * 1024), 1) if sz_b is not None else None,
                        }
                    )
                return out

    async def prune_drive_folder(
        self,
        folder_name: str,
        *,
        auth_key: str = "full_backup_folder_id",
        max_keep: int = 5,
        name_suffix: str = ".tar",
    ) -> list[str]:
        items = await self.list_drive_folder_files(
            folder_name, auth_key=auth_key, name_suffix=name_suffix
        )
        if len(items) <= max_keep:
            return []
        auth = self._read_auth()
        cid = str(auth.get("client_id") or "").strip()
        csec = str(auth.get("client_secret") or "").strip()
        rtok = str(auth.get("refresh_token") or "").strip()
        if not (cid and csec and rtok):
            return []
        deleted: list[str] = []
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as sess:
            access_token = await self._fetch_access_token(
                sess, client_id=cid, client_secret=csec, refresh_token=rtok
            )
            for old in items[max(1, max_keep) :]:
                nm_low = str(old.get("name") or "").lower()
                if "emergency_kit" in nm_low or not nm_low.endswith(".tar"):
                    continue
                fid = old.get("id")
                if not fid:
                    continue
                async with sess.delete(
                    f"{GOOGLE_DRIVE_FILES_URL}/{fid}",
                    headers={"Authorization": f"Bearer {access_token}"},
                ) as d_resp:
                    if d_resp.status in (200, 204):
                        deleted.append(str(old.get("name") or fid))
        return deleted

    async def stream_supervisor_backup_to_drive(
        self,
        *,
        slug: str,
        filename: str,
        folder_name: str = DEFAULT_FULL_BACKUP_FOLDER_NAME,
        auth_key: str = "full_backup_folder_id",
        progress_cb: Any = None,
    ) -> dict[str, Any]:
        """Stream a large Supervisor .tar snapshot directly to Google Drive in 8 MiB chunks."""
        if not self.supervisor_token:
            raise RuntimeError("Supervisor-API für Backup-Download nicht verfügbar.")
        auth = self._read_auth()
        cid = str(auth.get("client_id") or "").strip()
        csec = str(auth.get("client_secret") or "").strip()
        rtok = str(auth.get("refresh_token") or "").strip()
        if not (cid and csec and rtok):
            raise RuntimeError("Google Drive Zugangsdaten nicht eingerichtet.")

        timeout = aiohttp.ClientTimeout(total=2400, sock_read=120)
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            access_token = await self._fetch_access_token(
                sess, client_id=cid, client_secret=csec, refresh_token=rtok
            )
            folder_id = await self._ensure_named_drive_folder(
                sess, access_token, folder_name, auth, auth_key=auth_key
            )

            dl_url = f"{self.supervisor_root}/backups/{slug}/download"
            async with sess.get(
                dl_url,
                headers={"Authorization": f"Bearer {self.supervisor_token}"},
            ) as dl_resp:
                if dl_resp.status != 200:
                    err_txt = (await dl_resp.text())[:240]
                    raise RuntimeError(
                        f"Supervisor Backup-Download ({slug}) fehlgeschlagen (HTTP {dl_resp.status}): {err_txt}"
                    )
                cl_hdr = dl_resp.headers.get("Content-Length")
                total_bytes = int(cl_hdr) if cl_hdr and cl_hdr.isdigit() else None

                init_headers = {
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json; charset=UTF-8",
                    "X-Upload-Content-Type": "application/x-tar",
                }
                if total_bytes is not None:
                    init_headers["X-Upload-Content-Length"] = str(total_bytes)

                async with sess.post(
                    f"{GOOGLE_DRIVE_UPLOAD_URL}?uploadType=resumable&fields=id,name,size",
                    headers=init_headers,
                    json={"name": filename, "parents": [folder_id]},
                ) as init_resp:
                    if init_resp.status not in (200, 201):
                        txt = await init_resp.text()
                        raise RuntimeError(
                            f"Drive-Upload-Init fehlgeschlagen (HTTP {init_resp.status}): {txt[:200]}"
                        )
                    upload_uri = init_resp.headers.get("Location")
                    if not upload_uri:
                        raise RuntimeError("Drive-Upload hat keine Upload-URI zurückgegeben.")

                uploaded_json: dict[str, Any] = {}
                buf = bytearray()
                offset = 0

                async def _send_chunk(chunk_bytes: bytes, *, is_final: bool) -> dict[str, Any] | None:
                    end_idx = offset + len(chunk_bytes) - 1
                    if total_bytes is not None:
                        total_str = str(total_bytes)
                    elif is_final:
                        total_str = str(offset + len(chunk_bytes))
                    else:
                        total_str = "*"
                    headers = {
                        "Content-Type": "application/x-tar",
                        "Content-Length": str(len(chunk_bytes)),
                        "Content-Range": f"bytes {offset}-{end_idx}/{total_str}",
                    }
                    async with sess.put(upload_uri, headers=headers, data=chunk_bytes) as put_resp:
                        if put_resp.status in (200, 201):
                            return json.loads(await put_resp.text())
                        if put_resp.status == 308:
                            return None
                        p_txt = (await put_resp.text())[:240]
                        raise RuntimeError(
                            f"Drive Chunk-Upload fehlgeschlagen bei Byte {offset} (HTTP {put_resp.status}): {p_txt}"
                        )

                async for net_chunk in dl_resp.content.iter_chunked(512 * 1024):
                    buf.extend(net_chunk)
                    while len(buf) >= _UPLOAD_CHUNK_BYTES:
                        piece = bytes(buf[:_UPLOAD_CHUNK_BYTES])
                        del buf[:_UPLOAD_CHUNK_BYTES]
                        is_last = total_bytes is not None and (offset + len(piece) >= total_bytes) and len(buf) == 0
                        res = await _send_chunk(piece, is_final=is_last)
                        offset += len(piece)
                        if res:
                            uploaded_json = res
                        if progress_cb:
                            progress_cb(offset, total_bytes)

                if len(buf) > 0:
                    piece = bytes(buf)
                    buf.clear()
                    res = await _send_chunk(piece, is_final=True)
                    offset += len(piece)
                    if res:
                        uploaded_json = res
                    if progress_cb:
                        progress_cb(offset, total_bytes or offset)

        return {
            "file_id": uploaded_json.get("id"),
            "file_name": uploaded_json.get("name") or filename,
            "folder_id": folder_id,
            "folder_name": folder_name,
            "size_bytes": offset,
            "size_mb": round(offset / (1024 * 1024), 1),
            "uploaded_at": datetime.now(BERLIN_TZ).isoformat(),
        }

    async def upload_archive_to_drive(self, archive_path: Path) -> dict[str, Any]:
        auth = self._read_auth()
        cid = str(auth.get("client_id") or "").strip()
        csec = str(auth.get("client_secret") or "").strip()
        rtok = str(auth.get("refresh_token") or "").strip()
        if not (cid and csec and rtok):
            raise RuntimeError("Google Drive Zugangsdaten nicht eingerichtet.")

        total_bytes = archive_path.stat().st_size
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as sess:
            access_token = await self._fetch_access_token(
                sess, client_id=cid, client_secret=csec, refresh_token=rtok
            )
            folder_id = await self._ensure_drive_folder(sess, access_token, auth)

            # Resumable upload session
            init_headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": "application/gzip",
                "X-Upload-Content-Length": str(total_bytes),
            }
            async with sess.post(
                f"{GOOGLE_DRIVE_UPLOAD_URL}?uploadType=resumable&fields=id,name,size",
                headers=init_headers,
                json={"name": archive_path.name, "parents": [folder_id]},
            ) as init_resp:
                if init_resp.status not in (200, 201):
                    txt = await init_resp.text()
                    raise RuntimeError(f"Drive-Upload-Init fehlgeschlagen (HTTP {init_resp.status}): {txt[:200]}")
                upload_uri = init_resp.headers.get("Location")
                if not upload_uri:
                    raise RuntimeError("Drive-Upload hat keine Upload-URI zurückgegeben.")

            raw_bytes = archive_path.read_bytes()
            async with sess.put(
                upload_uri,
                headers={
                    "Content-Type": "application/gzip",
                    "Content-Length": str(total_bytes),
                },
                data=raw_bytes,
            ) as up_resp:
                up_txt = await up_resp.text()
                if up_resp.status not in (200, 201):
                    raise RuntimeError(f"Drive-Upload fehlgeschlagen (HTTP {up_resp.status}): {up_txt[:200]}")
                uploaded = json.loads(up_txt)

            # Retention: keep latest 14 archives in HomeAssistant_Energy_Backup
            retention = int(self._read_status().get("drive_retention_count") or 14)
            try:
                async with sess.get(
                    GOOGLE_DRIVE_FILES_URL,
                    params={
                        "q": f"'{folder_id}' in parents and trashed=false",
                        "orderBy": "createdTime desc",
                        "fields": "files(id,name,createdTime)",
                        "pageSize": 50,
                    },
                    headers={"Authorization": f"Bearer {access_token}"},
                ) as list_resp:
                    if list_resp.status == 200:
                        items = [
                            f
                            for f in ((await list_resp.json()).get("files") or [])
                            if str(f.get("name") or "").startswith("energy_backup_")
                        ]
                        for old in items[retention:]:
                            await sess.delete(
                                f"{GOOGLE_DRIVE_FILES_URL}/{old['id']}",
                                headers={"Authorization": f"Bearer {access_token}"},
                            )
            except Exception as exc:  # noqa: BLE001
                logger.debug("Drive-Aufbewahrungsbereinigung übersprungen: %s", exc)

        return {
            "file_id": uploaded.get("id"),
            "file_name": uploaded.get("name") or archive_path.name,
            "folder_id": folder_id,
            "folder_name": self.folder_name,
            "uploaded_at": datetime.now(BERLIN_TZ).isoformat(),
        }

    # ── Orchestrated Backup Run ───────────────────────────────────────────────

    async def run_backup(
        self,
        db: EnergyHistoryDB,
        *,
        upload_to_drive: bool = True,
    ) -> dict[str, Any]:
        if self._run_lock.locked():
            return {"status": "busy", "message": "Sicherung läuft bereits.", "status_info": self._read_status()}

        async with self._run_lock:
            snap = await asyncio.to_thread(
                create_energy_backup_archive, db, self.backup_root
            )
            now_iso = datetime.now(BERLIN_TZ).isoformat()
            patch: dict[str, Any] = {
                "last_run_at": now_iso,
                "last_local_archive": snap["archive_name"],
                "last_local_size_mb": snap["size_mb"],
                "last_error": None,
            }
            drive_res: dict[str, Any] | None = None
            drive_pending_auth = False

            if upload_to_drive:
                if self.is_drive_configured():
                    try:
                        drive_res = await self.upload_archive_to_drive(
                            Path(snap["archive_path"])
                        )
                        patch["last_drive_upload_at"] = drive_res["uploaded_at"]
                        patch["last_drive_file_name"] = drive_res["file_name"]
                        patch["last_drive_file_id"] = drive_res["file_id"]
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Google Drive Sync fehlgeschlagen: %s", exc)
                        patch["last_error"] = str(exc)
                else:
                    drive_pending_auth = True

            status_info = self._write_status(patch)
            db.log_migration(
                "energy_backup",
                "ok" if not patch.get("last_error") else "partial",
                {
                    "local_archive": snap["archive_name"],
                    "size_mb": snap["size_mb"],
                    "drive_uploaded": bool(drive_res),
                    "drive_pending_auth": drive_pending_auth,
                    "error": patch.get("last_error"),
                },
            )
            return {
                "status": "ok",
                "local": snap,
                "drive": drive_res,
                "drive_pending_auth": drive_pending_auth,
                "status_info": status_info,
            }

    def should_run_daily_now(self, now_loc: datetime | None = None) -> bool:
        """Return True once per day after 03:30 Europe/Berlin if today has no backup run yet."""
        now_loc = now_loc or datetime.now(BERLIN_TZ)
        if (now_loc.hour, now_loc.minute) < (3, 30):
            return False
        st = self._read_status()
        last_run = str(st.get("last_run_at") or "")
        today_prefix = now_loc.strftime("%Y-%m-%d")
        return not last_run.startswith(today_prefix)

    # ── Supervisor HA Backups & `sabeechen/hassio-google-drive-backup` ────────

    async def _sup_req(
        self,
        sess: aiohttp.ClientSession,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float = 20.0,
    ) -> tuple[int, dict[str, Any] | str]:
        if not self.supervisor_token:
            return (0, "Kein SUPERVISOR_TOKEN verfügbar")
        url = f"{self.supervisor_root}{path}"
        headers = {
            "Authorization": f"Bearer {self.supervisor_token}",
            "Content-Type": "application/json",
        }
        try:
            async with sess.request(
                method,
                url,
                headers=headers,
                json=json_body,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                txt = await resp.text()
                try:
                    parsed = json.loads(txt)
                    return (resp.status, parsed)
                except json.JSONDecodeError:
                    return (resp.status, txt)
        except Exception as exc:  # noqa: BLE001
            return (0, str(exc))

    async def get_ha_backup_and_addon_status(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "supervisor_available": bool(self.supervisor_token),
            "ha_backups_count": 0,
            "ha_latest_backup": None,
            "active_parallel_backup_addons": [],
            "sabeechen_addon": {
                "installed": False,
                "state": "not_installed",
                "slug": None,
                "name": "Home Assistant Google Drive Backup",
                "version": None,
                "webui": None,
                "ingress": False,
                "ingress_entry": None,
            },
        }
        if not self.supervisor_token:
            return out

        async with aiohttp.ClientSession() as sess:
            st_b, b_res = await self._sup_req(sess, "GET", "/backups", timeout=10.0)
            if st_b == 200 and isinstance(b_res, dict):
                bks = ((b_res.get("data") or {}).get("backups") or [])
                out["ha_backups_count"] = len(bks)
                if bks:
                    bks_sorted = sorted(bks, key=lambda x: str(x.get("date") or ""), reverse=True)
                    latest = bks_sorted[0]
                    size_val = latest.get("size")
                    out["ha_latest_backup"] = {
                        "slug": latest.get("slug"),
                        "name": latest.get("name"),
                        "date": latest.get("date"),
                        "type": latest.get("type"),
                        "size_mb": round(float(size_val), 1) if isinstance(size_val, (int, float)) else None,
                    }

            st_a, a_res = await self._sup_req(sess, "GET", "/addons", timeout=10.0)
            if st_a == 200 and isinstance(a_res, dict):
                addons = ((a_res.get("data") or {}).get("addons") or [])
                for ad in addons:
                    slug = str(ad.get("slug") or "")
                    name = str(ad.get("name") or "")
                    repo = str(ad.get("repository") or "")
                    state = str(ad.get("state") or "").lower()
                    if (
                        state == "started"
                        and "offline_home" not in slug.lower()
                        and ("backup" in slug.lower() or "backup" in name.lower())
                    ):
                        out["active_parallel_backup_addons"].append(name or slug)
                    if (
                        not out["sabeechen_addon"].get("installed")
                        and (
                            "google_drive_backup" in slug.lower()
                            or "google_drive_backup" in repo.lower()
                            or "google drive backup" in name.lower()
                        )
                    ):
                        _, info_res = await self._sup_req(sess, "GET", f"/addons/{slug}/info", timeout=10.0)
                        info_d = (info_res.get("data") if isinstance(info_res, dict) else {}) or {}
                        out["sabeechen_addon"] = {
                            "installed": True,
                            "state": ad.get("state") or info_d.get("state") or "unknown",
                            "slug": slug,
                            "name": name or info_d.get("name"),
                            "version": ad.get("version") or info_d.get("version"),
                            "webui": info_d.get("webui"),
                            "ingress": bool(info_d.get("ingress")),
                            "ingress_entry": info_d.get("ingress_entry"),
                            "ingress_panel": bool(info_d.get("ingress_panel")),
                        }
        return out

    async def install_sabeechen_gdrive_addon(self) -> dict[str, Any]:
        """Register `sabeechen/hassio-google-drive-backup`, install, and start it via Supervisor."""
        if not self.supervisor_token:
            raise RuntimeError("Supervisor-API nicht verfügbar.")

        async with aiohttp.ClientSession() as sess:
            # Check if already installed
            cur = await self.get_ha_backup_and_addon_status()
            addon = cur["sabeechen_addon"]
            target_slug = addon.get("slug")

            if not addon.get("installed"):
                # 1) Add repository (Supervisor accepts both old & new repo registration endpoints)
                st_r, res_r = await self._sup_req(
                    sess,
                    "POST",
                    "/store/repositories",
                    json_body={"repository": SABEECHEN_REPO_URL},
                    timeout=60.0,
                )
                if st_r not in (200, 201, 400):
                    # Try fallback check via /store first in case it's already added
                    logger.info("Store repo add returned HTTP %s: %s", st_r, res_r)
                await self._sup_req(sess, "POST", "/store/reload", timeout=45.0)

                # 2) Locate slug in /store
                st_s, store_res = await self._sup_req(sess, "GET", "/store", timeout=20.0)
                if st_s == 200 and isinstance(store_res, dict):
                    store_addons = ((store_res.get("data") or {}).get("addons") or [])
                    for item in store_addons:
                        sl = str(item.get("slug") or "")
                        nm = str(item.get("name") or "")
                        rp = str(item.get("repository") or "")
                        if (
                            "google_drive_backup" in sl.lower()
                            or "hassio-google-drive-backup" in rp.lower()
                            or "google drive backup" in nm.lower()
                        ):
                            target_slug = sl
                            break
                if not target_slug:
                    raise RuntimeError(
                        "Add-on 'Home Assistant Google Drive Backup' konnte im Supervisor Store nicht gefunden werden."
                    )

                # 3) Install
                st_i, res_i = await self._sup_req(
                    sess, "POST", f"/addons/{target_slug}/install", timeout=240.0
                )
                if st_i not in (200, 201):
                    raise RuntimeError(f"Installation von {target_slug} fehlgeschlagen (HTTP {st_i}): {res_i}")

            # 4) Start if not started
            if target_slug:
                await self._sup_req(sess, "POST", f"/addons/{target_slug}/start", timeout=60.0)

        return await self.get_ha_backup_and_addon_status()

    async def build_status_payload(self) -> dict[str, Any]:
        auth = self._read_auth()
        status = self._read_status()
        ha_status = await self.get_ha_backup_and_addon_status()
        return {
            "running": self._run_lock.locked(),
            "drive_configured": self.is_drive_configured(),
            "account_email": auth.get("account_email"),
            "folder_name": self.folder_name,
            "folder_id": auth.get("folder_id"),
            "status": status,
            "ha_backup": ha_status,
        }


class HAFullBackupManager:
    """Scheduled & on-demand HA Full Snapshots via Supervisor + Google Drive sync & rotation."""

    def __init__(
        self,
        *,
        data_dir: Path,
        drive_manager: GoogleDriveBackupManager,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.drive = drive_manager
        self.config_file = self.data_dir / "ha_full_backup_config.json"
        self.status_file = self.data_dir / "ha_full_backup_status.json"
        self._job_lock = asyncio.Lock()
        self._drive_cache: tuple[float, list[dict[str, Any]]] | None = None
        self._progress: dict[str, Any] = {
            "running": False,
            "step": "idle",
            "step_label": "",
            "progress_pct": 0,
            "started_at": None,
            "detail": "",
        }
        self._ensure_default_config_file()

    def _ensure_default_config_file(self) -> None:
        if not self.config_file.is_file():
            self._write_json(self.config_file, dict(DEFAULT_HA_BACKUP_CONFIG))

    @staticmethod
    def _read_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
        out = dict(default)
        if not path.is_file():
            return out
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                out.update(raw)
        except (OSError, json.JSONDecodeError):
            pass
        return out

    def _write_json(self, path: Path, payload: dict[str, Any]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def get_config(self) -> dict[str, Any]:
        cfg = sanitize_ha_backup_config(
            self._read_json(self.config_file, DEFAULT_HA_BACKUP_CONFIG)
        )
        if cfg.get("drive_folder_name") == "HomeAssistant_Full_Backups":
            cfg["drive_folder_name"] = DEFAULT_FULL_BACKUP_FOLDER_NAME
            self._write_json(self.config_file, cfg)
        return cfg

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_config()
        updated = sanitize_ha_backup_config(patch, base=cur)
        self._write_json(self.config_file, updated)
        return updated

    def _read_status(self) -> dict[str, Any]:
        default_st: dict[str, Any] = {
            "last_run_at": None,
            "last_scheduled_date": None,
            "last_trigger": None,
            "last_backup_slug": None,
            "last_backup_name": None,
            "last_backup_size_mb": None,
            "last_drive_upload_at": None,
            "last_drive_file_name": None,
            "last_drive_file_id": None,
            "last_pruned_local": [],
            "last_pruned_drive": [],
            "last_error": None,
        }
        return self._read_json(self.status_file, default_st)

    def _write_status(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self._read_status()
        cur.update(patch)
        self._write_json(self.status_file, cur)
        return cur

    def should_run_scheduled_now(self, now_loc: datetime | None = None) -> bool:
        cfg = self.get_config()
        if not cfg.get("enabled", True):
            return False
        now_loc = (now_loc or datetime.now(BERLIN_TZ)).astimezone(BERLIN_TZ)
        today_str = now_loc.strftime("%Y-%m-%d")
        st = self._read_status()
        if str(st.get("last_scheduled_date") or "") == today_str:
            return False

        hh, mm = map(int, str(cfg.get("time") or "03:00").split(":"))
        if (now_loc.hour, now_loc.minute) < (hh, mm):
            return False

        iv = str(cfg.get("interval") or "weekly").lower()
        if iv == "monthly":
            return now_loc.day == int(cfg.get("day_of_month") or 1)
        wd_idx = FULL_BACKUP_WEEKDAYS.index(
            str(cfg.get("weekday") or "monday").lower()
        )
        return now_loc.weekday() == wd_idx

    async def _list_supervisor_backups(self) -> list[dict[str, Any]]:
        if not self.drive.supervisor_token:
            return []
        async with aiohttp.ClientSession() as sess:
            st, res = await self.drive._sup_req(sess, "GET", "/backups", timeout=15.0)
        if st != 200 or not isinstance(res, dict):
            return []
        bks = ((res.get("data") or {}).get("backups") or [])
        items: list[dict[str, Any]] = []
        for b in bks:
            sz = b.get("size")
            items.append(
                {
                    "slug": str(b.get("slug") or ""),
                    "name": str(b.get("name") or b.get("slug") or "Backup"),
                    "date": str(b.get("date") or ""),
                    "type": str(b.get("type") or "full").lower(),
                    "size_mb": round(float(sz), 1) if isinstance(sz, (int, float)) else None,
                }
            )
        items.sort(key=lambda x: str(x.get("date") or ""), reverse=True)
        return items

    async def prune_local_full_backups(self, max_keep: int) -> list[str]:
        """Keep at most `max_keep` local backups of type == 'full' (never touches partial backups)."""
        all_bks = await self._list_supervisor_backups()
        full_bks = [b for b in all_bks if b.get("type") == "full" and b.get("slug")]
        keep_n = max(1, int(max_keep))
        if len(full_bks) <= keep_n:
            return []
        pruned: list[str] = []
        async with aiohttp.ClientSession() as sess:
            for old in full_bks[keep_n:]:
                slug = str(old["slug"])
                st, _ = await self.drive._sup_req(sess, "DELETE", f"/backups/{slug}", timeout=30.0)
                if st in (200, 204):
                    pruned.append(f"{old.get('name') or slug} ({slug})")
        return pruned

    async def prune_local_all_snapshots(
        self, max_keep: int, *, preserve_slugs: set[str] | None = None
    ) -> list[str]:
        """Keep at most `max_keep` newest local snapshots overall, always keeping `preserve_slugs`."""
        all_bks = await self._list_supervisor_backups()
        keep_n = max(1, int(max_keep))
        if len(all_bks) <= keep_n:
            return []
        keep_set: set[str] = set()
        for b in all_bks:
            s = str(b.get("slug") or "")
            if s and preserve_slugs and s in preserve_slugs and len(keep_set) < keep_n:
                keep_set.add(s)
        for b in all_bks:
            if len(keep_set) >= keep_n:
                break
            s = str(b.get("slug") or "")
            if s:
                keep_set.add(s)

        pruned: list[str] = []
        async with aiohttp.ClientSession() as sess:
            for old in all_bks:
                slug = str(old.get("slug") or "")
                if not slug or slug in keep_set:
                    continue
                st, _ = await self.drive._sup_req(sess, "DELETE", f"/backups/{slug}", timeout=30.0)
                if st in (200, 204):
                    pruned.append(f"{old.get('name') or slug} ({slug})")
        return pruned

    async def sync_existing_backup_to_drive(
        self, *, slug: str | None = None, prune_all_local_to_max: bool = False
    ) -> dict[str, Any]:
        """Upload an existing Supervisor full snapshot to Drive folder `Home Assistant` and prune."""
        if self._job_lock.locked():
            return {
                "status": "busy",
                "message": "Backup-/Sync-Vorgang läuft bereits.",
                "progress": dict(self._progress),
            }

        async with self._job_lock:
            cfg = self.get_config()
            now_loc = datetime.now(BERLIN_TZ)
            target_folder = str(cfg.get("drive_folder_name") or DEFAULT_FULL_BACKUP_FOLDER_NAME)
            self._progress = {
                "running": True,
                "step": "uploading",
                "step_label": "1/2 · Suche bestehenden HA-Voll-Snapshot…",
                "progress_pct": 10,
                "started_at": now_loc.isoformat(),
                "detail": target_folder,
            }
            try:
                if not self.drive.supervisor_token:
                    raise RuntimeError("Supervisor-API nicht verfügbar.")
                all_bks = await self._list_supervisor_backups()
                target = (
                    next((b for b in all_bks if b.get("slug") == slug), None)
                    if slug
                    else next((b for b in all_bks if b.get("type") == "full"), None)
                )
                if not target or not target.get("slug"):
                    raise RuntimeError("Kein passender lokaler HA-Voll-Snapshot gefunden.")
                use_slug = str(target["slug"])
                size_mb = target.get("size_mb")
                b_name = str(target.get("name") or use_slug)

                if not self.drive.is_drive_configured():
                    raise RuntimeError("Google Drive Zugangsdaten nicht eingerichtet.")

                self._progress.update(
                    {
                        "step": "uploading",
                        "step_label": f"1/2 · Lade '{b_name}' ({size_mb or '?'} MB) nach Google Drive…",
                        "progress_pct": 20,
                        "detail": f"Ziel: {target_folder}",
                    }
                )

                def _on_prog(done_b: int, tot_b: int | None) -> None:
                    if tot_b and tot_b > 0:
                        frac = min(1.0, done_b / float(tot_b))
                        self._progress["progress_pct"] = int(20 + round(frac * 65))
                        self._progress["detail"] = (
                            f"{round(done_b / (1024 * 1024), 1)} / {round(tot_b / (1024 * 1024), 1)} MB"
                        )

                date_part = str(target.get("date") or "")[:10] or now_loc.strftime("%Y-%m-%d")
                drive_fname = f"ha_full_backup_{date_part}_{use_slug}.tar"
                drive_res = await self.drive.stream_supervisor_backup_to_drive(
                    slug=use_slug,
                    filename=drive_fname,
                    folder_name=target_folder,
                    auth_key="full_backup_folder_id",
                    progress_cb=_on_prog,
                )

                self._progress.update(
                    {
                        "step": "pruning",
                        "step_label": "2/2 · Bereinige lokale Snapshots & Google Drive…",
                        "progress_pct": 92,
                        "detail": f"Lokal max. {cfg['max_local_backups']} · Drive max. {cfg['max_drive_backups']}",
                    }
                )
                pruned_local = (
                    await self.prune_local_all_snapshots(
                        int(cfg["max_local_backups"]), preserve_slugs={use_slug}
                    )
                    if prune_all_local_to_max
                    else await self.prune_local_full_backups(int(cfg["max_local_backups"]))
                )
                pruned_drive = await self.drive.prune_drive_folder(
                    target_folder,
                    auth_key="full_backup_folder_id",
                    max_keep=int(cfg["max_drive_backups"]),
                    name_suffix=".tar",
                )
                self._drive_cache = None

                patch: dict[str, Any] = {
                    "last_run_at": str(target.get("date") or now_loc.isoformat()),
                    "last_trigger": "sync_existing",
                    "last_backup_slug": use_slug,
                    "last_backup_name": b_name,
                    "last_backup_size_mb": size_mb,
                    "last_drive_upload_at": drive_res["uploaded_at"],
                    "last_drive_file_name": drive_res["file_name"],
                    "last_drive_file_id": drive_res["file_id"],
                    "last_pruned_local": pruned_local,
                    "last_pruned_drive": pruned_drive,
                    "last_error": None,
                }
                status_info = self._write_status(patch)
                self._progress = {
                    "running": False,
                    "step": "done",
                    "step_label": f"Fertig · '{b_name}' ({size_mb or '?'} MB) nach '{target_folder}' gesichert",
                    "progress_pct": 100,
                    "started_at": now_loc.isoformat(),
                    "detail": f"Bereinigt: {len(pruned_local)} lokal, {len(pruned_drive)} Drive",
                }
                return {
                    "status": "ok",
                    "slug": use_slug,
                    "drive": drive_res,
                    "pruned_local": pruned_local,
                    "pruned_drive": pruned_drive,
                    "status_info": status_info,
                }
            except Exception as exc:  # noqa: BLE001
                logger.warning("HA Bestands-Sync fehlgeschlagen: %s", exc)
                self._write_status({"last_error": str(exc)})
                self._progress = {
                    "running": False,
                    "step": "error",
                    "step_label": f"Fehler: {exc}",
                    "progress_pct": 0,
                    "started_at": now_loc.isoformat(),
                    "detail": str(exc),
                }
                raise

    async def run_full_backup(self, *, trigger: str = "manual") -> dict[str, Any]:
        if self._job_lock.locked():
            return {"status": "busy", "message": "Vollbackup läuft bereits.", "progress": dict(self._progress)}

        async with self._job_lock:
            cfg = self.get_config()
            now_loc = datetime.now(BERLIN_TZ)
            label = f"OHC Vollbackup {now_loc.strftime('%Y-%m-%d %H:%M')}"
            self._progress = {
                "running": True,
                "step": "creating",
                "step_label": "1/3 · Erstelle Home-Assistant-Vollbackup…",
                "progress_pct": 12,
                "started_at": now_loc.isoformat(),
                "detail": label,
            }
            try:
                if not self.drive.supervisor_token:
                    raise RuntimeError("Supervisor-API nicht verfügbar (hassio_api erforderlich).")

                async with aiohttp.ClientSession() as sess:
                    st_c, res_c = await self.drive._sup_req(
                        sess,
                        "POST",
                        "/backups/new/full",
                        json_body={"name": label},
                        timeout=600.0,
                    )
                if st_c not in (200, 201):
                    raise RuntimeError(f"Supervisor Vollbackup fehlgeschlagen (HTTP {st_c}): {res_c}")

                slug = str(((res_c.get("data") or {}).get("slug")) or "") if isinstance(res_c, dict) else ""
                bks = await self._list_supervisor_backups()
                created_meta = next((b for b in bks if b.get("slug") == slug), None)
                if not created_meta:
                    created_meta = next((b for b in bks if b.get("type") == "full"), None)
                    if created_meta:
                        slug = str(created_meta["slug"])
                if not slug:
                    raise RuntimeError("Konnte Backup-Slug nach Erstellung nicht ermitteln.")

                size_mb = created_meta.get("size_mb") if created_meta else None
                drive_res: dict[str, Any] | None = None
                drive_pending_auth = False

                if self.drive.is_drive_configured():
                    self._progress.update(
                        {
                            "step": "uploading",
                            "step_label": f"2/3 · Lade Vollbackup ({size_mb or '?'} MB) nach Google Drive…",
                            "progress_pct": 40,
                            "detail": f"Ziel: {cfg['drive_folder_name']}",
                        }
                    )

                    def _on_prog(done_b: int, tot_b: int | None) -> None:
                        if tot_b and tot_b > 0:
                            frac = min(1.0, done_b / float(tot_b))
                            self._progress["progress_pct"] = int(40 + round(frac * 45))
                            self._progress["detail"] = f"{round(done_b / (1024 * 1024), 1)} / {round(tot_b / (1024 * 1024), 1)} MB"

                    safe_stamp = now_loc.strftime("%Y-%m-%d_%H%M%S")
                    drive_fname = f"ha_full_backup_{safe_stamp}_{slug}.tar"
                    drive_res = await self.drive.stream_supervisor_backup_to_drive(
                        slug=slug,
                        filename=drive_fname,
                        folder_name=str(cfg.get("drive_folder_name") or DEFAULT_FULL_BACKUP_FOLDER_NAME),
                        auth_key="full_backup_folder_id",
                        progress_cb=_on_prog,
                    )
                else:
                    drive_pending_auth = True

                self._progress.update(
                    {
                        "step": "pruning",
                        "step_label": "3/3 · Bereinige alte Backups (Rotation)…",
                        "progress_pct": 92,
                        "detail": f"Lokal max. {cfg['max_local_backups']} · Drive max. {cfg['max_drive_backups']}",
                    }
                )
                pruned_local = await self.prune_local_full_backups(int(cfg["max_local_backups"]))
                pruned_drive: list[str] = []
                if self.drive.is_drive_configured():
                    pruned_drive = await self.drive.prune_drive_folder(
                        str(cfg.get("drive_folder_name") or DEFAULT_FULL_BACKUP_FOLDER_NAME),
                        auth_key="full_backup_folder_id",
                        max_keep=int(cfg["max_drive_backups"]),
                        name_suffix=".tar",
                    )
                    self._drive_cache = None

                patch: dict[str, Any] = {
                    "last_run_at": now_loc.isoformat(),
                    "last_trigger": trigger,
                    "last_backup_slug": slug,
                    "last_backup_name": (created_meta or {}).get("name") or label,
                    "last_backup_size_mb": size_mb,
                    "last_pruned_local": pruned_local,
                    "last_pruned_drive": pruned_drive,
                    "last_error": None,
                }
                if trigger == "scheduled":
                    patch["last_scheduled_date"] = now_loc.strftime("%Y-%m-%d")
                if drive_res:
                    patch["last_drive_upload_at"] = drive_res["uploaded_at"]
                    patch["last_drive_file_name"] = drive_res["file_name"]
                    patch["last_drive_file_id"] = drive_res["file_id"]

                status_info = self._write_status(patch)
                self._progress = {
                    "running": False,
                    "step": "done",
                    "step_label": (
                        f"Fertig · Vollbackup ({size_mb or '?'} MB) erstellt & auf Drive gesichert"
                        if drive_res
                        else f"Fertig · Vollbackup ({size_mb or '?'} MB) lokal erstellt (Drive-Login ausstehend)"
                    ),
                    "progress_pct": 100,
                    "started_at": now_loc.isoformat(),
                    "detail": f"Bereinigt: {len(pruned_local)} lokal, {len(pruned_drive)} Drive",
                }
                return {
                    "status": "ok",
                    "slug": slug,
                    "drive": drive_res,
                    "drive_pending_auth": drive_pending_auth,
                    "pruned_local": pruned_local,
                    "pruned_drive": pruned_drive,
                    "status_info": status_info,
                }
            except Exception as exc:  # noqa: BLE001
                logger.warning("HA Vollbackup fehlgeschlagen: %s", exc)
                self._write_status({"last_error": str(exc)})
                self._progress = {
                    "running": False,
                    "step": "error",
                    "step_label": f"Fehler: {exc}",
                    "progress_pct": 0,
                    "started_at": now_loc.isoformat(),
                    "detail": str(exc),
                }
                raise

    async def build_config_payload(self, *, refresh_drive: bool = False) -> dict[str, Any]:
        cfg = self.get_config()
        st = self._read_status()
        next_run = compute_next_ha_backup_run(cfg)
        all_bks = await self._list_supervisor_backups()
        full_bks = [b for b in all_bks if b.get("type") == "full"]
        ha_status = await self.drive.get_ha_backup_and_addon_status()
        sabeechen = ha_status.get("sabeechen_addon") or {}

        drive_items: list[dict[str, Any]] = []
        drive_error: str | None = None
        if self.drive.is_drive_configured():
            now_m = time.monotonic()
            if not refresh_drive and self._drive_cache and (now_m - self._drive_cache[0]) < 60.0:
                drive_items = self._drive_cache[1]
            else:
                try:
                    drive_items = await self.drive.list_drive_folder_files(
                        str(cfg.get("drive_folder_name") or DEFAULT_FULL_BACKUP_FOLDER_NAME),
                        auth_key="full_backup_folder_id",
                        name_suffix=".tar",
                    )
                    self._drive_cache = (now_m, drive_items)
                except Exception as exc:  # noqa: BLE001
                    drive_error = str(exc)

        drive_total_mb = round(sum(float(i.get("size_mb") or 0.0) for i in drive_items), 1)
        local_full_mb = round(sum(float(b.get("size_mb") or 0.0) for b in full_bks), 1)

        parallel_addons = ha_status.get("active_parallel_backup_addons") or []
        has_parallel_addon = bool(
            (sabeechen.get("installed") and sabeechen.get("state") == "started")
            or parallel_addons
        )
        collision_note = (
            "Hinweis: Paralleles Backup-Add-on erkannt – Offline Home Control verwaltet und rotiert lokal ausschließlich eigene Vollbackups."
            if has_parallel_addon
            else None
        )

        return {
            "config": cfg,
            "status": st,
            "progress": dict(self._progress),
            "next_run": next_run,
            "supervisor_available": bool(self.drive.supervisor_token),
            "drive_configured": self.drive.is_drive_configured(),
            "drive_folder_name": cfg.get("drive_folder_name") or DEFAULT_FULL_BACKUP_FOLDER_NAME,
            "drive_error": drive_error,
            "local": {
                "full_count": len(full_bks),
                "total_count": len(all_bks),
                "max_local_backups": int(cfg["max_local_backups"]),
                "full_total_mb": local_full_mb,
                "latest_full": full_bks[0] if full_bks else (all_bks[0] if all_bks else None),
                "items": full_bks[:10],
            },
            "drive": {
                "count": len(drive_items),
                "max_drive_backups": int(cfg["max_drive_backups"]),
                "total_mb": drive_total_mb,
                "latest": drive_items[0] if drive_items else None,
                "items": drive_items[:10],
            },
            "collision_info": {
                "sabeechen_installed": bool(sabeechen.get("installed")),
                "sabeechen_running": sabeechen.get("state") == "started",
                "parallel_addon_active": has_parallel_addon,
                "parallel_addons": parallel_addons,
                "note": collision_note,
            },
        }
