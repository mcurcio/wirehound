"""Story desk's composition root."""

from fastapi import FastAPI
from pydantic import PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class StoryDeskSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="STORY_DESK_", frozen=True)

    database_url: SecretStr
    hop_token: SecretStr
    waiting_max_attempts: PositiveInt = 5
    # S2 adds, all required: model_base_url, model_api_key, judge_model, embed_model, nearest_k, max_distance.


def create_app(settings: StoryDeskSettings) -> FastAPI:
    """Intake routes ``ItemSeen``, ``ItemEvidence`` (and ``ReplayRequested``, S4), ``/metrics``, ``/healthz``."""
    raise NotImplementedError
