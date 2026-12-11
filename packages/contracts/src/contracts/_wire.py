"""The one model configuration every wire record uses: frozen, camelCase on the wire, open to unknown fields."""

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class WireModel(BaseModel):
    """Base of every contract record, nested ones included.

    **A field this version does not know is ignored on read**, so a sender one release ahead is understood: refused, its
    good events would go to the dead-letter topic for as long as a deploy rolls. The other half of the rule is the
    sender's: **a field added later is optional, with a default** that means "an older sender did not say"; any other
    change is a new event type. In our own code a misspelt field is still an error: mypy's ``init_forbid_extra``."""

    model_config = ConfigDict(
        frozen=True,
        extra="ignore",
        alias_generator=to_camel,
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
    )
