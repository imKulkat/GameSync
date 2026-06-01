"""
watcher.py
----------
Watches enabled game folders using watchdog.
Debounces rapid file changes before queuing a sync job.
"""

import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

logger = logging.getLogger("gamesync.watcher")


class DebouncedHandler(FileSystemEventHandler):
    """
    Fires a callback at most once per `debounce_seconds` after the last
    file-system event in a watched directory.
    """

    def __init__(self, game_id: str, on_change: Callable[[str], None], debounce_seconds: float = 10.0):
        super().__init__()
        self.game_id = game_id
        self.on_change = on_change
        self.debounce_seconds = debounce_seconds
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()

    def _schedule(self):
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self.debounce_seconds, self._fire)
            self._timer.daemon = True
            self._timer.start()

    def _fire(self):
        logger.info("Debounce elapsed for '%s' — queuing sync", self.game_id)
        self.on_change(self.game_id)

    def on_any_event(self, event: FileSystemEvent):
        if event.is_directory:
            return
        logger.debug("FS event [%s] %s — debouncing…", event.event_type, event.src_path)
        self._schedule()

    def cancel(self):
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None


class GameWatcher:
    """
    Manages watchdog observers for all enabled games.
    Call `start()` once, then `update(games)` whenever the game list changes.
    """

    def __init__(self, on_change: Callable[[str], None], debounce_seconds: float = 10.0):
        self.on_change = on_change
        self.debounce_seconds = debounce_seconds
        self._observer = Observer()
        self._handlers: dict[str, list[DebouncedHandler]] = {}
        self._watches = []

    def start(self):
        self._observer.start()
        logger.info("File-system observer started")

    def stop(self):
        self._observer.stop()
        self._observer.join()
        logger.info("File-system observer stopped")

    def update(self, games: list[dict]):
        """
        Re-apply the current game list.
        Stops all existing watches and re-schedules enabled games.
        Call this after any config change (toggle, path edit, etc.).
        """
        # Cancel existing debounce timers
        for handlers in self._handlers.values():
            for h in handlers:
                h.cancel()

        # Unschedule all watches
        for watch in self._watches:
            try:
                self._observer.unschedule(watch)
            except Exception:
                pass
        self._watches.clear()
        self._handlers.clear()

        for game in games:
            if not game.get("enabled", False):
                continue
            game_id = game["id"]
            self._handlers[game_id] = []

            for path_str in game.get("paths", []):
                path_str = os.path.expandvars(path_str)
                path = Path(path_str)

                if not path.exists():
                    logger.warning("Watch path does not exist, skipping: %s", path)
                    continue

                handler = DebouncedHandler(game_id, self.on_change, self.debounce_seconds)
                self._handlers[game_id].append(handler)
                watch = self._observer.schedule(handler, str(path), recursive=True)
                self._watches.append(watch)
                logger.info("Watching [%s] %s", game_id, path)
