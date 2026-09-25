"""Golden resumes through a real LLM. Needs your config.yaml and API keys:

    uv run pytest -m eval tests/profile
"""

import pytest

from jobscout.llm import LLM
from jobscout.profile import extract_profile
from jobscout.settings import load_settings

pytestmark = pytest.mark.eval


def _contains_any(values: list[str], wanted: list[str]) -> bool:
    values = [v.lower() for v in values]
    return any(w.lower() in v or v in w.lower() for w in wanted for v in values)


def test_llm_extracts_the_golden_profile(golden):
    settings = load_settings()
    llm = LLM(settings.llm.model_copy(update={"cache": False}))
    if not llm.configured("resume_extractor"):
        pytest.skip("no model configured for resume_extractor in config.yaml")

    result = extract_profile(golden.text, llm)
    assert result.method == "llm", result.warning
    profile, expected = result.profile, golden.expected

    assert expected["name"].split()[0] in profile.name
    assert _contains_any(profile.target_roles, expected["roles_any"]), profile.target_roles
    assert profile.years_experience is not None
    assert abs(profile.years_experience - expected["years"]) <= expected["years_tolerance"], profile.years_experience
    assert profile.seniority in expected["seniority_any"], profile.seniority
    for skill in expected["skills_all"]:
        assert _contains_any(profile.skills, [skill]), (skill, profile.skills)
    assert _contains_any(profile.locations, expected["locations_any"]), profile.locations
    for mode in expected.get("work_modes_any", []):
        assert mode in profile.work_modes, profile.work_modes
