#!/usr/bin/env python3
"""Full thematic catalog crawler for service-public.gov.bf.

Walks every theme on /thematiques (68 themes), follows their paginated
procedure lists, and parses each procedure fiche (title, theme, public, cost,
delay, description, updated_at, url). Writes data/thematic_procedures.json:
  {"themes": [{slug, url, procedure_urls}], "procedures": [...]}.

The 11 life-event guides stay in data/procedures.json (separate crawl).
Re-run to refresh the catalog; each fiche is re-parsed from the live site.
"""

from __future__ import annotations

import html as html_lib
import json
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

BASE = "https://www.service-public.gov.bf"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) YawotoLegalBot/1.0"}
OUT = Path(__file__).resolve().parent.parent / "data" / "thematic_procedures.json"


def fetch(url: str, timeout: int = 45) -> str:
    parts = urlsplit(url)
    url = urlunsplit((parts.scheme, parts.netloc, quote(parts.path, safe="/%"), parts.query, parts.fragment))
    # curl has reliable connect/read timeouts; urllib hangs indefinitely on
    # SSL reads when the server stops responding mid-response (observed on
    # this site: a 13-minute hung read with no timeout firing).
    import subprocess

    result = subprocess.run(
        ["curl", "-sL", "-m", str(timeout), "-A", UA["User-Agent"], url],
        capture_output=True,
        timeout=timeout + 10,
        check=False,
    )
    return result.stdout.decode("utf-8", errors="replace")


def text_lines(html: str) -> list[str]:
    m = re.search(r"<main[^>]*>(.*?)</main>", html, re.S)
    body = m.group(1) if m else html
    body = re.sub(r"<script[^>]*>.*?</script>", "", body, flags=re.S)
    body = re.sub(r"<style[^>]*>.*?</style>", "", body, flags=re.S)
    text = re.sub(r"<[^>]+>", "\n", body)
    return [html_lib.unescape(l.strip()) for l in text.split("\n") if l.strip()]


def field(lines: list[str], label: str) -> str:
    for i, line in enumerate(lines):
        if line.lower() == label.lower() and i + 1 < len(lines):
            return lines[i + 1]
    return ""


def parse_fiche(url: str) -> dict:
    html = fetch(url)
    lines = text_lines(html)
    title = lines[0] if lines else url.rsplit("/", 1)[-1]
    theme = lines[1] if len(lines) > 1 else ""
    desc = ""
    for i, line in enumerate(lines):
        if line.lower() == "description" and i + 1 < len(lines):
            desc_lines = []
            for l in lines[i + 1 :]:
                if l in ("Passer à l'action", "Formulaires", "Trouver", "Infos clés"):
                    break
                desc_lines.append(l)
            desc = " ".join(desc_lines)[:1200]
            break
    updated = next((l for l in lines if l.startswith("Mis à jour le")), "")
    return {
        "slug": url.rsplit("/", 1)[-1],
        "title": title,
        "theme": theme,
        "public": field(lines, "Public"),
        "cost": field(lines, "Coût"),
        "delay": field(lines, "Délai"),
        "description": desc,
        "updated_at": updated.replace("Mis à jour le", "").strip(),
        "url": url,
    }


def main() -> None:
    index = fetch(f"{BASE}/thematiques")
    theme_urls = sorted(set(re.findall(r"href=[\"']([^\"']*thematiques/[^\"']+)[\"']", index)))
    theme_urls = [u for u in theme_urls if u.count("/") == 4 and "?" not in u]
    print(f"themes: {len(theme_urls)}")

    themes = []
    all_fiche_urls: list[str] = []
    for turl in theme_urls:
        slug = turl.rsplit("/", 1)[-1]
        fiche_urls: list[str] = []
        for page in range(1, 8):  # theme lists paginate (?page=N); stop at first empty page
            url = turl if page == 1 else f"{turl}?page={page}"
            try:
                html = fetch(url)
            except Exception as exc:
                print(f"  {slug} page {page} failed: {exc}")
                break
            found = sorted(set(re.findall(r"href=[\"']([^\"']*thematiques/[^\"']+)[\"']", html)))
            found = [
                u for u in found
                if u.count("/") == 5 and u.startswith(f"{BASE}/thematiques/{slug}/") and "?" not in u
            ]
            if not found:
                break
            fiche_urls.extend(found)
            time.sleep(2.0)
        fiche_urls = sorted(set(fiche_urls))
        themes.append({"slug": slug, "url": turl, "procedure_urls": fiche_urls})
        all_fiche_urls.extend(fiche_urls)
        print(f"  {slug}: {len(fiche_urls)} procedures")

    procedures = []
    for url in sorted(set(all_fiche_urls)):
        try:
            procedures.append(parse_fiche(url))
        except Exception as exc:
            print(f"  fiche failed {url}: {exc}")
        time.sleep(3.0)

    OUT.write_text(
        json.dumps({"version": 1, "themes": themes, "procedures": procedures}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(f"DONE: {len(themes)} themes, {len(procedures)} procedures -> {OUT}")


if __name__ == "__main__":
    main()
