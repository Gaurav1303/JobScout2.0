"""The LLM fallback for experience requirements the parser can't read.

The deterministic parser (``boards.experience``) handles most postings. This
reads the rest - only when it matters: the candidate's years are set and
postings with no readable requirement would otherwise be dropped.
"""

from __future__ import annotations

from dataclasses import replace

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from .boards.models import ExperienceReq, Job
from .llm import LLM

ROLE = "experience_reader"
PROMPT_VERSION = "experience-v1"
TASK = "experience_reader:reading"
BATCH_SIZE = 10
MAX_JOBS = 40
DESCRIPTION_CHARS = 2500

SYSTEM_PROMPT = """For each job posting, read the minimum years of professional experience it requires.
- Count only requirements, not "preferred" or "nice to have".
- If it gives a range ("3-5 years"), return both ends; "3+ years" has no maximum.
- If it states no years at all, return null for both.
- evidence: the few words the answer comes from (or empty)."""


class ExperienceReading(BaseModel):
    job_id: str
    min_years: float | None = Field(None, ge=0, le=30)
    max_years: float | None = Field(None, ge=0, le=40)
    evidence: str = ""


class ExperienceReply(BaseModel):
    readings: list[ExperienceReading] = Field(default_factory=list)


def _item(job: Job) -> str:
    return f"{job.title}\n{' '.join(job.description.split())[:DESCRIPTION_CHARS]}"


def _req(reading: ExperienceReading, previous: ExperienceReq | None) -> ExperienceReq:
    if reading.min_years is None:
        return previous or ExperienceReq()
    high = reading.max_years if reading.max_years is not None and reading.max_years >= reading.min_years else None
    return ExperienceReq(min_years=reading.min_years, max_years=high, basis="llm", evidence=reading.evidence[:120],
                         sde=previous.sde if previous else None, level=previous.level if previous else "")


def read_unknown(llm: LLM, jobs: list[Job]) -> tuple[list[Job], list[str]]:
    """``jobs`` with unreadable requirements read by the LLM where possible; returns (jobs, warnings)."""
    todo = [i for i, j in enumerate(jobs) if j.description and (j.experience is None or j.experience.min_years is None)]
    out = list(jobs)
    warnings: list[str] = []
    pending: list[int] = []
    for i in todo[:MAX_JOBS]:
        hit = llm.item_cached(ROLE, TASK, PROMPT_VERSION, _item(jobs[i]))
        if hit is not None:
            out[i] = replace(jobs[i], experience=_req(ExperienceReading.model_validate(hit), jobs[i].experience))
        else:
            pending.append(i)
    for start in range(0, len(pending), BATCH_SIZE):
        batch = pending[start : start + BATCH_SIZE]
        ids = {f"J{n}": i for n, i in enumerate(batch, start=1)}
        listing = "\n\n".join(f"[{jid}] {_item(jobs[i])}" for jid, i in ids.items())
        try:
            reply = llm.structured(ROLE, ExperienceReply, [SystemMessage(SYSTEM_PROMPT), HumanMessage(listing)],
                                   prompt_version=PROMPT_VERSION, cache_input=None)
        except Exception as exc:  # noqa: BLE001 - the parser's answer (unknown) stands
            warnings.append(f"Couldn't read experience requirements with the LLM ({type(exc).__name__}: {exc})")
            break
        for reading in reply.readings:
            i = ids.get(reading.job_id.strip().strip("[]").upper())
            if i is None:
                continue
            out[i] = replace(jobs[i], experience=_req(reading, jobs[i].experience))
            llm.item_store(ROLE, TASK, PROMPT_VERSION, _item(jobs[i]), reading.model_dump(mode="json"))
    return out, warnings
