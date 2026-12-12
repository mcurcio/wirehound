"""Story desk's composition root, and the store eval's (``store-eval``): both build the one placing core
(``app.placing.Placing``) from the same settings."""

from pathlib import Path
from typing import Self

from fastapi import FastAPI
from pydantic import AnyHttpUrl, Field, PositiveFloat, PositiveInt, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from events.intake import HopToken
from models.openai_compatible import OpenAICompatibleModels
from observability.tracing import TracingSettings
from persistence.ports import UnitOfWork
from sameness.version import JudgeVersion, VersionFingerprint
from story_desk.ports import StoryDeskScope


class JudgementSettings(BaseSettings):
    """What placing needs besides a database: all that ``store-eval`` reads beside its scratch store."""

    # An empty variable counts as one that is not set: that is how a compose file passes on what nobody has set.
    model_config = SettingsConfigDict(env_prefix="STORY_DESK_", frozen=True, env_ignore_empty=True)

    model_base_url: AnyHttpUrl
    """Of any endpoint that speaks OpenAI's API, up to and with its ``/v1``."""
    model_api_key: SecretStr
    judge_model: str
    embed_model: str
    model_timeout_seconds: PositiveFloat = 30.0
    candidate_limit: PositiveInt = 5
    """At most this many stories by meaning, and as many more sharing a subject (``FinderSettings.limit``)."""
    max_distance: PositiveFloat = 0.35
    """Cosine distance: a story farther away than this is not offered by meaning."""
    example_limit: int = Field(default=4, ge=0)
    """At most this many graded pairs shown to the judge, the nearest first."""
    judge_bundle: Path | None = None
    """The directory of the judge version's bundle; with it, ``judge_version`` names that version."""
    judge_version: VersionFingerprint | None = None
    """The fingerprint the install names: a bundle of another one stops the start."""

    @model_validator(mode="after")
    def _bundle_named(self) -> Self:
        """Both of ``judge_bundle`` and ``judge_version``, or neither (the shipped default); ``ValueError``
        ``STORY_DESK_JUDGE_BUNDLE and STORY_DESK_JUDGE_VERSION go together`` otherwise."""
        raise NotImplementedError

    def models(self, tracing: TracingSettings) -> OpenAICompatibleModels:
        raise NotImplementedError

    def version(self) -> JudgeVersion:
        """The judge version in force: the bundle in ``judge_bundle`` read with ``named=judge_version``, or the shipped
        default (``sameness.files.default_bundle`` named ``DEFAULT_VERSION``). Raises ``primitives.errors.UnusableFile``
        naming the directory and the ``BundleRefusal`` (kind, detail, and the computed fingerprint when there is one):
        the start stops."""
        raise NotImplementedError


class StoryDeskSettings(JudgementSettings):
    database_url: SecretStr
    hop_token: HopToken
    waiting_max_attempts: PositiveInt = 5


class StoreEvalSettings(JudgementSettings):
    """``store-eval``'s: Story desk's judgement settings and a scratch store of its own, never a desk's."""

    store_eval_database_url: SecretStr = Field(alias="STORE_EVAL_DATABASE_URL")
    """Its own name, not Story desk's: no setting meant for a desk can point the store eval at that desk's records."""


class OtherEmbeddingModel(Exception):
    """The held vectors are from another model than the configured one, and vectors of two cannot be compared."""


async def check_embedding_model(units: UnitOfWork[StoryDeskScope], configured: str) -> None:
    """Raises :class:`OtherEmbeddingModel` naming both models and the way out (set it back, or empty
    ``story_vectors``: then no item joins a story placed before)."""
    raise NotImplementedError


def create_app(settings: StoryDeskSettings) -> FastAPI:
    """Intake routes ``ItemSeen``, ``ItemEvidence``, ``/metrics``, ``/healthz``. Before the app is built:
    ``settings.version()`` and ``sameness.files.mechanics()`` (an ``UnusableFile`` stops the start). In its lifespan:
    the embedding-model check, then ``app.versions.take_up``; at shutdown the models are closed and the traces sent."""
    raise NotImplementedError


def store_eval(settings: StoreEvalSettings) -> str:
    """Migrate the scratch store, run every shipped seed case through ``app.store_eval.measure`` and answer
    ``app.store_report.report``. Raises ``app.store_eval.StoreNotEmpty``, ``primitives.errors.UnusableFile`` and
    ``primitives.errors.Unavailable`` for the launcher to tell in one line."""
    raise NotImplementedError


def bundle_fingerprint(directory: Path) -> str:
    """The fingerprint of the bundle in ``directory`` (``sameness.bundle.parse_bundle``), for an operator to name in
    ``STORY_DESK_JUDGE_VERSION``. Raises ``primitives.errors.UnusableFile`` naming the directory and the refusal."""
    raise NotImplementedError
