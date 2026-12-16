#!/usr/bin/env python3
"""Backfill ``legal_domains`` in ``data/legal_sources.json`` for indexed docs.

The explorer reads per-document domains from the manifest, but bulk-ingested
documents mostly never got one (ingest-time classification only fired when a
filename keyword matched): on the production corpus only ~1% of manifest
entries carried a domain. This pass fills the gaps from, in order:

1. the document's chunk metadata in the vector store (ingest-time
   classification, when it ran);
2. title/filename heuristics (``infer_legal_domains``);
3. with ``--llm``: batched LLM classification of the remaining titles into
   the configured taxonomy (20 titles per completion, JSON output validated
   against the known domain slugs).

Curated manifest values always win; the pass is idempotent and only fills
gaps. Runs INSIDE the api container (needs the vector store + data dir):

    git pull on the server, then:
    docker exec -i legal-ai-burkina-api-1 python - [--llm] [--no-chunks] \
        < scripts/backfill_legal_domains.py
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import json
import logging
import os
import tempfile
from pathlib import Path

from backend.core.config import get_settings
from backend.ingestion.classification import (
    infer_legal_domains,
    load_domain_keywords,
    load_domain_labels,
)
from backend.ingestion.versioning import VersionStore

logging.basicConfig(level=logging.WARNING)


def _atomic_write_json(path: Path, payload: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.stem, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _parse_llm_domain_batch(raw: str, known: set[str], size: int) -> dict[int, list[str]]:
    """Parse {"1": ["labor_code"], ...} from the LLM batch reply.

    Tolerates a surrounding prose/code fence and invalid slugs; indexes are
    1-based positions in the batch. Anything unusable yields {} (the batch is
    then skipped rather than guessed).
    """
    text = raw.strip()
    if "```" in text:
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        data = json.loads(text[start : end + 1])
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    result: dict[int, list[str]] = {}
    for key, value in data.items():
        try:
            idx = int(key)
        except (TypeError, ValueError):
            continue
        if not 1 <= idx <= size or not isinstance(value, list):
            continue
        domains = [str(d) for d in value if str(d) in known]
        if domains:
            result[idx] = domains
    return result


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--llm", action="store_true", help="classify remaining titles with the LLM")
    parser.add_argument("--no-chunks", action="store_true", help="skip the vector-store metadata pass")
    args = parser.parse_args()

    settings = get_settings()
    data_dir = Path(settings.data_dir)
    versions = VersionStore(data_dir)._load()
    try:
        journal = json.loads((data_dir / "ingestion_results.json").read_text(encoding="utf-8"))
    except OSError:
        journal = {}
    manifest_path = data_dir / "legal_sources.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    doc_meta = manifest.setdefault("document_metadata", {})

    store = None
    if not args.no_chunks:
        from backend.vectorstore.factory import get_vector_store

        store = await get_vector_store(settings)

    stats: collections.Counter = collections.Counter()
    to_llm: list[tuple[str, str]] = []

    def fill(fname: str, name: str, entry: dict, domains: list[str]) -> None:
        updated = {**entry, "legal_domains": domains}
        if not updated.get("document_name"):
            updated["document_name"] = name
        doc_meta[fname] = updated

    total = len(versions)
    for n, (document_id, _ventry) in enumerate(versions.items(), 1):
        jentry = journal.get(document_id) or {}
        path = jentry.get("path") or ""
        fname = path.rsplit("/", 1)[-1] if path else ""
        if not fname:
            stats["skipped_no_manifest_key"] += 1
            continue
        entry = doc_meta.get(fname) or {}
        if entry.get("legal_domains"):
            stats["already_classified"] += 1
            continue
        name = entry.get("document_name") or jentry.get("document_name") or document_id

        domains: list[str] = []
        if store is not None:
            try:
                chunks = await store.get_by_document_id(document_id)
                for chunk in chunks:
                    found = (chunk.metadata or {}).get("legal_domains") or []
                    if found:
                        domains = [str(d) for d in found]
                        break
            except Exception:
                stats["chunk_lookup_errors"] += 1
        if domains:
            stats["from_chunks"] += 1
        if not domains:
            domains = infer_legal_domains(f"{name} {fname}")
            if domains:
                stats["from_heuristics"] += 1
        if domains:
            fill(fname, name, entry, domains)
        else:
            to_llm.append((fname, name))
        if n % 500 == 0:
            print(f"progress {n}/{total} filled={stats['from_chunks'] + stats['from_heuristics']}", flush=True)

    _atomic_write_json(manifest_path, manifest)
    stats["unclassified_after_pass"] = len(to_llm)
    print("PASS 1 STATS:", dict(stats), flush=True)

    if not args.llm or not to_llm:
        return

    from backend.core.llm import get_llm
    from backend.core.model_roles import resolve_role_llm

    llm = get_llm(settings)
    if llm is None or getattr(llm, "provider", "mock") == "mock":
        print("no real LLM configured; skipping the LLM pass")
        return
    llm = resolve_role_llm("classification", llm, settings)
    known = set(load_domain_keywords())
    labels = load_domain_labels()
    taxonomy = "\n".join(f"- {slug}: {labels.get(slug, slug)}" for slug in sorted(known))
    system = (
        "Tu classifies des documents juridiques du Burkina Faso par domaine. "
        "Pour chaque titre numerote, choisis 1 a 3 domaines dans la liste ci-dessous "
        "(utilise les slugs exacts). Si aucun domaine ne convient clairement, "
        "reponds une liste vide pour ce titre. Reponds UNIQUEMENT avec un objet "
        "JSON de la forme {\"1\": [\"slug\"], \"2\": []} sans autre texte.\n"
        f"Domaines autorises:\n{taxonomy}"
    )
    llm_stats = collections.Counter()
    for start in range(0, len(to_llm), 20):
        batch = to_llm[start : start + 20]
        titles = "\n".join(f"{i}. {name}" for i, (_f, name) in enumerate(batch, 1))
        try:
            raw = await llm.complete(system, f"Titres:\n{titles}")
            parsed = _parse_llm_domain_batch(raw, known, len(batch))
        except Exception as exc:
            print(f"LLM batch {start // 20 + 1} failed: {exc}", flush=True)
            llm_stats["batch_errors"] += 1
            continue
        for idx, domains in parsed.items():
            fname, name = batch[idx - 1]
            fill(fname, name, doc_meta.get(fname) or {}, domains)
            llm_stats["llm_classified"] += 1
        if (start // 20) % 5 == 0:
            _atomic_write_json(manifest_path, manifest)
            print(f"LLM progress {start + len(batch)}/{len(to_llm)} classified={llm_stats['llm_classified']}", flush=True)
        await asyncio.sleep(0.3)
    _atomic_write_json(manifest_path, manifest)
    print("PASS 2 STATS:", dict(llm_stats), flush=True)
    remaining = sum(1 for _f, _n in to_llm if not (doc_meta.get(_f) or {}).get("legal_domains"))
    print(f"remaining unclassified: {remaining}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
