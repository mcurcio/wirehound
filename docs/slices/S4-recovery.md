# S4 · Recover from a backup

**Delivers:** an install whose databases were lost comes back from its backup, without repeating a story, by a procedure
that a test runs. And stored replies clean up after themselves, so that nobody has to remember a command.

**After:** S2 and S3 (it edits files of both). **Beside:** D1.

There is no replay protocol: no request, no topic, no service that answers with its current state. Kafka already holds
the recent events, and reading them again under a new group name is a feature it has. A version follows the clock, and
every event is applied by natural key or by version, so reading one again is safe.

**What was told is read back, not decided again.** Reading `items` again would not give the same stories: two items with
the same news are on different partitions, the one handled first founds the story, and its id is that item's. With a
perfect judge, a third of such stories still came back under the other id in a simulation, and stood in the feed twice.
`stories` holds what was decided: each story with its id, its words and its members, each member with its revision. So
Story desk first reads `stories`, its own output, to the end, and only then `items`. An item it finds in a story is not
placed again; only what was in no story yet is judged.

## Owns

`packages/persistence/**`, each service's `main.py`, settings and one new revision, Story desk's handlers, ports and
repositories, `src/launcher/**`, `tests/test_launcher.py`, the group names, Story desk's input topic and the reply
settings in `compose.yaml`, `tests/e2e/test_recovery.py`,
`docs/operations.md` §Recover from a backup (that one section; D1 owns the rest).

## The procedure

1. Stop the apps and the hops. Leave Kafka alone: it holds what the backup misses.
2. Restore **all** the databases from the same backup. They refer to each other's records, so never one alone.
3. Start Story desk and its hop alone, the hop on `stories` in place of `items`, under a new group name (`KAFKA_GROUP`),
   so that it reads from the oldest event Kafka still has. Wait until that group has nothing left to read (`LAG` 0 in
   `kafka-consumer-groups.sh --describe`), then stop the hop.
4. Put the hop back on `items`, under another new group name, and give the Consumer API's hop a new one too. Sourcing's
   hop keeps its name: old reads would only fetch today's pages again.
5. Start everything.

| What comes back | How |
|---|---|
| Items and stories older than the backup | the backup |
| Stories told since the backup | from `stories`, as they were told: ids, words, members |
| Items seen since the backup | from `items`; the ones in no story yet are placed |
| What new items are compared with | from `items`: the lead of a story read back gives that story its vector (`CandidateFinder.recorded`), without a judge. Also when its evidence is already held |
| The feed since the backup | from `stories` |
| Items the sources still list | Sourcing sees them as first seen and sends them again; what is held changes nothing |

## Frozen signatures

```python
# persistence.sqlalchemy.repositories
class SqlStoredReplies: def __init__(self, session: AsyncSession, tables: SharedTables, *, keep: timedelta) -> None
    # `put` also deletes up to ten replies stored longer ago than `keep`, the oldest first, skipping locked rows
# each service with a database, in its settings
stored_replies_days: PositiveInt = 15       # has to exceed retention.ms and segment.ms together (14 days by default)
# story_desk.ports.StoryRepository (beside S2's story_of_item, get, readings and save(story, *, over))
async def take_back(self, told: StoryChanged) -> UpsertResult       # added: kept as told, unless a newer version is held
# story_desk.app.handlers.StoryToldHandler: routes StoryChanged to `take_back`; emits nothing                    # added
# compose.yaml: KAFKA_GROUP: ${STORY_DESK_GROUP:-story-desk}, ${CONSUMER_API_GROUP:-consumer-api}
#   the Story desk hop's HOP_INPUT_TOPICS: ${STORY_DESK_TOPICS:-items}
# deleted: `<cli> prune-replies`, persistence.sqlalchemy.pruning
```

**To settle before this slice starts.** S2 changed what a story is, and this page has not caught up. A story now
holds the judge's description of it, its subjects and its lead's reading (`story_desk.domain.story.Story`), and every
decision is a placement record (`story_desk.ports.PlacementLog`). `StoryChanged` carries none of these: `as_event` keeps
them inside Story desk. So `take_back(told)` cannot make a `Story` from the event alone, and the placement records and
subjects written since the backup are in no topic. Either the event carries what a story read back needs, or a story
read back is described again by the judge (`SamenessJudge.describe`), with its placement history lost; the page is
corrected first, then the code.

`stored_replies` gets an index on `created_at`, in a revision per service. Ten at a time is more than one event adds, so
the table shrinks to its keep time and stays there.

## Green when

1. `test_recovery.py`: take a backup, let more items arrive, note the feed, replace the databases by the backup, follow
   the procedure. Among the new items are at least ten pairs that share a story, the two of a pair on different
   partitions, some founded by the one and some by the other. The feed then holds the same stories under the same ids,
   none twice; a story that changes afterwards changes in the feed (its version is above what the view holds); and a
   new item about a story read back joins it.
2. A reply older than the setting goes when new ones are stored; a younger one stays; two transactions storing at once
   do not wait for each other.
3. `ruff`, `mypy`, `lint-imports`, `pytest -n 4` on the owned paths.

Mutation probes: skip step 3 of the procedure (1 goes red: stories twice); give no vector back (1: the new item founds
a story); count versions from the held one alone (1:
the change does not arrive).

## What it costs

- What is older than Kafka's retention and newer than the backup is gone, except what the sources still list.
- An item that was seen but in no story yet when the databases were lost is judged now, with today's answer.
- A held item's newer revision that the judge found the same news as its story was never told (S2), so it is judged
  again. An answer that differs this time makes a story of it.
- One embedding call for each story read back.
- The placement records written between the backup and the loss are gone (see "To settle" above).
- Sourcing counts revisions on from the backup. A page that changed between the backup and the loss, and again later, can
  have its next change taken for one already held: that one change is missed.
- An event that comes back after its reply was deleted is handled anew, so the keep time has to exceed Kafka's.

## Land

`git add -A -- <owned paths> && git commit -m 'feat: recover from a backup' -- <owned paths>`
