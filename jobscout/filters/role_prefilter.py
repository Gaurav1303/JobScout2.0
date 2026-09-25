"""The cheap role gate on title and department, before any detail fetch or LLM call.

Two strengths:

- **strict** (keyword-only mode, no LLM judge): FaangScout 1.0's matching. Each
  role expands into synonyms (``normalize.ROLE_SYNONYMS``); a specialization
  in the role is mandatory ("backend engineer" must not match "Frontend
  Engineer"). This *is* the role decision.
- **loose** (an LLM judges next): keep anything whose title shares a
  meaningful word with a role or search term - "Founding Engineer" passes a
  "backend engineer" search, "Technical Recruiter" doesn't. Recall matters
  more than precision here; the judge decides.
"""

from __future__ import annotations

import re
from functools import lru_cache

from ..boards.models import Job
from ..boards.normalize import expand_role_query, normalize_title
from ..criteria import Criteria
from .base import Outcome, reject

#: Words that say nothing about the job family.
_FILLER = frozenset("""
senior sr junior jr lead staff principal head chief associate assistant entry level mid intern internship
and or of the a an in at for with to i ii iii iv v remote hybrid onsite full part time contract new grad
""".split())


@lru_cache(maxsize=1024)
def _compile(term: str) -> re.Pattern[str]:
    """Word-boundary match, tolerating hyphen/space variants ("back-end" / "back end")."""
    pattern = r"[\s\-/]+".join(re.escape(part) for part in re.split(r"[\s\-/]+", term) if part)
    return re.compile(rf"(?<![a-z0-9]){pattern}(?![a-z0-9])", re.IGNORECASE)


def strict_match(title: str, department: str, role: str) -> bool:
    query = expand_role_query(role)
    terms = query.required or query.optional
    if not terms:
        return True
    haystacks = (title, normalize_title(title), department)
    return any(_compile(t).search(h) for t in terms for h in haystacks if h)


def role_words(terms: list[str]) -> set[str]:
    """Meaningful words of the roles and search terms: "Senior Backend Engineer" -> {backend, engineer}."""
    words: set[str] = set()
    for term in terms:
        for word in re.findall(r"[a-z0-9+#&]+", term.lower()):
            if word not in _FILLER and (len(word) > 2 or term.upper() == term or word in ("ux", "ui", "qa", "ml", "ai", "rn", "hr", "pm")):
                words.add(word)
    return words


def loose_match(title: str, department: str, words: set[str]) -> bool:
    text = f"{title} {department}".lower()
    tokens = re.findall(r"[a-z0-9+#&]+", text)
    # A word matches the start of a title word: "engineer" also matches "engineering".
    return any(tok == w or (len(w) >= 5 and tok.startswith(w)) for tok in tokens for w in words)


def by_role(jobs: list[Job], criteria: Criteria, *, loose: bool) -> Outcome:
    terms = list(dict.fromkeys(criteria.roles + criteria.search_terms))
    if not terms:
        return list(jobs), []
    label = ", ".join(criteria.roles or terms)
    words = role_words(terms) if loose else set()
    kept, rejected = [], []
    for job in jobs:
        department = job.department or ""
        if loose:
            ok = loose_match(job.title, department, words)
        else:
            ok = any(strict_match(job.title, department, t) for t in terms)
        if ok:
            kept.append(job)
        else:
            rejected.append(reject(job, "role", f"title {job.title!r} does not match {label}"))
    return kept, rejected
