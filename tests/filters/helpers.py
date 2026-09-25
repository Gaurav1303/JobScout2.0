from datetime import UTC, datetime, timedelta

from jobscout.boards.models import Job
from jobscout.criteria import Criteria

NOW = datetime.now(UTC)


def job(title="Software Engineer", *, hours_ago=1.0, posted_at="unset", company="Acme", **kw) -> Job:
    if posted_at == "unset":
        posted_at = NOW - timedelta(hours=hours_ago)
    kw.setdefault("url", f"https://x/{title}")
    return Job(company=company, title=title, source="test", posted_at=posted_at, **kw)


def criteria(**kw) -> Criteria:
    window = kw.pop("window_hours", 24)
    kw.setdefault("since", NOW - timedelta(hours=window) if window else None)
    return Criteria(window_hours=window, **kw)


def titles(jobs) -> list[str]:
    return [j.title for j in jobs]
