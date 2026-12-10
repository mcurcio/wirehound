"""Sourcing's composition root: settings from the environment, the app, nothing computed here."""

from pathlib import Path

from fastapi import FastAPI
from pydantic import AnyHttpUrl, PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class SourcingSettings(BaseSettings):
    """Environment contract (documented in D1). Every value required unless defaulted; a missing one stops the start."""

    model_config = SettingsConfigDict(env_prefix="SOURCING_", frozen=True)

    database_url: SecretStr
    hop_token: SecretStr
    fetcher_url: AnyHttpUrl
    source_list: Path
    fetch_timeout_seconds: float = 45.0
    waiting_max_attempts: PositiveInt = 5


def create_app(settings: SourcingSettings) -> FastAPI:
    """Load and check the source list (a bad entry stops the start); wire the intake routes ``Tick``, ``ReadDue``,
    ``FetchDue`` (and ``ReplayRequested``, S4), ``/metrics`` and ``/healthz``."""
    raise NotImplementedError
