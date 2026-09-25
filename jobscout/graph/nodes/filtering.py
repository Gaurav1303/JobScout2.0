"""date_and_window -> prefilter -> enrich_details -> experience_filter."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from langgraph.runtime import Runtime

from ...boards.models import Job
from ...boards.providers.base import Provider, get_provider
from ...criteria import Criteria
from ...experience_llm import ROLE as EXPERIENCE_ROLE
from ...experience_llm import read_unknown
from ...filters import (
    annotate,
    by_employment,
    by_role,
    by_seniority,
    dedupe,
    fits_experience,
    in_locations,
    in_work_modes,
    within_window,
)
from ...filters.keywords import by_keywords
from ...store.tracking import FirstSeenStore
from ..state import ScoutContext, ScoutState

#: At most this many full postings are fetched per run (most recent first).
MAX_DETAIL_FETCHES = 400


def date_and_window(state: ScoutState, runtime: Runtime[ScoutContext]) -> dict:
    ctx = runtime.context
    started = state["started_at"]
    jobs = FirstSeenStore(ctx.engine, persist=ctx.persist).date(state.get("raw_jobs", []), now=started)
    unique = dedupe(jobs)
    kept, rejected = within_window(unique, state["criteria"], now=started)
    return {
        "candidates": kept,
        "rejections": rejected,
        "counts": {"fetched": len(jobs), "unique": len(unique), "in_window": len(kept)},
    }


def prefilter(state: ScoutState) -> dict:
    """Cheap checks on listing fields, before any per-job request or LLM call."""
    criteria = state["criteria"]
    jobs = state.get("candidates", [])
    rejected = []
    steps = (
        lambda js: by_role(js, criteria, loose=not state.get("keyword_only", True)),
        lambda js: in_locations(js, criteria),
        lambda js: in_work_modes(js, criteria),
        lambda js: by_employment(js, criteria),
        lambda js: by_keywords(js, _exclude_only(criteria)),
        lambda js: by_seniority(js, criteria),
    )
    for step in steps:
        jobs, dropped = step(jobs)
        rejected.extend(dropped)
    return {"candidates": jobs, "rejections": rejected, "counts": {"prefiltered": len(jobs)}}


def enrich_details(state: ScoutState, runtime: Runtime[ScoutContext]) -> dict:
    """Fetch full descriptions, only for jobs that got this far and only when something reads them."""
    criteria = state["criteria"]
    jobs = state.get("candidates", [])
    needed = criteria.years_experience is not None or criteria.include_keywords or not state.get("keyword_only", True)
    if not needed or not jobs:
        return {}
    epoch = datetime.min.replace(tzinfo=UTC)
    order = sorted(range(len(jobs)), key=lambda i: jobs[i].posted_at or epoch, reverse=True)
    todo = [i for i in order if not jobs[i].description and jobs[i].detail_url][:MAX_DETAIL_FETCHES]
    skipped = sum(1 for j in jobs if not j.description and j.detail_url) - len(todo)
    failures: list[str] = []
    enriched = _fetch_details(jobs, todo, runtime.context, failures)
    warnings = []
    if failures:
        warnings.append(
            f"Couldn't fetch the full posting for {len(failures)} job(s); their experience comes from the title alone "
            f"(first: {failures[0]})"
        )
    if skipped > 0:
        warnings.append(f"Fetched full postings for the {MAX_DETAIL_FETCHES} most recent jobs only; {skipped} were read from their listing.")
    return {"candidates": enriched, "warnings": warnings, "counts": {"details_fetched": len(todo) - len(failures)}}


def _fetch_details(jobs: list[Job], todo: list[int], ctx: ScoutContext, failures: list[str]) -> list[Job]:
    if not todo:
        return list(jobs)
    providers: dict[str, Provider] = {}
    gates: dict[str, threading.Semaphore] = {}
    for source in {jobs[i].source for i in todo}:
        providers[source] = get_provider(source, client=ctx.http)
        gates[source] = threading.Semaphore(providers[source].detail_concurrency)
    lock = threading.Lock()

    def detail(job: Job) -> Job:
        with gates[job.source]:
            try:
                return providers[job.source].fetch_details(job)
            except Exception as exc:  # noqa: BLE001 - keep the job, note the failure
                with lock:
                    failures.append(f"{job.company} {job.title!r}: {exc}")
                return job

    out = list(jobs)
    with ThreadPoolExecutor(max_workers=ctx.detail_workers) as pool:
        for i, job in zip(todo, pool.map(detail, [jobs[i] for i in todo]), strict=True):
            out[i] = job
    return out


def experience_filter(state: ScoutState, runtime: Runtime[ScoutContext]) -> dict:
    criteria = state["criteria"]
    jobs, rejected = by_keywords(state.get("candidates", []), _include_only(criteria))
    jobs = annotate(jobs)
    warnings: list[str] = []
    llm = runtime.context.llm
    # Unreadable requirements only cost something when they'd be dropped.
    wanted = criteria.years_experience is not None and not criteria.include_unknown_experience
    if wanted and llm is not None and llm.configured(EXPERIENCE_ROLE):
        jobs, warnings = read_unknown(llm, jobs)
    jobs, dropped = fits_experience(jobs, criteria)
    return {"candidates": jobs, "rejections": rejected + dropped, "warnings": warnings,
            "counts": {"experience_ok": len(jobs)}}


def _exclude_only(criteria: Criteria) -> Criteria:
    return criteria.model_copy(update={"include_keywords": []})


def _include_only(criteria: Criteria) -> Criteria:
    return criteria.model_copy(update={"exclude_keywords": []})
