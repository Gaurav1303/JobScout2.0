"""load_profile -> build_criteria -> resolve_companies."""

from __future__ import annotations

from langgraph.runtime import Runtime

from ...boards.companies.resolver import resolve_companies as resolve
from ...criteria import resolve_criteria
from ...expand import ROLE as EXPAND_ROLE
from ...expand import expand_roles
from ...profile.service import load_profile as load_stored_profile
from ..state import ScoutContext, ScoutState

JUDGE_ROLE = "relevance_judge"


def load_profile(state: ScoutState, runtime: Runtime[ScoutContext]) -> dict:
    stored = load_stored_profile(runtime.context.engine)
    return {"profile": stored.profile if stored else None}


def build_criteria(state: ScoutState, runtime: Runtime[ScoutContext]) -> dict:
    search = state["search"]
    criteria = resolve_criteria(
        search.settings,
        state.get("profile"),
        companies=search.companies,
        window_hours=search.window_hours,
        now=state["started_at"],
    )
    llm = runtime.context.llm
    keyword_only = llm is None or not llm.configured(JUDGE_ROLE)
    warnings = []
    if llm is not None and not search.settings.search_terms and criteria.roles and llm.configured(EXPAND_ROLE):
        profile = state.get("profile")
        try:
            terms = expand_roles(llm, criteria.roles, context=profile.headline if profile else "")
        except Exception as exc:  # noqa: BLE001 - the roles as typed still work
            warnings.append(f"Couldn't expand your roles into more search terms ({type(exc).__name__}); "
                            "searched for the roles as written.")
        else:
            criteria = criteria.model_copy(update={"search_terms": terms})
    if not criteria.roles:
        warnings.append("No target roles set, so every posting counts as a role match - add roles to your profile or filters.")
    if not criteria.companies:
        warnings.append("This search has no companies selected.")
    return {"criteria": criteria, "keyword_only": keyword_only, "warnings": warnings}


def resolve_companies(state: ScoutState, runtime: Runtime[ScoutContext]) -> dict:
    ctx = runtime.context
    resolved = resolve(state["criteria"].companies, ctx.registry, probe=ctx.probe_unknown, client=ctx.http)
    covered = sum(1 for c in resolved if c.resolved)
    return {"companies": resolved, "counts": {"companies": len(resolved), "covered": covered}}
