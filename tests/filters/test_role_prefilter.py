import pytest

from jobscout.filters import by_role
from jobscout.filters.role_prefilter import role_words

from .helpers import criteria, job, titles


def strict(role, names, **kw):
    kept, _ = by_role([job(t) for t in names], criteria(roles=[role], **kw), loose=False)
    return titles(kept)


def loose(roles, names, search_terms=()):
    kept, _ = by_role([job(t) for t in names], criteria(roles=list(roles), search_terms=list(search_terms)), loose=True)
    return titles(kept)


class TestStrict:
    """FaangScout 1.0's keyword matching: the role decision in keyword-only mode."""

    def test_matches_synonym(self):
        assert strict("backend engineer", ["Back End Software Developer", "Product Designer"]) == ["Back End Software Developer"]

    def test_no_role_passes_through(self):
        kept, rejected = by_role([job("Anything")], criteria(), loose=False)
        assert titles(kept) == ["Anything"] and rejected == []

    def test_backend_query_excludes_frontend_and_ml(self):
        kept = strict("backend engineer", ["Senior Backend Engineer", "Backend Engineer, Payments", "Frontend Engineer",
                                           "Machine Learning Engineer", "Engineering Manager, Backend", "Product Designer"])
        assert "Senior Backend Engineer" in kept and "Backend Engineer, Payments" in kept
        assert not {"Frontend Engineer", "Machine Learning Engineer", "Product Designer"} & set(kept)

    def test_hyphen_and_space_variants(self):
        assert len(strict("backend engineer", ["Back-End Developer", "Back End Engineer", "Server Side Engineer"])) == 3

    def test_unspecialized_query_is_broad(self):
        kept = strict("software engineer", ["Frontend Engineer", "Backend Engineer", "Product Designer"])
        assert kept == ["Frontend Engineer", "Backend Engineer"]

    def test_ml_query_excludes_plain_swe(self):
        kept = strict("machine learning engineer", ["Machine Learning Engineer", "Backend Engineer", "Applied Scientist"])
        assert kept == ["Machine Learning Engineer", "Applied Scientist"]

    def test_software_eng_abbreviation(self):
        kept = strict("software engineer", ["Software Eng - Content Management Systems", "Engineering Program Manager"])
        assert kept == ["Software Eng - Content Management Systems"]

    def test_goldman_title_shape(self):
        assert strict("software engineer", ["The Core Engineering-Bengaluru-Associate-Software Engineering"])

    def test_any_of_several_roles(self):
        kept = strict("product designer", ["Senior Product Designer", "Registered Nurse"])
        assert kept == ["Senior Product Designer"]
        crit = criteria(roles=["Registered Nurse", "Product Designer"])
        kept, _ = by_role([job("ICU Registered Nurse"), job("UX Designer"), job("Accountant")], crit, loose=False)
        assert titles(kept) == ["ICU Registered Nurse", "UX Designer"]  # 1.0's synonyms: UX designer ~ product designer

    def test_rejection_names_the_roles(self):
        _, rejected = by_role([job("Chef")], criteria(roles=["Registered Nurse"]), loose=False)
        assert rejected[0].filter_name == "role" and "Registered Nurse" in rejected[0].reason


class TestLoose:
    """Before the LLM judge: keep anything sharing a meaningful word with the roles."""

    def test_keeps_titles_keyword_matching_would_miss(self):
        kept = loose(["Backend Engineer"], ["Founding Engineer", "Engineering Manager, Platform", "Technical Recruiter"])
        assert kept == ["Founding Engineer", "Engineering Manager, Platform"]

    def test_filler_words_do_not_match(self):
        assert loose(["Senior Product Designer"], ["Senior Accountant", "Lead Product Designer"]) == ["Lead Product Designer"]

    def test_search_terms_and_abbreviations_count(self):
        kept = loose(["Registered Nurse"], ["ICU RN - Nights", "Nurse Practitioner", "Software Engineer"], search_terms=["RN"])
        assert kept == ["ICU RN - Nights", "Nurse Practitioner"]

    @pytest.mark.parametrize("terms,words", [
        (["Senior Backend Engineer"], {"backend", "engineer"}),
        (["UX Designer"], {"ux", "designer"}),
        (["Financial Analyst (FP&A)"], {"financial", "analyst", "fp&a"}),
    ])
    def test_role_words(self, terms, words):
        assert role_words(terms) == words
