"""Consumers from configuration: name, scope and a password hash (credentials never reach the domain)."""

import hashlib
import hmac
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, final

import yaml
from pydantic import SecretStr, TypeAdapter, ValidationError

from consumer_api.domain.consumers import Consumer, Scope
from contracts.ids import ConsumerName
from primitives.errors import UnusableFile

_SHA256: Final = re.compile(r"[0-9a-f]{64}")


@final
@dataclass(frozen=True, slots=True)
class ConsumerCredential:
    name: ConsumerName
    scope: Scope
    password_sha256: str
    """Hex SHA-256 of a generated high-entropy password (not a human password)."""

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("a consumer needs a name")
        if not _SHA256.fullmatch(self.password_sha256):
            raise ValueError("password_sha256 is not 64 lower-case hex digits")


class ConsumersFileError(UnusableFile):
    """The consumers file cannot be used. Never shows a value from it: it could be a password put there by mistake."""


_CREDENTIALS: Final = TypeAdapter(list[ConsumerCredential])


def load_consumers(path: Path) -> tuple[ConsumerCredential, ...]:
    """The YAML list at ``path``; raises :class:`ConsumersFileError`, so a bad file stops the start."""
    try:
        listed = yaml.safe_load(path.read_text(encoding="utf-8"))
        return tuple(_CREDENTIALS.validate_python(listed, extra="forbid"))
    except OSError as error:
        raise ConsumersFileError(f"{path}: cannot be read: {error.strerror}") from None
    except UnicodeDecodeError:
        raise ConsumersFileError(f"{path}: not UTF-8") from None
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        raise ConsumersFileError(f"{path}: not YAML{f', line {mark.line + 1}' if mark else ''}") from None
    except ValidationError as error:
        problems = error.errors(include_url=False, include_context=False, include_input=False)
        shown = "; ".join(f"{'.'.join(map(str, each['loc'])) or 'file'}: {each['msg']}" for each in problems)
        raise ConsumersFileError(f"{path}: {shown}") from None
    except ValueError:  # PyYAML's own, for what is written like a date and is none; the ones above are kinds of it
        raise ConsumersFileError(f"{path}: a value is written like a date or a number, and is neither") from None


class ConfiguredConsumers:
    """Satisfies ``consumer_api.ports.ConsumerDirectory``."""

    def __init__(self, credentials: Sequence[ConsumerCredential]) -> None:
        """Refuses two credentials with one name: which of them a reader means could not be told."""
        if len({credential.name for credential in credentials}) != len(credentials):
            raise ConsumersFileError("two consumers have one name")
        self._credentials = tuple(credentials)

    def by_basic(self, username: str, password: SecretStr) -> Consumer | None:
        """Compares with every credential, name and password both, whatever matched before: the time taken tells
        neither whether a name exists nor how much of a password was right."""
        name = _digest(username)
        secret = _digest(password.get_secret_value())
        found: Consumer | None = None
        for credential in self._credentials:
            same_name = hmac.compare_digest(name, _digest(credential.name))
            same_secret = hmac.compare_digest(secret, credential.password_sha256)
            if same_name & same_secret:
                found = Consumer(name=credential.name, scope=credential.scope)
        return found


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
