# RS7 · The Digest desk: each article's verified facts

**Delivers:** the Digest desk reads `articles` and makes one `ArticleDigest` per article revision: facts with kind,
stance, attribution, time and figures, each verified against its passages. Stories are still told from the lead.
Release after IN2 (expected 2.7.0).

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

## As built

- **Chunks** are content-defined: a chunk ends after a passage whose hash says so once it holds 120 words, and always
  before 500. A changed passage re-digests its own chunk, and the next one only when it moves where a chunk ends; a
  passage added at the top changes only the first. A chunk is reused as it is only when the same two pinned models
  made it (`made_by`); a pin change takes each article again at its next revision (see the two steps below).
- **Fact ids** are the smallest numbers no other fact of the revision holds: a fact of an unchanged chunk keeps its id,
  and a receiver resolves a fact through `(item, revision, fact)` (`FactRef`), so a number reused for another fact in a
  later revision is no clash.
- **Order of the checks:** the program's checks and the line filter run before the entailment call, so the verifier
  never reads a line that either refuses; each drops a fact, never mends it. A quote must also fit the page's
  `max-snippet`. A figure's value is compared as written in the passage, thousands separators ignored; a number in
  words is not a figure.
- **Two steps per chunk, each kept:** *state* (one digest-model call, the program's checks, fact ids given) stores the
  chunk as stated; *verify* (one verify-model call over the stored stated facts) stores those that hold. A chunk stated
  with no fact is verified at once, with no call. A failed verify call is retried by verify alone: the digest model is
  never asked again for a chunk it already stated. A new verify model only verifies again, never states: a stated
  chunk with its stated facts, a verified chunk with the facts the earlier verifier kept. A new digest model states the
  chunk again. Stated facts are never told.
- **Work per reply:** an `ArticleRendered` reply takes at most 2 steps, and a tick at most 2 over every due article,
  at most one per chunk and none started more than 5 s into the reply, so a reply ends inside the hop's call timeout. A
  chunk is so stated in one reply and verified in a later one (a tick). The digest is told once every chunk of the
  revision is verified by the models now pinned.
- **Failures:** `unavailable` (a 429 among them) defers with no attempt counted and stops the tick; any other failed
  call, of either step, counts one attempt, and the fifth parks the revision (logged; no digest) until a newer one comes.
- **A daily allowance of digest-model calls:** an install caps the state steps a UTC day takes
  (`DIGEST_DESK_DAILY_STATE_CALLS`, 200 by default). Each is counted in the desk's database (`allowance`, a row a day)
  before its call, in its own transaction, so a call that fails or times out counts and a restart resets nothing. Once
  the day's are spent, state steps wait with no attempt counted, the article still due, and verify steps still run;
  each reply logs it once. Due articles are taken the newest read first, so the allowance goes to fresh news.
  `digest_desk_state_calls_today` (read from the database at each scrape) lets an install alert.
- **Withheld:** `preview-rules` (`nosnippet` or `max-snippet: 0`), `unreadable` (also a withdrawn page), `partial`;
  told at once, with no model call.
- **Not in this slice:** the evals in CI and nightly, and the LiteLLM request-count limit with its 70 % alert (the
  install's), follow as RS7b. A `republish` of the digest layer comes with its first consumer (RS8).

## Green when

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | A fact whose figure is not in its passages is dropped | skip the figure check |
| 2 | A paraphrased "quote" is dropped | compare quotes loosely |
| 3 | A negated fact ("did not close") fails entailment against "closed" | skip entailment |
| 4 | An injected instruction line yields no fact | drop `pruned` |
| 5 | A revision that changes one passage re-digests one chunk, and other fact ids stay | re-digest all |
| 6 | A rate-limited model call defers the digest to a later tick | treat it as a failure |
