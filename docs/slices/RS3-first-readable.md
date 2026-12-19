# RS3 · Words from the first article that can be read

**Delivers:** a story whose lead could not be read (a sign-in wall, a refused fetch, a PDF) takes its words, picture
and link from the first article in it that can be read. Until then it is told from its titles, as today.

**After:** RS2. **Beside:** RS4 (disjoint files). **Package:** `story_desk` only.

## Owns

`services/story_desk/src/story_desk/domain/story.py` (`gives_words` only), `services/story_desk/src/story_desk/app/placing.py`,
`services/story_desk/tests/test_placing.py`, `services/story_desk/tests/test_story.py` (new, if the domain tests want a
file of their own).

## The rules

**The lead becomes the first article in the story that can be read.** An item placed in a story gives it its words when
it can be read and the story's lead could not: an item that joins, a member read again, or the lead itself read for the
first time. It becomes the lead (`told_by` with its `Telling`: words, link, publisher, picture, reading), the old lead
stays a member (so the feed lists it with the other reports), and the finder records the new lead's vector.

**Once a lead can be read, it stays.** A later readable item joins without changing the words, as today. Placements are
one at a time; two readable items decided at once are settled by RS2's commit re-check: the second is `Stale`, is
decided again, and joins.

**No words judge failure moves the lead without words:** past the words' bound the lead still moves, with the headline
made from the item's title and no summary, as a founding item's words are made today.

Costs, stated: the entry's link switches once, to another publisher; one more model call for each such story; a
headline told from the titles of the old lead is replaced by the new lead's.

## Frozen signatures

```python
# story_desk.domain.story
def gives_words(story: Story, item: Member) -> bool
    """Whether ``item``, placed in ``story`` as its newest revision, gives the story its words: ``item.readable`` and
    not ``story.telling.lead.readable``."""
# story_desk.app.placing: no signature changes. RS2 already asks `gives_words` for every `Same` verdict and applies
#   told_by after joined as after reread; only the rule's body widens here (placing.py is owned for a fix the tests
#   may show, not for planned changes)
```

## Green when (each with the mutation a named test must catch)

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | A story founded by an unreadable item, joined by a readable one: the event's lead, link, publisher, picture, headline and summary are the joiner's; the old lead is a member | keep RS2's "is the lead" condition: the joiner test fails |
| 2 | A second readable item joining afterwards changes neither words nor lead | drop `not story.telling.lead.readable`: the second-joiner test fails |
| 3 | A member already held, unreadable, read again readable while the lead is still unreadable, becomes the lead | ask for words only for items not yet members: the test fails |
| 4 | The finder records the new lead's vector; a later item near the new lead's text is offered that story | record the vector only on founding: the finder assertion fails |
| 5 | The words judge failing past its bound still moves the lead, with the joiner's title as headline and no summary | leave the lead in place on `WordsFailed`: the test fails |

**Checks:** `uv run ruff check . && uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`,
`uv run pytest -n 4 services/story_desk`.
