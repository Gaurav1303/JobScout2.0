"""Run a saved search through the graph. The CLI, the UI and the scheduler all come through here.

Every run gets a row in the ``run`` table and its own LangGraph thread, so a
preview can pause before sending (``resume_run``) and a crashed run can pick
up from its last completed step (``retry_run``) without fetching the boards
again.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from langgraph.types import Command
from sqlmodel import Session, select

from .boards.providers.base import DEFAULT_TIMEOUT, USER_AGENT
from .companies import app_registry
from .context import AppContext
from .graph import ScoutContext, build_graph, sqlite_checkpointer
from .graph.state import EmailSender
from .llm import LLM
from .notify.digest import Digest
from .notify.email import sender_from_settings
from .searches import DEFAULT_SEARCH_ID, ensure_default_search, get_search
from .store.models import RunRow, utcnow

logger = logging.getLogger(__name__)

Mode = Literal["send", "preview", "dry_run"]
UpdateCallback = Callable[[str, dict[str, Any]], None]

AWAITING_APPROVAL = "awaiting_approval"
SENT = "sent"
NOT_SENT = "not_sent"
DISCARDED = "discarded"
DRY_RUN = "dry_run"
FAILED = "failed"
RUNNING = "running"


@dataclass
class RunResult:
    run_id: int
    thread_id: str
    status: str
    digest: Digest | None = None
    values: dict[str, Any] = field(default_factory=dict)
    error: str = ""

    @property
    def matches(self) -> list:
        return list(self.values.get("matches", []))


@dataclass
class _Deps:
    """Overridable resources, mostly for tests: an HTTP client, an LLM, a sender."""

    http: httpx.Client | None = None
    llm: LLM | None = None
    sender: EmailSender | None = None
    probe_unknown: bool = False


def run_search(
    app: AppContext,
    search_id: str = DEFAULT_SEARCH_ID,
    *,
    mode: Mode = "send",
    on_update: UpdateCallback | None = None,
    http: httpx.Client | None = None,
    llm: LLM | None = None,
    sender: EmailSender | None = None,
    probe_unknown: bool = False,
) -> RunResult:
    registry = app_registry(app.engine)
    search = get_search(app.engine, search_id)
    if search is None:
        if search_id != DEFAULT_SEARCH_ID:
            raise KeyError(f"no saved search {search_id!r}")
        search = ensure_default_search(app.engine, registry)

    started = datetime.now(UTC)
    thread_id = f"{search.id}:{started.strftime('%Y-%m-%dT%H:%M:%S.%fZ')}"
    with Session(app.engine) as session:
        row = RunRow(search_id=search.id, thread_id=thread_id, mode=mode, status=RUNNING, started_at=started)
        session.add(row)
        session.commit()
        session.refresh(row)
        run_id = row.id
    state = {"search_id": search.id, "mode": mode, "started_at": started, "search": search}
    deps = _Deps(http=http, llm=llm, sender=sender, probe_unknown=probe_unknown)
    return _drive(app, run_id, thread_id, state, deps, on_update, registry=registry, mode=mode)


def resume_run(
    app: AppContext,
    run_id: int,
    decision: Literal["send", "discard"] = "send",
    *,
    on_update: UpdateCallback | None = None,
    http: httpx.Client | None = None,
    llm: LLM | None = None,
    sender: EmailSender | None = None,
) -> RunResult:
    """Answer a preview: send the digest it paused on, or discard it."""
    row = _run_row(app, run_id)
    if row.status != AWAITING_APPROVAL:
        raise ValueError(f"run {run_id} isn't waiting for approval (it's {row.status})")
    if not row.thread_id:
        raise ValueError(f"run {run_id} is too old to resume; run the search again")
    deps = _Deps(http=http, llm=llm, sender=sender)
    return _drive(app, run_id, row.thread_id, Command(resume=decision), deps, on_update, mode=row.mode)


def retry_run(
    app: AppContext,
    run_id: int,
    *,
    on_update: UpdateCallback | None = None,
    http: httpx.Client | None = None,
    llm: LLM | None = None,
    sender: EmailSender | None = None,
) -> RunResult:
    """Continue a failed run from its last completed step (e.g. after fixing SMTP settings)."""
    row = _run_row(app, run_id)
    if row.status != FAILED:
        raise ValueError(f"run {run_id} didn't fail (it's {row.status})")
    deps = _Deps(http=http, llm=llm, sender=sender)
    return _drive(app, run_id, row.thread_id, None, deps, on_update, mode=row.mode)


def _drive(app, run_id, thread_id, graph_input, deps: _Deps, on_update, *, mode, registry=None) -> RunResult:
    config = {"configurable": {"thread_id": thread_id}, "max_concurrency": 8, "recursion_limit": 100}
    with ExitStack() as stack:
        http = deps.http
        if http is None:
            http = stack.enter_context(httpx.Client(timeout=DEFAULT_TIMEOUT, follow_redirects=True,
                                                    headers={"User-Agent": USER_AGENT, "Accept": "application/json"}))
        checkpointer = sqlite_checkpointer(app.settings.checkpoint_path)
        stack.callback(checkpointer.conn.close)
        graph = build_graph(checkpointer)
        context = ScoutContext(
            engine=app.engine,
            registry=registry or app_registry(app.engine),
            http=http,
            llm=deps.llm if deps.llm is not None else app.llm(),
            sender=deps.sender if deps.sender is not None else sender_from_settings(app.settings.smtp),
            persist=mode != "dry_run",
            probe_unknown=deps.probe_unknown,
        )
        error = ""
        try:
            for update in graph.stream(graph_input, config, context=context, stream_mode="updates"):
                for node, values in update.items():
                    if on_update is not None and not node.startswith("__"):
                        on_update(node, values or {})
        except Exception as exc:  # noqa: BLE001 - recorded on the run; retry_run continues it
            logger.exception("run %s failed", run_id)
            error = f"{type(exc).__name__}: {exc}"
        snapshot = graph.get_state(config)
        values = dict(snapshot.values)

    if error:
        status = FAILED
    elif snapshot.next:
        status = AWAITING_APPROVAL
    elif values.get("sent"):
        status = SENT
    elif mode == "dry_run":
        status = DRY_RUN
    elif values.get("decision") == "discard":
        status = DISCARDED
    else:
        status = NOT_SENT
    digest = values.get("digest")
    _record(app, run_id, status, values, digest, error)
    return RunResult(run_id=run_id, thread_id=thread_id, status=status, digest=digest, values=values, error=error)


def _record(app: AppContext, run_id: int, status: str, values: dict, digest: Digest | None, error: str) -> None:
    with Session(app.engine) as session:
        row = session.get(RunRow, run_id)
        row.status = status
        row.error = error
        row.counts = dict(values.get("counts", {}))
        row.boards = [{"company": s.company, "source": s.source, "fetched": s.fetched, "error": s.error,
                       "elapsed_ms": s.elapsed_ms} for s in values.get("source_reports", [])]
        row.matches = digest.total if digest else 0
        if digest is not None:
            row.digest_subject = digest.subject
            row.digest_html = digest.html
            row.digest_text = digest.text
        row.sent = bool(values.get("sent"))
        if status != AWAITING_APPROVAL:
            row.finished_at = utcnow()
        session.add(row)
        session.commit()


def _run_row(app: AppContext, run_id: int) -> RunRow:
    with Session(app.engine) as session:
        row = session.get(RunRow, run_id)
        if row is None:
            raise KeyError(f"no run {run_id}")
        return row


def load_run(app: AppContext, run_id: int) -> RunResult:
    """A run's latest state from its checkpoint - e.g. a preview still waiting for Send / Discard."""
    row = _run_row(app, run_id)
    values: dict[str, Any] = {}
    if row.thread_id and app.settings.checkpoint_path.exists():
        checkpointer = sqlite_checkpointer(app.settings.checkpoint_path)
        try:
            values = dict(build_graph(checkpointer).get_state({"configurable": {"thread_id": row.thread_id}}).values)
        finally:
            checkpointer.conn.close()
    return RunResult(run_id=row.id, thread_id=row.thread_id, status=row.status, digest=values.get("digest"),
                     values=values, error=row.error)


def list_runs(app: AppContext, search_id: str | None = None, *, limit: int = 50) -> list[RunRow]:
    with Session(app.engine) as session:
        query = select(RunRow).order_by(RunRow.id.desc()).limit(limit)
        if search_id:
            query = query.where(RunRow.search_id == search_id)
        return list(session.exec(query))


def get_run(app: AppContext, run_id: int) -> RunRow:
    return _run_row(app, run_id)
