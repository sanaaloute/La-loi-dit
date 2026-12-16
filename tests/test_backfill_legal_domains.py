"""Tests for the backfill script's LLM batch-output parser."""

import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "backfill_legal_domains",
    Path(__file__).resolve().parents[1] / "scripts" / "backfill_legal_domains.py",
)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
parse = _mod._parse_llm_domain_batch

KNOWN = {"labor_code", "tax_law", "civil_law"}


def test_parse_plain_json():
    raw = '{"1": ["labor_code"], "2": [], "3": ["tax_law", "civil_law"]}'
    assert parse(raw, KNOWN, 3) == {1: ["labor_code"], 3: ["tax_law", "civil_law"]}


def test_parse_tolerates_code_fence_and_prose():
    raw = 'Voici le résultat:\n```json\n{"1": ["tax_law"]}\n```\nFin.'
    assert parse(raw, KNOWN, 1) == {1: ["tax_law"]}


def test_parse_drops_unknown_slugs_and_out_of_range_indexes():
    raw = '{"1": ["unknown_domain"], "2": ["labor_code"], "9": ["tax_law"]}'
    assert parse(raw, KNOWN, 2) == {2: ["labor_code"]}


@pytest.mark.parametrize("raw", ["", "no json here", "[1,2]", '{"1": "labor_code"}', "{broken"])
def test_parse_garbage_yields_empty(raw):
    assert parse(raw, KNOWN, 3) == {}
