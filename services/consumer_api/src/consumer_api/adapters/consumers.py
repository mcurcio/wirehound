"""Consumers from configuration: name, scope and a password hash (credentials never reach the domain)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import final

from pydantic import SecretStr

from consumer_api.domain.consumers import Consumer, Scope
from contracts.ids import ConsumerName


@final
@dataclass(frozen=True, slots=True)
class ConsumerCredential:
    name: ConsumerName
    scope: Scope
    password_sha256: str
    """Hex SHA-256 of a generated high-entropy password (not a human password)."""


class ConfiguredConsumers:
    """Satisfies ``consumer_api.ports.ConsumerDirectory``."""

    def __init__(self, credentials: Sequence[ConsumerCredential]) -> None:
        raise NotImplementedError

    def by_basic(self, username: str, password: SecretStr) -> Consumer | None:
        raise NotImplementedError
