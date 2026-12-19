# RS7 · Digests: each article's facts

**Delivers:** Story desk reads `articles` and makes one `ArticleDigest` per article revision: the article's facts in
checked lines, each checked against the passages it names. `ItemEvidence` is retired.

**After:** RS6. **Beside:** RS9. **Before:** RS8. **Packages:** `story_desk`, the retirement in `contracts`
(`ItemEvidence` moves to `RetiredEventType`: the one contracts edit after the interfaces commit), `sourcing` (stops
sending it).

## Owns

`services/story_desk/src/story_desk/{domain/digest.py,app/digesting.py,prompts/digest.v1.md}`, its tests, the
handler registration for `news.article.read.v1`, the graded and red-team sets for digests; the retirement above.

## The rules

**Placement reads the raw layer.** The sameness judge reads the passages joined, cut at 12,000 characters, as it read
`ItemEvidence.text`: placement does not change.

**The digest model** (tool-less, prompt `digest.v1.md`) is given the passages, numbered by their body index, and
answers facts: a sentence, a kind, the passage indexes. Each sentence goes through `check_line(pruned(...))`; a
refused one is left out. **The passage check:** a fact is kept only when its words are supported by the passages it
names (embedding similarity at least 0.75, placeholder, to the best of them, and every number in the fact appears in
them). No digest from a page whose rules refuse a snippet (`withheld="preview-rules"`) or that was not read
(`"unreadable"`).

## Green when

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | A fact whose number is not in its passages is dropped | skip the number check: the test fails |
| 2 | A fact naming a passage that does not exist is dropped | — |
| 3 | The injected line in the red-team article yields no fact | drop `pruned`: a red-team case fails |
| 4 | `nosnippet` gives a withheld digest with no facts | ignore `rules`: the test fails |
| 5 | A second identical `ArticleRead` makes no second model call | — |
