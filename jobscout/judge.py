"""The relevance judge: how well does each posting fit this candidate? (0-100, with a one-line reason)

Postings go to the model in batches; each verdict is cached on its own, keyed
by the candidate and the posting, so a job judged yesterday isn't judged
again today. Jobs the model couldn't score are kept, marked "unscored" - a
flaky model must never hide a real match.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field, field_validator

from .boards.models import Job, ScoredJob
from .boards.seen import job_key
from .criteria import Criteria
from .llm import LLM, BudgetExceeded, LLMUnavailable, StructuredOutputError
from .profile.schema import Profile

logger = logging.getLogger(__name__)

ROLE = "relevance_judge"
PROMPT_VERSION = "judge-v1"
TASK = "relevance_judge:verdict"
BATCH_SIZE = 12
DESCRIPTION_CHARS = 1800
#: A posting the judge calls irrelevant (another job family) scores at most this.
IRRELEVANT_CAP = 20

SYSTEM_PROMPT = """You screen job postings for one candidate, the way a sharp recruiter would: from the responsibilities and requirements, not keyword overlap.

For every posting return a verdict with its id:
- relevant: false when the posting is a different job family from what the candidate wants (a recruiter role for an engineer, a pharmacist role for a nurse), whatever else matches.
- fit_score 0-100: 85+ strong fit, apply now; 70-84 good fit; 50-69 partial fit (adjacent role, or a stretch on level or domain); below 50 poor fit.
- Weigh experience: a posting that needs far more years than the candidate has is a poor fit; one far more junior is a partial fit at best. Respect the places and work modes the candidate wants.
- reason: at most 25 words, specific to this posting and candidate, e.g. "Go payments backend; asks 5+ yrs vs your 4".
- matched_skills: the candidate's skills this posting asks for (at most 6)."""


class RelevanceVerdict(BaseModel):
    job_id: str
    relevant: bool
    fit_score: int = Field(ge=0, le=100)
    reason: str = ""
    matched_skills: list[str] = Field(default_factory=list)

    @field_validator("reason", mode="after")
    @classmethod
    def _short(cls, value: str) -> str:
        words = value.split()
        return " ".join(words[:25]) + ("…" if len(words) > 25 else "")


class JudgeReply(BaseModel):
    verdicts: list[RelevanceVerdict] = Field(default_factory=list)


def candidate_text(profile: Profile | None, criteria: Criteria) -> str:
    """The candidate as the judge sees them: the profile, with this search's choices on top."""
    base = profile or Profile()
    effective = base.model_copy(update={
        "target_roles": criteria.roles or base.target_roles,
        "years_experience": criteria.years_experience if criteria.years_experience is not None else base.years_experience,
        "locations": criteria.locations or base.locations,
        "work_modes": criteria.work_modes or base.work_modes,
    })
    text = effective.as_prompt_text()
    if criteria.seniority:
        text += f"\nWants seniority: {', '.join(criteria.seniority)}"
    return text


def job_text(job: Job) -> str:
    lines = [f"{job.title} — {job.company}"]
    if job.locations:
        lines.append(f"Location: {job.location_text}" + (" (remote)" if job.remote else ""))
    if job.department:
        lines.append(f"Team: {job.department}")
    if job.employment_type:
        lines.append(f"Type: {job.employment_type}")
    if job.experience is not None and job.experience.min_years is not None:
        lines.append(f"Experience asked: {job.experience.label()}")
    description = " ".join(job.description.split())
    if description:
        lines.append(f"Description: {description[:DESCRIPTION_CHARS]}{'…' if len(description) > DESCRIPTION_CHARS else ''}")
    return "\n".join(lines)


def _to_scored(job: Job, verdict: RelevanceVerdict) -> ScoredJob:
    score = verdict.fit_score if verdict.relevant else min(verdict.fit_score, IRRELEVANT_CAP)
    return ScoredJob(job=job, fit_score=score, reason=verdict.reason, matched_skills=tuple(verdict.matched_skills[:6]))


@dataclass
class Plan:
    """What's already known from the cache, and the batches still to judge."""

    cached: list[ScoredJob] = field(default_factory=list)
    batches: list[list[Job]] = field(default_factory=list)
    #: Jobs left unscored before asking: over the per-run cap or the call budget.
    skipped: int = 0


def plan(llm: LLM, candidate: str, jobs: list[Job], *, max_jobs: int, batch_size: int = BATCH_SIZE) -> Plan:
    result = Plan()
    todo: list[Job] = []
    for job in jobs:
        hit = llm.item_cached(ROLE, TASK, PROMPT_VERSION, candidate + "\n\n" + job_text(job))
        if hit is not None:
            result.cached.append(_to_scored(job, RelevanceVerdict.model_validate(hit)))
        else:
            todo.append(job)
    allowed = min(max_jobs, llm.budget_left() * batch_size)
    result.skipped = max(0, len(todo) - allowed)
    todo = todo[:allowed]
    result.batches = [todo[i : i + batch_size] for i in range(0, len(todo), batch_size)]
    return result


@dataclass
class BatchResult:
    scored: list[ScoredJob]
    #: Why this batch (or part of it) couldn't be scored.
    failure: str = ""


def judge_batch(llm: LLM, candidate: str, jobs: list[Job]) -> BatchResult:
    ids = {f"J{i}": job for i, job in enumerate(jobs, start=1)}
    listing = "\n\n".join(f"[{jid}] {job_text(job)}" for jid, job in ids.items())
    messages = [
        SystemMessage(SYSTEM_PROMPT),
        HumanMessage(f"Candidate:\n{candidate}\n\nPostings ({len(ids)}):\n\n{listing}\n\nReturn one verdict per posting id."),
    ]
    try:
        reply = llm.structured(ROLE, JudgeReply, messages, prompt_version=PROMPT_VERSION, cache_input=None)
    except (LLMUnavailable, StructuredOutputError, BudgetExceeded) as exc:
        return BatchResult([], str(exc))
    except Exception as exc:  # noqa: BLE001 - a provider outage leaves the jobs unscored, not lost
        logger.exception("relevance batch failed")
        return BatchResult([], f"{type(exc).__name__}: {exc}")

    scored: list[ScoredJob] = []
    for verdict in reply.verdicts:
        job = ids.pop(verdict.job_id.strip().strip("[]").upper(), None)
        if job is None:
            continue
        scored.append(_to_scored(job, verdict))
        llm.item_store(ROLE, TASK, PROMPT_VERSION, candidate + "\n\n" + job_text(job), verdict.model_dump(mode="json"))
    missing = f"the model skipped {len(ids)} posting(s)" if ids else ""
    return BatchResult(scored, missing)


def judged_keys(scored: list[ScoredJob]) -> set[str]:
    return {job_key(sj.job) for sj in scored}
