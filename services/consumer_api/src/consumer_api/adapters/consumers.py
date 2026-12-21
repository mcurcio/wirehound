"""Consumers from configuration (``logins``): name, scope and a password hash (credentials never reach the domain)."""

from collections.abc import Sequence
from pathlib import Path
from typing import Final, cast, get_args

from pydantic import SecretStr

from consumer_api.domain.consumers import Consumer, Scope
from logins import ConfiguredLogins, Credential, LoginsFileError, load_logins

ConsumerCredential = Credential
ConsumersFileError = LoginsFileError

SCOPES: Final[frozenset[str]] = frozenset(get_args(Scope.__value__))


def load_consumers(path: Path) -> tuple[Credential, ...]:
    """The YAML list at ``path`` (``logins.load_logins`` over Consumer API's scopes); raises
    :class:`ConsumersFileError`, so a bad file stops the start."""
    return load_logins(path, scopes=SCOPES)


class ConfiguredConsumers:
    """Satisfies ``consumer_api.ports.ConsumerDirectory``."""

    def __init__(self, credentials: Sequence[Credential]) -> None:
        """Refuses two credentials with one name, and a scope Consumer API does not serve."""
        if any(credential.scope not in SCOPES for credential in credentials):
            raise ConsumersFileError("a consumer has a scope Consumer API does not serve")
        self._logins = ConfiguredLogins(credentials)

    def by_basic(self, username: str, password: SecretStr) -> Consumer | None:
        """``logins.ConfiguredLogins.by_basic``: every credential compared, in constant time."""
        found = self._logins.by_basic(username, password)
        return None if found is None else Consumer(name=found.name, scope=cast("Scope", found.scope))
