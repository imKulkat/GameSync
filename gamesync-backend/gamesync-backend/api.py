"""
api.py
------
FastAPI router — all REST endpoints.
Imported and mounted by main.py.

Base path: /api  (set in main.py via include_router prefix)

Endpoints
---------
GET  /api/games                       List all games + last-sync summary
GET  /api/games/{id}                  Single game detail + last-sync summary
POST /api/games/{id}/toggle           Enable / disable a game
POST /api/games/{id}/sync-now         Immediately enqueue a sync (no debounce)
GET  /api/games/{id}/history          Rolling sync history (newest first)
GET  /api/status                      Daemon status, queue depth, uptime
"""

import platform
import socket
import time
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from config_manager import ConfigManager
from state import AppState, HISTORY_MAX

router = APIRouter()


# ── Helpers ────────────────────────────────────────────────────────────────────

def _find_game(cfg: dict, game_id: str) -> dict:
    """Return the game dict or raise 404."""
    for game in cfg["games"]:
        if game["id"] == game_id:
            return game
    raise HTTPException(status_code=404, detail=f"Game '{game_id}' not found")


def _game_payload(game: dict, last_sync: dict | None) -> dict[str, Any]:
    """Canonical game response shape used by list and detail endpoints."""
    return {
        "id": game["id"],
        "name": game["name"],
        "enabled": game["enabled"],
        "paths": game["paths"],
        "last_sync": last_sync,
    }


# ── Router factory ─────────────────────────────────────────────────────────────

def build_router(config_manager: ConfigManager, app_state: AppState) -> APIRouter:
    """
    Returns the FastAPI router with all endpoints wired up.
    Receives shared singletons from main.py so routes close over live state.
    """

    # ── GET /games ─────────────────────────────────────────────────────────────
    @router.get(
        "/games",
        summary="List all games",
        response_description="Array of game objects, each with last-sync summary",
    )
    def list_games() -> list[dict[str, Any]]:
        cfg = config_manager.get()
        return [
            _game_payload(g, app_state.last_sync.get(g["id"]))
            for g in cfg["games"]
        ]

    # ── GET /games/{id} ────────────────────────────────────────────────────────
    @router.get(
        "/games/{game_id}",
        summary="Get a single game",
        response_description="Game object with last-sync summary",
    )
    def get_game(game_id: str) -> dict[str, Any]:
        cfg = config_manager.get()
        game = _find_game(cfg, game_id)
        return _game_payload(game, app_state.last_sync.get(game_id))

    # ── POST /games/{id}/toggle ────────────────────────────────────────────────
    @router.post(
        "/games/{game_id}/toggle",
        summary="Enable or disable a game's sync",
        response_description="Updated game object",
    )
    def toggle_game(game_id: str) -> dict[str, Any]:
        cfg = config_manager.get()
        game = _find_game(cfg, game_id)
        game["enabled"] = not game["enabled"]
        config_manager.save(cfg)
        app_state.reload_watchers(cfg["games"])
        return _game_payload(game, app_state.last_sync.get(game_id))

    # ── POST /games/{id}/sync-now ──────────────────────────────────────────────
    @router.post(
        "/games/{game_id}/sync-now",
        summary="Immediately queue a sync (bypasses debounce)",
        response_description="Confirmation that the job was enqueued",
    )
    def sync_now(game_id: str) -> dict[str, Any]:
        cfg = config_manager.get()
        _find_game(cfg, game_id)  # raises 404 if missing
        app_state.enqueue(game_id)
        return {"ok": True, "queued": True, "game_id": game_id}

    # ── GET /games/{id}/history ────────────────────────────────────────────────
    @router.get(
        "/games/{game_id}/history",
        summary="Sync history for a game",
        response_description="Array of sync result objects, newest first",
    )
    def get_history(
        game_id: str,
        limit: int = Query(default=20, ge=1, le=HISTORY_MAX, description=f"Max results (1–{HISTORY_MAX})"),
    ) -> list[dict[str, Any]]:
        cfg = config_manager.get()
        _find_game(cfg, game_id)  # raises 404 if missing
        return app_state.get_history(game_id, limit=limit)

    # ── GET /status ────────────────────────────────────────────────────────────
    @router.get(
        "/status",
        summary="Daemon status",
        response_description="Server info, queue depth, uptime",
    )
    def get_status() -> dict[str, Any]:
        cfg = config_manager.get()
        srv = cfg["server"]
        return {
            "machine": socket.gethostname(),
            "platform": platform.system(),
            "server": {
                "type": srv.get("type", "sftp"),
                "host": srv["host"],
                "port": srv["port"],
                "username": srv["username"],
                "remote_base": srv["remote_base"],
            },
            "queue_depth": app_state.queue_depth(),
            "total_syncs": app_state.total_syncs,
            "uptime_seconds": round(time.time() - app_state.start_time, 1),
        }

    return router
