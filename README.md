# wirehound

Collects news from public sources (feeds, list pages such as GitHub Trending), folds the same news
from many places into one story, and publishes each story once, with a checked headline and a link
to the original, as a standard Atom feed any reader can follow.

**Status: pre-alpha.** The first milestone's interfaces are in place; nothing runs yet.

## Shape

Small Python services (Sourcing, Fetcher, Story desk, Consumer API), each with its own database,
behind one shared [Bento](https://warpstreamlabs.github.io/bento/) pipeline file that moves events
between Kafka and each service's `POST /v1/events` route. The services never speak Kafka.

| Path | Holds |
|---|---|
| `packages/` | shared code: the event contracts, the checked-line type, persistence, the event route, the model port, observability |
| `services/` | one directory per service: `domain/` (pure rules), `ports.py`, `app/` (handlers), `adapters/`, `main.py` |
| `pipelines/` | the two Bento files: `hop.v1.yaml` (every service's hop) and `clock.v1.yaml` |
| `docs/slices/` | the frozen interface page for each slice of the current milestone |

Design and operator documentation arrive with the milestone's docs slice.

## Development

```bash
uv sync --locked
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports
uv run pytest
```

## License

MIT
