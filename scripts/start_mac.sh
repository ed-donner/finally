#!/usr/bin/env bash
# Start FinAlly in Docker (macOS/Linux).
# Usage: scripts/start_mac.sh [--build] [--no-open]
set -euo pipefail

IMAGE="finally"
CONTAINER="finally"
VOLUME="finally-data"
PORT="${PORT:-8000}"
URL="http://localhost:${PORT}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

BUILD=0
OPEN=1
for arg in "$@"; do
  case "$arg" in
    --build) BUILD=1 ;;
    --no-open) OPEN=0 ;;
    -h|--help)
      echo "Usage: $0 [--build] [--no-open]"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      echo "Usage: $0 [--build] [--no-open]" >&2
      exit 1
      ;;
  esac
done

if ! command -v docker >/dev/null 2>&1; then
  echo "Error: docker is not installed or not on PATH." >&2
  exit 1
fi

if [ "$BUILD" -eq 1 ] || ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  echo "Building Docker image '$IMAGE'..."
  docker build -t "$IMAGE" "$ROOT_DIR"
fi

# Remove any existing container (running or stopped) so this script is idempotent
if docker container inspect "$CONTAINER" >/dev/null 2>&1; then
  echo "Removing existing '$CONTAINER' container..."
  docker rm -f "$CONTAINER" >/dev/null
fi

RUN_ARGS=(-d --name "$CONTAINER" -v "${VOLUME}:/app/db" -p "${PORT}:8000")
if [ -f "$ROOT_DIR/.env" ]; then
  RUN_ARGS+=(--env-file "$ROOT_DIR/.env")
else
  echo "Warning: $ROOT_DIR/.env not found; starting without it (AI chat will be unconfigured)." >&2
  echo "         Copy .env.example to .env and set OPENROUTER_API_KEY to enable chat." >&2
fi

echo "Starting '$CONTAINER' container..."
docker run "${RUN_ARGS[@]}" "$IMAGE" >/dev/null

echo "FinAlly is running at ${URL}"
echo "Stop it with: scripts/stop_mac.sh"

if [ "$OPEN" -eq 1 ]; then
  if command -v open >/dev/null 2>&1; then
    open "$URL" || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$URL" >/dev/null 2>&1 || true
  else
    echo "Open ${URL} in your browser."
  fi
fi
