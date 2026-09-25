"""Core data structures shared by every provider, filter, and the orchestrator.

Nothing in here imports from the rest of the package, so it stays safe to
import from anywhere without circularity.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any


class Precision(str, Enum):
    """How much to trust ``Job.posted_at``.

    Some boards only expose a "last updated" timestamp (Greenhouse) or a
    coarse relative string (Workday: "Posted 3 Days Ago"). The time-window
    filter needs to know the difference so it can be honest about edge cases.
    """

    EXACT = "exact"
    APPROXIMATE = "approximate"
    #: A calendar date with no time of day (Amazon: "March 5, 2026"). The
    #: timestamp lands at midnight, so the posting really happened anywhere in
    #: the following 24h - the time-window filter widens accordingly rather
    #: than dropping this morning's job because it parsed as "32h ago".
    DATE_ONLY = "date_only"
    #: The board publishes no dates (Jobvite, Rippling ATS). ``posted_at`` is
    #: when JobScout first saw the posting - see ``first_seen.py``.
    FIRST_SEEN = "first_seen"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class ExperienceReq:
    """Years of experience a posting asks for, and how we know.

    ``basis`` is "description" (read from the posting text), "ladder" (the
    title's level on the company's own ladder - "Salesforce MTS"), "title"
    (implied by a generic level like "Senior" or "Engineer II"), "llm" (read
    from the text by the LLM when the parser couldn't), or "unknown". ``max_years`` is None for open-ended requirements ("3+ years").
    ``sde`` is the level on the common SDE-1/2/3 scale when the title says.
    """

    min_years: float | None = None
    max_years: float | None = None
    basis: str = "unknown"
    evidence: str = ""
    sde: int | None = None
    #: The ladder level the title matched, e.g. "Salesforce MTS".
    level: str = ""

    def admits(self, years: float) -> bool | None:
        """Whether someone with ``years`` of experience fits. None if unknown."""
        if self.min_years is None:
            return None
        if years < self.min_years:
            return False
        return self.max_years is None or years <= self.max_years

    def label(self) -> str:
        if self.min_years is None:
            text = "not stated"
        else:
            lo = f"{self.min_years:g}"
            text = f"{lo}–{self.max_years:g} yrs" if self.max_years is not None else f"{lo}+ yrs"
            if self.basis == "ladder":
                text = f"~{text} ({self.level})"
            elif self.basis == "llm":
                text = f"{text} (read by AI)"
            elif self.basis != "description":
                text = f"~{text} (title)"
        return text

    def display(self) -> str:
        """``label()`` plus the SDE level when known: "3+ yrs · ≈ SDE-2"."""
        return f"{self.label()} · ≈ SDE-{self.sde}" if self.sde else self.label()


@dataclass(frozen=True, slots=True)
class Job:
    """A single job posting, normalised across every source."""

    company: str
    title: str
    url: str
    source: str
    external_id: str = ""
    posted_at: datetime | None = None
    precision: Precision = Precision.UNKNOWN
    locations: tuple[str, ...] = ()
    remote: bool | None = None
    department: str | None = None
    employment_type: str | None = None
    description: str = ""
    #: Where the provider can fetch the full posting when the listing didn't
    #: include a description (see ``Provider.fetch_details``).
    detail_url: str = ""
    #: Filled in by the experience filter.
    experience: ExperienceReq | None = None
    # Untouched provider payload, kept for debugging and for filters that want
    # to reach for a field we have not normalised yet.
    raw: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.posted_at is not None and self.posted_at.tzinfo is None:
            raise ValueError(f"posted_at must be timezone-aware: {self.posted_at!r}")
        # Checkpoint round-trips (msgpack) turn tuples into lists.
        if not isinstance(self.locations, tuple):
            object.__setattr__(self, "locations", tuple(self.locations))
        if not isinstance(self.precision, Precision):
            object.__setattr__(self, "precision", Precision(self.precision))

    @property
    def age(self) -> timedelta | None:
        if self.posted_at is None:
            return None
        return datetime.now(UTC) - self.posted_at

    @property
    def location_text(self) -> str:
        return ", ".join(self.locations)

    @property
    def dedupe_key(self) -> tuple[str, str]:
        """Same posting reached through two boards should collapse to one row."""
        from .normalize import dedupe_title, slugify

        return (slugify(self.company), dedupe_title(self.title) + "|" + self.location_text.lower())

    def searchable_text(self) -> str:
        parts = [self.title, self.department or "", self.location_text, self.employment_type or ""]
        return " ".join(p for p in parts if p).lower()


@dataclass(frozen=True, slots=True)
class ScoredJob:
    """A job that survived the filters, with the relevance judge's verdict.

    ``fit_score`` is 0-100, or None when the job wasn't scored (keyword-only
    mode, or the LLM failed on it - such jobs are kept, marked "unscored").
    """

    job: Job
    fit_score: int | None = None
    reason: str = ""
    matched_skills: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.matched_skills, tuple):
            object.__setattr__(self, "matched_skills", tuple(self.matched_skills))

    @property
    def scored(self) -> bool:
        return self.fit_score is not None


@dataclass(frozen=True, slots=True)
class Rejection:
    """A job that a filter dropped. Surfaced under ``--explain``."""

    job: Job
    filter_name: str
    reason: str


@dataclass(frozen=True, slots=True)
class CompanySource:
    """One board belonging to one company: provider name + provider config."""

    provider: str
    config: dict[str, Any] = field(default_factory=dict)

    def describe(self) -> str:
        key = self.config.get("board") or self.config.get("tenant") or self.config.get("token") or ""
        return f"{self.provider}:{key}" if key else self.provider


@dataclass(frozen=True, slots=True)
class ResolvedCompany:
    """A company name from the user mapped onto one or more boards."""

    query: str
    name: str
    sources: tuple[CompanySource, ...] = ()
    careers_url: str | None = None
    # "registry" when it came from companies.yaml, "discovered" when probed live,
    # "unresolved" when we could not find a board at all.
    origin: str = "registry"
    #: The registry's reason for having no board, if any.
    note: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.sources, tuple):
            object.__setattr__(self, "sources", tuple(self.sources))

    @property
    def resolved(self) -> bool:
        return bool(self.sources)


@dataclass(frozen=True, slots=True)
class FetchHints:
    """Optional narrowing passed down to providers.

    A provider may use these to let the board do the work server-side (Amazon
    and Workday both sort by date, Microsoft takes a query string). Hints are
    advisory: the filter pipeline is always the authority on what matches, so a
    provider is free to ignore them entirely.

    Most providers search one term and one place at a time and read
    ``role_query`` / ``location``; ``providers.base.fetch_all`` runs them once
    per term and place and merges the results.
    """

    since: datetime | None = None
    #: Role keywords for boards that search server-side ("software engineer").
    search_terms: tuple[str, ...] = ()
    #: Place names ("India", "Berlin") for boards that filter by place server-side.
    locations: tuple[str, ...] = ()
    max_results: int = 400

    @property
    def role_query(self) -> str | None:
        return self.search_terms[0] if self.search_terms else None

    @property
    def location(self) -> str | None:
        return self.locations[0] if self.locations else None


@dataclass
class SourceReport:
    """Per-board outcome, so a partial failure is visible rather than silent."""

    company: str
    source: str
    fetched: int = 0
    error: str | None = None
    elapsed_ms: int = 0

    @property
    def ok(self) -> bool:
        return self.error is None
