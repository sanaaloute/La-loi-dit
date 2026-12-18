#!/usr/bin/env python3
"""Multi-site incremental crawler for Burkina Faso public institutions.

Two site archetypes:
  - "wpdm" (WordPress Download Manager): section page lists /download/<slug>/
    package pages; each package page carries a ?wpdmdl=<id>&refresh=<tok> URL
    that serves the PDF (ARCEP, CNDH).
  - "direct": section page lists detail pages; each detail page links the PDF
    directly under wp-content/uploads/ (ARCOP).

Every site has its own output folder (data/legal_docs/<site>/) and state file
(data/crawl_<site>_state.json) so re-runs only fetch new documents.

Usage:
  python3 scripts/crawl_sources.py [--site arcep --site cndh ...] [--max 0]
  (no --site = all configured sites)

Ingest afterwards (when the ingestion lock is free):
  docker exec -i legal-ai-burkina-api-1 python -m backend.ingestion.pipeline \
      /app/data/legal_docs/<site> --no-gc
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
from urllib.parse import quote, urlsplit, urlunsplit

SITES = {
    "arcep": {
        "base": "https://www.arcep.bf",
        "type": "wpdm",
        "sections": [
            "/decisions/", "/decrets/", "/arretes/", "/textes-internationaux/",
            "/decisions-communication-electronique-2/", "/decisions-radiocommunication-2/",
            "/decisions-des-services-postaux-2/", "/autres-decisions-2/", "/reglementation-2/",
        ],
    },
    "cndh": {
        "base": "https://cndhburkina.bf",
        "type": "wpdm",
        "sections": ["/", "/declarations/", "/category/declarations/"],
    },
    "arcop": {
        "base": "https://arcop.bf",
        "type": "direct",
        "sections": ["/arretes/", "/decrets/", "/decisions/", "/lois/", "/documents/"],
    },
    "anac": {
        "base": "https://anac.bf",
        "type": "pdf-list",
        "sections": [
            "/arretes/", "/decrets-et-decisions/", "/directives-et-circulaires/",
            "/lois/", "/textes-communautaires/", "/textes-internationaux/",
            "/exploitations-techniques-ops/", "/permis-dexploitation-aerien-pea/",
        ],
    },
}

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) YawotoLegalBot/1.0"}
REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_RE = re.compile(r"href=[\"']((?:{base})/download/[^\"'#?]+)[\"']", re.I)
WPDM_URL_RE = re.compile(r"({base}/download/[^\"'\s<>]*wpdmdl=\d+&refresh=[a-f0-9]+)", re.I)
DETAIL_RE = re.compile(r"href=[\"']({base}/(?:arretes|decrets|decisions|lois|documents)/[^\"'#?]+/)[\"']", re.I)
PDF_RE = re.compile(r"(?:href|src)=[\"']([^\"']+\.pdf(?:#[^\"']*)?)[\"']", re.I)


def fetch(url: str, timeout: int = 45) -> bytes:
    # Slugs carry French accents; HTTP requires an ASCII request target.
    parts = urlsplit(url)
    url = urlunsplit((parts.scheme, parts.netloc, quote(parts.path, safe="/%"), parts.query, parts.fragment))
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def crawl_site(site: str, max_new: int = 0) -> tuple[int, int, int]:
    cfg = SITES[site]
    base = cfg["base"]
    out_dir = REPO_ROOT / "data" / "legal_docs" / site
    out_dir.mkdir(parents=True, exist_ok=True)
    state_path = REPO_ROOT / "data" / f"crawl_{site}_state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {"downloaded": []}
    done = set(state.get("downloaded", []))
    new = skipped = errors = 0

    for section in cfg["sections"]:
        if max_new and new >= max_new:
            break
        section_url = base + section
        try:
            html = fetch(section_url).decode("utf-8", errors="replace")
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"  section {section} failed: {exc}")
            continue
        if cfg["type"] == "wpdm":
            pattern = PACKAGE_RE.pattern.replace("{base}", re.escape(base))
            targets = sorted({m.rstrip("/") + "/" for m in re.findall(pattern, html, re.I)})
        elif cfg["type"] == "direct":
            pattern = DETAIL_RE.pattern.replace("{base}", re.escape(base))
            targets = sorted(set(re.findall(pattern, html, re.I)))
        else:  # pdf-list: section pages link PDFs directly (no detail page)
            targets = sorted({u.split("#")[0] for u in PDF_RE.findall(html) if "wp-content/uploads" in u})

        for target in targets:
            if max_new and new >= max_new:
                break
            slug = target.rstrip("/").rsplit("/", 1)[-1]
            slug = re.sub(r"\.pdf$", "", slug, flags=re.I)
            if slug in done:
                skipped += 1
                continue
            dest = out_dir / f"{site}_{slug}.pdf"
            if dest.exists() and dest.stat().st_size > 0:
                done.add(slug)
                skipped += 1
                continue
            if cfg["type"] == "pdf-list":
                download = target
            else:
                try:
                    page = fetch(target).decode("utf-8", errors="replace")
                except (urllib.error.URLError, TimeoutError) as exc:
                    print(f"  detail page failed {slug}: {exc}")
                    errors += 1
                    continue

                if cfg["type"] == "wpdm":
                    pattern = WPDM_URL_RE.pattern.replace("{base}", re.escape(base))
                    candidates = re.findall(pattern, page, re.I)
                    if not candidates:
                        print(f"  no download link: {slug}")
                        errors += 1
                        continue
                    download = next((c for c in candidates if slug in c), candidates[0]).replace("&amp;", "&")
                else:
                    pdfs = [u for u in PDF_RE.findall(page) if "wp-content/uploads" in u]
                    if not pdfs:
                        print(f"  no pdf on page: {slug}")
                        errors += 1
                        continue
                    download = pdfs[0].split("#")[0]

            try:
                payload = fetch(download, timeout=90)
            except (urllib.error.URLError, TimeoutError) as exc:
                print(f"  download failed {slug}: {exc}")
                errors += 1
                continue
            if not payload.startswith(b"%PDF-"):
                print(f"  not a PDF ({len(payload)} bytes): {slug}")
                errors += 1
                continue
            dest.write_bytes(payload)
            done.add(slug)
            new += 1
            print(f"  + {site}/{slug} ({len(payload)} bytes)")
            state["downloaded"] = sorted(done)
            state_path.write_text(json.dumps(state, indent=1), encoding="utf-8")
            time.sleep(1.0)
    return new, skipped, errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", action="append", choices=sorted(SITES), help="site(s) to crawl (default: all)")
    parser.add_argument("--max", type=int, default=0, help="max new downloads per site (0 = no limit)")
    args = parser.parse_args()
    for site in args.site or sorted(SITES):
        print(f"== {site} ==", flush=True)
        new, skipped, errors = crawl_site(site, args.max)
        print(f"{site}: new={new} skipped={skipped} errors={errors}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
