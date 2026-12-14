"""An index for what is asked of each entry: did its source have a good read after that one."""

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.create_index("ix_reads_source_id_read_id", "reads", ["source_id", "read_id"])
