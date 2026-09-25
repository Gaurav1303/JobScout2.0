"""Keep jobs the candidate has the experience for.

The requirement is read by ``boards.experience.assess`` (description first,
then the title's level on the company's ladder, then a generic reading of the
title). A job passes when its required range contains the candidate's years:
for 3 years, "2+ yrs" and "3-5 yrs" pass, "5+ yrs" and "0-2 yrs" don't.

Years stated in the posting always decide. When none are stated, a title at
the wanted SDE level on its company's ladder also passes (``sde_level``).
Postings that state nothing are kept, marked "not stated", unless
``include_unknown_experience`` is off - dropping them would hide real matches.
"""

from __future__ import annotations

from dataclasses import replace

from ..boards.experience import assess
from ..boards.models import ExperienceReq, Job
from ..criteria import Criteria
from .base import Outcome, reject


def annotate(jobs: list[Job]) -> list[Job]:
    return [replace(job, experience=assess(job)) for job in jobs]


def by_experience(jobs: list[Job], criteria: Criteria) -> Outcome:
    """Annotate every job with its requirement; with no candidate years, keep them all."""
    return fits_experience(annotate(jobs), criteria)


def fits_experience(annotated: list[Job], criteria: Criteria) -> Outcome:
    """Filter jobs whose ``experience`` is already set (see ``annotate``)."""
    years = criteria.years_experience
    if years is None:
        return list(annotated), []
    kept, rejected = [], []
    for job in annotated:
        req = job.experience or ExperienceReq()
        verdict = req.admits(years)
        at_level = criteria.sde_level is not None and req.basis != "description" and req.sde == criteria.sde_level
        if verdict or at_level or (verdict is None and criteria.include_unknown_experience):
            kept.append(job)
        else:
            why = "no stated requirement" if verdict is None else f"requires {req.label()}"
            evidence = f" ({req.evidence!r})" if req.evidence else ""
            rejected.append(reject(job, "experience", f"{why}{evidence}"))
    return kept, rejected
