"""The scheduler process (``jobscout schedule``): one job per active search that has a schedule.

Streamlit isn't a daemon, so scheduling lives in its own process. It re-reads
the searches every few minutes, so changes made in the UI take effect
without a restart. A laptop asleep at send time catches up on wake (within
``MISFIRE_GRACE``), and a run missed while the scheduler wasn't running at all
is made up once at start-up.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.base import BaseScheduler
from apscheduler.schedulers.blocking import BlockingScheduler
from sqlmodel import Session, select

from ..context import AppContext
from ..maintenance import prune
from ..searches import Search, list_searches
from ..service import AWAITING_APPROVAL, FAILED, RunResult, run_search
from ..store.db import aware
from ..store.models import RunRow
from .schedules import cron_trigger

logger = logging.getLogger(__name__)

MISFIRE_GRACE = timedelta(hours=6)
RELOAD_EVERY = timedelta(minutes=5)
JOB_PREFIX = "search:"

Runner = Callable[[AppContext, str], RunResult]


def _default_runner(app: AppContext, search_id: str) -> RunResult:
    return run_search(app, search_id, mode="send")


def local_timezone(name: str = ""):
    if name:
        return ZoneInfo(name)
    from tzlocal import get_localzone

    return get_localzone()


class ScoutScheduler:
    def __init__(self, app: AppContext, *, scheduler: BaseScheduler | None = None, runner: Runner = _default_runner) -> None:
        self.app = app
        self.tz = local_timezone(app.settings.timezone)
        self.scheduler = scheduler or BlockingScheduler(timezone=self.tz)
        self.runner = runner
        self._schedules: dict[str, str] = {}
        self._lock = threading.Lock()

    # -- jobs ---------------------------------------------------------------

    def sync(self) -> dict[str, str]:
        """Match the scheduler's jobs to the saved searches; returns {search_id: cron}."""
        wanted = {s.id: s.schedule for s in list_searches(self.app.engine, active_only=True) if s.schedule.strip()}
        with self._lock:
            for search_id in set(self._schedules) - set(wanted):
                self.scheduler.remove_job(JOB_PREFIX + search_id)
                del self._schedules[search_id]
                logger.info("unscheduled %s", search_id)
            for search_id, cron in wanted.items():
                if self._schedules.get(search_id) == cron:
                    continue
                try:
                    trigger = cron_trigger(cron, self.tz)
                except ValueError as exc:
                    logger.error("search %s has a bad schedule %r: %s", search_id, cron, exc)
                    continue
                # Not replace_existing: before start(), APScheduler 3 only queues the replacement.
                if self.scheduler.get_job(JOB_PREFIX + search_id) is not None:
                    self.scheduler.remove_job(JOB_PREFIX + search_id)
                self.scheduler.add_job(
                    self.run_now, trigger, args=[search_id], id=JOB_PREFIX + search_id, name=f"search {search_id}",
                    coalesce=True, max_instances=1,
                    misfire_grace_time=int(MISFIRE_GRACE.total_seconds()),
                )
                self._schedules[search_id] = cron
                logger.info("scheduled %s: %s", search_id, cron)
        return dict(self._schedules)

    def run_now(self, search_id: str) -> RunResult | None:
        logger.info("running search %s", search_id)
        try:
            result = self.runner(self.app, search_id)
        except Exception:  # noqa: BLE001 - one bad run must not stop the scheduler
            logger.exception("search %s crashed", search_id)
            return None
        level = logging.ERROR if result.status == FAILED else logging.INFO
        logger.log(level, "search %s: %s %s", search_id, result.status, result.error or (result.digest.subject if result.digest else ""))
        return result

    def missed(self, now: datetime | None = None) -> list[str]:
        """Searches whose latest scheduled time (within the grace period) passed with no run."""
        now = now or datetime.now(UTC)
        out = []
        for search in list_searches(self.app.engine, active_only=True):
            if not search.schedule.strip():
                continue
            try:
                trigger = cron_trigger(search.schedule, self.tz)
            except ValueError:
                continue
            due = self._last_fire_time(trigger, now)
            if due is not None and not self._ran_since(search, due):
                out.append(search.id)
        return out

    def catch_up(self, now: datetime | None = None) -> list[str]:
        ids = self.missed(now)
        for search_id in ids:
            self.run_now(search_id)
        return ids

    @staticmethod
    def _last_fire_time(trigger, now: datetime) -> datetime | None:
        fire = trigger.get_next_fire_time(None, now - MISFIRE_GRACE)
        last = None
        while fire is not None and fire <= now:
            last = fire
            fire = trigger.get_next_fire_time(fire, fire + timedelta(seconds=1))
        return last

    def _ran_since(self, search: Search, when: datetime) -> bool:
        with Session(self.app.engine) as session:
            rows = session.exec(select(RunRow).where(RunRow.search_id == search.id, RunRow.mode == "send"))
            return any(aware(r.started_at) >= when and r.status not in (FAILED, AWAITING_APPROVAL) for r in rows)

    # -- process ------------------------------------------------------------

    def start(self) -> None:
        self.sync()
        self.scheduler.add_job(self.sync, "interval", seconds=int(RELOAD_EVERY.total_seconds()), id="sync",
                               replace_existing=True, coalesce=True)
        self.scheduler.add_job(lambda: prune(self.app), "cron", hour=3, minute=17, id="maintenance",
                               replace_existing=True, coalesce=True, misfire_grace_time=24 * 3600)
        caught_up = self.catch_up()
        if caught_up:
            logger.info("caught up on missed runs: %s", ", ".join(caught_up))
        self.scheduler.start()

    def upcoming(self) -> list[tuple[str, datetime | None]]:
        """(search id, next run time) for every scheduled search; the scheduler needn't be running."""
        now = datetime.now(self.tz)
        out = []
        for search in list_searches(self.app.engine, active_only=True):
            if search.schedule.strip():
                try:
                    out.append((search.id, cron_trigger(search.schedule, self.tz).get_next_fire_time(None, now)))
                except ValueError:
                    out.append((search.id, None))
        return out


def background_scheduler(app: AppContext, **kwargs) -> ScoutScheduler:
    return ScoutScheduler(app, scheduler=BackgroundScheduler(timezone=local_timezone(app.settings.timezone)), **kwargs)
