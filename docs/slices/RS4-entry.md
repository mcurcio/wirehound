# RS4 · The entry: picture, opening, key points, where it was read, who else reports it

**Delivers:** each Atom entry carries the whole report as its `content` (the picture, the opening, the key points,
whether the original was read, the story it follows, and every other report by publisher) and the opening alone as its
`summary`, for readers and agents that show only that. And the docs say so.

**After:** RS2. **Beside:** RS3 (disjoint files). **Package:** `consumer_api`, plus the docs.

## Owns

- `services/consumer_api/**` (revision `0004` included)
- `tests/e2e/test_protocol_d.py`, `tests/e2e/test_feeds.py` (an assertion on the picture and the entry's parts)
- `README.md`, `docs/slices/README.md` (this feature's rows)

## The entry

In this order, every value escaped (`html.escape`, quotes included), nothing else from outside:

| Part | When | Written |
|---|---|---|
| `<title>`, `<link rel="alternate">`, `<author><name>`, `<published>`, `<updated>`, `<id>` | always | as today: the headline, the lead's link and publisher |
| `<summary type="text">` | a summary | the opening's sentences, one space between |
| `<content type="html">` | always | the parts below |
| `<img src="…" alt="" referrerpolicy="no-referrer">` | the lead has a picture | the picture's checked link; no size, no description: the words beside it carry its meaning |
| `<p>` | a summary | the opening's sentences, one space between |
| `<ul><li>…</li></ul>` | key points | one `<li>` each, in order |
| `<p>` | always | lead read, with a summary: `Summarised from the original at {publisher}.`; read, none: `The original at {publisher} was read; it is not summarised here.`; not read: `The original at {publisher} could not be read; this entry is from its titles only.` |
| `<p>Update to: {earlier}</p>` | it follows a story | as today |
| `<p>Also reported by: <a href="{link}">{publisher}</a>, …</p>` | other reports | one link each, by its publisher, in member order |

No `media:thumbnail` or enclosure: readers that list those as attachments would show the picture twice. `_FORMAT` is
raised to 4, so every reader's validator changes once.

## Frozen signatures

```python
# consumer_api.domain.view
@final @dataclass(frozen=True, slots=True)
class FoldedIn:
    """Another original that reports the story: its link and its publisher."""
    link: CheckedLink
    publisher: Host
ViewStory.folded_in: tuple[FoldedIn, ...]     # was tuple[CheckedLink, ...]; still without the lead's
# viewed(): FoldedIn(member.link, member.publisher) for each member that is not the lead's item and not at its link
# consumer_api.adapters.tables.ViewStoryRow.folded_in: Mapped[list[dict[str, str]]]  ({"link", "publisher"})
# consumer_api revision 0004_folded_in_publishers: each stored link becomes {"link": link, "publisher": its host,
#   lower-case, without "www."} (the rule `Member.publisher` follows)
# consumer_api.adapters.atom
_FORMAT: Final = 4
class FeedgenAtom: render(self, stories: Sequence[ViewStory]) -> bytes     # the entry above
```

## Docs

`README.md`: the opening paragraph and "The language model" say what an entry holds (a picture when the original
declares one, a summary as long as the story needs, whether the original was read, every other report by publisher);
that the picture is loaded by the reader from the address the original names, so a reader that wants the publisher not
to see its views turns on its own picture proxy; that a page asking for no summary or no picture (robots preview
directives, a TDM reservation) gets none; that upgrading retires `news.story.changed.v1`: stories told before the
upgrade keep their lines as their opening, and a v1 event still on `stories` is skipped. `docs/slices/README.md`: the
four rows of this feature.

## Green when (each with the mutation a named test must catch)

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | A story with picture, opening, 4 key points and 2 other reports renders the parts above in order; `summary` is the opening alone | put the key points in `summary` too: the test fails |
| 2 | A picture link holding `'` renders inside a quoted attribute, escaped | escape without quotes: the test fails |
| 3 | The three provenance lines, one per case (read with a summary, read without, not read) | key the line on `summary` alone: the not-read case fails |
| 4 | Other reports are named by publisher and linked; the lead's own link is not among them | render the link as the text: the publisher assertion fails |
| 5 | Postgres: revision `0004` upgrades rows holding links only, which read back with their publishers | store `publisher` as the whole host with `www.`: the test fails |
| 6 | e2e: a recorded article declaring a picture shows it in its entry's content; the walled one shows none and says it could not be read | drop the `<img>` part: the e2e test fails |
| 7 | The feed's fingerprint changes with `_FORMAT` (an ETag from before is not answered 304) | leave `_FORMAT` at 3: the validator test fails |

**Checks:** `uv run ruff check . && uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`,
`uv run pytest -n 4 services/consumer_api`, `uv run pytest tests/e2e` (Docker).
