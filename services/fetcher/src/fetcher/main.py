"""The Fetcher's composition root."""

from fastapi import FastAPI
from pydantic import PositiveFloat, PositiveInt
from pydantic_settings import BaseSettings, SettingsConfigDict


class FetcherSettings(BaseSettings):
    """Environment contract. No credential of any kind is accepted here."""

    model_config = SettingsConfigDict(env_prefix="FETCHER_", frozen=True)

    user_agent: str
    """Identifies the install to the sites it reads (a contact URL is customary)."""
    max_bytes: PositiveInt = 5 * 1024 * 1024
    timeout_seconds: PositiveFloat = 30.0
    max_redirects: PositiveInt = 5
    refused_cidrs: tuple[str, ...] = ()
    """Extra ranges the guard refuses (an install's cluster and service ranges)."""


def create_app(settings: FetcherSettings) -> FastAPI:
    """``POST /v1/fetch``, ``/metrics``, ``/healthz``; no event route."""
    raise NotImplementedError
