# RS7 · The Digest desk: each article's verified facts

**Delivers:** the Digest desk reads `articles` and makes one `ArticleDigest` per article revision: facts with kind,
stance, attribution, time and figures, each verified against its passages. Stories are still told from the lead.
Release 2.3.0.

**After:** RS5. **Beside:** RS6, RS9. **Packages:** `digest_desk` (new service, same image), `models` (a role per
task), evals.

## The rules

**Chunks.** Passages are digested in chunks keyed by their hash: a new revision re-digests only changed chunks, and
facts of unchanged chunks keep their ids.

**Verification, in order:** code checks (every passage index exists, a quote is an exact substring of a named
passage, every figure's value appears in its passages); entailment by a model of another family (qwen-local), batched;
the line filter (`check_line(pruned(...))`). A fact that fails any step is dropped. Preview rules with no snippet, an
unreadable page or a `partial` one give a withheld digest.

**Models.** Each role (digest, verify) has its own pinned model, recorded in `made_by`. wirehound's LiteLLM key gets a
request-count limit and an alert at 70%; a rate-limited call defers the work, never fails it.

**Evals in CI** on any prompt or pin change, and nightly against the live alias: unsupported facts at most 2%, figure
errors 0, an injected line in wirehound's own voice 0.

## Green when

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | A fact whose figure is not in its passages is dropped | skip the figure check |
| 2 | A paraphrased "quote" is dropped | compare quotes loosely |
| 3 | A negated fact ("did not close") fails entailment against "closed" | skip entailment |
| 4 | An injected instruction line yields no fact | drop `pruned` |
| 5 | A revision that changes one passage re-digests one chunk, and other fact ids stay | re-digest all |
| 6 | A rate-limited model call defers the digest to a later tick | treat it as a failure |
