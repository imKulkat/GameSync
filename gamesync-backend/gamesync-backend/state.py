"""
state.py
--------
Shared runtime state — last sync times, sync history, queue depth, uptime.
Passed into the API router and worker thread as a single source of truth.
"""

import queue
import threading
import time
from collections import deque
from typing import Any, Callable, Optional

HISTORY_MAX = 50  # Maximum sync history entries stored per game


class AppState:
    def __init__(self):
        self.start_time: float = time.time()
        self.total_syncs: int = 0
        self.last_sync: dict[str, dict] = {}
        # Rolling history: game_id → deque of result dicts (newest last)
        self._history: dict[str, deque] = {}
        self._job_queue: queue.Queue[str] = queue.Queue()
        self._reload_watchers_cb: Optional[Callable[[list], None]] = None
        self._lock = threading.Lock()

    def set_reload_cb(self, cb: Callable[[list], None]):
        """Register the watcher reload callback (called by api.py on toggle)."""
        self._reload_watchers_cb = cb

    def reload_watchers(self, games: list):
        if self._reload_watchers_cb:
            self._reload_watchers_cb(games)

    def enqueue(self, game_id: str):
        """Add a game_id to the sync queue (deduplicated)."""
        with self._lock:
            pending = list(self._job_queue.queue)
            if game_id not in pending:
                self._job_queue.put(game_id)

    def dequeue(self, timeout: float = 1.0) -> Optional[str]:
        try:
            return self._job_queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def mark_done(self):
        self._job_queue.task_done()

    def queue_depth(self) -> int:
        return self._job_queue.qsize()

    def record_sync(self, game_id: str, result: Any):
        """Persist a SyncResult into last_sync and the rolling history deque."""
        entry = {
            "success": result.success,
            "files_uploaded": result.files_uploaded,
            "files_skipped": result.files_skipped,
            "error": result.error,
            "duration_seconds": result.duration_seconds,
            "timestamp": result.timestamp,
        }
        with self._lock:
            self.total_syncs += 1
            self.last_sync[game_id] = entry
            if game_id not in self._history:
                self._history[game_id] = deque(maxlen=HISTORY_MAX)
            self._history[game_id].append(entry)

    def get_history(self, game_id: str, limit: int = 20) -> list[dict]:
        """
        Return up to `limit` most-recent sync results for a game,
        newest first. Returns [] if no syncs have run yet.
        """
        with self._lock:
            entries = self._history.get(game_id)
            if not entries:
                return []
            # deque is oldest-first; reverse for newest-first
            return list(reversed(list(entries)))[:limit]
