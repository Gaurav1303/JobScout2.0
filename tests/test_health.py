import httpx
from sqlmodel import Session
from typer.testing import CliRunner

from jobscout.cli import app as cli
from jobscout.context import open_app
from jobscout.health import board_health, by_provider, failing_streaks
from jobscout.service import run_search
from jobscout.settings import AppSettings
from jobscout.store.models import RunRow
from tests.graph.conftest import add_company, save


def _run(engine, *boards):
    with Session(engine) as session:
        session.add(RunRow(search_id="default", status="sent", boards=[
            {"company": c, "source": s, "fetched": 0 if err else 5, "error": err} for c, s, err in boards]))
        session.commit()


def test_board_health_counts_failures_and_streaks(tmp_path):
    engine = open_app(settings=AppSettings(data_dir=tmp_path)).engine
    _run(engine, ("Adobe", "workday:adobe", "HTTP 404"), ("Stripe", "greenhouse:stripe", None))
    _run(engine, ("Adobe", "workday:adobe", None), ("Stripe", "greenhouse:stripe", "timeout"))
    _run(engine, ("Adobe", "workday:adobe", "HTTP 404"), ("Stripe", "greenhouse:stripe", None))
    _run(engine, ("Adobe", "workday:adobe", "HTTP 410"), ("Stripe", "greenhouse:stripe", None))
    adobe, stripe = board_health(engine)
    assert (adobe.company, adobe.runs, adobe.failures, adobe.streak, adobe.last_error) == ("Adobe", 4, 3, 2, "HTTP 410")
    assert (stripe.failures, stripe.streak, stripe.provider) == (1, 0, "greenhouse")
    assert failing_streaks(engine, "default", [("Adobe", "workday:adobe")]) == {("Adobe", "workday:adobe"): 3}


def test_by_provider():
    rows = [("workday:a", True), ("workday:b", False), ("greenhouse:c", True)]
    assert by_provider(rows) == [("workday", 1, 2), ("greenhouse", 1, 1)]


def test_digest_warns_when_a_board_keeps_failing(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBSCOUT_HOME", str(tmp_path))
    app = open_app(settings=AppSettings(data_dir=tmp_path))
    add_company(app, "Acme")
    save(app, ["Acme"])
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    first = run_search(app, mode="dry_run", http=client)
    second = run_search(app, mode="dry_run", http=client)
    third = run_search(app, mode="dry_run", http=client)
    assert "failed" not in first.digest.text.split("Notes:")[-1] and "runs in a row" not in second.digest.text
    assert "Acme's job board (greenhouse:acme) has failed 3 runs in a row" in third.digest.text

    result = CliRunner().invoke(cli, ["health"])
    assert "[0/3 ok, failing 3 runs in a row] Acme (greenhouse:acme)" in result.output
