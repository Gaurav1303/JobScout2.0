"""The email digest: subject, HTML and plain text, rendered with Jinja2."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlparse

from jinja2 import Environment, PackageLoader, select_autoescape

from ..boards.models import Job, Precision, ScoredJob, SourceReport
from ..criteria import Criteria, window_label


@dataclass(frozen=True, slots=True)
class Digest:
    subject: str
    html: str
    text: str
    #: Matches in the email (the rest went past ``max_results``).
    shown: int
    total: int

    @property
    def empty(self) -> bool:
        return self.total == 0


_env = Environment(
    loader=PackageLoader("jobscout.notify", "templates"),
    autoescape=select_autoescape(enabled_extensions=("html.j2",), default_for_string=False),
    trim_blocks=True,
    lstrip_blocks=True,
)


def safe_url(url: str) -> str:
    """Only http(s) links reach the email: a board could hand us ``javascript:`` or ``data:`` URLs."""
    scheme = urlparse((url or "").strip()).scheme.lower()
    return url.strip() if scheme in ("http", "https") else "#"


def format_age(job: Job, *, now: datetime | None = None) -> str:
    """Age no more precise than the source: a date-only posting says "today", not "9h ago"."""
    if job.posted_at is None:
        return "date unknown"
    now = now or datetime.now(UTC)
    if job.precision is Precision.DATE_ONLY:
        days = (now.date() - job.posted_at.date()).days
        return {0: "today", 1: "yesterday"}.get(days, f"{days}d ago")
    hours = (now - job.posted_at).total_seconds() / 3600
    prefix = "first seen " if job.precision is Precision.FIRST_SEEN else ""
    if hours < 1:
        return f"{prefix}<1h ago"
    if hours < 48:
        return f"{prefix}{hours:.0f}h ago"
    return f"{prefix}{hours / 24:.0f}d ago"


def compose(
    *,
    search_name: str,
    criteria: Criteria,
    matches: list[ScoredJob],
    overflow: int,
    summary: list[tuple[str, str]],
    sources: list[SourceReport],
    warnings: list[str],
    keyword_only: bool,
    now: datetime | None = None,
) -> Digest:
    now = now or datetime.now(UTC)
    total = len(matches) + overflow
    window = window_label(criteria.window_hours) if criteria.window_hours else "all time"
    date = now.strftime("%Y-%m-%d")
    if total:
        subject = f"JobScout: {total} new match{'es' if total != 1 else ''} (last {window}) — {date}"
    else:
        subject = f"JobScout: nothing new (last {window}) — {date}"

    rows = [
        {
            "company": sj.job.company,
            "title": sj.job.title,
            "url": safe_url(sj.job.url),
            "location": sj.job.location_text or "—",
            "age": format_age(sj.job, now=now),
            "experience": sj.job.experience.display() if sj.job.experience else "—",
            "fit": f"{sj.fit_score}" if sj.fit_score is not None else "—",
            "reason": sj.reason,
        }
        for sj in matches
    ]
    context = {
        "search_name": search_name,
        "scope": criteria.scope_line(),
        "rows": rows,
        "total": total,
        "overflow": overflow,
        "summary": summary,
        "errors": [s for s in sources if not s.ok],
        "boards_ok": sum(1 for s in sources if s.ok),
        "boards_total": len(sources),
        "warnings": warnings,
        "keyword_only": keyword_only,
        "window": window,
        "date": date,
    }
    return Digest(
        subject=subject,
        html=_env.get_template("digest.html.j2").render(**context),
        text=_env.get_template("digest.txt.j2").render(**context),
        shown=len(matches),
        total=total,
    )
