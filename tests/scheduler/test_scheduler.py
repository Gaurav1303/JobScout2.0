from datetime import UTC, datetime, timedelta

import pytest
from apscheduler.schedulers.background import BackgroundScheduler

from jobscout.context import open_app
from jobscout.scheduler import ScoutScheduler, cron_trigger, daily, describe, every_hours, validate, weekdays
from jobscout.searches import Search, save_search
from jobscout.service import RunResult
from jobscout.settings import AppSettings
from jobscout.store.models import RunRow

SAT_NOON = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)  # a Saturday


class TestSchedules:
    def test_weekday_numbers_mean_what_cron_means(self):
        # APScheduler 3 alone would read "1-5" as Tue-Sat.
        nxt = cron_trigger("0 9 * * 1-5", "UTC").get_next_fire_time(None, SAT_NOON)
        assert nxt.strftime("%A %H:%M") == "Monday 09:00"
        assert cron_trigger("0 9 * * 0", "UTC").get_next_fire_time(None, SAT_NOON).strftime("%A") == "Sunday"
        assert cron_trigger("0 9 * * 7", "UTC").get_next_fire_time(None, SAT_NOON).strftime("%A") == "Sunday"
        assert cron_trigger("0 9 * * 6,0", "UTC").get_next_fire_time(None, SAT_NOON).strftime("%A") == "Sunday"
        assert cron_trigger("0 9 * * mon-fri", "UTC").get_next_fire_time(None, SAT_NOON).strftime("%A") == "Monday"

    def test_helpers_and_descriptions(self):
        assert daily(8, 45) == "45 8 * * *" and describe(daily(8, 45)) == "every day at 08:45"
        assert describe(weekdays(9)) == "weekdays at 09:00"
        assert describe(every_hours(6)) == "every 6 hours"
        assert describe("") == "not scheduled" and describe("0 9 1 * *") == "0 9 1 * *"
        with pytest.raises(ValueError):
            every_hours(0)

    def test_validate(self):
        assert validate("45 8 * * *") is None
        assert "five cron fields" in validate("every day")
        assert validate("99 8 * * *") is not None
        assert validate("0 9 * * 3-1") is not None


class Recorder:
    def __init__(self):
        self.ran: list[str] = []

    def __call__(self, app, search_id):
        self.ran.append(search_id)
        return RunResult(run_id=0, thread_id="", status="sent")


@pytest.fixture
def app(tmp_path):
    return open_app(settings=AppSettings(data_dir=tmp_path, timezone="UTC"))


def make(app, runner=None):
    return ScoutScheduler(app, scheduler=BackgroundScheduler(timezone="UTC"), runner=runner or Recorder())


def test_sync_follows_the_saved_searches(app):
    save_search(app.engine, Search(id="a", schedule="45 8 * * *"))
    save_search(app.engine, Search(id="b", schedule="0 */6 * * *"))
    save_search(app.engine, Search(id="off", schedule="0 9 * * *", active=False))
    save_search(app.engine, Search(id="none"))
    scheduler = make(app)
    assert scheduler.sync() == {"a": "45 8 * * *", "b": "0 */6 * * *"}
    assert sorted(j.id for j in scheduler.scheduler.get_jobs()) == ["search:a", "search:b"]

    save_search(app.engine, Search(id="a", schedule="0 7 * * 1-5"))
    save_search(app.engine, Search(id="b", schedule="0 */6 * * *", active=False))
    assert scheduler.sync() == {"a": "0 7 * * 1-5"}
    [job] = scheduler.scheduler.get_jobs()
    assert job.id == "search:a" and "mon,tue,wed,thu,fri" in str(job.trigger)


def test_bad_schedule_is_skipped(app):
    save_search(app.engine, Search(id="a", schedule="whenever"))
    assert make(app).sync() == {}


def test_catch_up_runs_only_what_was_missed(app):
    save_search(app.engine, Search(id="missed", schedule="0 9 * * *"))
    save_search(app.engine, Search(id="done", schedule="0 9 * * *"))
    save_search(app.engine, Search(id="long_ago", schedule="0 1 * * *"))
    from sqlmodel import Session

    with Session(app.engine) as session:
        session.add(RunRow(search_id="done", mode="send", status="sent", started_at=datetime(2026, 9, 26, 9, 1, tzinfo=UTC)))
        session.commit()
    runner = Recorder()
    scheduler = make(app, runner)
    now = datetime(2026, 9, 26, 11, 0, tzinfo=UTC)  # 9:00 was two hours ago; 1:00 is past the 6h grace
    assert scheduler.missed(now) == ["missed"]
    assert scheduler.catch_up(now) == ["missed"] and runner.ran == ["missed"]


def test_a_crashing_run_does_not_stop_the_scheduler(app):
    def explode(app, search_id):
        raise RuntimeError("boom")

    assert make(app, explode).run_now("a") is None


def test_upcoming(app):
    save_search(app.engine, Search(id="a", schedule="45 8 * * *"))
    [(search_id, when)] = make(app).upcoming()
    assert search_id == "a" and (when.hour, when.minute) == (8, 45)
    assert when - datetime.now(UTC) < timedelta(days=1, minutes=1)
