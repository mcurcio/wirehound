"""Sameness: stories as the judge describes them, their subjects, the placement log, the judge versions, the finder's
and the reading-vectors' projections, and when the models last answered. Redone over PR 2's ``0002_meaning`` (never
released): no S1 story has a description, so ``members`` and ``stories`` are emptied and every held item is placed
again on its next event. The columns are ``story_desk.adapters.tables``'s; ``tests/test_migrations.py`` holds the two
together.

The extension has to be there already unless the login may create one: pgvector lets only a superuser."""

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    """``CREATE EXTENSION IF NOT EXISTS vector``; ``DELETE FROM members``, ``DELETE FROM stories``; ``stories`` gains
    ``summary``, ``description``, ``lead_reading`` (all not null, ``jsonb``); then ``subjects``, ``subject_aliases``,
    ``story_subjects``, ``judge_versions``, ``versions_in_force``, ``placements``, ``story_vectors``,
    ``reading_vectors``, ``model_answers``, each with the four audit columns."""
    raise NotImplementedError


def downgrade() -> None:
    raise NotImplementedError
