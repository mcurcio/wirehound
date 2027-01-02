"""A placement says when its report joined a very near story without the judge: ``placements.joined_within``, the
distance in force then. Of every placement before this revision the judge was asked: ``NULL``."""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.add_column("placements", sa.Column("joined_within", sa.Float(), nullable=True))
