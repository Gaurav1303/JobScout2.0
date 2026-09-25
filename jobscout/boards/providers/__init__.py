"""Job-board provider plugins.

Importing this package registers every built-in provider in
:data:`jobscout.boards.providers.base.REGISTRY`. Adding a new board backend means
adding a module here with an ``@register("name")``-decorated ``Provider``
subclass and importing it below - nothing else in the codebase changes.
"""

from . import (  # noqa: F401
    amazon,
    apple,
    ashby,
    atlassian,
    eightfold,
    goldman_sachs,
    google_careers,
    greenhouse,
    jobvite,
    lever,
    mynexthire,
    oracle_hcm,
    phonepe,
    rippling_ats,
    sharechat,
    smartrecruiters,
    talentbrew,
    workday,
)
from .base import REGISTRY, FetchHints, Provider, ProviderError, get_provider  # noqa: F401

__all__ = ["REGISTRY", "Provider", "ProviderError", "get_provider", "FetchHints"]
