"""Whole runs against the offline fixture board: parity with 1.0, preview/send, retries."""

import httpx
import pytest

from jobscout.companies import app_registry
from jobscout.service import get_run, list_runs, resume_run, retry_run, run_search
from jobscout.store.tracking import SeenStore

from .conftest import CountingTransport, RecordingSender, save

DEMO = ["Demo Greenhouse Co", "Demo Lever Co", "Demo Ashby Co", "Demo Amazon", "Demo Microsoft"]


@pytest.fixture
def board(fixture_board, monkeypatch):
    _, overrides = fixture_board
    monkeypatch.setenv("JOBSCOUT_COMPANIES_FILE", str(overrides))
    return overrides


def http():
    return httpx.Client(transport=httpx.HTTPTransport())


def pairs(result):
    return sorted((sj.job.company, sj.job.title) for sj in result.matches)


def test_same_matches_as_faangscout_1_on_the_fixtures(app, board):
    """1.0 with --role "backend engineer" --hours 24 finds these two postings on every fixture board."""
    from datetime import UTC, datetime, timedelta

    save(app, DEMO, roles=["backend engineer"])
    result = run_search(app, mode="dry_run", http=http())
    expected = [(c, t) for c in DEMO for t in ("Senior Backend Engineer", "Backend Engineer, Payments")]
    # Amazon's dates are day-only, so its 44h-old "Engineering Manager, Backend" gets the rest of
    # its day as grace (as in 1.0) - inside a 24h window at some hours of the day.
    started = result.values["started_at"]
    posted_day = (started - timedelta(hours=44)).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=UTC)
    if posted_day + timedelta(hours=24) >= started - timedelta(hours=24):
        expected.append(("Demo Amazon", "Engineering Manager, Backend"))
    assert pairs(result) == sorted(expected)
    assert datetime.now(UTC) >= started
    assert result.digest.subject.startswith(f"JobScout: {len(expected)} new matches (last 24h)")
    assert all(s.ok for s in result.values["source_reports"])


def test_preview_waits_then_sends_and_remembers(app, board):
    sender = RecordingSender()
    save(app, DEMO[:1], roles=["backend engineer"], email_to="me@example.com")
    preview = run_search(app, mode="preview", http=http(), sender=sender)
    assert preview.status == "awaiting_approval" and sender.sent == []
    assert get_run(app, preview.run_id).digest_subject == preview.digest.subject

    done = resume_run(app, preview.run_id, "send", http=http(), sender=sender)
    assert done.status == "sent"
    [(digest, to)] = sender.sent
    assert to == "me@example.com" and digest.total == 2
    assert SeenStore(app.engine, "default").filter_new([sj.job for sj in done.matches]) == []

    # The next run sends only what's new: nothing, and it says why.
    again = run_search(app, mode="send", http=http(), sender=sender)
    assert again.status == "sent" and again.digest.empty
    assert "Demo Greenhouse Co: 2 matching roles, already sent in an earlier email" in again.digest.text
    assert [r.status for r in list_runs(app)] == ["sent", "sent"]


def test_discarded_preview_sends_and_marks_nothing(app, board):
    sender = RecordingSender()
    save(app, DEMO[:1], roles=["backend engineer"])
    preview = run_search(app, mode="preview", http=http(), sender=sender)
    result = resume_run(app, preview.run_id, "discard", http=http(), sender=sender)
    assert result.status == "discarded" and sender.sent == []
    assert len(SeenStore(app.engine, "default").filter_new([sj.job for sj in preview.matches])) == 2
    with pytest.raises(ValueError, match="isn't waiting"):
        resume_run(app, preview.run_id, "send", http=http(), sender=sender)


def test_nothing_new_and_empty_emails_off_sends_nothing(app, board):
    sender = RecordingSender()
    save(app, DEMO[:1], roles=["registered nurse"], email_on_empty=False)
    result = run_search(app, mode="send", http=http(), sender=sender)
    assert result.status == "not_sent" and sender.sent == []
    assert "none match registered nurse" in result.digest.text


def test_nothing_new_with_empty_emails_on_sends_the_why(app, board):
    sender = RecordingSender()
    save(app, DEMO[:1], roles=["registered nurse"])
    assert run_search(app, mode="send", http=http(), sender=sender).status == "sent"
    assert sender.sent[0][0].subject.startswith("JobScout: nothing new (last 24h)")


def test_failed_send_is_retried_without_fetching_again(app, board):
    save(app, DEMO[:2], roles=["backend engineer"])
    transport = CountingTransport(httpx.HTTPTransport().handle_request)
    client = httpx.Client(transport=transport)
    sender = RecordingSender(fail_times=1)
    failed = run_search(app, mode="send", http=client, sender=sender)
    assert failed.status == "failed" and "SMTP down" in failed.error
    fetched = len(transport.requests)
    assert fetched > 0

    done = retry_run(app, failed.run_id, http=client, sender=sender)
    assert done.status == "sent" and len(sender.sent) == 1
    assert len(transport.requests) == fetched  # resumed at send_email, boards not fetched again


def test_dry_run_writes_nothing(app, board):
    sender = RecordingSender()
    save(app, DEMO[:1], roles=["backend engineer"])
    first = run_search(app, mode="dry_run", http=http(), sender=sender)
    second = run_search(app, mode="dry_run", http=http(), sender=sender)
    assert pairs(first) == pairs(second) and sender.sent == []


def test_missing_recipient_fails_clearly(app, board):
    save(app, DEMO[:1], roles=["backend engineer"], email_to="")
    result = run_search(app, mode="send", http=http(), sender=RecordingSender())
    assert result.status == "failed" and "no recipient address" in result.error


def test_default_search_selects_every_covered_company(app, board):
    from jobscout.searches import get_search

    run_search(app, mode="dry_run", http=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404))))
    search = get_search(app.engine)
    covered = [e.name for e in app_registry(app.engine).entries if e.resolved]
    assert sorted(search.companies, key=str.lower) == sorted(covered, key=str.lower)
    assert "Walmart" not in search.companies and "Stripe" in search.companies


def test_scheduled_run_emails_a_real_smtp_server(app, board, smtp_server, monkeypatch):
    from jobscout.notify.email import SmtpSender
    from jobscout.settings import SmtpSettings

    controller, inbox = smtp_server
    save(app, DEMO[:2], roles=["backend engineer"], email_to="me@example.com")
    sender = SmtpSender(SmtpSettings(host=controller.hostname, port=controller.port, security="none",
                                     username="me@example.com"), password="app-password")
    result = run_search(app, mode="send", http=http(), sender=sender)
    assert result.status == "sent"
    [(mail_from, rcpt, message)] = inbox.messages
    assert rcpt == ["me@example.com"] and message["Subject"].startswith("JobScout: 4 new matches (last 24h)")
    html = message.get_body(("html",)).get_content()
    assert "Senior Backend Engineer" in html and "example-lever.test/demo/200" in html


def test_a_waiting_preview_can_be_reloaded_and_expires_after_pruning(app, board):
    from datetime import UTC, datetime, timedelta

    from jobscout.maintenance import prune
    from jobscout.service import load_run

    save(app, DEMO[:1], roles=["backend engineer"])
    preview = run_search(app, mode="preview", http=http(), sender=RecordingSender())
    loaded = load_run(app, preview.run_id)
    assert loaded.status == "awaiting_approval" and loaded.digest == preview.digest and len(loaded.matches) == 2

    prune(app, now=datetime.now(UTC) + timedelta(days=15))
    assert get_run(app, preview.run_id).status == "expired"
    with pytest.raises(ValueError, match="isn't waiting"):
        resume_run(app, preview.run_id, "send", http=http(), sender=RecordingSender())
    assert load_run(app, preview.run_id).values == {}
