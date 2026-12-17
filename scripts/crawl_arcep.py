#!/usr/bin/env python3
"""Incremental crawler for ARCEP Burkina (arcep.bf) legal texts and decisions.

The site is WordPress + WP Download Manager:
  section page  ->  /download/<slug>/ package page  ->  ?wpdmdl=<id>&refresh=<tok>
  download URL (serves the actual PDF).

Downloads every package reachable from the regulation sections into
``data/legal_docs/arcep/`` and records completed slugs in
``data/crawl_arcep_state.json`` so re-runs only fetch what's new.

Usage (on the server, from the repo):
  python3 scripts/crawl_arcep.py [--section /decisions/] [--max 0]

After downloading, ingest with:
  docker exec -i legal-ai-burkina-api-1 python -m backend.ingestion.pipeline \
      /app/data/legal_docs/arcep --no-gc   (once the main run has finished)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://www.arcep.bf"
SECTIONS = [
    "/decisions/",
    "/decrets/",
    "/arretes/",
    "/textes-internationaux/",
    "/decisions-communication-electronique-2/",
    "/decisions-radiocommunication-2/",
    "/decisions-des-services-postaux-2/",
    "/autres-decisions-2/",
    "/reglementation-2/",
]
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) YawotoLegalBot/1.0"}
REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = REPO_ROOT / "data" / "legal_docs" / "arcep"
STATE_PATH = REPO_ROOT / "data" / "crawl_arcep_state.json"
PACKAGE_RE = re.compile(r"href=[\"']((?:https://www\.arcep\.bf)?/download/[^\"'#?]+)[\"']", re.I)
DOWNLOAD_RE = re.compile(r"(https://www\.arcep\.bf/download/[^\"'\s<>]*wpdmdl=\d+&refresh=[a-f0-9]+)", re.I)


def fetch(url: str, timeout: int = 45) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def package_links(section: str) -> list[str]:
    try:
        html = fetch(BASE + section).decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError) as exc:
        print(f"  section {section} failed: {exc}")
        return []
    links = set()
    for match in PACKAGE_RE.findall(html):
        url = match if match.startswith("http") else BASE + match
        links.add(url.rstrip("/") + "/")
    return sorted(links)


def download_url(package_url: str) -> str | None:
    try:
        html = fetch(package_url).decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError) as exc:
        print(f"  package page failed {package_url}: {exc}")
        return None
    candidates = DOWNLOAD_RE.findall(html)
    if not candidates:
        return None
    # Prefer the link belonging to THIS package (its URL contains the slug);
    # pages also list related packages with their own wpdmdl ids.
    slug = package_url.rstrip("/").rsplit("/", 1)[-1]
    for cand in candidates:
        if slug in cand:
            return cand.replace("&amp;", "&")
    return candidates[0].replace("&amp;", "&")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--section", default=None, help="scan only this section path")
    parser.add_argument("--max", type=int, default=0, help="max new downloads (0 = no limit)")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    state = {"downloaded": []}
    if STATE_PATH.exists():
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    done = set(state.get("downloaded", []))

    new = skipped = errors = 0
    for section in ([args.section] if args.section else SECTIONS):
        print(f"== {section} ==", flush=True)
        for package_url in package_links(section):
            slug = package_url.rstrip("/").rsplit("/", 1)[-1]
            if slug in done:
                skipped += 1
                continue
            if args.max and new >= args.max:
                print("max reached")
                return 0
            target = OUT_DIR / f"arcep_{slug}.pdf"
            if target.exists() and target.stat().st_size > 0:
                done.add(slug)
                skipped += 1
                continue
            url = download_url(package_url)
            if not url:
                print(f"  no download link: {slug}")
                errors += 1
                continue
            try:
                payload = fetch(url, timeout=90)
            except (urllib.error.URLError, TimeoutError) as exc:
                print(f"  download failed {slug}: {exc}")
                errors += 1
                continue
            if not payload.startswith(b"%PDF-"):
                print(f"  not a PDF ({len(payload)} bytes): {slug}")
                errors += 1
                continue
            target.write_bytes(payload)
            done.add(slug)
            new += 1
            print(f"  + {slug} ({len(payload)} bytes)")
            state["downloaded"] = sorted(done)
            STATE_PATH.write_text(json.dumps(state, indent=1), encoding="utf-8")
            time.sleep(1.0)
    print(f"DONE new={new} skipped={skipped} errors={errors} total_known={len(done)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
