#!/bin/bash
# start.sh — one-command setup for GameSync on Ubuntu / CasaOS
# Usage:  chmod +x start.sh && ./start.sh

set -e

echo ""
echo "┌─────────────────────────────────────┐"
echo "│        GameSync  —  starting up      │"
echo "└─────────────────────────────────────┘"
echo ""

# ── Check Docker ──────────────────────────────────────────────────────────────
if ! command -v docker &> /dev/null; then
  echo "ERROR: Docker is not installed."
  echo "Install it with:  curl -fsSL https://get.docker.com | sh"
  exit 1
fi

if ! docker compose version &> /dev/null; then
  echo "ERROR: Docker Compose v2 is not available."
  echo "Update Docker to a recent version or install the compose plugin."
  exit 1
fi

# ── Create folders Docker will bind-mount ─────────────────────────────────────
mkdir -p watches saves
echo "✓  Created  ./watches/  (drop game save folders here)"
echo "✓  Created  ./saves/    (synced saves land here)"
echo ""

# ── Build and start ───────────────────────────────────────────────────────────
echo "Building image and starting container..."
docker compose up -d --build

echo ""
echo "✓  GameSync is running!"
echo ""
echo "   Dashboard / API docs:  http://$(hostname -I | awk '{print $1}'):8007/docs"
echo "   REST status:           http://$(hostname -I | awk '{print $1}'):8007/api/status"
echo ""
echo "Next steps:"
echo "  1. Copy a game save folder into ./watches/<game-id>/"
echo "     e.g.  cp -r ~/HollowKnight ./watches/hollow_knight"
echo "  2. Make sure config.json has a matching entry for that game-id"
echo "  3. Saves will be mirrored automatically to ./saves/"
echo ""
echo "To stop:    docker compose down"
echo "To view logs: docker compose logs -f"
