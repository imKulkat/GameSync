"""
main.py
-------
Entry point for the GameSync daemon.

Run with:
    python main.py

Or with auto-reload during development:
    uvicorn main:app --host 127.0.0.1 --port 8007 --reload
"""

import logging
import signal
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from api import build_router
from config_manager import ConfigManager
from state import AppState
from watcher import GameWatcher
from worker import SyncWorker

# ── Logging ────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("gamesync")

# ── Singletons ─────────────────────────────────────────────────────────────────
config_manager = ConfigManager()
app_state = AppState()
worker = SyncWorker(config_manager, app_state)


def on_file_change(game_id: str):
    """Called by the file-watcher when a save file changes."""
    app_state.enqueue(game_id)


cfg = config_manager.get()
watcher = GameWatcher(
    on_change=on_file_change,
    debounce_seconds=cfg.get("sync", {}).get("debounce_seconds", 10),
)

# Let api.py hot-reload watchers after a toggle
app_state.set_reload_cb(watcher.update)


# ── Lifespan ───────────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start background threads before serving, clean up on shutdown."""
    logger.info("Starting GameSync daemon…")
    watcher.start()
    watcher.update(config_manager.get()["games"])
    worker.start()
    logger.info("GameSync daemon running on http://0.0.0.0:8007")
    yield
    logger.info("Shutting down…")
    watcher.stop()
    worker.stop()


# ── FastAPI app ────────────────────────────────────────────────────────────────
app = FastAPI(
    title="GameSync",
    description="Game-save sync daemon — REST API",
    version="1.0.0",
    lifespan=lifespan,
)

# Allow the Lovable frontend (or any local origin) to call the API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],      # Restrict to your Lovable domain in production
    allow_methods=["*"],
    allow_headers=["*"],
)

# REST routes
app.include_router(build_router(config_manager, app_state), prefix="/api")

# Placeholder UI (static/index.html)
static_dir = Path(__file__).parent / "static"
app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")


# ── Dev entry point ────────────────────────────────────────────────────────────
if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8007,
        reload=False,   # Set True for hot-reload during development
        log_level="info",
    )
