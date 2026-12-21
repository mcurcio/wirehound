"""Logins from configuration: a name, a scope and a password hash. Each service names the scopes it serves; the
credentials never reach a domain."""

import hashlib
import hmac
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, final

import yaml
from pydantic import SecretStr, TypeAdapter, ValidationError

from contracts.ids import ConsumerName
from primitives.errors import UnusableFile

_SHA256: Final = re.compile(r"[0-9a-f]{64}")


@final
@dataclass(frozen=True, slots=True)
class Credential:
    name: ConsumerName
    scope: str
    """One of the scopes the service that reads the file serves (``load_logins`` refuses any other)."""
    password_sha256: str
    """Hex SHA-256 of a generated high-entropy password (not a human password)."""

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("a consumer needs a name")
        if not _SHA256.fullmatch(self.password_sha256):
            raise ValueError("password_sha256 is not 64 lower-case hex digits")


class LoginsFileError(UnusableFile):
    """The logins file cannot be used. Never shows a value from it: it could be a password put there by mistake."""


_CREDENTIALS: Final = TypeAdapter(list[Credential])


def load_logins(path: Path, *, scopes: Collection[str]) -> tuple[Credential, ...]:
    """The YAML list at ``path``, each credential's scope one of ``scopes``; raises :class:`LoginsFileError`, so a bad
    file stops the start."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise LoginsFileError(f"{path}: cannot be read: {error.strerror}") from None
    except UnicodeDecodeError:
        raise LoginsFileError(f"{path}: not UTF-8") from None
    try:
        listed = yaml.safe_load(text)
    except Exception as error:  # PyYAML's own, or whatever Python raised at a value that is not what it is written as
        mark = getattr(error, "problem_mark", None)
        raise LoginsFileError(f"{path}: not YAML{f', line {mark.line + 1}' if mark else ''}") from None
    try:
        credentials = tuple(_CREDENTIALS.validate_python(listed, extra="forbid"))
    except ValidationError as error:
        problems = error.errors(include_url=False, include_context=False, include_input=False)
        shown = "; ".join(f"{'.'.join(map(str, each['loc'])) or 'file'}: {each['msg']}" for each in problems)
        raise LoginsFileError(f"{path}: {shown}") from None
    for place, credential in enumerate(credentials):
        if credential.scope not in scopes:
            raise LoginsFileError(f"{path}: {place}.scope: not one of {', '.join(sorted(scopes))}")
    return credentials


class ConfiguredLogins:
    """The credentials of one file, looked up by a Basic login."""

    def __init__(self, credentials: Sequence[Credential]) -> None:
        """Refuses two credentials with one name: which of them a reader means could not be told."""
        if len({credential.name for credential in credentials}) != len(credentials):
            raise LoginsFileError("two consumers have one name")
        self._credentials = tuple(credentials)

    def by_basic(self, username: str, password: SecretStr) -> Credential | None:
        """Compares with every credential, name and password both, whatever matched before: the time taken tells
        neither whether a name exists nor how much of a password was right."""
        name = _digest(username)
        secret = _digest(password.get_secret_value())
        found: Credential | None = None
        for credential in self._credentials:
            same_name = hmac.compare_digest(name, _digest(credential.name))
            same_secret = hmac.compare_digest(secret, credential.password_sha256)
            if same_name & same_secret:
                found = credential
        return found


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
