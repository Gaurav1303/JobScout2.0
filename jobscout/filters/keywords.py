"""Include/exclude keywords.

Exclude words are matched against the title only ("Sales", "Manager").
Include words may appear in the title, department or description - when any
are set, a job must mention at least one.
"""

from __future__ import annotations

import re
from functools import lru_cache

from ..boards.models import Job
from ..criteria import Criteria
from .base import Outcome, reject


@lru_cache(maxsize=256)
def _pattern(term: str) -> re.Pattern[str]:
    parts = [re.escape(p) for p in re.split(r"[\s\-/]+", term.strip()) if p]
    return re.compile(r"(?<![a-z0-9])" + r"[\s\-/]+".join(parts) + r"(?![a-z0-9])", re.I)


def mentions(text: str, term: str) -> bool:
    return bool(text) and _pattern(term).search(text) is not None


def by_keywords(jobs: list[Job], criteria: Criteria) -> Outcome:
    if not criteria.include_keywords and not criteria.exclude_keywords:
        return list(jobs), []
    kept, rejected = [], []
    for job in jobs:
        hit = next((t for t in criteria.exclude_keywords if mentions(job.title, t)), None)
        if hit:
            rejected.append(reject(job, "keywords", f"title mentions excluded {hit!r}"))
            continue
        if criteria.include_keywords:
            text = " ".join((job.title, job.department or "", job.description))
            if not any(mentions(text, t) for t in criteria.include_keywords):
                rejected.append(reject(job, "keywords", f"mentions none of {', '.join(criteria.include_keywords)}"))
                continue
        kept.append(job)
    return kept, rejected
