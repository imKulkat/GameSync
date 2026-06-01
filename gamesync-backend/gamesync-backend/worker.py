"""
worker.py
---------
Background thread that drains the sync job queue.
Retries failed syncs up to config["sync"]["retry_attempts"] times.
"""

import logging
import threading
import time

from config_manager import ConfigManager
from state import AppState
from sync_engine import SFTPBackend, get_backend

logger = logging.getLogger("gamesync.worker")


class SyncWorker(threading.Thread):
    def __init__(self, config_manager: ConfigManager, app_state: AppState):
        super().__init__(name="SyncWorker", daemon=True)
        self._config = config_manager
        self._state = app_state
        self._backend: SFTPBackend | None = None
        self._stop_event = threading.Event()

    def _get_backend(self) -> SFTPBackend:
        """Lazy-init or reuse the SFTP backend."""
        if self._backend is None:
            cfg = self._config.get()
            self._backend = get_backend(cfg["server"])
        return self._backend

    def _get_game(self, game_id: str) -> dict | None:
        cfg = self._config.get()
        for game in cfg["games"]:
            if game["id"] == game_id:
                return game
        return None

    def run(self):
        logger.info("SyncWorker started")
        while not self._stop_event.is_set():
            game_id = self._state.dequeue(timeout=1.0)
            if game_id is None:
                continue

            game = self._get_game(game_id)
            if game is None:
                logger.warning("Unknown game_id in queue: %s — skipping", game_id)
                self._state.mark_done()
                continue

            if not game.get("enabled", False):
                logger.info("Game '%s' was disabled before sync ran — skipping", game_id)
                self._state.mark_done()
                continue

            cfg = self._config.get()
            max_attempts = cfg.get("sync", {}).get("retry_attempts", 3)
            retry_delay = cfg.get("sync", {}).get("retry_delay_seconds", 5)

            for attempt in range(1, max_attempts + 1):
                logger.info("Syncing '%s' (attempt %d/%d)…", game_id, attempt, max_attempts)
                backend = self._get_backend()
                result = backend.sync_game(game_id, game["paths"])
                self._state.record_sync(game_id, result)

                if result.success:
                    logger.info(
                        "Sync OK [%s] — %d uploaded, %d skipped in %.1fs",
                        game_id,
                        result.files_uploaded,
                        result.files_skipped,
                        result.duration_seconds,
                    )
                    break
                else:
                    logger.error("Sync FAILED [%s]: %s", game_id, result.error)
                    # Invalidate backend so next attempt reconnects
                    self._backend = None
                    if attempt < max_attempts:
                        logger.info("Retrying in %ds…", retry_delay)
                        time.sleep(retry_delay)

            self._state.mark_done()

    def stop(self):
        self._stop_event.set()
