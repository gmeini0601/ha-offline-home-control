"""Daily local hot-backup & Google Drive sync for Offline Home Control energy archives,
plus Supervisor integration for `sabeechen/hassio-google-drive-backup`.

Security invariant:
- Google OAuth client secrets & refresh tokens are stored ONLY inside
  `<data_dir>/gdrive_backup_auth.json` with restrictive file permissions (`0o600`),
  never committed to Git and never returned in HTTP API responses.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timezone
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
GOOGLE_OAUTH_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_DRIVE_FILES_URL = "https://www.googleapis.com/drive/v3/files"
GOOGLE_DRIVE_UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/drive/v3/about?fields=user(emailAddress,displayName)"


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

    async def _ensure_drive_folder(
        self, sess: aiohttp.ClientSession, access_token: str, auth: dict[str, Any]
    ) -> str:
        headers = {"Authorization": f"Bearer {access_token}"}
        saved_fid = str(auth.get("folder_id") or "").strip()
        if saved_fid:
            async with sess.get(
                f"{GOOGLE_DRIVE_FILES_URL}/{saved_fid}",
                params={"fields": "id,name,trashed"},
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status == 200:
                    meta = await resp.json()
                    if not meta.get("trashed"):
                        return str(meta["id"])

        q = (
            f"name='{self.folder_name}' and "
            "mimeType='application/vnd.google-apps.folder' and trashed=false"
        )
        async with sess.get(
            GOOGLE_DRIVE_FILES_URL,
            params={"q": q, "fields": "files(id,name)", "pageSize": 5},
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            if resp.status == 200:
                files = (await resp.json()).get("files") or []
                if files:
                    fid = str(files[0]["id"])
                    auth["folder_id"] = fid
                    self._write_auth(auth)
                    return fid

        async with sess.post(
            GOOGLE_DRIVE_FILES_URL,
            headers={**headers, "Content-Type": "application/json"},
            json={
                "name": self.folder_name,
                "mimeType": "application/vnd.google-apps.folder",
            },
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            txt = await resp.text()
            if resp.status not in (200, 201):
                raise RuntimeError(f"Drive-Ordner '{self.folder_name}' konnte nicht angelegt werden (HTTP {resp.status}): {txt[:200]}")
            created = json.loads(txt)
            fid = str(created["id"])
            auth["folder_id"] = fid
            self._write_auth(auth)
            return fid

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
                    if (
                        "google_drive_backup" in slug.lower()
                        or "google_drive_backup" in repo.lower()
                        or "google drive backup" in name.lower()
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
                        break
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
