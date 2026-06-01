"""
sync_engine.py
--------------
Handles syncing game saves to local storage or a remote SFTP server.

Backends:
  local  — copies files to a local directory (default for Docker deployments)
  sftp   — uploads to a remote server via paramiko (for Windows daemon use)

To add a new backend:
  1. Subclass SyncBackend and implement `sync_game(game_id, paths) -> SyncResult`
  2. Register it in get_backend() for a new "type" string
"""

import os
import shutil
import socket
import threading
import time
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import paramiko

logger = logging.getLogger("gamesync.sync_engine")


@dataclass
class SyncResult:
    game_id: str
    success: bool
    files_uploaded: int = 0
    files_skipped: int = 0
    error: Optional[str] = None
    duration_seconds: float = 0.0
    timestamp: float = field(default_factory=time.time)


# ── Helpers ────────────────────────────────────────────────────────────────────

def _needs_copy(src: Path, dst: Path) -> bool:
    """True if dst is missing, a different size, or older than src."""
    if not dst.exists():
        return True
    src_stat = src.stat()
    dst_stat = dst.stat()
    if src_stat.st_size != dst_stat.st_size:
        return True
    if src_stat.st_mtime > dst_stat.st_mtime + 1:
        return True
    return False


# ── Local backend ──────────────────────────────────────────────────────────────

class LocalBackend:
    """
    Copies save folders to a local destination directory.
    Destination layout: <remote_base>/<machine_name>/<game_id>/<relative_path>

    This is the default backend for Docker deployments — saves land in the
    ./saves/ bind-mount next to docker-compose.yml.
    """

    def __init__(self, config: dict):
        self.remote_base = config["remote_base"].rstrip("/")

    def sync_game(self, game_id: str, local_paths: list[str]) -> SyncResult:
        start = time.time()
        machine = socket.gethostname()
        uploaded = 0
        skipped = 0

        try:
            for local_root_str in local_paths:
                local_root_str = os.path.expandvars(local_root_str)
                local_root = Path(local_root_str)

                if not local_root.exists():
                    logger.warning("Watch path does not exist, skipping: %s", local_root)
                    continue

                dest_base = Path(self.remote_base) / machine / game_id

                if local_root.is_file():
                    dest_base.mkdir(parents=True, exist_ok=True)
                    dest_file = dest_base / local_root.name
                    if _needs_copy(local_root, dest_file):
                        shutil.copy2(str(local_root), str(dest_file))
                        logger.info("Copied: %s → %s", local_root, dest_file)
                        uploaded += 1
                    else:
                        skipped += 1
                    continue

                for local_file in local_root.rglob("*"):
                    if not local_file.is_file():
                        continue
                    relative = local_file.relative_to(local_root)
                    dest_dir = dest_base / relative.parent
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    dest_file = dest_dir / local_file.name

                    if _needs_copy(local_file, dest_file):
                        shutil.copy2(str(local_file), str(dest_file))
                        logger.info("Copied: %s → %s", local_file.name, dest_file)
                        uploaded += 1
                    else:
                        skipped += 1

            return SyncResult(
                game_id=game_id,
                success=True,
                files_uploaded=uploaded,
                files_skipped=skipped,
                duration_seconds=round(time.time() - start, 2),
            )

        except Exception as exc:
            logger.error("Local sync failed for %s: %s", game_id, exc, exc_info=True)
            return SyncResult(
                game_id=game_id,
                success=False,
                error=str(exc),
                duration_seconds=round(time.time() - start, 2),
            )


# ── SFTP backend ───────────────────────────────────────────────────────────────

class SFTPBackend:
    """
    Uploads local save folders to a remote SFTP server via paramiko.
    Remote layout: <remote_base>/<machine_name>/<game_id>/<relative_path>

    Use this when running the daemon on Windows and syncing to a remote server.
    """

    def __init__(self, config: dict):
        self.host = config["host"]
        self.port = config.get("port", 22)
        self.username = config["username"]
        self.remote_base = config["remote_base"].rstrip("/")
        self._client: Optional[paramiko.SSHClient] = None
        self._sftp: Optional[paramiko.SFTPClient] = None
        self._lock = threading.Lock()

    def _connect(self):
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(
            hostname=self.host,
            port=self.port,
            username=self.username,
            timeout=15,
        )
        self._client = client
        self._sftp = client.open_sftp()
        logger.info("SFTP connected to %s@%s:%d", self.username, self.host, self.port)

    def _ensure_connected(self):
        try:
            if self._sftp is None:
                self._connect()
                return
            self._sftp.stat(".")
        except Exception:
            logger.warning("SFTP connection lost, reconnecting…")
            self._close()
            self._connect()

    def _close(self):
        try:
            if self._sftp:
                self._sftp.close()
        except Exception:
            pass
        try:
            if self._client:
                self._client.close()
        except Exception:
            pass
        self._sftp = None
        self._client = None

    def _remote_makedirs(self, remote_path: str):
        parts = remote_path.replace("\\", "/").split("/")
        current = ""
        for part in parts:
            if not part:
                current = "/"
                continue
            current = (current.rstrip("/") + "/" + part) if current else part
            try:
                self._sftp.stat(current)
            except FileNotFoundError:
                try:
                    self._sftp.mkdir(current)
                    logger.debug("Created remote dir: %s", current)
                except Exception as exc:
                    logger.warning("Could not create %s: %s", current, exc)

    def _needs_upload(self, local_path: Path, remote_path: str) -> bool:
        try:
            remote_stat = self._sftp.stat(remote_path)
            local_stat = local_path.stat()
            if local_stat.st_size != remote_stat.st_size:
                return True
            if local_stat.st_mtime > remote_stat.st_mtime + 1:
                return True
            return False
        except FileNotFoundError:
            return True

    def sync_game(self, game_id: str, local_paths: list[str]) -> SyncResult:
        start = time.time()
        machine = socket.gethostname()
        uploaded = 0
        skipped = 0

        with self._lock:
            try:
                self._ensure_connected()

                for local_root_str in local_paths:
                    local_root_str = os.path.expandvars(local_root_str)
                    local_root = Path(local_root_str)

                    if not local_root.exists():
                        logger.warning("Local path does not exist, skipping: %s", local_root)
                        continue

                    if local_root.is_file():
                        remote_dir = f"{self.remote_base}/{machine}/{game_id}"
                        self._remote_makedirs(remote_dir)
                        remote_file = f"{remote_dir}/{local_root.name}"
                        if self._needs_upload(local_root, remote_file):
                            self._sftp.put(str(local_root), remote_file)
                            logger.info("Uploaded: %s → %s", local_root, remote_file)
                            uploaded += 1
                        else:
                            skipped += 1
                        continue

                    for local_file in local_root.rglob("*"):
                        if not local_file.is_file():
                            continue
                        relative = local_file.relative_to(local_root)
                        remote_dir = f"{self.remote_base}/{machine}/{game_id}/{relative.parent}".replace("\\", "/")
                        self._remote_makedirs(remote_dir)
                        remote_file = f"{remote_dir}/{local_file.name}"

                        if self._needs_upload(local_file, remote_file):
                            self._sftp.put(str(local_file), remote_file)
                            logger.info("Uploaded: %s → %s", local_file.name, remote_file)
                            uploaded += 1
                        else:
                            skipped += 1

                return SyncResult(
                    game_id=game_id,
                    success=True,
                    files_uploaded=uploaded,
                    files_skipped=skipped,
                    duration_seconds=round(time.time() - start, 2),
                )

            except Exception as exc:
                logger.error("Sync failed for %s: %s", game_id, exc, exc_info=True)
                self._close()
                return SyncResult(
                    game_id=game_id,
                    success=False,
                    error=str(exc),
                    duration_seconds=round(time.time() - start, 2),
                )


# ── Factory ────────────────────────────────────────────────────────────────────

def get_backend(server_config: dict) -> "LocalBackend | SFTPBackend":
    """
    Returns the correct sync backend based on config["server"]["type"].

    "local"  — copies to a local path (default for Docker, no SSH needed)
    "sftp"   — uploads via paramiko (for Windows daemon → remote server)
    """
    backend_type = server_config.get("type", "local").lower()
    if backend_type == "local":
        return LocalBackend(server_config)
    if backend_type == "sftp":
        return SFTPBackend(server_config)
    raise ValueError(f"Unsupported sync backend type: '{backend_type}' — use 'local' or 'sftp'")
