from datetime import UTC, datetime, timedelta

from jobscout.boards.models import Job, Precision
from jobscout.boards.seen import SeenStore, job_key

NOW = datetime(2026, 9, 22, 10, 0, tzinfo=UTC)


def job(title="Engineer", *, ext="1", hours_ago=3.0, precision=Precision.EXACT, **kw):
    return Job(company="Acme", title=title, url=f"https://x/{ext}", source="greenhouse",
               external_id=ext, posted_at=NOW - timedelta(hours=hours_ago), precision=precision, **kw)


class TestSeenStore:
    def test_filters_and_persists(self, tmp_path):
        path = tmp_path / "state" / "seen.json"
        store = SeenStore(path)
        a, b = job(ext="a"), job(ext="b")
        assert store.filter_new([a, b]) == [a, b]
        store.mark([a])
        store.save()

        reloaded = SeenStore(path)
        assert reloaded.filter_new([a, b]) == [b]

    def test_key_falls_back_to_url(self):
        assert job_key(Job(company="A", title="t", url="https://u", source="s")) == "https://u"

    def test_old_entries_expire(self, tmp_path):
        path = tmp_path / "seen.json"
        store = SeenStore(path)
        store.mark([job(ext="old")], now=NOW - timedelta(days=40))
        store.mark([job(ext="new")], now=NOW)
        store.save(now=NOW)
        assert SeenStore(path).filter_new([job(ext="old"), job(ext="new")]) == [job(ext="old")]

    def test_corrupt_file_is_treated_as_empty(self, tmp_path):
        path = tmp_path / "seen.json"
        path.write_text("{not json")
        assert SeenStore(path).filter_new([job()]) == [job()]
