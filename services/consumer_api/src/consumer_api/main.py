"""Consumer API's composition root."""

from pathlib import Path

from fastapi import FastAPI
from pydantic import AnyHttpUrl, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class ConsumerApiSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONSUMER_API_", frozen=True)

    database_url: SecretStr
    hop_token: SecretStr
    consumers_file: Path
    """YAML list of ``ConsumerCredential`` (name, scope, password_sha256)."""
    feed_id: str
    feed_title: str = "News"
    public_url: AnyHttpUrl
    """The base URL readers use; the feed's self link is ``<public_url>/feed.atom``."""


def create_app(settings: ConsumerApiSettings) -> FastAPI:
    """Intake route ``StoryChanged``, ``GET /feed.atom``, ``/metrics``, ``/healthz``."""
    raise NotImplementedError
