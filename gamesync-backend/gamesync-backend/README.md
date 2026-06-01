# GameSync Backend

Game-save sync daemon — watches local save folders and mirrors them to an Ubuntu SFTP server.

## Project Structure

```
gamesync-backend/
├── main.py            # Entry point — wires FastAPI, watcher, worker
├── api.py             # REST route definitions
├── config_manager.py  # Load / save config.json (thread-safe)
├── state.py           # Shared runtime state (queue, last-sync times, history)
├── sync_engine.py     # SFTP upload logic via paramiko
├── watcher.py         # watchdog file-watcher with debounce
├── worker.py          # Background thread that drains the sync queue
├── config.json        # Your game list + server settings
├── requirements.txt
└── static/
    └── index.html     # Placeholder UI (real UI built in Lovable)
```

---

## Quick Start (Windows)

### 1. Install Python 3.11+
Download from https://python.org — tick "Add to PATH" during setup.

### 2. Create a virtual environment
```cmd
cd gamesync-backend
python -m venv .venv
.venv\Scripts\activate
```

### 3. Install dependencies
```cmd
pip install -r requirements.txt
```

### 4. Configure config.json
Edit `config.json`:
- Set real game save paths (`%USERNAME%` expands automatically at runtime)
- Set `server.host` to your Ubuntu server's IP or hostname
- Set `server.username` to your SSH username

### 5. Set up SSH key auth (recommended)
```cmd
ssh-keygen -t ed25519 -C "gamesync"
type %USERPROFILE%\.ssh\id_ed25519.pub
```
Copy the output and add it to `~/.ssh/authorized_keys` on your Ubuntu server.
Paramiko will use your SSH agent or `~/.ssh/id_ed25519` automatically.

### 6. Run the daemon
```cmd
python main.py
```
Or with auto-reload during development:
```cmd
uvicorn main:app --host 127.0.0.1 --port 8007 --reload
```

### 7. Open the UI
Visit **http://127.0.0.1:8007** — placeholder game list.
Interactive API docs: **http://127.0.0.1:8007/docs**

---

## API Reference

Base URL: `http://127.0.0.1:8007/api`

All responses are JSON. All timestamps are **Unix epoch seconds** (float).
Errors follow FastAPI's default shape: `{ "detail": "<message>" }`.

---

### `GET /api/games`

List all configured games with their latest sync summary.

**Response — `200 OK`**
```json
[
  {
    "id": "hollow_knight",
    "name": "Hollow Knight",
    "enabled": true,
    "paths": [
      "C:\\Users\\kul\\AppData\\LocalLow\\Team Cherry\\Hollow Knight"
    ],
    "last_sync": {
      "success": true,
      "files_uploaded": 3,
      "files_skipped": 12,
      "error": null,
      "duration_seconds": 1.42,
      "timestamp": 1717200000.0
    }
  }
]
```

`last_sync` is `null` if the game has never been synced.

---

### `GET /api/games/{id}`

Fetch a single game by its ID.

**Response — `200 OK`**  
Same shape as one element of `GET /api/games`.

**Response — `404 Not Found`**
```json
{ "detail": "Game 'unknown_id' not found" }
```

---

### `POST /api/games/{id}/toggle`

Toggle the enabled/disabled state of a game.
Immediately hot-reloads the file-watcher — disabled games stop being watched.

**Response — `200 OK`**
```json
{
  "id": "hollow_knight",
  "name": "Hollow Knight",
  "enabled": false,
  "paths": ["C:\\Users\\kul\\AppData\\LocalLow\\Team Cherry\\Hollow Knight"],
  "last_sync": { ... }
}
```

**Response — `404 Not Found`**
```json
{ "detail": "Game 'unknown_id' not found" }
```

---

### `POST /api/games/{id}/sync-now`

Immediately enqueue a sync job for the given game — bypasses the 10-second
file-watcher debounce. The background worker processes it as soon as it is free.
Duplicate jobs are silently deduplicated (two rapid calls won't queue twice).

**Response — `200 OK`**
```json
{
  "ok": true,
  "queued": true,
  "game_id": "hollow_knight"
}
```

**Response — `404 Not Found`**
```json
{ "detail": "Game 'unknown_id' not found" }
```

---

### `GET /api/games/{id}/history`

Rolling sync history for a game, newest first.
Stores up to the last 50 sync results in memory (resets on daemon restart).

**Query parameters**

| Param | Type | Default | Max | Description |
|-------|------|---------|-----|-------------|
| `limit` | int | `20` | `50` | Number of results to return |

**Response — `200 OK`**
```json
[
  {
    "success": true,
    "files_uploaded": 3,
    "files_skipped": 12,
    "error": null,
    "duration_seconds": 1.42,
    "timestamp": 1717200000.0
  },
  {
    "success": false,
    "files_uploaded": 0,
    "files_skipped": 0,
    "error": "Connection refused",
    "duration_seconds": 15.01,
    "timestamp": 1717196400.0
  }
]
```

Returns `[]` if no syncs have run for this game yet.

**Response — `404 Not Found`**
```json
{ "detail": "Game 'unknown_id' not found" }
```

---

### `GET /api/status`

Daemon health and server connection info.

**Response — `200 OK`**
```json
{
  "machine": "DESKTOP-KUL",
  "platform": "Windows",
  "server": {
    "type": "sftp",
    "host": "my-ubuntu-server",
    "port": 22,
    "username": "kul",
    "remote_base": "/srv/gamesync"
  },
  "queue_depth": 0,
  "total_syncs": 17,
  "uptime_seconds": 3600.1
}
```

---

## Shared Response Types (for Lovable)

Use these TypeScript interfaces when building the frontend:

```typescript
interface LastSync {
  success: boolean;
  files_uploaded: number;
  files_skipped: number;
  error: string | null;
  duration_seconds: number;
  timestamp: number; // Unix epoch seconds
}

interface Game {
  id: string;
  name: string;
  enabled: boolean;
  paths: string[];
  last_sync: LastSync | null;
}

interface SyncNowResponse {
  ok: boolean;
  queued: boolean;
  game_id: string;
}

interface Status {
  machine: string;
  platform: string;
  server: {
    type: string;
    host: string;
    port: number;
    username: string;
    remote_base: string;
  };
  queue_depth: number;
  total_syncs: number;
  uptime_seconds: number;
}
```

---

## Integrating with Lovable

The API is CORS-open (`allow_origins=["*"]`). Point your Lovable frontend at:

```
http://127.0.0.1:8007/api
```

Restrict `allow_origins` in `main.py` to your Lovable domain before going to production.

**Suggested polling strategy:**
- Poll `GET /api/status` + `GET /api/games` every 10 seconds for live queue/sync state.
- After calling `/sync-now` or `/toggle`, re-fetch immediately (don't wait for the next poll).
- Use `GET /api/games/{id}/history?limit=10` to populate a per-game history panel.

---

## Extending the Sync Engine

`sync_engine.py` is designed for extension:

1. Create a new class (e.g. `S3Backend`) with `sync_game(game_id, paths) -> SyncResult`
2. Add a branch in `get_backend()` for your new `"type"` string
3. Set `config.json → server.type` to your new type

The watcher, worker, and API are backend-agnostic — only `get_backend()` needs to change.

---

## Run as a Windows Service (optional)

Use [NSSM](https://nssm.cc/) to register the daemon as a Windows service so it starts automatically:

```cmd
nssm install GameSync "C:\path\to\.venv\Scripts\python.exe" "C:\path\to\gamesync-backend\main.py"
nssm set GameSync AppDirectory "C:\path\to\gamesync-backend"
nssm start GameSync
```
