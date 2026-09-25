from jobscout.boards.models import Precision
from jobscout.filters import dedupe, within_window

from .helpers import criteria, job


def test_keeps_within_window():
    kept, rejected = within_window([job(hours_ago=1), job(hours_ago=23.9)], criteria())
    assert len(kept) == 2 and rejected == []


def test_drops_outside_window():
    kept, rejected = within_window([job(hours_ago=25)], criteria())
    assert kept == [] and rejected[0].filter_name == "posted_within"


def test_drops_undated_by_default():
    kept, rejected = within_window([job(posted_at=None)], criteria())
    assert kept == [] and rejected[0].reason == "no parseable post date"


def test_keeps_undated_when_included():
    kept, _ = within_window([job(posted_at=None)], criteria(include_undated=True))
    assert len(kept) == 1


def test_no_window_keeps_everything():
    kept, _ = within_window([job(hours_ago=1000)], criteria(window_hours=None))
    assert len(kept) == 1


def test_date_only_gets_a_days_grace():
    """Amazon-style date-only posting from yesterday parses to midnight (32h) but must survive 24h."""
    kept, _ = within_window([job(hours_ago=32, precision=Precision.DATE_ONLY)], criteria())
    assert len(kept) == 1


def test_date_only_grace_is_bounded():
    kept, _ = within_window([job(hours_ago=60, precision=Precision.DATE_ONLY)], criteria())
    assert kept == []


def test_exact_precision_gets_no_grace():
    kept, _ = within_window([job(hours_ago=32, precision=Precision.EXACT)], criteria())
    assert kept == []


def test_dedupe_keeps_different_levels_apart():
    jobs = [job("Software Engineer II", url="u1"), job("Software Engineer III", url="u2")]
    assert len(dedupe(jobs)) == 2


def test_dedupe_collapses_the_same_posting_and_prefers_a_dated_copy():
    undated = job("Backend Engineer", posted_at=None, url="u1", locations=("Remote",))
    dated = job("Backend Engineer", url="u2", locations=("Remote",))
    assert dedupe([undated, dated]) == [dated]
