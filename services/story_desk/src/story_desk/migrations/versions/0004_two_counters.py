"""A story counts its records apart from what it tells (``StoryChanged.revision`` and ``version``): ``revision`` and
``told_at`` are added. A story held before was told at its version (milliseconds of the clock), and that is its
revision too. Its pictures stay, as the first members' fold: the lead's preview picture."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    op.add_column("stories", sa.Column("revision", sa.BigInteger(), nullable=True))
    op.add_column("stories", sa.Column("told_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE stories SET revision = version, told_at = to_timestamp(version / 1000.0)")
    op.alter_column("stories", "revision", nullable=False)
    op.alter_column("stories", "told_at", nullable=False)
