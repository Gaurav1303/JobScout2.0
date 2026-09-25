from dataclasses import replace
from datetime import UTC, datetime, timedelta

from jobscout.boards.experience import assess
from jobscout.boards.models import (
    CompanySource,
    ExperienceReq,
    Job,
    Precision,
    Rejection,
    ResolvedCompany,
    ScoredJob,
    SourceReport,
)
from jobscout.criteria import Criteria
from jobscout.notify import company_summary, compose, format_age

NOW = datetime(2026, 9, 22, 10, 0, tzinfo=UTC)
CRITERIA = Criteria(roles=["Software Engineer"], locations=["India"], years_experience=3, window_hours=24, min_fit_score=60)


def job(title="Software Engineer", *, company="Acme", ext="1", hours_ago=3.0, precision=Precision.EXACT, **kw):
    return Job(company=company, title=title, url=f"https://x/{company}/{ext}", source="greenhouse", external_id=ext,
               posted_at=NOW - timedelta(hours=hours_ago), precision=precision, **kw)


def co(name, *, note="", resolved=True):
    sources = (CompanySource("greenhouse", {"board": name}),) if resolved else ()
    return ResolvedCompany(query=name, name=name, sources=sources, note=note)


def test_every_outcome_gets_a_line():
    senior = job("Senior Software Engineer", company="Adobe", description="Requires 5+ years of experience")
    senior = replace(senior, experience=assess(senior))
    names = ["Acme", "Stripe", "Rippling", "Coinbase", "Rubrik", "Adobe", "PhonePe", "Airbnb", "Walmart", "Swiggy", "Uber"]
    companies = [co(n) for n in names[:-3]] + [co("Walmart", note="search API too brittle", resolved=False), co("Swiggy"), co("Uber")]
    lines = dict(company_summary(
        companies,
        matches=[ScoredJob(job(company="Acme"))],
        sources=[SourceReport(n, f"greenhouse:{n}", fetched=5) for n in names if n not in ("Airbnb", "Walmart")]
        + [SourceReport("Airbnb", "greenhouse:airbnb", error="HTTP 404 Not Found")],
        rejections=[
            Rejection(job(company="Stripe"), "posted_within", "posted 50h ago, outside window"),
            Rejection(replace(job(company="Rippling"), posted_at=None, precision=Precision.FIRST_SEEN),
                      "posted_within", "no parseable post date"),
            Rejection(job("Account Executive", company="Coinbase"), "role", "no"),
            Rejection(job(company="Rubrik"), "location", "'Palo Alto' is not in India"),
            Rejection(job(company="Rubrik", ext="2"), "location", "'Remote - US' is not in India"),
            Rejection(senior, "experience", "requires 5+ yrs"),
            Rejection(job(company="PhonePe"), "already_sent", "sent in an earlier email"),
            Rejection(job(company="Swiggy"), "fit_score", "fit 42: backend-heavy role"),
            Rejection(job(company="Swiggy", ext="2"), "fit_score", "fit 55: close, but data engineering"),
        ],
        criteria=CRITERIA,
        overflow=[ScoredJob(job(company="Uber"))],
    ))
    assert "Acme" not in lines
    assert lines["Stripe"] == "no new postings in the last 24h"
    assert lines["Rippling"].startswith("no new postings in the last 24h (this board shows no dates")
    assert lines["Coinbase"] == "1 new posting, none match Software Engineer"
    assert lines["Rubrik"] == "2 new matching roles, none in India"
    assert lines["Adobe"] == "1 new matching India role, doesn't fit 3 yrs (needs 5+ yrs)"
    assert lines["PhonePe"] == "1 matching role, already sent in an earlier email"
    assert lines["Airbnb"].startswith("couldn't check the board (HTTP 404")
    assert lines["Walmart"] == "not covered (search API too brittle)"
    assert lines["Swiggy"] == "2 candidates, none scored 60+ for fit (best: 55)"
    assert lines["Uber"] == "1 match past the email's limit of 50"


def test_format_age():
    assert format_age(job(hours_ago=5), now=NOW) == "5h ago"
    assert format_age(job(hours_ago=2, precision=Precision.DATE_ONLY), now=NOW) == "today"
    assert format_age(job(hours_ago=20, precision=Precision.DATE_ONLY), now=NOW) == "yesterday"
    assert format_age(job(hours_ago=5, precision=Precision.FIRST_SEEN), now=NOW) == "first seen 5h ago"
    assert format_age(Job(company="A", title="t", url="u", source="s"), now=NOW) == "date unknown"


def test_digest_with_matches():
    rows = [ScoredJob(job("Backend <Payments>", locations=("Pune, India",),
                          experience=ExperienceReq(3, None, "description")), 88, "Go + Kafka payments work", ("Go",)),
            ScoredJob(job("SWE II", ext="2"))]
    digest = compose(search_name="India backend", criteria=CRITERIA, matches=rows, overflow=3,
                     summary=[("Walmart", "not covered (brittle)")], sources=[SourceReport("Acme", "gh", 4)],
                     warnings=["Couldn't fetch 1 posting"], keyword_only=False, now=NOW)
    assert digest.subject == "JobScout: 5 new matches (last 24h) — 2026-09-22"
    assert (digest.shown, digest.total, digest.empty) == (2, 5, False)
    assert "Backend &lt;Payments&gt;" in digest.html  # escaped
    assert 'href="https://x/Acme/1"' in digest.html and ">88<" in digest.html
    assert "Go + Kafka payments work" in digest.html and "…and 3 more" in digest.html
    assert "Walmart" in digest.html and "Couldn&#39;t fetch 1 posting" in digest.html
    assert "Keyword-only" not in digest.html
    assert "- Acme: Backend <Payments> [fit 88]" in digest.text
    assert "Pune, India · 3h ago · 3+ yrs" in digest.text
    assert "India backend" in digest.text and "Software Engineer · India · 3 yrs · last 24h" in digest.text


def test_empty_keyword_only_digest():
    digest = compose(search_name="S", criteria=CRITERIA.model_copy(update={"window_hours": 168}), matches=[], overflow=0,
                     summary=[("Stripe", "no new postings in the last 7d")], sources=[], warnings=[], keyword_only=True, now=NOW)
    assert digest.empty and digest.subject == "JobScout: nothing new (last 7d) — 2026-09-22"
    assert "Keyword-only mode" in digest.html and "Keyword-only mode" in digest.text
    assert "No new openings matched in the last 7d." in digest.text
    assert "Stripe: no new postings in the last 7d" in digest.text


def test_only_web_links_reach_the_email():
    from jobscout.notify.digest import safe_url

    assert safe_url("https://x/1") == "https://x/1" and safe_url(" http://x ") == "http://x"
    assert safe_url("javascript:alert(1)") == "#" and safe_url("data:text/html,hi") == "#" and safe_url("") == "#"
    evil = ScoredJob(replace(job("Engineer"), url="javascript:alert(document.cookie)"))
    digest = compose(search_name="S", criteria=CRITERIA, matches=[evil], overflow=0, summary=[], sources=[],
                     warnings=[], keyword_only=True, now=NOW)
    assert "javascript:" not in digest.html and 'href="#"' in digest.html
