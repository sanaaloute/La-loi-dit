#!/usr/bin/env python3
"""Crawl Burkina's service-public.gov.bf life-event guides and procedure fiches.

Builds ``data/procedures.json``:
  guides     — the 11 "Comment faire si" life-event guides (house, business,
               birth, marriage, CNIB, passport, retirement, school, death,
               criminal record, job search) with their associated procedures;
  procedures — each fiche: title, theme, public, cost, delay, description,
               updated_at and source URL.

Re-run to refresh; the file is rewritten from the live site each time.
"""

from __future__ import annotations

import html as html_lib
import json
import re
import time
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

BASE = "https://www.service-public.gov.bf"
GUIDES = [
    "je-construis-ma-maison",
    "je-cree-mon-entreprise",
    "je-declare-une-naissance",
    "je-declare-un-deces",
    "je-demande-ma-cnib",
    "je-demande-un-casier-judiciaire",
    "je-demande-un-passeport",
    "je-me-marie",
    "je-pars-a-la-retraite",
    "je-scolarise-mon-enfant",
    "je-cherche-un-emploi",
]
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) YawotoLegalBot/1.0"}
OUT = Path(__file__).resolve().parent.parent / "data" / "procedures.json"


def fetch(url: str, timeout: int = 45) -> str:
    parts = urlsplit(url)
    url = urlunsplit((parts.scheme, parts.netloc, quote(parts.path, safe="/%"), parts.query, parts.fragment))
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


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


def parse_guide(slug: str) -> tuple[dict, list[str]]:
    url = f"{BASE}/comment-faire-si/{slug}"
    html = fetch(url)
    lines = text_lines(html)
    title = lines[0] if lines else slug
    subtitle = next((l for l in lines[1:6] if l.lower().startswith("guide complet")), "")
    fiches = re.findall(r"href=[\"']([^\"']+)[\"'][^>]*>\s*Voir la fiche", html)
    procedures = []
    for link in sorted(set(fiches)):
        procedures.append(link)
    guide = {
        "slug": slug,
        "title": title,
        "subtitle": subtitle,
        "url": url,
        "procedure_urls": procedures,
    }
    return guide, procedures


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
    guides = []
    all_fiche_urls: list[str] = []
    for slug in GUIDES:
        try:
            guide, fiche_urls = parse_guide(slug)
        except Exception as exc:
            print(f"guide {slug} failed: {exc}")
            continue
        guides.append(guide)
        all_fiche_urls.extend(fiche_urls)
        print(f"guide {slug}: {len(fiche_urls)} procedures")
        time.sleep(0.5)

    procedures = []
    for url in sorted(set(all_fiche_urls)):
        try:
            procedures.append(parse_fiche(url))
            print(f"  fiche: {url.rsplit('/', 1)[-1]}")
        except Exception as exc:
            print(f"  fiche failed {url}: {exc}")
        time.sleep(0.5)

    OUT.write_text(
        json.dumps({"version": 1, "guides": guides, "procedures": procedures}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(f"DONE: {len(guides)} guides, {len(procedures)} procedures -> {OUT}")


if __name__ == "__main__":
    main()
