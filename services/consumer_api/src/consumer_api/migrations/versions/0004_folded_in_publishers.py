"""Each other report names its publisher: a stored link becomes ``{"link", "publisher"}``, the publisher its host,
lower-case, without ``www.`` (the rule ``Member.publisher`` follows). A checked link is ``https://<host>/...``, its host
already lower-case, with no user or port."""

from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    op.execute(
        "UPDATE view_stories SET folded_in = ("
        " SELECT jsonb_agg(jsonb_build_object('link', link, 'publisher',"
        r" regexp_replace(lower(substring(link FROM '^https://([^/?#]+)')), '^www\.', '')) ORDER BY place)"
        " FROM jsonb_array_elements_text(folded_in) WITH ORDINALITY AS other(link, place))"
        " WHERE jsonb_typeof(folded_in -> 0) = 'string'"
    )
