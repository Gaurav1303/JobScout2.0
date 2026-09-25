"""What a search looks for.

``SearchSettings`` is what the user saves (the Filters page). ``Criteria`` is
what one run uses: the settings with blanks filled from the profile, and the
time window pinned to the run's start so a resumed run keeps the same window.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .profile.schema import Profile, Seniority, WorkMode

EmploymentType = Literal["full_time", "part_time", "contract", "internship", "temporary"]
EMPLOYMENT_TYPES: tuple[str, ...] = ("full_time", "part_time", "contract", "internship", "temporary")
WORK_MODES: tuple[str, ...] = ("remote", "hybrid", "onsite")


def _clean(values: list[str]) -> list[str]:
    out: dict[str, str] = {}
    for value in values:
        text = " ".join(str(value).split()).strip(" ,;")
        if text and text.lower() not in out:
            out[text.lower()] = text
    return list(out.values())


class SearchSettings(BaseModel):
    """The saved filters of one search. Empty lists mean "no restriction" or "take it from the profile"."""

    model_config = ConfigDict(extra="ignore")

    #: Job titles to look for. Empty: the profile's target roles.
    roles: list[str] = Field(default_factory=list)
    #: Keywords sent to career sites that search by keyword. Empty: the roles (plus LLM expansion).
    search_terms: list[str] = Field(default_factory=list)
    #: A job must mention one of these in its title, department or description (if any are set).
    include_keywords: list[str] = Field(default_factory=list)
    #: A job whose title mentions any of these is dropped.
    exclude_keywords: list[str] = Field(default_factory=list)
    #: Countries, cities or regions ("India", "Berlin", "Europe"). Empty: the profile's locations.
    locations: list[str] = Field(default_factory=list)
    #: Accepted work modes; empty accepts any (and jobs that don't say).
    work_modes: list[WorkMode] = Field(default_factory=list)
    #: Also keep remote jobs based in other countries.
    remote_anywhere: bool = False
    #: The candidate's years of experience. None: the profile's.
    years_experience: float | None = None
    #: Keep jobs whose experience requirement can't be read.
    include_unknown_experience: bool = True
    #: For software roles: a title at this SDE level on its company's ladder passes
    #: even when its years range doesn't ("Salesforce MTS" is SDE-2). None: off.
    sde_level: int | None = None
    #: Accepted seniority levels; empty accepts any.
    seniority: list[Seniority] = Field(default_factory=list)
    employment_types: list[EmploymentType] = Field(default_factory=list)
    include_undated: bool = False
    min_fit_score: int = Field(60, ge=0, le=100)
    max_results: int = Field(50, ge=1, le=500)

    @field_validator("roles", "search_terms", "include_keywords", "exclude_keywords", "locations", mode="after")
    @classmethod
    def _clean_lists(cls, values: list[str]) -> list[str]:
        return _clean(values)


class Criteria(BaseModel):
    """One run's resolved criteria."""

    model_config = ConfigDict(extra="forbid")

    companies: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)
    search_terms: list[str] = Field(default_factory=list)
    include_keywords: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    work_modes: list[str] = Field(default_factory=list)
    remote_anywhere: bool = False
    years_experience: float | None = None
    include_unknown_experience: bool = True
    sde_level: int | None = None
    seniority: list[str] = Field(default_factory=list)
    employment_types: list[str] = Field(default_factory=list)
    window_hours: float | None = 24.0
    include_undated: bool = False
    min_fit_score: int = 60
    max_results: int = 50
    #: Oldest posting time that counts, pinned when the run started.
    since: datetime | None = None

    @property
    def accepts_remote(self) -> bool:
        return not self.work_modes or "remote" in self.work_modes

    def scope_line(self) -> str:
        """ "Backend Engineer · India · 3 yrs · last 24h" for digests and logs."""
        parts = [", ".join(self.roles) or "any role"]
        if self.locations:
            parts.append(", ".join(self.locations))
        if self.work_modes:
            parts.append("/".join(self.work_modes))
        if self.years_experience is not None:
            parts.append(f"{self.years_experience:g} yrs")
        if self.window_hours:
            parts.append(f"last {window_label(self.window_hours)}")
        return " · ".join(parts)


def window_label(hours: float) -> str:
    """24 -> "24h", 168 -> "7d"."""
    if hours >= 48 and hours % 24 == 0:
        return f"{hours / 24:g}d"
    return f"{hours:g}h"


def resolve_criteria(
    settings: SearchSettings,
    profile: Profile | None,
    *,
    companies: list[str],
    window_hours: float | None,
    now: datetime,
) -> Criteria:
    """Fill the settings' blanks from the profile and pin the time window."""
    profile = profile or Profile()
    roles = settings.roles or list(profile.target_roles)
    locations: list[str] = []
    work_modes = list(settings.work_modes)
    # "Remote" typed as a location is a work mode, not a place.
    for place in settings.locations or list(profile.locations):
        mode = place.strip().lower()
        if mode in WORK_MODES:
            work_modes.append(mode)
        else:
            locations.append(place)
    if not settings.work_modes and not settings.locations:
        work_modes.extend(profile.work_modes)
    years = settings.years_experience if settings.years_experience is not None else profile.years_experience
    return Criteria(
        companies=list(dict.fromkeys(companies)),
        roles=_clean(roles),
        search_terms=_clean(settings.search_terms or roles),
        include_keywords=settings.include_keywords,
        exclude_keywords=settings.exclude_keywords,
        locations=_clean(locations),
        work_modes=list(dict.fromkeys(work_modes)),
        remote_anywhere=settings.remote_anywhere,
        years_experience=years,
        include_unknown_experience=settings.include_unknown_experience,
        sde_level=settings.sde_level,
        seniority=list(settings.seniority),
        employment_types=list(settings.employment_types),
        window_hours=window_hours,
        include_undated=settings.include_undated,
        min_fit_score=settings.min_fit_score,
        max_results=settings.max_results,
        since=now - timedelta(hours=window_hours) if window_hours else None,
    )
