"""The graph with mocked boards: FaangScout 1.0's orchestrator tests, ported."""

from datetime import UTC, datetime, timedelta

import httpx

from jobscout.profile import Profile, save_profile
from jobscout.service import run_search

from .conftest import add_company, http_with, save

NOW = datetime.now(UTC)


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def gh(*postings):
    """A Greenhouse payload: (id, title, hours_ago, location)."""
    return {"jobs": [{"id": i, "title": t, "absolute_url": f"https://x/{i}", "updated_at": _iso(NOW - timedelta(hours=h)),
                      "location": {"name": loc} if loc else {}, "departments": [], "content": ""}
                     for i, t, h, loc in postings]}


def dry(app, handler):
    return run_search(app, mode="dry_run", http=http_with(handler))


def titles(result):
    return [sj.job.title for sj in result.matches]


def test_full_pipeline_filters_and_dedupes(app):
    add_company(app, "Acme")
    save(app, ["Acme"], roles=["backend engineer"])
    payload = gh((1, "Backend Engineer", 2, "Remote"), (2, "Backend Engineer", 100, "SF"), (3, "Recruiter", 1, "NY"))
    result = dry(app, lambda r: httpx.Response(200, json=payload))
    assert result.status == "dry_run" and result.error == ""
    assert titles(result) == ["Backend Engineer"]
    [report] = result.values["source_reports"]
    assert (report.fetched, report.error) == (3, None)
    assert result.values["counts"]["fetched"] == 3 and result.values["counts"]["in_window"] == 2


def test_provider_error_is_isolated_per_board(app):
    add_company(app, "GoodCo")
    add_company(app, "BadCo")
    save(app, ["GoodCo", "BadCo"])

    def handler(request):
        if "goodco" in str(request.url):
            return httpx.Response(200, json={"jobs": []})
        return httpx.Response(404)

    result = dry(app, handler)
    errors = {s.company: s.error for s in result.values["source_reports"]}
    assert errors["GoodCo"] is None and "HTTP 404" in errors["BadCo"]
    assert "BadCo: couldn't check the board" in result.digest.text


def test_unresolved_and_uncovered_companies_are_reported(app):
    save(app, ["Totally Unknown Co", "Walmart"])
    result = dry(app, lambda r: httpx.Response(500))
    assert result.matches == [] and result.values.get("source_reports", []) == []
    assert "Totally Unknown Co: not covered (no job board found)" in result.digest.text
    assert "Walmart: not covered (search runs through a versioned GraphQL query" in result.digest.text


def test_results_sorted_most_recent_first(app):
    add_company(app, "Acme")
    save(app, ["Acme"])
    payload = gh((1, "A", 10, "X"), (2, "B", 1, "X"), (3, "C", 5, "X"))
    assert titles(dry(app, lambda r: httpx.Response(200, json=payload))) == ["B", "C", "A"]


def test_max_results_applies_after_sort(app):
    add_company(app, "Acme")
    save(app, ["Acme"], max_results=2)
    payload = gh(*[(i, f"Job {i}", i, "X") for i in range(1, 6)])
    result = dry(app, lambda r: httpx.Response(200, json=payload))
    assert titles(result) == ["Job 1", "Job 2"]
    assert len(result.values["overflow"]) == 3 and result.digest.total == 5
    assert "…and 3 more" in result.digest.html


def test_dedup_keeps_levels_but_collapses_the_same_posting_on_two_boards(app):
    add_company(app, "Acme", "acme-old", "acme-new")
    save(app, ["Acme"])
    payload = gh((1, "Software Engineer II", 1, "Remote"), (2, "Software Engineer III", 1, "Remote"))
    result = dry(app, lambda r: httpx.Response(200, json=payload))
    assert sorted(titles(result)) == ["Software Engineer II", "Software Engineer III"]
    assert result.values["counts"]["fetched"] == 4 and result.values["counts"]["unique"] == 2


def test_profile_fills_blank_filters(app):
    add_company(app, "Acme")
    save(app, ["Acme"])
    save_profile(app.engine, Profile(target_roles=["Backend Engineer"], locations=["India"], years_experience=3))
    payload = gh((1, "Backend Engineer", 1, "Pune, India"), (2, "Backend Engineer", 1, "Austin, TX"),
                 (3, "Product Designer", 1, "Pune, India"), (4, "Senior Backend Engineer", 1, "Bengaluru"))
    result = dry(app, lambda r: httpx.Response(200, json=payload))
    criteria = result.values["criteria"]
    assert (criteria.roles, criteria.locations, criteria.years_experience) == (["Backend Engineer"], ["India"], 3)
    assert titles(result) == ["Backend Engineer"]
    reasons = {r.job.title + "@" + r.job.location_text: r.filter_name for r in result.values["rejections"]}
    assert reasons == {"Backend Engineer@Austin, TX": "location", "Product Designer@Pune, India": "role",
                       "Senior Backend Engineer@Bengaluru": "experience"}


def test_search_terms_reach_keyword_search_boards(app):
    from jobscout.boards.models import CompanySource
    from jobscout.companies import save_company

    save_company(app.engine, "Acme Workday", [CompanySource("workday", {"host": "acme.wd1.myworkdayjobs.com",
                                                                        "tenant": "acme", "site": "Careers"})])
    save(app, ["Acme Workday"], roles=["Product Designer"], search_terms=["product designer", "ux designer"])
    seen: list[str] = []

    def handler(request):
        import json

        seen.append(json.loads(request.content)["searchText"])
        return httpx.Response(200, json={"total": 0, "jobPostings": []})

    dry(app, handler)
    assert seen == ["product designer", "ux designer", ""]


def test_progress_updates_name_each_step(app):
    add_company(app, "Acme")
    save(app, ["Acme"], roles=["engineer"])
    nodes: list[str] = []
    run_search(app, mode="dry_run", http=http_with(lambda r: httpx.Response(200, json=gh((1, "Engineer", 1, "X")))),
               on_update=lambda node, values: nodes.append(node))
    assert nodes == ["load_profile", "build_criteria", "resolve_companies", "fetch_company", "date_and_window",
                     "prefilter", "enrich_details", "experience_filter", "rank", "drop_already_sent", "compose_digest",
                     "approve"]


def test_checkpoints_are_checked_in_strict_mode():
    """So a type missing from graph.build.CHECKPOINT_TYPES fails these tests."""
    from langgraph.checkpoint.serde import _msgpack

    assert _msgpack.STRICT_MSGPACK_ENABLED
