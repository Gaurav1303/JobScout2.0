"""The judge on the labelled eval set.

The harness test runs offline with a scripted model. The real evaluation
needs your config.yaml and API keys:

    uv run pytest -m eval tests/eval
"""

import pytest

from jobscout.evals import load_cases, run_judge_eval
from jobscout.llm import LLM, LLMSettings
from jobscout.settings import load_settings
from tests.fakes import ScriptedChatModel, task_responder


def test_the_eval_set_is_balanced_across_three_professions():
    profiles, cases = load_cases()
    assert set(profiles) == {"backend", "designer", "nurse"}
    assert len(cases) == 50
    for name in profiles:
        mine = [c for c in cases if c["profile"] == name]
        assert 6 <= sum(c["fit"] for c in mine) <= len(mine) - 6


def test_harness_metrics_with_a_scripted_model():
    fits = {c["title"] for c in load_cases()[1] if c["fit"]}
    wrong = {"Principal Engineer", "Graphic Designer"}  # two deliberate false positives

    def score(title):
        good = title in fits or title in wrong
        return good, 80 if good else 20, "scripted"

    llm = LLM(LLMSettings(default={"provider": "ollama", "model": "fake"}, cache=False),
              model_factory=lambda ms: ScriptedChatModel(responder=task_responder(score)))
    report = run_judge_eval(llm)
    assert len(report.cases) == 50 and report.unscored == 0
    assert report.recall == 1.0
    tp = len([c for c in report.cases if c.expected])
    # The scorer sees only titles, so the onsite-New-York "Senior Product Designer" also scores 80.
    assert report.precision == pytest.approx(tp / (tp + 3))
    assert {(c.title, c.location) for c in report.mistakes()} == {
        ("Principal Engineer", "Bengaluru, India"), ("Graphic Designer", "Berlin, Germany"),
        ("Senior Product Designer", "New York, NY, US")}
    assert report.mean_score(True) == 80
    assert "ollama:fake: precision" in report.summary()


@pytest.mark.eval
def test_configured_judge_on_the_eval_set():
    settings = load_settings()
    llm = LLM(settings.llm.model_copy(update={"cache": False,
                                             "budget": settings.llm.budget.model_copy(update={"max_calls_per_run": 50})}))
    if not llm.configured("relevance_judge"):
        pytest.skip("no model configured for relevance_judge in config.yaml")
    report = run_judge_eval(llm)
    print("\n" + report.summary())
    for case in report.mistakes():
        print(f"  MISS {case.profile}: {case.title} ({case.location}) expected={case.expected} "
              f"fit={case.fit_score} - {case.reason}")
    assert report.unscored == 0
    assert report.precision >= 0.8 and report.recall >= 0.8
    assert report.mean_score(True) - report.mean_score(False) >= 25
