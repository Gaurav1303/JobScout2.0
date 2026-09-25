"""The per-company "No match today" line: where each company's jobs dropped out.

Every company asked for is accounted for. The funnel is read from the
rejections: jobs that reached a stage are those rejected at that stage or
later (plus any that matched), so the line names the first stage where
everything was dropped - "2 new matching roles, none in India".
"""

from __future__ import annotations

from collections.abc import Iterable

from ..boards.models import Precision, Rejection, ResolvedCompany, ScoredJob, SourceReport
from ..criteria import Criteria, window_label
from ..filters.base import STAGES

_EMPLOYMENT_LABELS = {"full_time": "full-time", "part_time": "part-time", "contract": "contract",
                      "internship": "internships", "temporary": "temporary"}


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def company_summary(
    companies: Iterable[ResolvedCompany],
    *,
    matches: Iterable[ScoredJob],
    rejections: Iterable[Rejection],
    sources: Iterable[SourceReport],
    criteria: Criteria,
    overflow: Iterable[ScoredJob] = (),
) -> list[tuple[str, str]]:
    """``(company, why)`` for every company that has no row in the digest."""
    with_rows = {sj.job.company for sj in matches}
    cut = {}
    for sj in overflow:
        cut[sj.job.company] = cut.get(sj.job.company, 0) + 1
    by_company: dict[str, dict[str, list[Rejection]]] = {}
    for r in rejections:
        by_company.setdefault(r.job.company, {}).setdefault(r.filter_name, []).append(r)
    reports: dict[str, list[SourceReport]] = {}
    for s in sources:
        reports.setdefault(s.company, []).append(s)
    window = f"the last {window_label(criteria.window_hours)}" if criteria.window_hours else "this window"

    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for company in companies:
        name = company.name
        if name in with_rows or name in seen:
            continue
        seen.add(name)
        if not company.resolved:
            out.append((name, f"not covered ({company.note})" if company.note else "not covered (no job board found)"))
            continue
        srcs = reports.get(name, [])
        if srcs and all(not s.ok for s in srcs):
            out.append((name, f"couldn't check the board ({(srcs[0].error or '')[:90]})"))
            continue
        if cut.get(name):
            out.append((name, f"{_plural(cut[name], 'match')} past the email's limit of {criteria.max_results}"))
            continue
        out.append((name, _funnel_line(by_company.get(name, {}), criteria, window)))
    return out


def _funnel_line(by_stage: dict[str, list[Rejection]], criteria: Criteria, window: str) -> str:
    def reached(stage: str) -> int:
        return sum(len(by_stage.get(s, [])) for s in STAGES[STAGES.index(stage):])

    if reached("role") == 0:
        why = f"no new postings in {window}"
        if any(r.job.precision is Precision.FIRST_SEEN for r in by_stage.get("posted_within", [])):
            why += " (this board shows no dates; postings count as new the day they first appear)"
        return why

    where = f" {criteria.locations[0]}" if len(criteria.locations) == 1 else ""
    stages = STAGES[1:]
    for index, stage in enumerate(stages):
        following = stages[index + 1] if index + 1 < len(stages) else None
        if following is not None and reached(following) > 0:
            continue
        n = reached(stage)
        dropped = by_stage.get(stage, [])
        if stage == "role":
            return f"{_plural(n, 'new posting')}, none match {_roles(criteria)}"
        if stage == "location":
            return f"{_plural(n, 'new matching role')}, none in {', '.join(criteria.locations)}"
        if stage == "work_mode":
            return f"{_plural(n, f'new matching{where} role')}, none {' or '.join(criteria.work_modes)}"
        if stage == "employment":
            kinds = " or ".join(_EMPLOYMENT_LABELS.get(t, t) for t in criteria.employment_types)
            return f"{_plural(n, f'new matching{where} role')}, none {kinds}"
        if stage == "keywords":
            return f"{_plural(n, f'new matching{where} role')}, none pass your keyword filters"
        if stage == "seniority":
            return f"{_plural(n, f'new matching{where} role')}, none at {' / '.join(criteria.seniority)} level"
        if stage == "experience":
            return _experience_line(n, dropped, criteria, where)
        if stage == "fit_score":
            scores = [_score(r) for r in dropped]
            best = max((s for s in scores if s is not None), default=None)
            tail = f" (best: {best})" if best is not None else ""
            return f"{_plural(n, 'candidate')}, none scored {criteria.min_fit_score}+ for fit{tail}"
        if stage == "already_sent":
            return f"{_plural(n, 'matching role')}, already sent in an earlier email"
    return "nothing new"  # pragma: no cover - every path above returns


def _roles(criteria: Criteria) -> str:
    roles = criteria.roles or criteria.search_terms
    if not roles:
        return "your search"
    return roles[0] if len(roles) == 1 else f"{', '.join(roles[:-1])} or {roles[-1]}"


def _experience_line(n: int, dropped: list[Rejection], criteria: Criteria, where: str) -> str:
    reqs = sorted({r.job.experience for r in dropped if r.job.experience and r.job.experience.min_years is not None},
                  key=lambda e: e.min_years)
    needs = ", ".join(dict.fromkeys(e.label() for e in reqs[:3]))
    verdict = "none fits" if n > 1 else "doesn't fit"
    years = f"{criteria.years_experience:g} yrs" if criteria.years_experience is not None else "your experience"
    line = f"{_plural(n, f'new matching{where} role')}, {verdict} {years}"
    return f"{line} (needs {needs})" if needs else line


def _score(rejection: Rejection) -> int | None:
    # "fit 42: reason" - see graph.nodes.rank.
    head = rejection.reason.split(":", 1)[0]
    return int(head.split()[-1]) if head.startswith("fit ") and head.split()[-1].isdigit() else None
