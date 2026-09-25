"""Load, save and (re)build the user's profile from their resume."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from ..llm import LLM
from ..store.db import DEFAULT_USER_ID, aware
from ..store.models import ProfileRow, utcnow
from .extract import extract_profile
from .parse import read_resume
from .schema import Profile


@dataclass
class StoredProfile:
    profile: Profile
    resume_path: str
    resume_hash: str
    resume_text: str
    updated_at: datetime


@dataclass
class IngestResult:
    stored: StoredProfile
    #: False when the resume was unchanged and the saved (possibly edited) profile was kept.
    extracted: bool
    method: str = ""
    warning: str = ""


def load_profile(engine: Engine, user_id: int = DEFAULT_USER_ID) -> StoredProfile | None:
    with Session(engine) as session:
        row = session.exec(select(ProfileRow).where(ProfileRow.user_id == user_id)).first()
        if row is None:
            return None
        return StoredProfile(
            profile=Profile.model_validate(row.profile_json or {}),
            resume_path=row.resume_path,
            resume_hash=row.resume_hash,
            resume_text=row.resume_text,
            updated_at=aware(row.updated_at),
        )


def save_profile(
    engine: Engine,
    profile: Profile,
    *,
    resume_path: str | None = None,
    resume_hash: str | None = None,
    resume_text: str | None = None,
    user_id: int = DEFAULT_USER_ID,
) -> StoredProfile:
    """Save the profile; resume fields left as None keep their saved values."""
    with Session(engine, expire_on_commit=False) as session:
        row = session.exec(select(ProfileRow).where(ProfileRow.user_id == user_id)).first()
        if row is None:
            row = ProfileRow(user_id=user_id)
        row.profile_json = profile.model_dump(mode="json")
        if resume_path is not None:
            row.resume_path = resume_path
        if resume_hash is not None:
            row.resume_hash = resume_hash
        if resume_text is not None:
            row.resume_text = resume_text
        row.updated_at = utcnow()
        session.add(row)
        session.commit()
    stored = load_profile(engine, user_id)
    assert stored is not None
    return stored


def ingest_resume(
    path: str | Path,
    *,
    engine: Engine,
    resumes_dir: str | Path,
    llm: LLM | None,
    force: bool = False,
    user_id: int = DEFAULT_USER_ID,
) -> IngestResult:
    """Read a resume and build the profile from it.

    An unchanged resume (same hash) keeps the saved profile, with the user's
    edits, unless ``force`` asks to extract again.
    """
    text, digest = read_resume(path)
    existing = load_profile(engine, user_id)
    if existing is not None and existing.resume_hash == digest and not force:
        return IngestResult(existing, extracted=False)

    extraction = extract_profile(text, llm)
    copy = _keep_copy(Path(path), Path(resumes_dir), digest)
    stored = save_profile(engine, extraction.profile, resume_path=str(copy), resume_hash=digest,
                          resume_text=text, user_id=user_id)
    return IngestResult(stored, extracted=True, method=extraction.method, warning=extraction.warning)


def _keep_copy(source: Path, resumes_dir: Path, digest: str) -> Path:
    resumes_dir.mkdir(parents=True, exist_ok=True)
    target = resumes_dir / f"{digest[:12]}{source.suffix.lower()}"
    if source.resolve() != target.resolve():
        shutil.copyfile(source, target)
    return target
