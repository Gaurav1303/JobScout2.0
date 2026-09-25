"""Wire the nodes into the scout graph (docs/BLUEPRINT.md section 5)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from ..boards.models import (
    CompanySource,
    ExperienceReq,
    Job,
    Precision,
    Rejection,
    ResolvedCompany,
    ScoredJob,
    SourceReport,
)
from ..criteria import Criteria, SearchSettings
from ..notify.digest import Digest
from ..profile.schema import Profile
from ..searches import Search
from .nodes.fetch import fetch_company, route_fetches
from .nodes.filtering import date_and_window, enrich_details, experience_filter, prefilter
from .nodes.finish import approve, compose_digest, drop_already_sent, rank, route_after_approve, send_email
from .nodes.judge import judge_batch, judge_relevance, route_after_experience, route_judging
from .nodes.setup import build_criteria, load_profile, resolve_companies
from .state import ScoutContext, ScoutState

#: The only classes a checkpoint may rebuild (on top of LangGraph's safe built-ins).
CHECKPOINT_TYPES = [
    Job, ExperienceReq, Precision, ScoredJob, Rejection, SourceReport, ResolvedCompany, CompanySource,
    Profile, Criteria, Search, SearchSettings, Digest,
]


def serializer() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)


def sqlite_checkpointer(path: str | Path) -> SqliteSaver:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    # The scheduler and the UI may write at once; wait for the lock rather than fail.
    conn = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
    return SqliteSaver(conn, serde=serializer())


def build_graph(checkpointer: BaseCheckpointSaver | None = None):
    graph = StateGraph(ScoutState, context_schema=ScoutContext)
    graph.add_node("load_profile", load_profile)
    graph.add_node("build_criteria", build_criteria)
    graph.add_node("resolve_companies", resolve_companies)
    graph.add_node("fetch_company", fetch_company)
    graph.add_node("date_and_window", date_and_window)
    graph.add_node("prefilter", prefilter)
    graph.add_node("enrich_details", enrich_details)
    graph.add_node("experience_filter", experience_filter)
    graph.add_node("judge_relevance", judge_relevance)
    graph.add_node("judge_batch", judge_batch)
    graph.add_node("rank", rank)
    graph.add_node("drop_already_sent", drop_already_sent)
    graph.add_node("compose_digest", compose_digest)
    graph.add_node("approve", approve)
    graph.add_node("send_email", send_email)

    graph.add_edge(START, "load_profile")
    graph.add_edge("load_profile", "build_criteria")
    graph.add_edge("build_criteria", "resolve_companies")
    graph.add_conditional_edges("resolve_companies", route_fetches, ["fetch_company", "compose_digest"])
    graph.add_edge("fetch_company", "date_and_window")
    graph.add_edge("date_and_window", "prefilter")
    graph.add_edge("prefilter", "enrich_details")
    graph.add_edge("enrich_details", "experience_filter")
    graph.add_conditional_edges("experience_filter", route_after_experience, ["judge_relevance", "rank"])
    graph.add_conditional_edges("judge_relevance", route_judging, ["judge_batch", "rank"])
    graph.add_edge("judge_batch", "rank")
    graph.add_edge("rank", "drop_already_sent")
    graph.add_edge("drop_already_sent", "compose_digest")
    graph.add_edge("compose_digest", "approve")
    graph.add_conditional_edges("approve", route_after_approve, ["send_email", END])
    graph.add_edge("send_email", END)
    return graph.compile(checkpointer=checkpointer)
