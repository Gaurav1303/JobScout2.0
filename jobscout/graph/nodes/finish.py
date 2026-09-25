"""rank -> drop_already_sent -> compose_digest -> approve -> send_email."""

from __future__ import annotations

from datetime import UTC, datetime

from langgraph.runtime import Runtime
from langgraph.types import interrupt

from ...boards.models import ScoredJob
from ...boards.seen import job_key
from ...filters.base import reject
from ...health import STREAK_WARNING, failing_streaks
from ...notify.digest import compose
from ...notify.summary import company_summary
from ...store.tracking import SeenStore
from ..state import ScoutContext, ScoutState

_EPOCH = datetime.min.replace(tzinfo=UTC)


def rank(state: ScoutState) -> dict:
    """Best fit first, then most recent. Below the threshold is dropped; unscored jobs are kept."""
    criteria = state["criteria"]
    candidates = state.get("candidates", [])
    verdicts = {job_key(sj.job): sj for sj in state.get("scored", [])}
    ranked: list[ScoredJob] = []
    rejected = []
    for job in candidates:
        verdict = verdicts.get(job_key(job))
        if verdict is None:
            ranked.append(ScoredJob(job=job))
        elif verdict.fit_score is not None and verdict.fit_score < criteria.min_fit_score:
            rejected.append(reject(job, "fit_score", f"fit {verdict.fit_score}: {verdict.reason}"))
        else:
            ranked.append(ScoredJob(job=job, fit_score=verdict.fit_score, reason=verdict.reason,
                                    matched_skills=verdict.matched_skills))
    ranked.sort(key=lambda sj: (sj.fit_score is not None, sj.fit_score or 0, sj.job.posted_at or _EPOCH), reverse=True)
    warnings = []
    failures = [f for f in state.get("judge_failures", []) if f]
    if failures:
        unscored = sum(1 for sj in ranked if sj.fit_score is None)
        warnings.append(f"The LLM couldn't score {unscored} job(s) ({failures[0][:160]}); they're listed without a fit score.")
    return {"matches": ranked, "rejections": rejected, "warnings": warnings,
            "counts": {"ranked": len(ranked), "scored": len(verdicts)}}


def drop_already_sent(state: ScoutState, runtime: Runtime[ScoutContext]) -> dict:
    criteria = state["criteria"]
    matches = state.get("matches", [])
    sent = SeenStore(runtime.context.engine, state["search_id"]).sent_keys([job_key(sj.job) for sj in matches])
    new = [sj for sj in matches if job_key(sj.job) not in sent]
    rejected = [reject(sj.job, "already_sent", "sent in an earlier email") for sj in matches if job_key(sj.job) in sent]
    return {
        "matches": new[: criteria.max_results],
        "overflow": new[criteria.max_results :],
        "rejections": rejected,
        "counts": {"new": len(new)},
    }


def compose_digest(state: ScoutState, runtime: Runtime[ScoutContext]) -> dict:
    criteria = state["criteria"]
    matches = state.get("matches", [])
    overflow = state.get("overflow", [])
    failing = [(s.company, s.source) for s in state.get("source_reports", []) if not s.ok]
    warnings = list(state.get("warnings", []))
    streaks = failing_streaks(runtime.context.engine, state["search_id"], failing) if failing else {}
    for (company, source), streak in sorted(streaks.items()):
        if streak >= STREAK_WARNING:
            warnings.append(f"{company}'s job board ({source}) has failed {streak} runs in a row - it may have moved. "
                            f"`jobscout check \"{company}\"` shows the error.")
    summary = company_summary(
        state.get("companies", []),
        matches=matches,
        rejections=state.get("rejections", []),
        sources=state.get("source_reports", []),
        criteria=criteria,
        overflow=overflow,
    )
    digest = compose(
        search_name=state["search"].name,
        criteria=criteria,
        matches=matches,
        overflow=len(overflow),
        summary=summary,
        sources=state.get("source_reports", []),
        warnings=warnings,
        keyword_only=state.get("keyword_only", True),
        now=state["started_at"],
    )
    return {"digest": digest}


def approve(state: ScoutState) -> dict:
    """Decide whether to send; in preview mode, pause for the user's Send / Discard."""
    search = state["search"]
    digest = state.get("digest")
    if state["mode"] == "dry_run" or digest is None:
        return {"approved": False, "decision": "dry_run"}
    if digest.empty and not search.email_on_empty:
        return {"approved": False, "decision": "nothing_new"}
    if state["mode"] == "preview":
        decision = interrupt({"subject": digest.subject, "total": digest.total})
        return {"approved": decision == "send", "decision": "send" if decision == "send" else "discard"}
    return {"approved": True, "decision": "send"}


def route_after_approve(state: ScoutState) -> str:
    return "send_email" if state.get("approved") else "__end__"


def send_email(state: ScoutState, runtime: Runtime[ScoutContext]) -> dict:
    ctx = runtime.context
    search = state["search"]
    if ctx.sender is None:
        raise RuntimeError("email isn't set up - add your SMTP server in the Email settings")
    if not search.email_to:
        raise RuntimeError(f"search {search.name!r} has no recipient address")
    ctx.sender.send(state["digest"], search.email_to)
    if ctx.persist:
        SeenStore(ctx.engine, state["search_id"]).mark([sj.job for sj in state.get("matches", [])])
    return {"sent": True}
