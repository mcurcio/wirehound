"""Consumers: a name and a scope, from the credential; never a request parameter."""

from dataclasses import dataclass
from typing import Literal, final

from contracts.ids import ConsumerName

type Scope = Literal["feed", "deliver", "answer"]
"""Which routes a credential opens. M1 serves ``feed`` only; ``deliver`` (M3) and ``answer`` (M4) follow."""


@final
@dataclass(frozen=True, slots=True)
class Consumer:
    name: ConsumerName
    scope: Scope
