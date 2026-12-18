#!/usr/bin/env python3
"""Full thematic catalog from service-public.gov.bf theme pages only.

Each theme page lists its procedures with title, summary and the fiche URL.
We extract those directly — no per-fiche fetches (the site's fiche pages
intermittently hang connections, which stalled the per-fiche crawler).

Output: data/thematic_procedures.json with themes + procedures (title, theme,
summary, url). Cost/delay/public fields are only on the fiche pages and are
left empty for now (can be enriched later on demand).
"""

from __future__ import annotations

import html as html_lib
import json
import re
import time
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

import requests

BASE = "https://www.service-public.gov.bf"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) YawotoLegalBot/1.0"}
OUT = Path(__file__).resolve().parent.parent / "data" / "thematic_procedures.json"


def fetch(url: str) -> str:
    parts = urlsplit(url)
    url = urlunsplit((parts.scheme, parts.netloc, quote(parts.path, safe="/%"), parts.query, parts.fragment))
    resp = requests.get(url, headers=UA, timeout=(10, 20))
    resp.raise_for_status()
    return resp.text


def main() -> None:
    index = fetch(f"{BASE}/thematiques")
    theme_urls = sorted(set(re.findall(r"href=[\"']([^\"']*thematiques/[^\"']+)[\"']", index)))
    theme_urls = [u for u in theme_urls if u.count("/") == 4 and "?" not in u]
    print(f"themes: {len(theme_urls)}")

    themes = []
    all_procedures = []
    for turl in theme_urls:
        slug = turl.rsplit("/", 1)[-1]
        theme_procs: dict[str, dict] = {}
        for page in range(1, 8):
            url = turl if page == 1 else f"{turl}?page={page}"
            try:
                html = fetch(url)
            except Exception as exc:
                print(f"  {slug} page {page} failed: {exc}")
                break
            # Each procedure item: a link to its fiche + title + summary.
            items = re.findall(
                r"<a[^>]+href=[\"']([^\"']*thematiques/[^\"']+)[\"'][^>]*>(.*?)</a>",
                html,
                re.S,
            )
            found_new = False
            for link, inner in items:
                if link.count("/") != 5 or not link.startswith(f"{BASE}/thematiques/{slug}/"):
                    continue
                if link in theme_procs:
                    continue
                text = re.sub(r"<[^>]+>", " ", inner)
                text = html_lib.unescape(" ".join(text.split()))
                if not text or "Voir la fiche" in text:
                    # The link's own text is the procedure title + summary;
                    # strip the trailing "Voir la fiche" CTA.
                    text = text.replace("Voir la fiche", "").strip()
                if not text:
                    continue
                theme_procs[link] = {
                    "slug": link.rsplit("/", 1)[-1],
                    "title": text[:200],
                    "theme": slug,
                    "summary": text[:600],
                    "url": link,
                }
                found_new = True
            if not found_new:
                break
            time.sleep(1.0)
        themes.append({"slug": slug, "url": turl, "procedure_urls": sorted(theme_procs)})
        all_procedures.extend(theme_procs.values())
        print(f"  {slug}: {len(theme_procs)} procedures")

    OUT.write_text(
        json.dumps({"version": 1, "themes": themes, "procedures": all_procedures}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(f"DONE: {len(themes)} themes, {len(all_procedures)} procedures -> {OUT}")


if __name__ == "__main__":
    main()
