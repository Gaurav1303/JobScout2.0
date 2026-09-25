"""The company registry the app uses: bundled boards, then the user's own additions.

Order of precedence (later wins for the same company): the bundled
``known_boards.yaml``, a ``JOBSCOUT_COMPANIES_FILE`` overrides file if set, then
companies added in the app (the ``company_override`` table).
"""

from __future__ import annotations

from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from .boards.companies.registry import CompanyRegistry, RegistryEntry, load_registry
from .boards.models import CompanySource
from .store.models import CompanyOverride


def app_registry(engine: Engine | None = None, overrides_file: str | None = None) -> CompanyRegistry:
    registry = load_registry(overrides_file)
    if engine is not None:
        with Session(engine) as session:
            rows = list(session.exec(select(CompanyOverride)))
        if rows:
            registry.merge(CompanyRegistry(entries=[_entry(row) for row in rows]))
    return registry


def _entry(row: CompanyOverride) -> RegistryEntry:
    return RegistryEntry(
        name=row.name,
        aliases=tuple(row.aliases or ()),
        sources=tuple(CompanySource(provider=s["provider"], config=dict(s.get("config") or {})) for s in row.sources or []),
        note=row.note,
    )


def save_company(
    engine: Engine,
    name: str,
    sources: list[CompanySource],
    *,
    aliases: list[str] | None = None,
    note: str = "",
    careers_url: str = "",
) -> None:
    with Session(engine) as session:
        row = session.exec(select(CompanyOverride).where(CompanyOverride.name == name)).first() or CompanyOverride(name=name)
        row.aliases = list(aliases or [])
        row.sources = [{"provider": s.provider, "config": dict(s.config)} for s in sources]
        row.note = note
        row.careers_url = careers_url
        session.add(row)
        session.commit()


def delete_company(engine: Engine, name: str) -> None:
    with Session(engine) as session:
        row = session.exec(select(CompanyOverride).where(CompanyOverride.name == name)).first()
        if row is not None:
            session.delete(row)
            session.commit()


def user_companies(engine: Engine) -> list[CompanyOverride]:
    with Session(engine) as session:
        return list(session.exec(select(CompanyOverride).order_by(CompanyOverride.name)))
