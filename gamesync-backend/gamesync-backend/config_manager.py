"""
config_manager.py
-----------------
Loads and saves config.json. Thread-safe.
Hot-reload is triggered automatically after toggle calls in api.py.
"""

import json
import logging
import threading
from pathlib import Path

logger = logging.getLogger("gamesync.config")

CONFIG_PATH = Path(__file__).parent / "config.json"


class ConfigManager:
    def __init__(self, path: Path = CONFIG_PATH):
        self._path = path
        self._lock = threading.RLock()
        self._config: dict = {}
        self.load()

    def load(self) -> dict:
        """Read config from disk. Returns the parsed dict."""
        with self._lock:
            with open(self._path, "r", encoding="utf-8") as f:
                self._config = json.load(f)
            logger.info("Config loaded from %s", self._path)
            return self._config

    def get(self) -> dict:
        """Return the in-memory config (does not re-read disk)."""
        with self._lock:
            return self._config

    def save(self, config: dict):
        """Persist config to disk and update in-memory copy."""
        with self._lock:
            self._config = config
            with open(self._path, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=2)
            logger.info("Config saved to %s", self._path)
