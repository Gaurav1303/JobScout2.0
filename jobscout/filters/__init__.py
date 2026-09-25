"""Deterministic job filters: every one is ``(jobs, criteria) -> (kept, rejected)``."""

from .base import STAGES, Outcome, reject
from .employment import by_employment, employment_type
from .experience import annotate, by_experience, fits_experience
from .keywords import by_keywords
from .location import in_locations, in_work_modes, work_mode
from .role_prefilter import by_role
from .seniority import by_seniority, seniority_of
from .time_window import dedupe, within_window

__all__ = [
    "STAGES",
    "Outcome",
    "annotate",
    "by_employment",
    "by_experience",
    "by_keywords",
    "by_role",
    "by_seniority",
    "dedupe",
    "employment_type",
    "fits_experience",
    "in_locations",
    "in_work_modes",
    "reject",
    "seniority_of",
    "within_window",
    "work_mode",
]
