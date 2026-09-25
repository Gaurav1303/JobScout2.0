"""Find a company's job board from its careers page URL (ATS fingerprinting).

Most careers pages link to, embed or redirect to a job-board vendor, and the
vendor URL names the board: ``jobs.lever.co/acme``,
``boards.greenhouse.io/acme``, ``acme.wd5.myworkdayjobs.com/External``. The
URL the user pasted is checked first (it may be the board itself), then the
page's HTML. Every candidate is confirmed the way ``discover`` does it -
through the provider that will fetch it, keeping the first that returns
real postings. Nothing found there falls back to guessing slugs from the name.
"""

from __future__ import annotations

import re
import time
from urllib.parse import parse_qs, urlparse

import httpx

from .discover import Attempt, DiscoveryResult, discover_one
from .models import CompanySource, FetchHints
from .providers.base import ProviderError, get_provider

BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"

#: vendor -> (pattern with a named ``token`` group, provider name, config builder)
_MARKERS: tuple[tuple[re.Pattern[str], str, object], ...] = (
    (re.compile(r"(?:boards|job-boards)(?:-api)?\.greenhouse\.io/(?:v1/boards/|embed/job_board\?for=)?(?P<token>[\w-]+)", re.I),
     "greenhouse", lambda m: {"board": m["token"]}),
    (re.compile(r"greenhouse\.io/embed/job_board(?:/js)?\?for=(?P<token>[\w-]+)", re.I),
     "greenhouse", lambda m: {"board": m["token"]}),
    (re.compile(r"jobs\.lever\.co/(?P<token>[\w-]+)", re.I), "lever", lambda m: {"site": m["token"]}),
    (re.compile(r"jobs\.ashbyhq\.com/(?P<token>[\w.-]+)", re.I), "ashby", lambda m: {"board": m["token"]}),
    (re.compile(r"(?:careers|jobs)\.smartrecruiters\.com/(?P<token>[\w-]+)", re.I),
     "smartrecruiters", lambda m: {"company": m["token"]}),
    (re.compile(r"(?P<tenant>[\w-]+)\.(?P<wd>wd\d+)\.myworkdayjobs\.com/(?:(?:[a-z]{2}-[A-Z]{2})/)?(?P<site>[\w-]+)", re.I),
     "workday", lambda m: {"host": f"{m['tenant']}.{m['wd']}.myworkdayjobs.com", "tenant": m["tenant"], "site": m["site"]}),
    (re.compile(r"jobs\.jobvite\.com/(?P<token>[\w-]+)", re.I), "jobvite", lambda m: {"company": m["token"]}),
    (re.compile(r"ats\.rippling\.com/(?P<token>[\w-]+)", re.I), "rippling_ats", lambda m: {"board": m["token"]}),
)
#: Path words that follow a vendor host but aren't board tokens.
_NOT_TOKENS = frozenset({"embed", "v1", "api", "jobs", "job", "careers", "static", "assets", "js", "css", "wday", "cxs", "en-us"})


def fingerprint(text: str) -> list[CompanySource]:
    """Every distinct board a URL or page names, in the order found."""
    found: dict[tuple, CompanySource] = {}
    for pattern, provider, build in _MARKERS:
        for match in pattern.finditer(text or ""):
            config = build(match)
            token = next(iter(config.values()))
            if str(token).lower() in _NOT_TOKENS:
                continue
            key = (provider, tuple(sorted(config.items())))
            found.setdefault(key, CompanySource(provider=provider, config=config))
    return list(found.values())


def _query_tokens(url: str) -> str:
    """Greenhouse embeds put the board in the query string: ``?for=acme`` / ``?gh_src=``."""
    query = parse_qs(urlparse(url).query)
    return " ".join(f"boards.greenhouse.io/{v}" for v in query.get("for", []))


def discover_from_url(
    name: str,
    careers_url: str,
    *,
    client: httpx.Client | None = None,
) -> DiscoveryResult:
    result = DiscoveryResult(company=name)
    started = time.monotonic()
    owns = client is None
    client = client or httpx.Client(timeout=httpx.Timeout(20.0, connect=8.0), follow_redirects=True,
                                    headers={"User-Agent": BROWSER_UA, "Accept": "text/html,application/json;q=0.9,*/*;q=0.8"})
    try:
        candidates = fingerprint(careers_url + " " + _query_tokens(careers_url))
        try:
            page = client.get(careers_url)
            candidates += [c for c in fingerprint(f"{page.url} {page.text}") if c not in candidates]
        except httpx.HTTPError as exc:
            result.attempts.append(Attempt("page", {"url": careers_url}, "error", repr(exc)))
        for source in candidates:
            if _confirm(result, source, name, client):
                break
        if not result.found:
            fallback = discover_one(name, (), {}, client)
            result.attempts.extend(fallback.attempts)
            if fallback.found:
                result.source, result.total_jobs, result.sample_titles = fallback.source, fallback.total_jobs, fallback.sample_titles
    finally:
        if owns:
            client.close()
    result.careers_url = careers_url
    result.elapsed_ms = int((time.monotonic() - started) * 1000)
    return result


def _confirm(result: DiscoveryResult, source: CompanySource, name: str, client: httpx.Client) -> bool:
    try:
        jobs = get_provider(source.provider, client=client).fetch({**source.config, "company_name": name},
                                                                  FetchHints(max_results=1))
    except ProviderError as exc:
        result.attempts.append(Attempt(source.provider, source.config, "error", str(exc)))
        return False
    except Exception as exc:  # noqa: BLE001 - one bad candidate must not end the search
        result.attempts.append(Attempt(source.provider, source.config, "error", f"unexpected: {exc!r}"))
        return False
    if not jobs:
        result.attempts.append(Attempt(source.provider, source.config, "empty", "0 postings"))
        return False
    result.attempts.append(Attempt(source.provider, source.config, "hit", f"{len(jobs)} postings"))
    result.source, result.total_jobs, result.sample_titles = source, len(jobs), [j.title for j in jobs[:3]]
    return True
