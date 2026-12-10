"""The checked link: the only link form an item, a story's lead or a feed entry may carry."""

from typing import Final, Literal, final

from pydantic import GetCoreSchemaHandler
from pydantic_core import CoreSchema, core_schema

from checked_line._witness import Witness
from primitives.result import Result

MAX_LINK_LENGTH: Final = 2048

type LinkRefusal = Literal["not-https", "credentials-or-port", "not-public-host", "bad-characters", "too-long"]


@final
class CheckedLink(str):
    """An ``https`` URL to a public host, tracking parameters stripped, normalised. Only ``check_link`` builds one.

    The normalised form is identity: ``ItemId`` is a hash of it, so normalisation changes are breaking changes.
    """

    __slots__ = ()

    def __new__(cls, value: str, witness: Witness) -> "CheckedLink":
        raise NotImplementedError

    @classmethod
    def __get_pydantic_core_schema__(cls, source: type[object], handler: GetCoreSchemaHandler) -> CoreSchema:
        """Validate a JSON string by running :func:`check_link` again; serialise as the string."""
        return core_schema.no_info_after_validator_function(_revalidate, core_schema.str_schema())


def check_link(raw: str) -> Result[CheckedLink, LinkRefusal]:
    """Strip tracking parameters (``utm_*``, ``fbclid``, ``gclid``, ``ref``), normalise, then check.

    ``not-https`` any other scheme (``http`` is refused, never upgraded); ``credentials-or-port`` user info or an
    explicit port; ``not-public-host`` an IP literal, ``localhost`` or a single-label or reserved name (no DNS: that
    is the Fetcher's guard); ``bad-characters`` whitespace or control characters; ``too-long`` over
    :data:`MAX_LINK_LENGTH`. Pure; no I/O.
    """
    raise NotImplementedError


def _revalidate(value: str) -> CheckedLink:
    """Pydantic's after-validator: ``check_link`` on the decoded string; a refusal raises ``ValueError``."""
    raise NotImplementedError
