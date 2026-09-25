from datetime import UTC, datetime, timedelta

from jobscout.boards.models import Job, Precision
from jobscout.store import make_engine
from jobscout.store.tracking import FirstSeenStore, SeenStore

DAY1 = datetime(2026, 9, 23, 3, 30, tzinfo=UTC)


def undated(title, company="Nutanix"):
    return Job(company=company, title=title, url=f"https://x/{title}", source="jobvite", external_id=title,
               precision=Precision.FIRST_SEEN)


class TestSeenStore:
    def test_filters_and_marks_per_search(self):
        engine = make_engine(":memory:")
        a, b = undated("a"), undated("b")
        store = SeenStore(engine, "s1")
        assert store.filter_new([a, b]) == [a, b]
        store.mark([a])
        store.mark([a])  # idempotent
        assert SeenStore(engine, "s1").filter_new([a, b]) == [b]
        assert SeenStore(engine, "other").filter_new([a, b]) == [a, b]

    def test_old_entries_expire(self):
        engine = make_engine(":memory:")
        store = SeenStore(engine, "s")
        store.mark([undated("old")], now=DAY1 - timedelta(days=100))
        store.mark([undated("new")], now=DAY1)
        store.prune(now=DAY1)
        assert store.filter_new([undated("old"), undated("new")]) == [undated("old")]


class TestFirstSeenStore:
    def test_first_run_is_backlog_then_new_jobs_are_dated(self):
        engine = make_engine(":memory:")
        first = FirstSeenStore(engine).date([undated("Old Job")], now=DAY1)
        assert first[0].posted_at is None  # already listed when tracking began

        day2 = DAY1 + timedelta(days=1)
        second = {j.title: j.posted_at for j in FirstSeenStore(engine).date([undated("Old Job"), undated("New Job")], now=day2)}
        assert second == {"Old Job": None, "New Job": day2}

        third = FirstSeenStore(engine).date([undated("New Job")], now=day2 + timedelta(days=1))
        assert third[0].posted_at == day2

    def test_boards_are_tracked_separately(self):
        engine = make_engine(":memory:")
        FirstSeenStore(engine).date([undated("A", company="Nutanix")], now=DAY1)
        later = FirstSeenStore(engine).date([undated("B", company="Nutanix"), undated("C", company="Rippling")],
                                            now=DAY1 + timedelta(hours=5))
        assert {j.title: j.posted_at for j in later} == {"B": DAY1 + timedelta(hours=5), "C": None}

    def test_dated_jobs_pass_through(self):
        dated = Job(company="A", title="T", url="u", source="greenhouse", posted_at=DAY1, precision=Precision.EXACT)
        assert FirstSeenStore(make_engine(":memory:")).date([dated]) == [dated]

    def test_dry_run_records_nothing(self):
        engine = make_engine(":memory:")
        FirstSeenStore(engine, persist=False).date([undated("A")], now=DAY1)
        # Still a new board on the next real run: its backlog stays undated.
        dated = FirstSeenStore(engine).date([undated("A"), undated("B")], now=DAY1 + timedelta(days=1))
        assert [j.posted_at for j in dated] == [None, None]

    def test_forgets_long_gone_postings(self):
        engine = make_engine(":memory:")
        store = FirstSeenStore(engine)
        store.date([undated("Gone")], now=DAY1)
        store.prune(now=DAY1 + timedelta(days=90))
        store.date([undated("Other")], now=DAY1 + timedelta(days=90))
        again = store.date([undated("Gone")], now=DAY1 + timedelta(days=91))
        assert again[0].posted_at == DAY1 + timedelta(days=91)  # seen afresh


def test_a_database_from_an_older_version_gets_new_columns(tmp_path):
    import sqlite3

    from sqlmodel import Session, select

    from jobscout.store.models import RunRow

    path = tmp_path / "old.db"
    make_engine(path).dispose()
    with sqlite3.connect(path) as con:  # simulate a version before run.boards and run.sent existed
        con.execute("ALTER TABLE run DROP COLUMN boards")
        con.execute("ALTER TABLE run DROP COLUMN sent")
        con.execute("INSERT INTO run (search_id, thread_id, mode, status, error, started_at, counts, matches, "
                    "digest_subject, digest_html, digest_text) VALUES ('default', '', 'send', 'sent', '', "
                    "'2026-09-01 08:00:00', '{}', 3, 's', '', '')")
    engine = make_engine(path)
    with Session(engine) as session:
        [row] = session.exec(select(RunRow)).all()
    assert (row.boards, row.sent, row.matches) == ([], False, 3)
