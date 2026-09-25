import pytest

from jobscout.filters import by_employment, by_experience, by_keywords, by_seniority, employment_type, seniority_of

from .helpers import criteria, job, titles


class TestKeywords:
    def test_exclude_matches_the_title_only(self):
        jobs = [job("Sales Engineer"), job("Backend Engineer", description="work with sales")]
        kept, rejected = by_keywords(jobs, criteria(exclude_keywords=["sales"]))
        assert titles(kept) == ["Backend Engineer"]
        assert rejected[0].reason == "title mentions excluded 'sales'"

    def test_include_needs_one_mention_anywhere(self):
        jobs = [job("Engineer", description="We use Kafka daily"), job("Engineer 2", department="Payments"), job("Engineer 3")]
        kept, _ = by_keywords(jobs, criteria(include_keywords=["kafka", "payments"]))
        assert titles(kept) == ["Engineer", "Engineer 2"]

    def test_word_boundaries_and_hyphen_variants(self):
        kept, _ = by_keywords([job("Javascript Dev"), job("Java Dev"), job("Front-end Dev")],
                              criteria(include_keywords=["java", "front end"]))
        assert titles(kept) == ["Java Dev", "Front-end Dev"]


class TestEmployment:
    @pytest.mark.parametrize("raw,title,expected", [
        ("FullTime", "Engineer", "full_time"), ("Full-time", "Engineer", "full_time"), ("Regular", "Engineer", "full_time"),
        ("Part time", "Engineer", "part_time"), ("Contractor", "Engineer", "contract"), (None, "Contract Designer", "contract"),
        (None, "Software Engineering Intern", "internship"), ("Fixed Term", "Engineer", "temporary"), (None, "Engineer", None),
    ])
    def test_employment_type(self, raw, title, expected):
        assert employment_type(job(title, employment_type=raw)) == expected

    def test_filter_keeps_unknown(self):
        jobs = [job("A", employment_type="Full-time"), job("B Intern"), job("C")]
        kept, rejected = by_employment(jobs, criteria(employment_types=["full_time"]))
        assert titles(kept) == ["A", "C"] and rejected[0].reason == "internship, not full-time"


class TestSeniority:
    @pytest.mark.parametrize("title,level", [
        ("Software Engineering Intern", "intern"), ("Junior Data Analyst", "associate"), ("Software Engineer I", "associate"),
        ("Software Engineer II", "mid"), ("Senior Product Designer", "senior"), ("Staff Software Engineer", "lead"),
        ("Senior Staff Engineer", "lead"), ("Tech Lead", "lead"), ("Engineering Manager", "manager"),
        ("Director of Nursing", "director"), ("Head of Design", "director"), ("Product Manager", None),
        ("Staff Nurse", None), ("Staff Accountant", None), ("Registered Nurse", None),
    ])
    def test_seniority_of(self, title, level):
        assert seniority_of(title) == level

    def test_filter_keeps_unknown_levels(self):
        jobs = [job("Senior Designer"), job("Junior Designer"), job("Designer")]
        kept, rejected = by_seniority(jobs, criteria(seniority=["mid", "senior"]))
        assert titles(kept) == ["Senior Designer", "Designer"]
        assert rejected[0].reason == "associate-level title, not mid, senior"


def _ladder(company, title, description=""):
    return job(title, company=company, description=description)


class TestExperience:
    def test_annotates_and_keeps_unknown_by_default(self):
        fits, senior, unknown = job(description="2+ years of experience"), job("Senior SWE"), job(description="Nice team")
        kept, rejected = by_experience([fits, senior, unknown], criteria(years_experience=3))
        assert [k.experience.label() for k in kept] == ["2+ yrs", "not stated"]
        assert "requires ~5+ yrs (title)" in rejected[0].reason

    def test_can_drop_unknown(self):
        kept, _ = by_experience([job(description="Nice team")], criteria(years_experience=3, include_unknown_experience=False))
        assert kept == []

    def test_no_years_keeps_all_but_annotates(self):
        kept, rejected = by_experience([job("Senior SWE")], criteria())
        assert rejected == [] and kept[0].experience.label() == "~5+ yrs (title)"

    # 1.0's "either counts" rules, with the SDE level set.
    def test_mastercard_senior_with_no_stated_years_is_kept(self):
        kept, _ = by_experience([_ladder("Mastercard", "Senior Software Engineer")], criteria(years_experience=3, sde_level=2))
        assert titles(kept) == ["Senior Software Engineer"]

    def test_walmart_se_iii_is_kept(self):
        kept, _ = by_experience([_ladder("Walmart", "Software Engineer III")], criteria(years_experience=3, sde_level=2))
        assert titles(kept) == ["Software Engineer III"]

    def test_sde2_ladder_level_outside_the_range_still_counts(self):
        kept, _ = by_experience([_ladder("Salesforce", "Member of Technical Staff")], criteria(years_experience=5, sde_level=2))
        assert titles(kept) == ["Member of Technical Staff"]

    def test_stated_years_still_decide(self):
        j = _ladder("Cohesity", "Software Engineer 3 (MTS 3)", "Requires 6+ years of experience")
        kept, rejected = by_experience([j], criteria(years_experience=3, sde_level=2))
        assert kept == [] and "requires 6+ yrs" in rejected[0].reason

    def test_other_ladder_levels_are_dropped(self):
        jobs = [_ladder("Salesforce", "Senior Member of Technical Staff"), _ladder("Salesforce", "LMTS")]
        kept, rejected = by_experience(jobs, criteria(years_experience=3, sde_level=2))
        assert kept == []
        assert rejected[0].reason.startswith("requires ~4–8 yrs (Salesforce SMTS)")
