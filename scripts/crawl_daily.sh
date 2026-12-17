#!/usr/bin/env bash
# Daily source watch: download new documents from every configured institution,
# then ingest the new site folders when the ingestion lock is free.
#
# Safe to run while the main corpus run is active: downloads proceed normally,
# and the ingestion step is SKIPPED when the lock is held (it will happen on a
# later run once the main run finishes — the pipeline is content-hash
# idempotent, so nothing is ever ingested twice).
#
# Install (server):  crontab entry — 0 4 * * * cd /root/legal-ai-burkina && bash scripts/crawl_daily.sh >> /tmp/crawl_daily.log 2>&1
set -uo pipefail
cd "$(dirname "$0")/.."

echo "=== $(date -u +%Y-%m-%dT%H:%M:%SZ) crawl_daily start ==="

echo "-- institution crawlers (arcep, cndh, arcop) --"
python3 scripts/crawl_sources.py || echo "WARNING: crawl_sources failed"

echo "-- assemblee incremental crawler --"
python3 scripts/crawl_assemblee.py --pages 2 || echo "WARNING: crawl_assemblee failed"

echo "-- life-event procedures (service-public.gov.bf) --"
python3 scripts/crawl_procedures.py || echo "WARNING: crawl_procedures failed"

# Ingestion env: reuse the ingestion container's environment (never printed).
docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' yawoto-ingest-solo > /tmp/crawl_ingest_env.txt
chmod 600 /tmp/crawl_ingest_env.txt

for folder in arcep cndh arcop to_ingest; do
    if [ ! -d "data/legal_docs/$folder" ]; then
        continue
    fi
    count=$(find "data/legal_docs/$folder" -name "*.pdf" -type f | wc -l | tr -d ' ')
    if [ "$count" = "0" ]; then
        continue
    fi
    echo "-- ingest $folder ($count pdfs) --"
    if docker run --rm --name "yawoto-ingest-$folder" \
        --network legal-ai-burkina_legal-net --memory 6442450944 \
        -v /root/legal-ai-burkina/data:/app/data \
        -v /root/legal-ai-burkina/data-wS:/app/data-wS \
        --env-file /tmp/crawl_ingest_env.txt -w /app \
        ghcr.io/sanaaloute/legal-ai-burkina-api:latest \
        python -m backend.ingestion.pipeline "/app/data/legal_docs/$folder" --no-gc 2>&1 | tail -5; then
        echo "ingest $folder done"
    else
        echo "ingest $folder skipped/failed (lock busy or error — will retry on the next run)"
    fi
done

rm -f /tmp/crawl_ingest_env.txt
echo "=== $(date -u +%Y-%m-%dT%H:%M:%SZ) crawl_daily end ==="
