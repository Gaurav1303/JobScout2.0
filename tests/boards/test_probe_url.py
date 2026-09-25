import httpx
import pytest

from jobscout.boards.models import CompanySource
from jobscout.boards.probe_url import discover_from_url, fingerprint


@pytest.mark.parametrize("text,provider,config", [
    ("https://boards.greenhouse.io/figma", "greenhouse", {"board": "figma"}),
    ('<script src="https://boards.greenhouse.io/embed/job_board/js?for=acme"></script>', "greenhouse", {"board": "acme"}),
    ("https://job-boards.greenhouse.io/anthropic/jobs/123", "greenhouse", {"board": "anthropic"}),
    ('<a href="https://jobs.lever.co/palantir/abc">', "lever", {"site": "palantir"}),
    ("https://jobs.ashbyhq.com/openai", "ashby", {"board": "openai"}),
    ("https://careers.smartrecruiters.com/Visa1/", "smartrecruiters", {"company": "Visa1"}),
    ("https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/x", "workday",
     {"host": "nvidia.wd5.myworkdayjobs.com", "tenant": "nvidia", "site": "NVIDIAExternalCareerSite"}),
    ("https://jobs.jobvite.com/nutanix/jobs", "jobvite", {"company": "nutanix"}),
    ("https://ats.rippling.com/rippling/jobs", "rippling_ats", {"board": "rippling"}),
])
def test_fingerprint(text, provider, config):
    assert fingerprint(text)[0] == CompanySource(provider, config)


def test_fingerprint_skips_non_tokens_and_duplicates():
    page = "https://boards.greenhouse.io/embed/x https://boards.greenhouse.io/acme https://boards.greenhouse.io/acme"
    assert fingerprint(page) == [CompanySource("greenhouse", {"board": "acme"})]


def _gh(jobs):
    return {"jobs": [{"id": i, "title": t, "absolute_url": f"u{i}", "updated_at": "2026-09-01T00:00:00Z",
                      "location": {}, "departments": [], "content": ""} for i, t in enumerate(jobs)]}


def test_finds_the_board_linked_from_a_careers_page():
    def handler(request):
        host, path = request.url.host, request.url.path
        if host == "www.acme.com":
            return httpx.Response(200, text='<a href="https://boards.greenhouse.io/acmecorp">Open roles</a>')
        if host == "boards-api.greenhouse.io" and "acmecorp" in path:
            return httpx.Response(200, json=_gh(["Designer", "Engineer"]))
        return httpx.Response(404)

    result = discover_from_url("Acme", "https://www.acme.com/careers", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert result.found and result.source == CompanySource("greenhouse", {"board": "acmecorp"})
    assert result.sample_titles == ["Designer", "Engineer"] and result.careers_url == "https://www.acme.com/careers"


def test_the_pasted_url_can_be_the_board_itself():
    def handler(request):
        if request.url.host == "api.lever.co":
            return httpx.Response(200, json=[{"id": "1", "text": "Nurse", "hostedUrl": "u", "createdAt": 0, "categories": {}}])
        return httpx.Response(403)  # the careers page itself blocks scripts

    result = discover_from_url("Acme", "https://jobs.lever.co/acmehealth", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert result.found and result.source.config == {"site": "acmehealth"}


def test_falls_back_to_slug_guessing():
    def handler(request):
        if request.url.host == "api.ashbyhq.com" and "zeno" in request.url.path:
            return httpx.Response(200, json={"jobs": [{"id": "1", "title": "Chef", "jobUrl": "u", "publishedAt": "2026-09-01T00:00:00Z"}]})
        if request.url.host == "zeno.example":
            return httpx.Response(200, text="<html>no vendor links, just a React app</html>")
        return httpx.Response(404)

    result = discover_from_url("Zeno", "https://zeno.example/careers", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert result.found and result.source.provider == "ashby"


def test_empty_boards_are_not_trusted():
    def handler(request):
        if request.url.host == "www.acme.com":
            return httpx.Response(200, text="https://boards.greenhouse.io/acme")
        if request.url.host == "boards-api.greenhouse.io":
            return httpx.Response(200, json={"jobs": []})
        return httpx.Response(404)

    result = discover_from_url("Acme", "https://www.acme.com/", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert not result.found
    assert ("greenhouse", "empty") in {(a.provider, a.outcome) for a in result.attempts}
