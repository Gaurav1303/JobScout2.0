"""SQLite tables (docs/BLUEPRINT.md section 8).

One local user for now, but every per-user table carries ``user_id`` so
several users can come later without rewriting the schema. JSON columns hold
Pydantic dumps (profile, criteria) that the app validates on the way out.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(UTC)


class User(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str = ""
    email: str = ""


class ProfileRow(SQLModel, table=True):
    __tablename__ = "profile"

    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    resume_path: str = ""
    resume_hash: str = ""
    resume_text: str = ""
    #: ``profile.schema.Profile`` as edited by the user.
    profile_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    updated_at: datetime = Field(default_factory=utcnow)


class SearchRow(SQLModel, table=True):
    __tablename__ = "search"

    id: str = Field(primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    name: str = ""
    #: ``criteria.SearchSettings`` - roles, locations, window, experience, keywords, ...
    criteria_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    companies: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    window_hours: float = 24.0
    #: Five-field cron expression in the user's local time, e.g. "0 9 * * *".
    schedule: str = ""
    email_to: str = ""
    email_on_empty: bool = True
    active: bool = True
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class CompanyOverride(SQLModel, table=True):
    """A user-added company, or a fixed board config, merged over the bundled registry."""

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    aliases: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    #: ``[{provider, config}]``, the registry YAML's shape.
    sources: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    note: str = ""
    careers_url: str = ""
    created_at: datetime = Field(default_factory=utcnow)


class SeenJob(SQLModel, table=True):
    """A posting already emailed for a search, so it is never sent twice."""

    search_id: str = Field(primary_key=True)
    job_key: str = Field(primary_key=True)
    sent_at: datetime = Field(default_factory=utcnow)


class FirstSeenBoard(SQLModel, table=True):
    """When a date-less board was first tracked; its backlog then stays undated."""

    board_key: str = Field(primary_key=True)
    tracked_since: datetime = Field(default_factory=utcnow)


class FirstSeen(SQLModel, table=True):
    """When a posting on a date-less board first appeared. ``first_seen`` None = backlog."""

    board_key: str = Field(primary_key=True)
    job_key: str = Field(primary_key=True)
    first_seen: datetime | None = None
    last_seen: datetime = Field(default_factory=utcnow)


class RunRow(SQLModel, table=True):
    __tablename__ = "run"

    id: int | None = Field(default=None, primary_key=True)
    search_id: str = Field(index=True)
    #: The LangGraph thread the run's checkpoints live under.
    thread_id: str = ""
    mode: str = "send"
    status: str = "running"
    error: str = ""
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    #: Jobs remaining after each stage: {"fetched": 812, "in_window": 40, ...}.
    counts: dict[str, int] = Field(default_factory=dict, sa_column=Column(JSON))
    #: Every board's outcome: [{company, source, fetched, error, elapsed_ms}] - for health reporting.
    boards: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    matches: int = 0
    digest_subject: str = ""
    digest_html: str = ""
    digest_text: str = ""
    sent: bool = False


class LlmCacheRow(SQLModel, table=True):
    __tablename__ = "llm_cache"

    key: str = Field(primary_key=True)
    task: str = Field(default="", index=True)
    value_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow)
