"""judge_relevance (cache lookups, budget, batching) -> judge_batch x N (parallel LLM calls)."""

from __future__ import annotations

from datetime import UTC, datetime

from langgraph.runtime import Runtime
from langgraph.types import Send

from ... import judge
from ..state import ScoutContext, ScoutState

_EPOCH = datetime.min.replace(tzinfo=UTC)


def route_after_experience(state: ScoutState) -> str:
    if state.get("keyword_only", True) or not state.get("candidates"):
        return "rank"
    return "judge_relevance"


def judge_relevance(state: ScoutState, runtime: Runtime[ScoutContext]) -> dict:
    llm = runtime.context.llm
    criteria = state["criteria"]
    candidate = judge.candidate_text(state.get("profile"), criteria)
    # When the budget can't cover every job, the most recent ones get judged.
    jobs = sorted(state.get("candidates", []), key=lambda j: j.posted_at or _EPOCH, reverse=True)
    plan = judge.plan(llm, candidate, jobs, max_jobs=llm.settings.budget.max_jobs_judged_per_run)
    warnings = []
    if plan.skipped:
        warnings.append(f"{plan.skipped} job(s) weren't scored because this run hit its LLM budget "
                        "(llm.budget in config.yaml); they're listed without a fit score.")
    return {
        "scored": plan.cached,
        "judge_batches": plan.batches,
        "judge_candidate": candidate,
        "warnings": warnings,
        "counts": {"judged_from_cache": len(plan.cached), "judge_batches": len(plan.batches)},
    }


def route_judging(state: ScoutState) -> list[Send] | str:
    batches = state.get("judge_batches") or []
    candidate = state.get("judge_candidate", "")
    return [Send("judge_batch", {"jobs": batch, "candidate": candidate}) for batch in batches] or "rank"


def judge_batch(payload: dict, runtime: Runtime[ScoutContext]) -> dict:
    result = judge.judge_batch(runtime.context.llm, payload["candidate"], payload["jobs"])
    return {"scored": result.scored, "judge_failures": [result.failure] if result.failure else []}
