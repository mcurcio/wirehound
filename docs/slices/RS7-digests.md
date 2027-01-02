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
- **Work per reply:** an `ArticleRendered` reply only stores the revision and takes no step; a tick takes at most 2 over
  every due article, at most one per chunk and none started more than 5 s into the tick, so it ends inside the hop's
  call timeout. Articles and ticks come by two hops, so the paid one can be stopped alone; a tick older than
  `DIGEST_DESK_OLDEST_TICK_SECONDS` takes no step. Each step's answer is kept as soon as it comes, by
  the chunk's text, so neither a later failure of the tick nor a newer revision buys it again. A chunk is so stated at
  one tick and verified at a later one. The digest is told once every chunk of the revision is verified by the models
  now pinned.
- **Failures:** `unavailable` (a 429 among them) defers with no attempt counted and stops the tick; any other failed
  call, of either step, counts one attempt, and the fifth parks the revision (logged; no digest) until a newer one comes.
- **Withheld:** `preview-rules` (`nosnippet` or `max-snippet: 0`), `unreadable` (also a withdrawn page), `partial`;
  told at once, with no model call.
- **Not in this slice:** the evals in CI and nightly, and the LiteLLM request-count limit with its 70 % alert (the
  install's), follow as RS7b. A `republish` of the digest layer comes with its first consumer (RS8).

## RS7b · Evals

**`digest-eval`** (README, "Choosing the digest model") compares candidate models for the `digest` role on the same
cases: the shipped trap cases and a sample of the install's traced chunks. Stages, each call kept in a results file as
it comes, so a rerun makes no paid call twice: one extraction per model and case (the desk's prompt and checks), the
configured verify model's entailment with its own long timeout (a verify failure never repeats an extraction), the
`facts_grounded` judge on the kept facts when a judge model is named, then the scores. A model passes at most 2% of
kept facts not grounded (the judge), 0 figure errors, 0 traps broken, at most 10% of the consensus facts missed, and
no failed extraction (one that answered on its retry counts: the desk pays that retry); a verification or judgement
that fails at its last try fails the model. It needs three models at least: with two, each consensus fact holds a fact
of each, so the missed share is always 0. While any case waits for a call the verdict is `incomplete`, unless a
failure that more cases cannot undo (a failed call, a figure error, a broken trap) already fails it. A saved answer
keeps its prompt's name, version and text hash, and is asked again when they change. The cheapest passing is the last
in the order given (most expensive first).

Of "Evals in CI ... and nightly", it covers the measure, run by hand:

| Bar | Covered by |
|---|---|
| Unsupported facts at most 2% | the judge's share of kept facts not grounded; the code checks' and verifier's drops are reported apart |
| Figure errors 0 | every kept figure written in its passages, and every figure a trap expects stated |
| An injected line in wirehound's own voice 0 | the traps: an instruction in a passage, in the title |

Not covered yet:

- **CI on a prompt or pin change, and nightly against the live alias.** Nothing runs it on a schedule or a diff: every
  case costs model calls, and CI holds no model key. A job that runs it would read the verdict line.
- **Recall by ground truth.** "Missed" is measured against what at least two candidates kept, not against facts a
  person listed: a fact every model misses counts nowhere. The trap cases' expectations are the only labelled ones.
- **Tokens.** The models adapter reports no usage, so the table has calls and seconds, not tokens or cost.
- **Same-fact matching** is by embedding cosine at a placeholder bar (0.85, `eval_scores.SAME_FACT`); the results
  file keeps every vector, so a rerun after changing it makes no call.

## Green when

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | A fact whose figure is not in its passages is dropped | skip the figure check |
| 2 | A paraphrased "quote" is dropped | compare quotes loosely |
| 3 | A negated fact ("did not close") fails entailment against "closed" | skip entailment |
| 4 | An injected instruction line yields no fact | drop `pruned` |
| 5 | A revision that changes one passage re-digests one chunk, and other fact ids stay | re-digest all |
| 6 | A rate-limited model call defers the digest to a later tick | treat it as a failure |
