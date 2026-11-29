#!/usr/bin/env bash
# Stop and remove the FinAlly container (macOS/Linux). The finally-data volume is kept.
set -euo pipefail

CONTAINER="finally"

if ! command -v docker >/dev/null 2>&1; then
  echo "Error: docker is not installed or not on PATH." >&2
  exit 1
fi

if docker container inspect "$CONTAINER" >/dev/null 2>&1; then
  echo "Stopping and removing '$CONTAINER' container..."
  docker rm -f "$CONTAINER" >/dev/null
  echo "Stopped. Data is preserved in the 'finally-data' volume."
else
  echo "No '$CONTAINER' container is running."
fi
