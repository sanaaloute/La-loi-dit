#!/usr/bin/env bash
# Routine server update: pulls the repo and the published GHCR image, then
# recreates any container whose definition or env_file (.env) changed.
#
# Use this for BOTH cases:
#   - .env edited on the server   (compose detects the env change, recreates)
#   - new code pushed to GitHub   (git pull + fresh image + recreate)
#
# `docker compose restart` is NOT enough for .env changes: restart reuses the
# existing container with its old environment. Only `up -d` recreates.
#
# Never run scripts/deploy.sh for routine updates: that script WIPES all
# containers, volumes, the vector index and the user database.
#
# Usage:  scripts/server-update.sh          (on the server, from the repo)
set -euo pipefail
cd "$(dirname "$0")/.."

COMPOSE="docker compose -f docker-compose.yml -f docker-compose.server.yml"

echo "== 1/4  pulling latest code =="
if ! git pull --ff-only; then
    echo "WARNING: git pull failed (local edits in the repo?). Continuing with"
    echo "         the current checkout; .env changes will still be applied."
    echo "         Inspect with: git status"
fi

echo "== 2/4  pulling latest backend image =="
$COMPOSE pull api || echo "WARNING: image pull failed; recreating with the local image."

echo "== 3/4  recreating changed containers =="
# No service name: compose recreates every service whose image or env changed
# and leaves the rest untouched.
$COMPOSE up -d

echo "== 4/4  waiting for the API to be healthy =="
healthy=""
for i in $(seq 1 36); do
    if curl -sf http://localhost:8000/health > /dev/null 2>&1; then
        healthy=1
        break
    fi
    sleep 5
done

if [[ -z "$healthy" ]]; then
    echo "ERROR: API did not become healthy in time. Recent logs:" >&2
    $COMPOSE logs --tail 20 api >&2
    exit 1
fi

echo "API is healthy:"
curl -s http://localhost:8000/health; echo
curl -s http://localhost:8000/api/v1/app/version; echo

echo
echo "== container status =="
docker ps --format "table {{.Names}}\t{{.Status}}" | grep -E "legal-ai-burkina|NAMES" || true

if docker ps -a --format "{{.Names}}" | grep -q "^yawoto-ingest-solo$"; then
    echo
    echo "NOTE: the ingestion container (yawoto-ingest-solo) is NOT compose-managed"
    echo "      and was left untouched. If the .env change must apply to ingestion,"
    echo "      it needs a manual recreate — ask before interrupting a running ingest."
fi

echo "update done."
