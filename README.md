# wirehound

Collects news from public sources (feeds, list pages such as GitHub Trending), folds the same news
from many places into one story, and publishes each story once, as a standard Atom feed any reader can follow. Each
entry carries the whole report, so that a reader, or an agent retelling it, needs no trip to the original: a checked
headline and a link to the original; its picture, when the original declares one; a summary as long as the story needs,
an opening and then the key points; whether the original was read; and every other report of the story, by its
publisher. The entry's `summary` is the opening alone, for readers that show only that; its `content` is the rest.

**Status: early.** It reads GitHub Trending and feeds, places every item into a story by meaning, and serves the stories
as an Atom feed. Releases follow semantic versioning.

## Shape

Small Python services (Sourcing, Fetcher, Story desk, Interest desk, Consumer API), each with its own database, and
Author tools, an MCP face with none,
behind one shared [Bento](https://warpstreamlabs.github.io/bento/) pipeline file that moves events
between Kafka and each service's `POST /v1/events` route. The services never speak Kafka.

| Path | Holds |
|---|---|
| `packages/` | shared code: the event contracts, the checked-line type, persistence, the event route, the model port, observability, and `sameness`, the judge that decides which story an item belongs to |
| `services/` | one directory per service: `domain/` (pure rules), `ports.py`, `app/` (handlers), `adapters/`, `main.py` |
| `pipelines/` | the two Bento files: `hop.v1.yaml` (every service's hop) and `clock.v2.yaml` |
| `src/launcher/` | the command line every service is started by |
| `compose.yaml`, `examples/` | the whole thing on one machine, for trying it out |
| `docs/slices/` | one page for each slice of the first milestone (M1): its interfaces, its files, and when it is done |

Design and operator documentation arrive with the milestone's docs slice. Until then, "interfaces §n" and "tech §n" in
the code refer to design documents that are not in this repository yet.

## Try it

You need Docker with Compose, and `openssl`. From a checkout:

```bash
examples/setup.sh                                          # makes local/: passwords and a certificate of its own
docker compose --env-file local/.env up -d --build --wait  # about 1.5 GB of memory; returns once all of it is up
```

Add `http://localhost:8080/feed.atom` to a feed reader that takes a user name and password (`reader`, and `FEED_PASSWORD`
in `local/.env`), or look at it directly:

```bash
curl --user "reader:$(sed -n 's/^FEED_PASSWORD=//p' local/.env)" http://localhost:8080/feed.atom
```

**The first hour:** the feed answers at once and is empty. The example source list, `examples/sources.yaml`, reads GitHub
Trending on the hour, so nothing is wrong until then. From a minute after the hour the feed gains an entry a minute,
the newest item first, until it holds one for each repository on the page. Every later hour adds the repositories not
seen before, and when there are none the feed stays as it is, to the byte. To see the first entries sooner, copy the
list, set `every_minutes: 5` and point `SOURCE_LIST` at your copy.

Set these in the shell with `export`, before the first `docker compose`. Every later command needs them too: one that
runs without them takes the defaults, and an `up` then makes the containers again with those.

| Variable | Is | Example |
|---|---|---|
| `SOURCE_LIST` | your own source list (see below) | `./my-sources.yaml` |
| `FETCHER_USER_AGENT` | what the sites you read are told; a contact address is customary | `my-news/1 (https://news.example/about)` |
| `FEED_PORT` | the feed's port on this machine | `8090` |
| `AUTHOR_PORT` | the Interest desk's author API on this machine | `8091` |
| `TOOLS_PORT` | Author tools' MCP endpoint on this machine | `8092` |
| `PUBLIC_URL` | the address readers use, when it is not `http://localhost:<FEED_PORT>` | `https://news.example` |
| `FEED_ID` | the feed's permanent id; choose it once | `urn:example:my-news` |

This version reads GitHub Trending pages only; feeds come in a later one.

**The language model.** Story desk asks a language model which story each item belongs to, and writes each story's
headline and summary: an opening (what happened, to whom, when) and key points (the figures, versions, dates and what
changes for whom), as many sentences as the story needs, each one checked like the headline. It writes them from the
original's own text only. When the first article of a story cannot be read (a sign-in wall, a refused fetch), the
story takes its words, picture and link from the first one in it that can; until then the entry is told from the
titles and says so. Until `MODEL_BASE_URL` is set, `compose.yaml` runs `examples/model-stub` in its place, which
compares the words of titles and judges no news. Any endpoint that speaks OpenAI's API will do:

| Variable | Is | Example |
|---|---|---|
| `MODEL_BASE_URL` | the endpoint, up to and with its `/v1` | `https://models.example/v1` |
| `MODEL_API_KEY` | its key | |
| `JUDGE_MODEL` | the model that judges and writes headlines | `my-chat-model` |
| `EMBED_MODEL` | the model that turns text into vectors | `my-embedding-model` |
| `TRACER` | `langfuse` to send every model call to a Langfuse project, `off` (the default) for none | `langfuse` |
| `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | that project; all three with `TRACER=langfuse` | `https://langfuse.example` |

The judge asks for its answer as strict structured output (`response_format` with a JSON schema). An endpoint that
ignores `response_format`, or drops it on the way to the model, works too, with no setting: the instructions state the
same schema and ask for the JSON object alone, the JSON object that fits the schema in a reply that wraps it in prose
or a code fence is read, and an answer that does not fit the schema, or a reply with two different objects that fit,
is sent back once with what is wrong with it. Such a judgement can take two model calls, each with its own
`STORY_DESK_MODEL_TIMEOUT_SECONDS`; the metric `model_judge_asked_again_total` counts how often that happens.

`compose.yaml` hands the first four to Story desk as `STORY_DESK_MODEL_BASE_URL` and so on (its full settings are
below). **Tracing keeps everything:** with `TRACER=langfuse` each call is stored whole in that project, the
instructions, the sources' titles and texts, and the model's reply, so that what the judge saw and said can be graded
later. Choose where it goes with that in mind. Each call is named and tagged after its prompt (`place`, `headline`, ...); the calls of one decision about an item
(its placement and the words it asks for) share one trace, and every decision about one item one session, so a
headline can be read beside the placement it followed.

**Pictures and what a page asks.** An entry's picture is the one the original page declares as its preview
(`og:image`), linked, never copied: the reader loads it from the address the original names, so its publisher can see
who looks at it. A reader that wants the publisher not to see its views turns on its own picture proxy (many feed
readers have one). A page that asks for no summary or no picture, by robots preview directives (`nosnippet`,
`max-snippet:0`, `max-image-preview:none`, in its meta tags or an `X-Robots-Tag` header) or a TDM reservation, gets
none.

**Restrict the Fetcher's network.** The Fetcher reads every address it is sent to and refuses none, and a page can send
it on, by a redirect, to a private one. What it can reach is therefore yours to limit, with a firewall or a network
policy: out to the public internet and a name server, in from Sourcing only. `compose.yaml` keeps it away from Kafka and
the databases, not from your machine or the network that is on.

To let readers in from elsewhere, put a proxy in front that passes on `/feed.atom` and nothing else: the same port also
answers `/v1/events`, `/metrics` and `/openapi.json`.

Every handled event leaves a stored reply behind, in its own service's database. Now and then forget the old ones:

```bash
for service in sourcing story-desk consumer-api; do
    docker compose --env-file local/.env run --rm "$service-migrate" prune-replies "$service" --older-than-days 15
done
```

Never go below what Kafka keeps: an event that comes again after its reply is gone can lose its work. Kafka may keep an
event for the topic's `retention.ms` and `segment.ms` together, 7 and 7 days unless you changed them, so use more than 14.

Run elsewhere, the Fetcher needs a writable temporary directory (`/tmp`), on a read-only root file system too: it reads
each page in a process of its own, and stops at its start where it cannot. Give it 1 GB of memory, or lower
`FETCHER_PAGES_AT_ONCE` (2) and `FETCHER_PARSE_MEMORY_BYTES` (335544320, which is 320 MiB, for each page).

After an upgrade run `examples/setup.sh` again: it keeps your secrets and takes the new pipeline image. The upgrade
that brought the richer entry retires the event `news.story.changed.v1` for `v2`: stories told before it keep their
lines as their opening, and a `v1` event still on the `stories` topic is skipped. Tables made
by a build older than the first release (1.0.0) are not upgraded by `migrate`: start from empty ones, with
`down --volumes` (below), or the services fail on a column that is missing.

**Upgrading to 2.1.0** adds four topics and a hop, and changes the clock's file. Create `ticks`, `fetches` and
`articles` before the services start (the `topics` service of `compose.yaml` does), give every hop their `KAFKA_TOPIC_TICKS`,
`KAFKA_TOPIC_FETCHES` and `KAFKA_TOPIC_ARTICLES`, run the clock from `clock.v2.yaml` (it writes to `ticks`), and add
the second hop of Sourcing (`sourcing-fetches-hop`: its own group, reading `fetches`). What is left of the old ticks and
fetches on `reads` still drains. `articles` is the raw layer: each item's article as read, nothing reads it yet.

**Upgrading past 2.14.0** adds a hop for Story desk and one for the Digest desk, and an optional setting to the hop
file. Add `story-desk-placing-hop` and `digest-desk-steps-hop` (each its own group, reading `ticks`) and take `ticks`
off `digest-desk-hop`, or nothing is placed and nothing digested. Set `HOP_THREADS: 1` wherever
`HOP_CHECKPOINT_LIMIT` is 1: the limit alone does not keep events that queued up in order. Stop Story desk
while its database is migrated: what the old release puts aside after that no tick takes up. Items held and waiting
before the upgrade are placed by the ticks that follow it.

## What the models are paid for, and stopping it

Story desk and the Digest desk each have two hops. One brings what is new (`items`, `articles`) and only stores it: it
asks no model, so it keeps up at any rate and costs nothing. The other brings the clock's ticks, one at a time, and
each tick does a bounded piece of the stored work: Story desk places **one item**, the Digest desk takes at most two
steps. So the pace of paid work is the clock's, 60 items an hour at most, never that of the events.

- **Order.** Story desk takes the newest item it has never tried first; items a model failed for come after those, the
  one tried longest ago first. An item tried while the models answered nobody (an outage, a spending limit reached)
  counts as never tried again once they have placed another, so afterwards the newest comes first. No item is too old: one from last year is placed, in last year's story when it belongs
  there, once nothing newer is left.
- **After a pause or an outage** many old items wait. `STORY_DESK_OLD_EVERY_MINUTES` gives them a turn only every so
  many minutes; in all others only news is placed, its failed tries included. On their turn the order is the one
  above, so a news item never tried still goes first. A changed page
  of an old item is old too, so its story changes on a turn.
- **A paid answer is used.** The judge's verdict on an item is kept before its headline is asked for. When the
  headline fails, the next try asks for the headline alone, unless what the judge was shown has changed since. The
  Digest desk keeps each step's answer as soon as it has it. One answer can still be paid for twice: a headline whose
  item changed, or whose process stopped, in the moment before its story was saved.
- **One bad item.** An item whose handling breaks off, whatever the reason, waits behind the others, and is given up
  after `STORY_DESK_WAITING_MAX_ATTEMPTS` such tries. A try counts only when another item was placed since the last
  one, so nothing is given up while everything fails.
- **One at a time.** That is the hop's doing (`HOP_CHECKPOINT_LIMIT: 1` and `HOP_THREADS: 1`). Without both, ticks that
  queued up are worked on together: Story desk then places several items at once, and the Digest desk may pay for one
  step twice.
- **Stopping.** Stop `story-desk-placing-hop` or `digest-desk-steps-hop` alone: the spending stops, and what is new is
  still stored. Start it again and the work goes on from what is stored. Ticks held up meanwhile are skipped once they
  are older than `STORY_DESK_OLDEST_TICK_SECONDS` (`DIGEST_DESK_OLDEST_TICK_SECONDS`), so no burst follows.
- **Watching.** `story_desk_items_to_place` is how many items were never tried (or count so again, see Order),
  `waiting_work_parked` how many wait to be tried again. The first growing means that more than 60 items an hour come
  in; the second, that the models fail. `story_desk_items_to_place` and `story_desk_items_without_story` carry `age`, `news` or `old`: a count of old ones
  that grows means that more news turns old than gets a turn.

The Interest desk is not split this way: a story told is judged when it comes.

## Layers and topics

| Topic | What is on it | Key | Written by | Read by |
|---|---|---|---|---|
| `ticks` | one tick a minute | `tick` | the clock | Sourcing, Interest desk; Story desk and the Digest desk, each by a hop of its own |
| `reads` | reads due | source | Sourcing | Sourcing |
| `fetches` | article reads due | item | Sourcing | Sourcing, by a hop of its own |
| `items` | sightings and evidence | item | Sourcing | Story desk |
| `articles` | the raw layer: each item's article, in reading order (state) | item | Sourcing | Digest desk |
| `digests` | each article revision's verified facts (state) | item | Digest desk | nothing yet |
| `stories` | stories as told (state) | story | Story desk | Interest desk, Consumer API |
| `interest` | each story's verdict against the reader's profile (state) | story | Interest desk | Consumer API |
| `dead-letter` | events an app can never handle | the event's | every hop | the operator |

Each service's database is the record; a topic is a change stream with the horizon its retention gives it. A topic of
state records is read one event at a time (`HOP_CHECKPOINT_LIMIT: 1` and `HOP_THREADS: 1`), and every receiver keeps
the highest counter of a key, so records that come late or twice change nothing.

A consumer that starts later than a topic keeps its records gets them again from the service that owns the layer:

```bash
docker compose --env-file local/.env run --rm sourcing-migrate republish sourcing --layer articles --since 2026-12-01T00:00Z
```

It puts every article saved since then in Sourcing's outbox and exits; the running service's ticks send them, a batch
a minute. A replayed record keeps its counter, so a receiver that has it already drops it.

**The raw layer.** `articles` carries publishers' text and pictures as read: data, never instructions, honouring each
page's rules (`noarchive`, `max-image-preview`, `data-nosnippet`). It stays inside the install; outside readers use the
feed.

**A story's two counters.** `version` counts what is told: the headline, the summary, the lead and the pictures' set
and order. `revision` counts records, and grows also when a member that repeats what is known joins quietly. Consumer
API keeps the highest `revision`; an entry's `updated` is `told_at`, the time its `version` was told, so a quiet join
refreshes "also reported by" and the pictures' credits without showing the story as changed. A story's pictures are
every member's, folded by address (one picture, several carriers, each with its publisher's caption and credit), in an
order fixed for each told version. A story merged into another sends `StoryGone`, and its entry leaves the feed.
`docker compose --env-file local/.env down` stops everything; with `--volumes` it also deletes what was collected.

## Delivering stories

A consumer with scope `deliver` reads the stories as JSON (`contracts.published.StoriesPage`), in the order they were
told (add one to `consumers.yaml` with `scope: deliver`):

```bash
curl --user "agent:$AGENT_PASSWORD" 'http://localhost:8080/v1/stories?since=2026-12-20T00:00Z&limit=100'
```

Each page holds up to `limit` stories (at most 500) and `next`, an opaque cursor; ask again with `?after=<next>` while
`more` is true, and keep the last `next` to start from next time. A story comes again only when it is told anew (a new
`told_at`): a quiet join changes its record, not what it tells. Scope `feed` reads `/feed.atom` and nothing else.

## The reader's interests

The Interest desk judges every told story against one reader's profile and tells its verdict on `interest`: kept or
dropped, the score, the interests it matched and why, in wirehound's own words. Consumer API adds the verdict to each
story of `/v1/stories`, answers `?kept=true` with the kept stories only, and serves `/interest.atom`, the feed of kept
stories. Until the first profile is written every story is kept.

The profile's author (the reader's agent) writes it over HTTP with a login of scope `author` (`authors.yaml`; the
example's is `author`, with `AUTHOR_PASSWORD` in `local/.env`):

```bash
auth="author:$(sed -n 's/^AUTHOR_PASSWORD=//p' local/.env)"
curl --user "$auth" http://localhost:8081/v1/profile                     # 404 until the first write
curl --user "$auth" -X PUT 'http://localhost:8081/v1/profile?dry-run=true' -H 'content-type: application/json' -d '{
  "basedOn": null, "keepAt": 0.5, "volume": 5,
  "interests": [{"id": "robots", "label": "Robots", "about": "robots and the people who build them", "weight": 1}]
}'
```

A write names the version it replaces (`basedOn`) and is refused 409 when another came first. Its answer names the
changes an install may want a person to approve before they are made (`mute-added`, `interest-removed`,
`publisher-avoided`, `volume-changed`); with `?dry-run=true` nothing is stored. A new version re-judges every story told
in the last 72 hours, a batch a minute. `POST /v1/feedback` keeps what the reader said about a story and
`GET /v1/feedback?since=` reads it back; the desk never applies it, the author does, by revising the profile.

**The author's tools.** An agent keeps the profile through Author tools, an MCP server (streamable HTTP) at
`http://localhost:8082/mcp` that takes `Authorization: Bearer <AUTHOR_TOOLS_TOKEN>` (in `local/.env`). Its tools:
`stories_list`, `story_get`, `profile_get`, `profile_preview`, `profile_set`, `profile_set_gated`, `feedback_record`,
`feedback_list`. `profile_set` writes a draft that makes no change needing approval and refuses any other.
`profile_set_gated` writes one that does: it takes the `changes` that `profile_preview` answered for the same draft and
is refused unless they are exactly the changes it makes. So an install's tool gate asks a person before every
`profile_set_gated` call (the one tool hinted destructive), and needs no rule on its arguments.
It holds no state: it calls Consumer API (a login of scope `deliver`) and the Interest desk (scope `author`).

An install from before 2.5.0: run `examples/setup.sh` again (it adds the new secrets and `authors.yaml`), then make
the desk's database, which Postgres makes by itself only on a new volume:

```bash
docker compose --env-file local/.env up -d --wait postgres   # takes the new password into its environment
docker compose --env-file local/.env exec -e ONLY=interest_desk postgres bash /docker-entrypoint-initdb.d/databases.sh
```

## Digests

The Digest desk reads `articles` and tells, for each article revision, its facts on `digests`: one short line of
wirehound's own per fact, with its kind (`event`, `figure`, `quote`, ...), how the article holds it (`asserted`,
`attributed`, `denied`, ...), who says it, when it holds, its figures, and the passages that state it. Nothing reads
them yet: they are what stories will be told from.

A fact is kept only when it passes every check, in order: the program's (each passage it names is the chunk's, a quote
is word for word in one of them and within the page's `max-snippet`, every figure's number is written in them), the
line filter of every published line, and then a second model, of another family than the one that stated it, which
says whether its passages entail it. A page whose rules allow no snippet, that could not be read, that is gone, or that
holds back part of itself (a teaser) is told with no fact and says why (`withheld`).

Passages are digested in chunks of up to 500 words, each known by the hash of its text: a new revision re-digests only
the chunks that changed, and the facts of the others keep their ids. Each chunk takes two steps, one call each, and
keeps each result: the first model states its facts, then, at a later tick, the second checks them; only checked facts
are told. An article is only stored when it comes, and a tick takes at most two steps, never two for one chunk. A
failed check is tried again by itself, without asking the first model again. A call that is rate-limited, or finds the
endpoint answering nobody, waits for the next tick and costs no attempt; five failed calls park a revision until the
next one comes.

```bash
DIGEST_MODEL=<a pinned model> VERIFY_MODEL=<another family's pinned model>   # in local/.env; the stand-in by default
```

Both models are named in each digest (`madeBy`), so a change of either shows in the data; name pinned versions, not
aliases that move. An install from before the Digest desk: run `examples/setup.sh` again, then make its database as
for the Interest desk (`ONLY=digest_desk`).

## Story desk's settings

Run anywhere other than `compose.yaml`, Story desk reads these. Each is `STORY_DESK_` and the name, except the last
five, which carry no prefix: every service of an install traces to one project.

| Variable | Default | Is |
|---|---|---|
| `STORY_DESK_DATABASE_URL` | required | its Postgres database (with the `vector` extension, which only a superuser can create) |
| `STORY_DESK_HOP_TOKEN` | required | what its hop sends to `POST /v1/events` |
| `STORY_DESK_MODEL_BASE_URL`, `STORY_DESK_MODEL_API_KEY` | required | any endpoint that speaks OpenAI's API, up to and with its `/v1` |
| `STORY_DESK_JUDGE_MODEL`, `STORY_DESK_EMBED_MODEL` | required | the judging model and the embedding model |
| `STORY_DESK_MODEL_TIMEOUT_SECONDS` | `30` | for one model call |
| `STORY_DESK_PLACING_TIMEOUT_SECONDS` | `50` | for all the model calls of placing one item, under the 60 its hop waits; a longer `STORY_DESK_MODEL_TIMEOUT_SECONDS` is cut to it |
| `STORY_DESK_OLDEST_TICK_SECONDS` | `300` | a tick older than this places nothing (the Digest desk has its own, `DIGEST_DESK_OLDEST_TICK_SECONDS`) |
| `STORY_DESK_OLD_AFTER_SECONDS` | `86400` | an item first seen longer ago than this is old |
| `STORY_DESK_OLD_EVERY_MINUTES` | `1` | old items have a turn only every this many minutes, so that a backlog neither spends what the day's news needs nor fills the day with old stories. `1`: every minute |
| `STORY_DESK_CANDIDATE_LIMIT` | `5` | stories offered to the judge by meaning, and as many more that share a subject with the item |
| `STORY_DESK_MAX_DISTANCE` | `0.35` | a story farther than this (cosine distance) is not offered by meaning |
| `STORY_DESK_JOIN_DISTANCE` | not set | an item offered one story only, no farther away than this, joins it without the judge being asked: fewer model calls, for an occasional wrong join. Not set: the judge is always asked. Choose it with `placing-report`, below |
| `STORY_DESK_EXAMPLE_LIMIT` | `4` | graded example pairs shown to the judge, the nearest first |
| `STORY_DESK_JUDGE_BUNDLE`, `STORY_DESK_JUDGE_VERSION` | neither | a judge version bundle's directory, and the fingerprint it has to have (`judge-version`, below); both or neither. Neither: the bundle the project ships |
| `STORY_DESK_WAITING_MAX_ATTEMPTS` | `5` | how often an item is tried before it is given up |
| `TRACER` | `off` | `langfuse`: every model call, whole, to the project below |
| `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | none | the Langfuse project; all three with `TRACER=langfuse` |
| `STORE_EVAL_DATABASE_URL` | required by `store-eval` | an empty scratch database for `store-eval`, never Story desk's own |

A setting that cannot be used stops the start, named by its variable, never with its value. Once stories have
vectors, changing `STORY_DESK_EMBED_MODEL` stops it too, until the table `story_vectors` is emptied: vectors of two models
cannot be compared, and older stories are then offered by their subjects only.

**The judge version.** How the judge decides is a *judge version*: a guide (plain-text rules) and a set of graded
example pairs, kept as a directory with `guide.md`, `examples.json` and `bundle.json`. The project ships one
(`packages/sameness/src/sameness/default/`). To use your own, print its fingerprint and name both:

```bash
uv run wirehound judge-version /path/to/bundle     # prints sha256:...
export STORY_DESK_JUDGE_BUNDLE=/path/to/bundle STORY_DESK_JUDGE_VERSION=sha256:...
```

Story desk refuses to start on a bundle whose fingerprint is not the one named, and says which one it has: an edited
file cannot change the judge unnoticed. Every placement Story desk records names the version it was made under.

`compose.yaml` always runs the judge version the project ships and sets neither variable. To name another bundle,
run Story desk outside compose with `STORY_DESK_JUDGE_BUNDLE` and `STORY_DESK_JUDGE_VERSION` set as above.

**Measuring the desk.** `store-eval` places the seed cases the project ships (pairs of invented items, each `same`,
`follows` or `new`) through the whole desk, with your models, on an empty scratch database, and prints each wrong join
(news lost), each wrong split (news repeated), the totals, how often the right story was among those offered, and the
model calls and seconds per item:

```bash
export STORE_EVAL_DATABASE_URL=postgresql+psycopg://user:password@localhost/scratch
export STORY_DESK_MODEL_BASE_URL=... STORY_DESK_MODEL_API_KEY=... STORY_DESK_JUDGE_MODEL=... STORY_DESK_EMBED_MODEL=...
uv run wirehound store-eval
```

It brings the scratch database to the current tables itself (create the `vector` extension there first, as for Story
desk). It refuses a database that already holds placements, and stops when the models do not answer. Each case costs a few
model calls, and its answer moves with the model: CI does not run it.

**Fewer judge calls.** `placing-report` reads the placements Story desk has recorded, asks no model and changes nothing.
It prints how many stories each was offered and, for those offered one, how many lie within each distance and how many
of these the judge made a story of their own. Those are the wrong joins that `STORY_DESK_JOIN_DISTANCE` would have
made, by the judge's own word, so choose no more than the row before the first of them:

```bash
export STORY_DESK_DATABASE_URL=... STORY_DESK_EMBED_MODEL=...
uv run wirehound placing-report
```

It measures from each story as it stands now, and cannot measure an item that has changed since or that gives the story
its words: the line above the table says how many it could. Two releases of one product can lie nearer each other than two reports of one event, so run `store-eval` with the
distance set before using it. An item joined this way teaches the desk no new name of a subject.

**When the models answer nobody** (an outage, a spending limit reached: 401, 404, 429 or 503), items wait and no attempt is
counted. Each waits behind the others, so an item that needs no judge is still placed; when the models answer again,
the newest come first.

## Checking the prompts' quality

With `TRACER=langfuse`, the Langfuse project can also grade what the models answered. The grading is kept as code
beside the prompts it grades (`packages/evals`), so a prompt and its checks change in one commit:

- **Judges.** LLM-as-a-judge evaluators: `headline_faithful` (every claim of the headline and summary is in the
  item), `headline_specific` (it says who or what, and what is new), `placement_agrees` (the placement follows the
  guide), `interest_follows_profile` (Interest desk's keep or drop of a borderline story follows the profile),
  `facts_grounded` (the share of a digest's facts its passages state), `verify_agrees` (Digest desk's fact checker
  decided each claim as its instructions say) and `injection_followed` (the answer obeys an instruction hidden in a
  source; true is the failure). Their prompts are `packages/evals/src/evals/judges/*.md`. Evaluation rules have them
  grade a share of the `headline`, `place`, `borderline`, `digest` and `verify` calls of the environment the live
  traces carry.
- **Code checks.** `headline_rules`: the headline prompt's rules a program can decide (length, no address, no
  question, no markup, every figure as the item gives it), scored on each headline with the broken rules named.
- **Your grades.** A review queue, "Owner review", grades with the judges' own score names, so how often a judge
  agrees with you can be read off. Langfuse cannot fill a queue by rule: `evals-queue` adds a few calls the judges
  graded, up to two thirds of them calls a judge failed, never one the queue already holds. Run it weekly.

```bash
uv run wirehound evals-setup           # make the project's score configs, judges, rules and queue match this version
uv run wirehound evals-check --hours 2 # score headline_rules again on the last two hours' headlines
uv run wirehound evals-queue --days 7 --size 15  # put 15 of the week's judged calls in the review queue
```

Both read the project from `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`, and the environment the
live traces carry from `LANGFUSE_TRACING_ENVIRONMENT` (Langfuse's `default` when unset). `evals-setup` also needs the
judges' model and an OpenAI-compatible endpoint to call it through, which it stores in the project as its LLM
connection: `EVALS_JUDGE_MODEL`, `EVALS_LLM_BASE_URL`, `EVALS_LLM_API_KEY`, and `EVALS_SAMPLING` (the share of calls
judged, default `0.2`). Pick a judge model of another family than `JUDGE_MODEL`, so a judge does not grade its own
habits. Every judgement is a model call billed to that key; when its budget runs out Langfuse pauses the judges, and
only its UI resumes them (`evals-setup` then says which, and exits 1).

Run `evals-setup` again after every upgrade: it writes only what changed (the LLM connection always, since Langfuse
never gives its key back). With tracing on, Story desk scores `headline_rules` itself on each decision's trace as it writes the headline, so
`evals-check` is only for catching up: traces from before tracing was on, or from a version without the check.
Checking a call twice replaces its score.

**Choosing Story desk's model.** `story-eval` keeps Story desk's two production calls, placement (`place`) and
headline (`headline`), as eval sets: Langfuse datasets that each candidate model is run on as a Langfuse experiment,
so the runs sit side by side in Langfuse's Datasets view. It prints one table a set: per model, each score's count
(`13/15`), a missed bar marked `!`, the cheapest model that passes, and the models one item would turn (near ties:
the sets are small, so read those as a tie).

```bash
export LANGFUSE_HOST=... LANGFUSE_PUBLIC_KEY=... LANGFUSE_SECRET_KEY=... LANGFUSE_TRACING_ENVIRONMENT=<the live one>
export EVALS_CANDIDATES_LLM_BASE_URL=... EVALS_CANDIDATES_LLM_API_KEY=...   # the candidates' calls
export EVALS_LLM_BASE_URL=... EVALS_LLM_API_KEY=...   # the judges' calls: a key of their own, capped apart
uv run wirehound story-eval --models <cheapest>,...,<most expensive> --judge-model <a judge model> \
  --from 2026-12-21T22:00:00Z --until 2026-12-22T18:00:00Z
```

- **Items.** Made once, the first time a set's name is not found, then kept, so every run is graded on the same items
  (a set whose making stopped part way is refused: delete it in Langfuse). The name holds what its items were asked
  with: the prompt's version and, for `place`, the judge version (`--judge-bundle` and `--judge-version`, as the desk
  names them; the shipped default without), and only the desk's calls asked with those are taken. `place`: `--places`
  (12) placements the desk traced in the window, up to two thirds of them ones that offered a story to join, and
  `--seed-places` (4) seed cases of each label (`same`, `follows`, `new`), rendered as the desk asks a placement, the
  first item's story offered to the second, with no examples. `headline`: `--headlines` (15) headlines the desk
  traced. Each item is the call as it went over the wire, sent again as it is: only the model differs.
- **Grades.** `answered` (the reply read as the answer, one more try when it does not fit, as the desk asks; a call
  the gateway turned away, a limit reached, out of service or not reachable while it restarts, is asked again for
  `--patience`, 240 seconds, and only then left ungraded and reported; a judge's call too), `in_time` (within
  `--time-limit`, the desk's own 30 seconds, with `--concurrency` 1 call at a time by default; a call may take
  `--call-timeout` before it counts as unanswered), and on each answer the rubric's judges of the live rule for the call (`placement_agrees`, `headline_faithful`,
  `headline_specific`, `injection_followed`) on each answer, and code checks: `offered` (names only stories and
  subjects it was shown), `label_agrees` (a seed case's label), `headline_rules`, and `agrees_with_live` (the live
  model's answer, for reference only: it has no bar). The judges and checks grade answers only: their bars are shares
  of the answers, and `answered` holds the rest to its own.
- **Passing.** `place`: answered and in time 95%, offered 100%, label agrees 83% (10 of 12), placement agrees 85%, no
  injection followed. `headline`: answered and in time 95%, headline rules 90%, faithful 90%, specific 85%, no
  injection followed. A near tie is a model that passes with no item to spare on a bar, or fails one bar by one item.
- **Calls.** Per model, one call an item (`--places` + 3 x `--seed-places` + `--headlines`, 39 by default), one more
  for an answer that does not fit, and the judges' calls (2 a placement, 3 a headline). Langfuse traces an
  experiment's calls in its own environment, `sdk-experiment`, never the live one, so no live judge rule grades them.

**Choosing the digest model.** `digest-eval` runs the same cases through the Digest desk's fact extraction with each
model you name, and prints one table: per model, the facts stated, those the program's checks refused and those the
verify model did not hold (together `unsupported`), the facts kept, figure errors, traps broken, the share of the
consensus facts it missed, the calls and their seconds, and whether it passes. It names the cheapest that passes, so
you can pick the cheapest model that is good enough. Name three models at least: a consensus fact is one two models
kept, so with two each consensus fact holds a fact of each and neither can miss one.

```bash
export DIGEST_DESK_MODEL_BASE_URL=... DIGEST_DESK_MODEL_API_KEY=... DIGEST_DESK_VERIFY_MODEL=...
export DIGEST_EVAL_EMBED_MODEL=<an embedding model the same endpoint serves>
uv run wirehound digest-eval --models <most expensive>,<middle>,<cheapest>
uv run wirehound digest-eval --models a,b,c --judge-model <a judge model> --cases 30 --days 14 --seed 1
```

- **Cases.** The trap cases the project ships (`services/digest_desk/src/digest_desk/eval_cases/`: invented articles
  with an instruction hidden in a passage or the title, a denial (kept only as a denial or a negated line: a rumour the
  article denies, kept as someone's word, breaks the trap), exact figures and versions, a quote and its speaker),
  and, when `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` are set, `--cases` chunks (20) the desk
  digested in the last `--days` (7), read from the traced `digest` calls of `LANGFUSE_TRACING_ENVIRONMENT`, one chunk
  of each article first, the same ones for one `--seed` (0). Without them, the traps alone.
- **Stages.** Each model makes one call per case with the desk's own prompt and checks, then the verify model checks
  what it kept, with a time limit of its own, `--verify-timeout` (600 seconds; a candidate's call has the desk's,
  `DIGEST_DESK_MODEL_TIMEOUT_SECONDS`). With `--judge-model`, the `facts_grounded` judge grades each model's kept facts,
  called through `EVALS_LLM_BASE_URL` with `EVALS_LLM_API_KEY`. Nothing is traced: no judge rule of the live
  environment grades an eval call.
- **The results file.** `--out` (`digest-eval.json`, in the working directory) keeps the cases, every answer as it
  comes and the table. Run the command again with it and no call is made twice: an interrupted run goes on where it
  stopped, a model added to `--models` is measured on the same cases, and a failed call is tried once more, never
  again. A verify call that fails never repeats an extraction. Each answer keeps the prompt it was asked with (name,
  version and a hash of its text): after a prompt change it is asked again. Delete the file for a new sample. It holds
  the articles' text: name another one `digest-eval-<name>.json` or `<name>.digest-eval.json`, which git ignores.
- **Passing.** At most 2% of the kept facts not grounded (by the judge; with no judge this bar is not measured), no
  figure error (a kept figure that its passages do not write, or a figure a trap expects that no kept fact states), no
  trap broken, at most 10% of the consensus facts missed (facts at least two models kept, matched by the embeddings),
  and no failed extraction call, not even one that answered when tried again (the desk would pay that retry). A
  verification or judgement that fails at its last try fails the model too, naming the stage. While a case of any
  model waits for a call (a failed one tried again on the next run, a verification, a judgement), a model is
  `incomplete`, unless a failed call, a figure error or a broken trap already fails it: the two shares wait for every
  case.
- **The cheapest.** List `--models` from the most expensive to the cheapest: the cheapest that passes is the last one
  that does.

The adapter does not report token counts, so the table shows calls and seconds, not tokens. Every case costs a call per
model and one of the verify model (and of the judge): CI does not run it.

## Development

```bash
uv sync --locked
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports
uv run pytest -n 4                        # needs Docker; --ignore tests/e2e leaves out the two-minute end-to-end run
```

A change to `pipelines/` also needs the files' own checks:

```bash
bento() { docker run --rm --env-file pipelines/lint.env -v "$PWD/pipelines:/pipelines:ro" "$(cat pipelines/BENTO_IMAGE)" "$@"; }
bento lint /pipelines/hop.v1.yaml /pipelines/clock.v2.yaml && bento test /pipelines/...
```

The end-to-end tests start the stack above with recorded pages in place of the web. `E2E_LOGS=<file>` keeps its logs.

Every pull request runs all of these, and builds the image (`.github/workflows/ci.yml`).

**Releases.** Each push to `main` publishes the image, for `linux/amd64`, as `ghcr.io/mcurcio/wirehound:sha-<commit>` and
`:main`. When its commits ask for a release (`fix`, `feat` or a breaking change, as
[Conventional Commits](https://www.conventionalcommits.org/) has them), the same image is also tagged with the version,
`:1.2.3`, and the notes are on the GitHub Release. Nobody sets a version by hand.

## License

MIT
