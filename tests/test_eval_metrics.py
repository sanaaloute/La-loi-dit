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


# ---------------------------------------------------------------------------
# answer_relevance tolerance
# ---------------------------------------------------------------------------


def test_relevance_accepts_digit_form_of_number_word():
    from backend.evaluation.metrics import answer_relevance

    assert answer_relevance("Le taux est de 18 %.", ["dix-huit"]) == 1.0


def test_relevance_accepts_number_word_form_of_digit():
    from backend.evaluation.metrics import answer_relevance

    assert answer_relevance("L'homme a dix-huit ans et la femme dix-sept ans.", ["18 ans", "17 ans"]) == 1.0


def test_relevance_does_not_match_year_for_small_number():
    from backend.evaluation.metrics import answer_relevance

    # "18" must not match 2018 or 1980 (digit boundaries)
    assert answer_relevance("En 2018 et 1980, rien de pertinent.", ["18"]) == 0.0


def test_relevance_mixed_content():
    from backend.evaluation.metrics import answer_relevance

    answer = "Le mariage est permis à 18 ans pour l'homme et 17 ans pour la femme."
    assert answer_relevance(answer, ["dix-huit ans", "dix-sept ans"]) == 1.0
