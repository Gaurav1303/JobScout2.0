import json
from datetime import UTC, datetime

from jobscout import judge
from jobscout.boards.models import ExperienceReq, Job
from jobscout.criteria import Criteria
from jobscout.expand import expand_roles
from jobscout.experience_llm import read_unknown
from jobscout.filters import annotate
from jobscout.llm import LLM, LLMCache, LLMSettings
from jobscout.profile import Profile
from jobscout.store import make_engine
from tests.fakes import ScriptedChatModel, task_responder

NOW = datetime.now(UTC)
PROFILE = Profile(target_roles=["Backend Engineer"], years_experience=4, skills=["Go", "Kafka"], summary="Payments backends.")
CRITERIA = Criteria(roles=["Backend Engineer"], locations=["India"], years_experience=4)


def job(title, n=1, **kw):
    return Job(company="Acme", title=title, url=f"https://x/{n}", source="greenhouse", external_id=str(n), posted_at=NOW, **kw)


def make_llm(model, *, cache=True, calls=200, jobs=400):
    settings = LLMSettings(default={"provider": "ollama", "model": "m"}, cache=cache,
                           budget={"max_calls_per_run": calls, "max_jobs_judged_per_run": jobs})
    return LLM(settings, cache=LLMCache(make_engine(":memory:")) if cache else None, model_factory=lambda ms: model)


def scorer(title):
    if "Backend" in title:
        return True, 88, "Go payments backend"
    if "Engineer" in title:
        return True, 55, "adjacent engineering role"
    return False, 70, "different job family"


class TestPrompt:
    def test_candidate_text_uses_the_searchs_choices(self):
        text = judge.candidate_text(PROFILE.model_copy(update={"locations": ["Berlin"]}), CRITERIA)
        assert "Target roles: Backend Engineer" in text and "Experience: 4 years" in text
        assert "Wants to work in: India" in text and "Berlin" not in text

    def test_job_text_is_compact(self):
        long = "Build payments. " * 500
        text = judge.job_text(job("Backend Engineer", locations=("Pune, India",), description=long,
                                  experience=ExperienceReq(3, None, "description")))
        assert text.startswith("Backend Engineer — Acme\nLocation: Pune, India\nExperience asked: 3+ yrs\nDescription: ")
        assert len(text) < judge.DESCRIPTION_CHARS + 200 and text.endswith("…")


class TestJudge:
    def test_batch_scores_and_caps_irrelevant_jobs(self):
        model = ScriptedChatModel(responder=task_responder(scorer))
        llm = make_llm(model)
        result = judge.judge_batch(llm, "cand", [job("Backend Engineer", 1), job("Data Engineer", 2), job("Recruiter", 3)])
        assert {sj.job.title: sj.fit_score for sj in result.scored} == {"Backend Engineer": 88, "Data Engineer": 55, "Recruiter": 20}
        assert result.failure == ""
        assert "[J1] Backend Engineer — Acme" in model.prompt_text(0)

    def test_verdicts_are_cached_per_job(self):
        model = ScriptedChatModel(responder=task_responder(scorer))
        llm = make_llm(model)
        first = [job("Backend Engineer", 1), job("Data Engineer", 2)]
        judge.judge_batch(llm, "cand", first)
        # A new run with one old and one new job asks only about the new one.
        plan = judge.plan(llm, "cand", [first[1], job("Backend Engineer II", 3)], max_jobs=100)
        assert [sj.job.title for sj in plan.cached] == ["Data Engineer"]
        assert [[j.title for j in b] for b in plan.batches] == [["Backend Engineer II"]]
        # A different candidate is a different question.
        assert judge.plan(llm, "someone else", first, max_jobs=100).cached == []

    def test_plan_batches_and_caps(self):
        llm = make_llm(ScriptedChatModel(), calls=2)
        jobs = [job(f"Engineer {i}", i) for i in range(40)]
        plan = judge.plan(llm, "cand", jobs, max_jobs=30, batch_size=12)
        assert [len(b) for b in plan.batches] == [12, 12] and plan.skipped == 16  # 2 calls left, 12 jobs each

    def test_skipped_and_malformed_ids(self):
        reply = {"verdicts": [{"job_id": "[j1]", "relevant": True, "fit_score": 91,
                               "reason": " ".join(["word"] * 40)}]}
        llm = make_llm(ScriptedChatModel(replies=[json.dumps(reply)]))
        result = judge.judge_batch(llm, "cand", [job("A", 1), job("B", 2)])
        [scored] = result.scored
        assert scored.fit_score == 91 and scored.reason.endswith("…") and len(scored.reason.split()) == 25
        assert result.failure == "the model skipped 1 posting(s)"

    def test_failure_leaves_jobs_unscored(self):
        llm = make_llm(ScriptedChatModel(replies=[RuntimeError("503 overloaded")]))
        result = judge.judge_batch(llm, "cand", [job("A")])
        assert result.scored == [] and "503 overloaded" in result.failure


class TestExpand:
    def test_roles_first_then_extra_titles(self):
        model = ScriptedChatModel(responder=task_responder(expansions={"Product Designer": ["UX Designer", "product designer",
                                                                                          "UI/UX Designer", "Senior Designer Lead Role Title Words"]}))
        llm = make_llm(model)
        assert expand_roles(llm, ["Product Designer"]) == ["Product Designer", "UX Designer", "UI/UX Designer"]
        expand_roles(llm, ["Product Designer"])
        assert len(model.calls) == 1  # cached

    def test_no_roles_no_call(self):
        assert expand_roles(make_llm(ScriptedChatModel()), []) == []


class TestExperienceReader:
    def test_reads_only_unknown_requirements(self):
        model = ScriptedChatModel(responder=task_responder(years=lambda text: (5, None) if "seasoned" in text else (None, None)))
        llm = make_llm(model)
        jobs = annotate([
            job("Engineer", 1, description="We want a seasoned engineer with a decade-ish of work."),
            job("Engineer", 2, description="3+ years of experience"),
            job("Engineer", 3, description="Great team."),
            job("Engineer", 4),
        ])
        out, warnings = read_unknown(llm, jobs)
        assert [j.experience.label() for j in out] == ["5+ yrs (read by AI)", "3+ yrs", "not stated", "not stated"]
        assert warnings == []
        body = model.calls[0][1].text
        assert "seasoned" in body and "3+ years" not in body  # only unknowns were sent

    def test_failure_keeps_the_parsers_answer(self):
        llm = make_llm(ScriptedChatModel(replies=[RuntimeError("down")]))
        out, warnings = read_unknown(llm, annotate([job("Engineer", description="Great team.")]))
        assert out[0].experience.label() == "not stated" and "down" in warnings[0]
