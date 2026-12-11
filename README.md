# wirehound

Collects news from public sources (feeds, list pages such as GitHub Trending), folds the same news
from many places into one story, and publishes each story once, with a checked headline and a link
to the original, as a standard Atom feed any reader can follow.

**Status: pre-alpha.** The thinnest path runs end to end: GitHub Trending, one story per repository, the feed.

## Shape

Small Python services (Sourcing, Fetcher, Story desk, Consumer API), each with its own database,
behind one shared [Bento](https://warpstreamlabs.github.io/bento/) pipeline file that moves events
between Kafka and each service's `POST /v1/events` route. The services never speak Kafka.

| Path | Holds |
|---|---|
| `packages/` | shared code: the event contracts, the checked-line type, persistence, the event route, the model port, observability |
| `services/` | one directory per service: `domain/` (pure rules), `ports.py`, `app/` (handlers), `adapters/`, `main.py` |
| `pipelines/` | the two Bento files: `hop.v1.yaml` (every service's hop) and `clock.v1.yaml` |
| `src/launcher/` | the command line every service is started by |
| `compose.yaml`, `examples/` | the whole thing on one machine, for trying it out |
| `docs/slices/` | one page for each slice of the first milestone (M1): its interfaces, its files, and when it is done |

Design and operator documentation arrive with the milestone's docs slice. Until then, "interfaces §n" and "tech §n" in
the code point to two design pages that are still to come.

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
Trending on the hour, so nothing is wrong until then. About a minute after the hour the feed holds one entry for each
repository on the page. Every later hour adds the repositories not seen before, and when there are none the feed stays
as it is, to the byte. To see the first entries sooner, copy the list, set `every_minutes: 5` and point `SOURCE_LIST` at
your copy.

Set these in the shell with `export`, before the first `docker compose`. Every later command needs them too: one that
runs without them takes the defaults, and an `up` then makes the containers again with those.

| Variable | Is | Example |
|---|---|---|
| `SOURCE_LIST` | your own source list (see below) | `./my-sources.yaml` |
| `FETCHER_USER_AGENT` | what the sites you read are told; a contact address is customary | `my-news/1 (https://news.example/about)` |
| `FEED_PORT` | the feed's port on this machine | `8090` |
| `PUBLIC_URL` | the address readers use, when it is not `http://localhost:<FEED_PORT>` | `https://news.example` |
| `FEED_ID` | the feed's permanent id; choose it once | `urn:example:my-news` |

This version reads GitHub Trending pages only; feeds come in a later one.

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
`FETCHER_PAGES_AT_ONCE` (2) and `FETCHER_PARSE_MEMORY_BYTES` (384 MB for each page).

After an upgrade run `examples/setup.sh` again: it keeps your secrets and takes the new pipeline image. Until the first
release the tables themselves can change, and `migrate` does not notice: start from empty ones, with `down --volumes`
(below), or the services fail on a column that is missing.
`docker compose --env-file local/.env down` stops everything; with `--volumes` it also deletes what was collected.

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
bento lint /pipelines/hop.v1.yaml /pipelines/clock.v1.yaml && bento test /pipelines/...
```

The end-to-end tests start the stack above with recorded pages in place of the web. `E2E_LOGS=<file>` keeps its logs.

Every pull request runs all of these, and builds the image (`.github/workflows/ci.yml`).

## License

MIT
