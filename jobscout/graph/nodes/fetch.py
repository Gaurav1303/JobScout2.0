"""Fan out one fetch per company; each returns jobs and a per-board report, never an exception."""

from __future__ import annotations

import logging
import time
from dataclasses import replace

from langgraph.runtime import Runtime
from langgraph.types import Send

from ...boards.models import FetchHints, Job, ResolvedCompany, SourceReport
from ...boards.providers.base import ProviderError, fetch_all, get_provider
from ...criteria import Criteria
from ..state import ScoutContext, ScoutState

logger = logging.getLogger(__name__)


def route_fetches(state: ScoutState) -> list[Send] | str:
    criteria = state["criteria"]
    sends = [Send("fetch_company", {"company": c, "criteria": criteria}) for c in state.get("companies", []) if c.resolved]
    return sends or "compose_digest"


def fetch_company(payload: dict, runtime: Runtime[ScoutContext]) -> dict:
    company: ResolvedCompany = payload["company"]
    criteria: Criteria = payload["criteria"]
    hints = FetchHints(
        since=criteria.since,
        search_terms=tuple(criteria.search_terms),
        locations=tuple(criteria.locations),
    )
    jobs: list[Job] = []
    reports: list[SourceReport] = []
    for source in company.sources:
        started = time.monotonic()
        report = SourceReport(company=company.name, source=source.describe())
        try:
            provider = get_provider(source.provider, client=runtime.context.http)
            fetched = fetch_all(provider, {**source.config, "company_name": company.name}, hints)
        except ProviderError as exc:
            report.error = str(exc)
        except Exception as exc:  # noqa: BLE001 - one bad board never fails the run
            logger.exception("unexpected error fetching %s / %s", company.name, source.describe())
            report.error = f"unexpected error: {exc!r}"
        else:
            report.fetched = len(fetched)
            # The raw payload is only for debugging a provider; keep checkpoints small.
            jobs.extend(replace(j, raw={}) for j in fetched)
        report.elapsed_ms = int((time.monotonic() - started) * 1000)
        reports.append(report)
    return {"raw_jobs": jobs, "source_reports": reports}
