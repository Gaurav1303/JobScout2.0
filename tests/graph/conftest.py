from __future__ import annotations

import httpx
import pytest

from jobscout.boards.models import CompanySource
from jobscout.companies import save_company
from jobscout.context import open_app
from jobscout.criteria import SearchSettings
from jobscout.searches import Search, save_search
from jobscout.settings import AppSettings


class RecordingSender:
    def __init__(self, fail_times: int = 0) -> None:
        self.sent: list[tuple] = []
        self.fail_times = fail_times

    def send(self, digest, to) -> None:
        if self.fail_times:
            self.fail_times -= 1
            raise RuntimeError("SMTP down")
        self.sent.append((digest, to))


class CountingTransport(httpx.MockTransport):
    def __init__(self, handler) -> None:
        self.requests: list[httpx.Request] = []

        def record(request):
            self.requests.append(request)
            return handler(request)

        super().__init__(record)


@pytest.fixture
def app(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("JOBSCOUT_HOME", str(home))
    monkeypatch.delenv("JOBSCOUT_COMPANIES_FILE", raising=False)
    return open_app(settings=AppSettings(data_dir=home))


@pytest.fixture
def sender():
    return RecordingSender()


def http_with(handler) -> httpx.Client:
    return httpx.Client(transport=CountingTransport(handler))


def add_company(app, name, *boards, provider="greenhouse"):
    save_company(app.engine, name, [CompanySource(provider, {"board": b}) for b in boards or (name.lower(),)])


def save(app, companies, *, email_to="me@example.com", window_hours=24, email_on_empty=True, **settings):
    return save_search(app.engine, Search(companies=companies, settings=SearchSettings(**settings),
                                          window_hours=window_hours, email_to=email_to, email_on_empty=email_on_empty))
