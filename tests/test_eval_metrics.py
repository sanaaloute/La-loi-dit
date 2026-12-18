"""Tests for the evaluation document matcher (backend/evaluation/metrics.py)."""

from backend.evaluation.metrics import _doc_matches


def test_clean_title_matches_crawler_filename():
    assert _doc_matches(
        "burkina-faso_code_travail_028-2008-an_code-du-travail.pdf",
        "Code du travail du Burkina Faso",
    )


def test_accented_title_matches_crawler_filename():
    assert _doc_matches(
        "burkina-faso_code_impots_058-2017-an_code-general-des-impots.pdf",
        "Code général des impôts du Burkina Faso",
    )


def test_underscores_and_hyphens_are_spaces():
    assert _doc_matches("some_doc-file_name.pdf", "doc file")


def test_unrelated_document_does_not_match():
    assert not _doc_matches("legiburkina_decret_1980_314_sobotex.pdf", "Code du travail")
