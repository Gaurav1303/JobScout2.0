"""Helpers shared by the Streamlit pages."""

from __future__ import annotations

import os
import re
from pathlib import Path

import streamlit as st
from sqlalchemy.engine import Engine

from ..boards.companies.registry import CompanyRegistry
from ..companies import app_registry
from ..context import AppContext
from ..searches import DEFAULT_SEARCH_ID, Search, ensure_default_search, get_search, save_search
from ..settings import AppSettings, config_path, default_data_dir, load_settings, save_settings
from ..store import make_engine

#: Boards that publish no dates; their postings are dated by when JobScout first saw them.
UNDATED_PROVIDERS = frozenset({"jobvite", "rippling_ats", "talentbrew", "goldman_sachs", "google_careers"})


@st.cache_resource(show_spinner=False)
def _engine(db_path: str) -> Engine:
    return make_engine(db_path)


def app() -> AppContext:
    """Fresh settings on every rerun (the LLM and Email pages edit them); one engine per database."""
    settings = load_settings()
    settings.home.mkdir(parents=True, exist_ok=True)
    return AppContext(settings=settings, engine=_engine(str(settings.db_path)), config_path=config_path())


def registry(ctx: AppContext) -> CompanyRegistry:
    return app_registry(ctx.engine)


def current_search(ctx: AppContext) -> Search:
    search_id = st.session_state.get("search_id", DEFAULT_SEARCH_ID)
    return get_search(ctx.engine, search_id) or ensure_default_search(ctx.engine, registry(ctx))


def store_search(ctx: AppContext, search: Search, message: str = "Saved") -> None:
    save_search(ctx.engine, search)
    st.toast(message)


def store_settings(ctx: AppContext, settings: AppSettings, message: str = "Settings saved") -> None:
    path = save_settings(settings, ctx.config_path)
    st.toast(f"{message} to {path}")


def tags(label: str, values: list[str], *, key: str, help: str | None = None, placeholder: str = "Type and press Enter") -> list[str]:
    """A multiselect you can type new entries into."""
    return st.multiselect(label, options=list(values), default=list(values), accept_new_options=True, key=key,
                          help=help, placeholder=placeholder)


def env_status(name: str | None) -> str:
    if not name:
        return "no key needed"
    return f"`{name}` is set" if os.environ.get(name) else f"`{name}` is **not set**"


_ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


def save_secret(name: str, value: str) -> Path:
    """Put ``name=value`` in <data dir>/.env (owner-only) and this process's environment."""
    path = default_data_dir() / ".env"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = path.read_text().splitlines() if path.exists() else []
    lines = [line for line in lines if (m := _ENV_LINE.match(line)) is None or m.group(1) != name]
    lines.append(f"{name}={value}")
    path.write_text("\n".join(lines) + "\n")
    path.chmod(0o600)
    os.environ[name] = value
    return path


def privacy_note() -> None:
    st.caption(
        "🔒 Your resume text is sent to the language model provider you chose in **LLM settings**. "
        "Pick Ollama (or another local server) to keep it on this machine."
    )


def keyword_only_note(ctx: AppContext) -> bool:
    """Show a note and return True when no model judges relevance."""
    if ctx.settings.llm.for_role("relevance_judge") is None:
        st.info("**Keyword-only mode**: no language model is set up, so jobs are matched by title keywords "
                "and get no fit score. Add a model in **LLM settings** for scored, reasoned matches.")
        return True
    return False
