"""Runs with a language model (a scripted fake) on the offline fixture board."""

import httpx
import pytest

from jobscout.llm import LLM, LLMCache, LLMSettings
from jobscout.service import run_search
from tests.fakes import ScriptedChatModel, task_responder

from .conftest import CountingTransport, save

DEMO = ["Demo Greenhouse Co", "Demo Lever Co", "Demo Ashby Co", "Demo Amazon", "Demo Microsoft"]


@pytest.fixture
def board(fixture_board, monkeypatch):
    monkeypatch.setenv("JOBSCOUT_COMPANIES_FILE", str(fixture_board[1]))


def scorer(title):
    if "Backend" in title:
        return True, 88, "backend payments work"
    if "Engineer" in title:
        return True, 55, "engineering, but not backend"
    return False, 60, "not an engineering role"


def llm_for(app, model, **budget):
    settings = LLMSettings(default={"provider": "ollama", "model": "m"}, budget=budget or {})
    return LLM(settings, cache=LLMCache(app.engine), model_factory=lambda ms: model)


def run(app, model, **kw):
    return run_search(app, mode="dry_run", http=kw.pop("http", None) or httpx.Client(transport=httpx.HTTPTransport()),
                      llm=llm_for(app, model, **kw.pop("budget", {})), **kw)


def by_title(result):
    return {sj.job.title: sj.fit_score for sj in result.matches}


def test_judge_decides_with_the_threshold(app, board):
    save(app, DEMO[:1], roles=["backend engineer"], min_fit_score=60)
    model = ScriptedChatModel(responder=task_responder(scorer))
    result = run(app, model)
    assert by_title(result) == {"Senior Backend Engineer": 88, "Backend Engineer, Payments": 88}
    stages = {r.job.title: r.filter_name for r in result.values["rejections"] if r.filter_name in ("role", "fit_score")}
    # The loose gate let every engineering title through to the judge; the judge sent the non-backend ones back.
    assert stages["Technical Recruiter"] == "role" and stages["Product Designer"] == "role"
    assert stages["Frontend Engineer"] == "fit_score" and stages["Software Development Engineer II"] == "fit_score"
    assert "backend payments work" in result.digest.html and "Keyword-only" not in result.digest.html
    assert "- Demo Greenhouse Co: Senior Backend Engineer [fit 88]" in result.digest.text


def test_lower_threshold_keeps_adjacent_roles_ranked_below(app, board):
    save(app, DEMO[:1], roles=["backend engineer"], min_fit_score=50)
    result = run(app, ScriptedChatModel(responder=task_responder(scorer)))
    scores = [sj.fit_score for sj in result.matches]
    assert scores == sorted(scores, reverse=True) and scores[:2] == [88, 88] and set(scores[2:]) == {55}


def test_second_run_uses_cached_verdicts(app, board):
    save(app, DEMO[:2], roles=["backend engineer"])
    model = ScriptedChatModel(responder=task_responder(scorer))
    first = run(app, model)
    calls = len(model.calls)
    assert calls > 0
    second = run(app, model)
    assert len(model.calls) == calls  # expansion and every verdict came from the cache
    assert by_title(second) == by_title(first)
    assert second.values["counts"]["judge_batches"] == 0


def test_judge_outage_keeps_jobs_unscored(app, board):
    save(app, DEMO[:1], roles=["backend engineer"])

    def broken(messages):
        if "screen job postings" in messages[0].text:
            raise RuntimeError("503 overloaded")
        return task_responder()(messages)

    result = run(app, ScriptedChatModel(responder=broken))
    assert len(result.matches) == 5 and all(sj.fit_score is None for sj in result.matches)
    assert any("couldn't score 5 job(s)" in w for w in result.values["warnings"])
    assert "couldn&#39;t score 5 job(s)" in result.digest.html


def test_budget_leaves_the_rest_unscored(app, board):
    save(app, DEMO[:2], roles=["backend engineer"])
    result = run(app, ScriptedChatModel(responder=task_responder(scorer)), budget={"max_jobs_judged_per_run": 4})
    scored = [sj for sj in result.matches if sj.fit_score is not None]
    unscored = [sj for sj in result.matches if sj.fit_score is None]
    assert len(scored) <= 4 and unscored
    assert result.matches.index(unscored[0]) > result.matches.index(scored[-1])  # scored first
    assert any("hit its LLM budget" in w for w in result.values["warnings"])


def test_expanded_search_terms_reach_keyword_search_boards(app, board):
    save(app, ["Demo Amazon"], roles=["backend engineer"])
    transport = CountingTransport(httpx.HTTPTransport().handle_request)
    model = ScriptedChatModel(responder=task_responder(scorer, expansions={"backend engineer": ["server engineer", "api developer"]}))
    result = run(app, model, http=httpx.Client(transport=transport))
    assert result.values["criteria"].search_terms == ["backend engineer", "server engineer", "api developer"]
    queries = {r.url.params.get("base_query") for r in transport.requests if r.url.path.endswith("search.json")}
    assert queries == {"backend engineer", "server engineer", "api developer"}


def test_user_search_terms_are_not_expanded(app, board):
    save(app, DEMO[:1], roles=["backend engineer"], search_terms=["backend"])
    model = ScriptedChatModel(responder=task_responder(scorer, expansions={"backend engineer": ["should not appear"]}))
    result = run(app, model)
    assert result.values["criteria"].search_terms == ["backend"]
    assert not any("search company career sites" in c[0].text for c in model.calls)
