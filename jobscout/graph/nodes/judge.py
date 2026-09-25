"""The relevance judge (Phase 4). Until then every run is keyword-only."""

from __future__ import annotations

from langgraph.types import Send

from ..state import ScoutState


def route_judging(state: ScoutState) -> list[Send] | str:
    return "rank"


def judge_batch(payload: dict) -> dict:
    raise NotImplementedError
