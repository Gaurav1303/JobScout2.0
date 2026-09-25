"""The SQLite database: one file under the data directory (``~/.jobscout`` by default)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC
from pathlib import Path

from sqlalchemy import event, inspect, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine, select

from . import models

DB_FILENAME = "jobscout.db"
DEFAULT_USER_ID = 1


def make_engine(path: str | Path) -> Engine:
    """An engine for the database at ``path`` (":memory:" for tests), tables created."""
    url = "sqlite://" if str(path) == ":memory:" else f"sqlite:///{Path(path)}"
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    kwargs: dict = {"connect_args": {"check_same_thread": False, "timeout": 30}}
    if str(path) == ":memory:":
        from sqlalchemy.pool import StaticPool

        kwargs["poolclass"] = StaticPool
    engine = create_engine(url, **kwargs)
    event.listen(engine, "connect", _sqlite_pragmas)
    SQLModel.metadata.create_all(engine)
    _add_missing_columns(engine)
    _ensure_default_user(engine)
    return engine


def _add_missing_columns(engine: Engine) -> None:
    """Bring a database from an older version up to date: ``create_all`` adds tables, not columns.

    New columns always have defaults, so ``ALTER TABLE ... ADD COLUMN`` is enough.
    """
    inspector = inspect(engine)
    with engine.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            existing = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in existing:
                    continue
                kind = column.type.compile(dialect=engine.dialect)
                default = _sql_default(_python_default(table.name, column.name))
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" {kind}{default}'))


def _python_default(table_name: str, column_name: str):
    """The model field's default (or default_factory's value) for a column."""
    for model in _table_models(SQLModel):
        if model.__tablename__ == table_name:
            field = model.model_fields.get(column_name)
            if field is None:
                return None
            return field.default_factory() if field.default_factory is not None else field.default
    return None


def _table_models(base):
    for sub in base.__subclasses__():
        if getattr(sub, "__table__", None) is not None:
            yield sub
        yield from _table_models(sub)


def _sql_default(value) -> str:
    """A constant SQL DEFAULT clause for a Python default."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return f" DEFAULT {int(value)}"
    if isinstance(value, int | float):
        return f" DEFAULT {value}"
    if isinstance(value, list | dict):
        return f" DEFAULT '{json.dumps(value)}'"
    if isinstance(value, str):
        return " DEFAULT '" + value.replace("'", "''") + "'"
    return ""


def _sqlite_pragmas(dbapi_connection, _record) -> None:
    cursor = dbapi_connection.cursor()
    # WAL lets the UI read while the scheduler writes.
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def _ensure_default_user(engine: Engine) -> None:
    with Session(engine) as session:
        if session.get(models.User, DEFAULT_USER_ID) is None:
            session.add(models.User(id=DEFAULT_USER_ID))
            session.commit()


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    """A session that commits on success and rolls back on error."""
    with Session(engine, expire_on_commit=False) as session:
        try:
            yield session
            session.commit()
        except BaseException:
            session.rollback()
            raise


def aware(value):
    """SQLite returns naive datetimes; everything stored is UTC."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


__all__ = ["DB_FILENAME", "DEFAULT_USER_ID", "Session", "aware", "make_engine", "select", "session_scope"]
