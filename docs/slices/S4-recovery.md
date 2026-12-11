# S4 · Recover from a backup

**Delivers:** an install whose databases were lost comes back from its backup, without repeating a story, by a procedure
that a test runs. And stored replies clean up after themselves, so that nobody has to remember a command.

**After:** S2 and S3 (it edits files of both). **Beside:** D1.

There is no replay protocol: no request, no topic, no service that answers with its current state. Kafka already holds
the recent events, and reading them again under a new group name is a feature it has. What makes that safe is in the
contracts: a story's id comes from what founded it, a version follows the clock, and every event is applied by natural
key or by version.

## Owns

`packages/persistence/**`, each service's `main.py`, settings and one new revision, `src/launcher/**`,
`tests/test_launcher.py`, the group names and reply settings in `compose.yaml`, `tests/e2e/test_recovery.py`,
`docs/operations.md` §Recover from a backup (that one section; D1 owns the rest).

## The procedure

1. Stop the apps and the hops. Leave Kafka alone: it holds what the backup misses.
2. Restore **all** the databases from the same backup. They refer to each other's records, so never one alone.
3. Give Story desk's and the Consumer API's hops new group names (`KAFKA_GROUP`), so that they read from the oldest event
   Kafka still has. Sourcing's hop keeps its name: old reads would only fetch today's pages again.
4. Start everything.

| What comes back | How |
|---|---|
| Items and stories older than the backup | the backup |
| Items seen since the backup | from `items`, placed again |
| The feed since the backup | from `stories` |
| Items the sources still list | Sourcing sees them as first seen and sends them again; what is held changes nothing |

## Frozen signatures

```python
# persistence.sqlalchemy.repositories
class SqlStoredReplies: def __init__(self, session: AsyncSession, tables: SharedTables, *, keep: timedelta) -> None
    # `put` also deletes up to ten replies stored longer ago than `keep`, the oldest first, skipping locked rows
# each service with a database, in its settings
stored_replies_days: PositiveInt = 15       # has to exceed retention.ms and segment.ms together (14 days by default)
# compose.yaml: KAFKA_GROUP: ${STORY_DESK_GROUP:-story-desk}, ${CONSUMER_API_GROUP:-consumer-api}
# deleted: `<cli> prune-replies`, persistence.sqlalchemy.pruning
```

`stored_replies` gets an index on `created_at`, in a revision per service. Ten at a time is more than one event adds, so
the table shrinks to its keep time and stays there.

## Green when

1. `test_recovery.py`: take a backup, let more items arrive, note the feed, replace the databases by the backup, follow
   the procedure. The feed then holds the same stories under the same ids, none twice, and a story that changes
   afterwards changes in the feed (its version is above what the view holds).
2. A reply older than the setting goes when new ones are stored; a younger one stays; two transactions storing at once
   do not wait for each other.
3. `ruff`, `mypy`, `lint-imports`, `pytest -n 4` on the owned paths.

Mutation probes: found stories under a fresh id (1 goes red: stories twice); count versions from the held one alone (1:
the change does not arrive).

## What it costs

- What is older than Kafka's retention and newer than the backup is gone, except what the sources still list.
- Placing again asks the model again, for at most the retention's items, and it may group a few otherwise.
- Sourcing counts revisions on from the backup. A page that changed between the backup and the loss, and again later, can
  have its next change taken for one already held: that one change is missed.
- An event that comes back after its reply was deleted is handled anew, so the keep time has to exceed Kafka's.

## Land

`git add -A -- <owned paths> && git commit -m 'feat: recover from a backup' -- <owned paths>`
