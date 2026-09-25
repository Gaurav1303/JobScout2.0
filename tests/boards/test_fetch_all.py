"""fetch_all: one board, several search terms and places, merged."""

import json

import httpx
import pytest

from jobscout.boards.models import FetchHints, Job
from jobscout.boards.providers.apple import AppleJobsProvider
from jobscout.boards.providers.base import Provider, ProviderError, fetch_all
from jobscout.boards.providers.goldman_sachs import GoldmanSachsProvider
from jobscout.boards.providers.workday import WorkdayProvider


class Recorder(Provider):
    """Returns one job per (term, place) call, plus one shared job every call returns."""

    def __init__(self, *, keyword=False, location=False, fail_on=None):
        super().__init__(client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
        self.keyword_search = keyword
        self.location_search = location
        self.calls: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
        self.fail_on = fail_on

    def fetch(self, config, hints):
        self.calls.append((hints.search_terms, hints.locations))
        if self.fail_on and self.fail_on in hints.search_terms:
            raise ProviderError("boom")
        key = f"{hints.role_query}@{hints.location}"
        return [Job(company="A", title=key, url=f"https://x/{key}", source="t", external_id=key),
                Job(company="A", title="shared", url="https://x/shared", source="t", external_id="shared")]


def test_full_list_board_is_fetched_once_with_every_hint():
    provider = Recorder()
    hints = FetchHints(search_terms=("a", "b"), locations=("India", "Berlin"))
    fetch_all(provider, {}, hints)
    assert provider.calls == [(("a", "b"), ("India", "Berlin"))]


def test_keyword_board_runs_once_per_term_capped_at_three_and_merges():
    provider = Recorder(keyword=True)
    jobs = fetch_all(provider, {}, FetchHints(search_terms=("a", "b", "a", "c", "d")))
    assert [c[0] for c in provider.calls] == [("a",), ("b",), ("c",)]
    assert sorted(j.external_id for j in jobs) == ["a@None", "b@None", "c@None", "shared"]


def test_location_board_runs_once_per_place_and_term():
    provider = Recorder(keyword=True, location=True)
    fetch_all(provider, {}, FetchHints(search_terms=("a", "b"), locations=("India", "Berlin")))
    assert provider.calls == [(("a",), ("India",)), (("a",), ("Berlin",)),
                              (("b",), ("India",)), (("b",), ("Berlin",))]


def test_no_terms_means_one_unnarrowed_search():
    provider = Recorder(keyword=True, location=True)
    fetch_all(provider, {}, FetchHints())
    assert provider.calls == [((), ())]


def test_any_failed_search_fails_the_board():
    provider = Recorder(keyword=True, fail_on="b")
    with pytest.raises(ProviderError):
        fetch_all(provider, {}, FetchHints(search_terms=("a", "b")))


def test_apple_collapses_unmapped_places_into_one_worldwide_search():
    provider = AppleJobsProvider()
    config = {"location_codes": {"India": "india-INDC"}}
    assert provider.search_locations(config, ("india", "Berlin", "Paris")) == ["india", None]
    assert provider.search_locations(config, ("India",)) == ["India"]
    assert provider.search_locations({"location": "united-states-USA"}, ("India",)) == [None]


def test_apple_fetches_each_mapped_place_and_worldwide_once():
    seen: list[str | None] = []

    def handler(request):
        seen.append(request.url.params.get("location"))
        return httpx.Response(200, text="")

    provider = AppleJobsProvider(client=httpx.Client(transport=httpx.MockTransport(handler)))
    fetch_all(provider, {"location_codes": {"India": "india-INDC"}},
              FetchHints(search_terms=("swe",), locations=("India", "Berlin", "Paris")))
    assert seen == ["india-INDC", None]


def test_goldman_with_a_fixed_country_searches_once():
    assert GoldmanSachsProvider().search_locations({"country": "India"}, ("India", "UK")) == [None]
    assert GoldmanSachsProvider().search_locations({}, ("India", "UK")) == ["India", "UK"]


def test_workday_runs_a_keyword_pass_per_term_then_one_unfiltered_pass():
    texts: list[str] = []

    def handler(request):
        texts.append(json.loads(request.content)["searchText"])
        return httpx.Response(200, json={"total": 0, "jobPostings": []})

    provider = WorkdayProvider(client=httpx.Client(transport=httpx.MockTransport(handler)))
    config = {"host": "x.wd1.myworkdayjobs.com", "tenant": "x", "site": "S"}
    fetch_all(provider, config, FetchHints(search_terms=("product designer", "ux designer", "ui", "extra")))
    assert texts == ["product designer", "ux designer", "ui", ""]
