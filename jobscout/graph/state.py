"""The graph's state and its run-time context."""

from __future__ import annotations

import operator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Protocol, TypedDict

import httpx
from sqlalchemy.engine import Engine

from ..boards.companies.registry import CompanyRegistry
from ..boards.models import Job, Rejection, ResolvedCompany, ScoredJob, SourceReport
from ..criteria import Criteria
from ..llm import LLM
from ..notify.digest import Digest
from ..profile.schema import Profile
from ..searches import Search


def merge_counts(left: dict[str, int] | None, right: dict[str, int] | None) -> dict[str, int]:
    return {**(left or {}), **(right or {})}


class ScoutState(TypedDict, total=False):
    search_id: str
    #: "send" (scheduled), "preview" (stop before sending for approval), "dry_run" (never send or record).
    mode: str
    started_at: datetime
    search: Search
    profile: Profile | None
    criteria: Criteria
    #: No LLM judges relevance: keyword matching decides the role.
    keyword_only: bool
    companies: list[ResolvedCompany]
    raw_jobs: Annotated[list[Job], operator.add]
    source_reports: Annotated[list[SourceReport], operator.add]
    #: Jobs still in play, stage by stage.
    candidates: list[Job]
    #: Verdicts from the relevance judge (cache hits and batches).
    scored: Annotated[list[ScoredJob], operator.add]
    #: The candidate as the judge sees them, and the batches still to judge.
    judge_candidate: str
    judge_batches: list[list[Job]]
    #: Why batches (or parts of them) went unscored.
    judge_failures: Annotated[list[str], operator.add]
    #: What the email shows, best first.
    matches: list[ScoredJob]
    #: New matches past ``max_results``.
    overflow: list[ScoredJob]
    rejections: Annotated[list[Rejection], operator.add]
    #: Jobs left after each stage, for the run log.
    counts: Annotated[dict[str, int], merge_counts]
    digest: Digest | None
    approved: bool
    #: "send", "discard" (preview answered no), "nothing_new" (empty and email_on_empty off), "dry_run".
    decision: str
    sent: bool
    warnings: Annotated[list[str], operator.add]


class EmailSender(Protocol):
    def send(self, digest: Digest, to: str) -> None: ...


@dataclass
class ScoutContext:
    """Everything nodes need that isn't state: passed on every invoke, never checkpointed."""

    engine: Engine
    registry: CompanyRegistry
    http: httpx.Client
    llm: LLM | None = None
    sender: EmailSender | None = None
    #: False for dry runs: nothing is written to the seen/first-seen stores.
    persist: bool = True
    #: Try Greenhouse/Lever/Ashby slugs for companies the registry doesn't know.
    probe_unknown: bool = False
    detail_workers: int = 8
