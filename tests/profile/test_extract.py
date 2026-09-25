import json
from datetime import date

import pytest
from pydantic import ValidationError

from jobscout.llm import LLM, LLMSettings
from jobscout.profile import Profile, extract_profile, heuristic_profile
from tests.fakes import ScriptedChatModel

TODAY = date(2026, 9, 25)
LLM_SETTINGS = LLMSettings(default={"provider": "ollama", "model": "llama3.1"})


def test_heuristics_on_every_golden_resume(golden):
    expected = golden.expected["heuristic"]
    profile = heuristic_profile(golden.text, today=TODAY)
    assert profile.name == golden.expected["name"]
    assert profile.headline == expected["headline"]
    if "years" in expected:
        assert profile.years_experience == pytest.approx(expected["years"], abs=0.1)
    for skill in expected["skills_include"]:
        assert skill in profile.skills


def test_heuristic_years_merge_overlapping_jobs_and_skip_study():
    text = "\n".join([
        "Jo Bloggs", "Accountant", "Experience",
        "Firm A", "Jan 2020 - Dec 2022",
        "Firm B (part-time, overlapping)", "Jun 2022 - Dec 2023",
        "Audit Intern", "Jun 2019 - Aug 2019",
        "Education", "BSc Accounting 2016 - 2019",
    ])
    assert heuristic_profile(text, today=TODAY).years_experience == 4.0


def test_heuristic_seniority_from_title_then_years():
    assert heuristic_profile("Ana Lima\nSenior Accountant\n", today=TODAY).seniority == "senior"
    assert heuristic_profile("Ana Lima\nAccountant\n7 years of experience in audit", today=TODAY).seniority == "senior"
    assert heuristic_profile("Ana Lima\nAccountant\n", today=TODAY).seniority is None


def test_no_llm_uses_heuristics():
    result = extract_profile("Priya Raman\nBackend Engineer\nSkills: Go, Java", None)
    assert result.method == "heuristic" and result.profile.skills == ["Go", "Java"]
    assert extract_profile("Priya Raman\nBackend Engineer", LLM(LLMSettings())).method == "heuristic"


def test_llm_extraction_sends_the_resume_and_normalizes_the_answer(golden):
    answer = {
        "name": "Test Person",
        "target_roles": ["Backend Engineer", "backend engineer", " Software Engineer "],
        "years_experience": 4.25,
        "seniority": "mid",
        "skills": ["Go", "Java", "go"],
        "locations": ["Bengaluru"],
        "work_modes": ["remote", "remote"],
    }
    model = ScriptedChatModel(replies=[json.dumps(answer)])
    llm = LLM(LLM_SETTINGS, model_factory=lambda ms: model)
    result = extract_profile(golden.text, llm)
    assert result.method == "llm"
    assert result.profile.target_roles == ["Backend Engineer", "Software Engineer"]
    assert result.profile.skills == ["Go", "Java"]
    assert result.profile.years_experience == 4.2
    assert result.profile.work_modes == ["remote"]
    prompt = model.prompt_text(0)
    assert golden.text.splitlines()[0] in prompt
    assert "today is" in prompt


def test_llm_failure_falls_back_to_heuristics_with_a_warning():
    model = ScriptedChatModel(replies=["I can't do that", "still no"])
    llm = LLM(LLM_SETTINGS, model_factory=lambda ms: model)
    result = extract_profile("Priya Raman\nBackend Engineer\nSkills: Go, Java", llm)
    assert result.method == "heuristic"
    assert "LLM extraction failed" in result.warning
    assert result.profile.name == "Priya Raman"


def test_provider_error_falls_back_too():
    model = ScriptedChatModel(replies=[RuntimeError("503 overloaded")])
    llm = LLM(LLM_SETTINGS, model_factory=lambda ms: model)
    result = extract_profile("Priya Raman\nBackend Engineer", llm)
    assert result.method == "heuristic" and "503 overloaded" in result.warning


def test_profile_validation():
    assert Profile(years_experience=-3).years_experience == 0
    assert Profile(years_experience=80).years_experience == 60
    with pytest.raises(ValidationError):
        Profile(seniority="wizard")
    with pytest.raises(ValidationError):
        Profile(work_modes=["from the moon"])


def test_profile_prompt_text():
    text = Profile(target_roles=["Nurse"], years_experience=8, skills=["ICU"], locations=["Austin"],
                   work_modes=["onsite"]).as_prompt_text()
    assert "Target roles: Nurse" in text and "Experience: 8 years" in text and "Wants to work in: Austin, onsite" in text
