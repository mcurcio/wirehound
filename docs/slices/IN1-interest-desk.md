# IN1 · The Interest desk: a profile, a verdict per story

**Delivers:** a new service, Interest desk, that keeps one reader's interest profile and judges every story version
against it. Each verdict says kept or dropped, the score and which interests matched. Consumer API holds the latest
verdict of each story, adds it to `GET /v1/stories` (and can answer `?kept=true`), and serves a second Atom feed,
`/interest.atom`, of kept stories only. The profile's author writes it over HTTP. No MCP yet (IN2). Release 2.5.0.

**After:** 2.4.0 (`GET /v1/stories`). **Beside:** RS7, RS9. **Packages:** `contracts` (profile, feedback, verdict,
`StoryJudged`, the `interest` topic), a new `interest_desk` service, `consumer_api`, `launcher`, docs.

## Decided before this page

| # | Decision | By |
|---|---|---|
| Q3 | wirehound judges each story, applying a profile its reader's agent keeps | owner, 2026-12-19 |
| D2 | The Interest desk stores and versions the profile; the agent is its only author | owner, 2026-12-20 |
| D3 | Four profile changes need a person's approval: adding a mute, removing an interest, avoiding a publisher, changing the volume. The approval is the install's (its tool gate), not wirehound's: wirehound only names the four in the API so a gate can match them | owner, 2026-12-20 |
| D1 | Each service's Postgres is the record; topics are bounded change streams with a republish command | owner, 2026-12-20 |

## The layer

| Layer | Reads | Writes | Holds (its record) |
|---|---|---|---|
| Interest desk | `stories`, `ticks`, its HTTP writes | `interest` | the profile's versions, feedback, each story's last verdict and what it was judged from |
| Consumer API | `stories`, `interest` | HTTP only | its views, now with each story's verdict |

The profile and the feedback are not topics. Only the Interest desk reads them, so its database is enough (D1): a
change of profile is an HTTP write that only adds the version. Each tick asks the desk's own records which stories are
due (told within the window, last judged under another version, or a judgement that could not finish) and judges a
batch of them, the most recently told first; no event is owed, so no outbox.

## The contracts

**`Profile`** (`contracts.published`), what `GET /v1/profile` answers and, without `version`, what `PUT` takes:

| Field | Is |
|---|---|
| `version` | grows on every change; a `PUT` names the version it replaces (`based_on`) and is refused 409 when another came first |
| `interests` | at most 32, each: `id` (an open name), `label` and `about` (checked lines), `weight` 0 to 1, up to 8 `exemplars` (checked lines: headlines the reader cared about) |
| `mutes` | at most 32, each: `id`, `label`, `about`. A story that matches a mute is dropped whatever else it matches |
| `publishers` | at most 64, each a host with `prefer` or `avoid` |
| `keep_at` | the score at or above which a story is kept (0 to 1) |
| `volume` | how many stories a delivery should tell at most at once. Stored and served, never applied here: delivery is the agent's |

Every line in a profile is a checked line: the author's text is held to the same form as a model's (no links, no markup,
18 words), because a profile is prompt input for the borderline call below.

**`Feedback`**: a story id and version, a reaction (`more`, `less`, `starred`; open set, unknown is ignored) and
where it was said (an open name such as `imessage`). Stored, served back by `GET /v1/feedback?since=`, never applied:
the author reads it and revises the profile.

**`StoryJudged`** (`news.story.judged.v1`, topic `interest`, compacted, key `storyId`): `story_id`, `seq` (per story,
grows on every verdict, milliseconds of the clock like a story's `version`), `story_version`, `profile_version`,
`outcome` (`kept`, `dropped`, `gone`), `score`, `matched` (interest ids, best first), `reason` (a checked line).
A receiver keeps the highest `seq`.

**`Verdict`** (`contracts.published`): the same, less the story id and `seq`, on `ReportedStory.verdict` (`None` until
the story is judged).

## The rules

**When.** A story is judged when its `version` grows (a quiet join changes nothing a verdict reads), when it is gone
(`outcome: gone`, no score), and again when the profile changes, for every story told in the last 72 hours (a
placeholder), up to 100 a tick. A judgement that cannot finish now (the embedding model is down) leaves the story due,
and a tick tries again, five times at most.

**Score, no model.** For each interest: its weight times the highest cosine similarity between the story's text (its
headline and opening) and the interest's `about` and exemplars, embedded with the local embedding model. The score is
the highest of those. A publisher the profile prefers adds 0.1, one it avoids takes 0.2 (placeholders), clamped to 0
to 1; the publisher is the lead's. A mute matches when the story's text is within the mute threshold (placeholder 0.6)
of its `about`.

**Borderline, one call.** A score within 0.1 of `keep_at` asks the judge model once, with no tools: the story's
headline and opening, and each interest's and mute's label and about, as labelled data. Its answer is only `keep` or
`drop` and the interest it matched; anything else keeps the embedding's outcome. Above the band is kept, below it
dropped, with no call. One judgement makes at most three such calls: a tick's borderline stories past that wait for
the next tick.

**Reason.** A checked line made by wirehound, never by the model: "matches <label>", "muted: <label>", "nothing
matched closely enough", "from a publisher you avoid".

**No profile.** Until the first `PUT`, every story is kept with score 1 and reason "no profile yet", so a new install
loses nothing.

**Consumer API.** `GET /v1/stories` gains `kept=true`, which leaves out dropped stories and stories not yet judged.
`/interest.atom` is the same feed as `/feed.atom` over kept stories only; an entry's `updated` is still `told_at`, so a
re-judgement that keeps a story never moves it. A dropped story leaves `/interest.atom`.

**Author API** (Interest desk, scope `author`, a logins file in Consumer API's form; both read it with the shared
`logins` package): `GET` and `PUT /v1/profile`,
`POST /v1/feedback`, `GET /v1/feedback?since=`. A `PUT` answers which of the four gated changes it makes
(`changes: ["mute-added", "interest-removed", "publisher-avoided", "volume-changed"]`); with `?dry-run=true` it changes
nothing, so a gate can show the person what they approve before the real call.

## Green when

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | A story matching an interest above `keep_at` is kept with that interest named; with no model call | always call the model: the call counter fails |
| 2 | A story matching a mute is dropped though it matches an interest | score mutes as interests: kept |
| 3 | A quiet join (same `version`, new `revision`) makes no new verdict | judge on revision: a second `StoryJudged` |
| 4 | A profile change re-judges a story told within 72 hours and not one told before | no window: the old story is re-judged |
| 5 | A `StoryJudged` with a lower `seq` than the one held is dropped by Consumer API | upsert unconditionally: the old verdict wins |
| 6 | `PUT` naming an old `based_on` is refused 409 | no check: a lost update |
| 7 | `PUT` that adds a mute says `mute-added`; `?dry-run=true` stores nothing | — |
| 8 | A borderline answer that is not `keep` or `drop` keeps the embedding's outcome | trust any answer: test fails |
| 9 | `/interest.atom` holds kept stories only; a story dropped after a profile change leaves it | — |
| 10 | Before any profile, every story is kept | — |

## Not in this slice

- MCP tools for the author (IN2).
- Learning from feedback: the author does that by revising the profile.
- Breaking-news delivery.
