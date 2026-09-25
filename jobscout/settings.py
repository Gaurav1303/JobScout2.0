"""App settings: config.yaml (LLM, SMTP server, data directory) plus secrets from .env.

Where config.yaml is read from, first match wins: an explicit path, the
``JOBSCOUT_CONFIG`` environment variable, ``./config.yaml``, then
``<data dir>/config.yaml``. The data directory is ``~/.jobscout`` unless
``JOBSCOUT_HOME`` or ``data_dir`` says otherwise. Secrets (API keys, the SMTP
password) never go in config.yaml - only the *names* of the environment
variables that hold them.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .llm.config import LLMSettings

CONFIG_ENV = "JOBSCOUT_CONFIG"
HOME_ENV = "JOBSCOUT_HOME"


def default_data_dir() -> Path:
    return Path(os.environ.get(HOME_ENV) or "~/.jobscout").expanduser()


class SmtpSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    host: str = ""
    #: 587 with STARTTLS, 465 with SSL.
    port: int = 587
    security: Literal["starttls", "ssl", "none"] = "starttls"
    username: str = ""
    #: The From address; defaults to ``username``.
    sender: str = ""
    #: Environment variable holding the password (or a Gmail app password).
    password_env: str = "JOBSCOUT_SMTP_PASSWORD"

    @property
    def configured(self) -> bool:
        return bool(self.host and (self.sender or self.username))

    @property
    def from_address(self) -> str:
        return self.sender or self.username


class AppSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data_dir: Path = Field(default_factory=default_data_dir)
    #: IANA name for schedules ("Asia/Kolkata"); empty means this machine's zone.
    timezone: str = ""
    llm: LLMSettings = Field(default_factory=LLMSettings)
    smtp: SmtpSettings = Field(default_factory=SmtpSettings)

    @property
    def home(self) -> Path:
        return Path(self.data_dir).expanduser()

    @property
    def db_path(self) -> Path:
        return self.home / "jobscout.db"

    @property
    def checkpoint_path(self) -> Path:
        return self.home / "checkpoints.db"

    @property
    def resumes_dir(self) -> Path:
        return self.home / "resumes"


def config_path(explicit: str | Path | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    if os.environ.get(CONFIG_ENV):
        return Path(os.environ[CONFIG_ENV]).expanduser()
    local = Path("config.yaml")
    if local.exists():
        return local
    return default_data_dir() / "config.yaml"


def load_env() -> None:
    """Load secrets from ./.env and <data dir>/.env; the real environment wins."""
    from dotenv import load_dotenv

    load_dotenv(Path(".env"), override=False)
    load_dotenv(default_data_dir() / ".env", override=False)


def load_settings(path: str | Path | None = None) -> AppSettings:
    load_env()
    target = config_path(path)
    if not target.exists():
        return AppSettings()
    data = yaml.safe_load(target.read_text()) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{target} must contain a YAML mapping")
    return AppSettings.model_validate(data)


def save_settings(settings: AppSettings, path: str | Path | None = None) -> Path:
    target = config_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    data = settings.model_dump(mode="json", exclude_none=True)
    if Path(data["data_dir"]).expanduser() == default_data_dir():
        data.pop("data_dir")
    target.write_text(yaml.safe_dump(data, sort_keys=False))
    return target
