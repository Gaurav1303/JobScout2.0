"""Saved searches: filters, companies, schedule and recipient.

The schema allows several per user; the app starts with one, ``default``.
A new search selects every company the bundled registry can fetch.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from .boards.companies.registry import CompanyRegistry
from .criteria import SearchSettings
from .store.db import DEFAULT_USER_ID
from .store.models import SearchRow, utcnow

DEFAULT_SEARCH_ID = "default"


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = DEFAULT_SEARCH_ID
    name: str = "My job search"
    companies: list[str] = Field(default_factory=list)
    settings: SearchSettings = Field(default_factory=SearchSettings)
    window_hours: float = Field(24.0, gt=0, le=24 * 60)
    #: Five-field cron in the user's time zone ("45 8 * * *" = daily 8:45). Empty: no schedule.
    schedule: str = ""
    email_to: str = ""
    #: Send a short "nothing new, and why" email on days with no matches.
    email_on_empty: bool = True
    active: bool = True


def covered_companies(registry: CompanyRegistry) -> list[str]:
    return sorted((e.name for e in registry.entries if e.resolved), key=str.lower)


def new_search(registry: CompanyRegistry, **fields) -> Search:
    fields.setdefault("companies", covered_companies(registry))
    return Search(**fields)


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or DEFAULT_SEARCH_ID


def _to_model(row: SearchRow) -> Search:
    return Search(
        id=row.id,
        name=row.name,
        companies=list(row.companies or []),
        settings=SearchSettings.model_validate(row.criteria_json or {}),
        window_hours=row.window_hours,
        schedule=row.schedule,
        email_to=row.email_to,
        email_on_empty=row.email_on_empty,
        active=row.active,
    )


def get_search(engine: Engine, search_id: str = DEFAULT_SEARCH_ID) -> Search | None:
    with Session(engine) as session:
        row = session.get(SearchRow, search_id)
        return _to_model(row) if row is not None else None


def list_searches(engine: Engine, *, active_only: bool = False, user_id: int = DEFAULT_USER_ID) -> list[Search]:
    with Session(engine) as session:
        query = select(SearchRow).where(SearchRow.user_id == user_id)
        if active_only:
            query = query.where(SearchRow.active == True)  # noqa: E712 - SQL expression
        return [_to_model(row) for row in session.exec(query.order_by(SearchRow.created_at))]


def save_search(engine: Engine, search: Search, *, user_id: int = DEFAULT_USER_ID) -> Search:
    with Session(engine) as session:
        row = session.get(SearchRow, search.id) or SearchRow(id=search.id, user_id=user_id)
        row.name = search.name
        row.companies = list(search.companies)
        row.criteria_json = search.settings.model_dump(mode="json")
        row.window_hours = search.window_hours
        row.schedule = search.schedule
        row.email_to = search.email_to
        row.email_on_empty = search.email_on_empty
        row.active = search.active
        row.updated_at = utcnow()
        session.add(row)
        session.commit()
    return search


def delete_search(engine: Engine, search_id: str) -> None:
    with Session(engine) as session:
        row = session.get(SearchRow, search_id)
        if row is not None:
            session.delete(row)
            session.commit()


def search_from_yaml(data: dict, *, search_id: str = DEFAULT_SEARCH_ID) -> Search:
    """A search from YAML: JobScout 2.0's own export, or FaangScout 1.0's scout.yaml.

    1.0 keys: role, hours, location, experience (years, or {years, sde}),
    companies, include_undated, limit. As in 1.0, an experience setting
    also accepts titles at SDE-2 on their company's ladder unless it says otherwise.
    """
    if "settings" in data:
        return Search.model_validate({**data, "id": data.get("id") or search_id})
    companies = data.get("companies") or []
    if isinstance(companies, str):
        companies = [c.strip() for c in companies.split(",")]
    experience = data.get("experience")
    years, sde = None, None
    if isinstance(experience, dict):
        years, sde = experience.get("years"), experience.get("sde", 2)
    elif experience is not None:
        years, sde = float(experience), 2
    settings = SearchSettings(
        roles=[data["role"]] if data.get("role") else [],
        locations=[data["location"]] if data.get("location") else [],
        years_experience=years,
        sde_level=sde,
        include_undated=bool(data.get("include_undated", False)),
        max_results=int(data.get("limit") or 50),
    )
    return Search(id=search_id, name=data.get("name") or "Imported from scout.yaml",
                  companies=list(dict.fromkeys(str(c).strip() for c in companies if str(c).strip())),
                  settings=settings, window_hours=float(data.get("hours", 24)))


def ensure_default_search(engine: Engine, registry: CompanyRegistry) -> Search:
    """The default search, created (every covered company selected) on first use."""
    existing = get_search(engine, DEFAULT_SEARCH_ID)
    if existing is not None:
        return existing
    return save_search(engine, new_search(registry, id=DEFAULT_SEARCH_ID))
