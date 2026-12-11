# D1 · Documentation

**Delivers:** the project documented for any install: what it is, a quickstart, every configuration option, how
the pieces talk, how to operate it. Written for a stranger: no install's names, hosts or setup; placeholders per
RFC 2606/5737 (`example.com`, `192.0.2.0/24`).

**After:** S1 (starts once the environment contract exists). **Beside:** S2, S3, R1, S4. Lands last and closes M1;
a code slice is never failed on a documentation finding.

## Owns

`README.md`, `CONTRIBUTING.md`, `docs/**` except `docs/slices/**`.

## Contents

| File | Holds |
|---|---|
| `README.md` | what it is, status, a quickstart on `compose.yaml`, the configuration index, how to extend (a new source, a new extractor, another model endpoint, another carrier than Bento) |
| `docs/protocol.md` | the one page the code cites: the hop protocol and its rules, the topics, and the two rules of a changing event (an unknown field is ignored; a later field is optional with a default, anything else is a new type). Citations of "interfaces §n", "tech §n" and "rule n" in code and pipelines are rewritten to it, or go |
| `docs/configuration.md` | every setting of every service, the source-list format with an example and its limits, the consumers file, the pipeline environment |
| `docs/bring-your-own.md` | your own Kafka and Postgres (below) |
| `docs/operations.md` | migrations, metrics and alerts (below), dead letters (below), what a long stall costs; §Recover from a backup is S4's |
| `docs/contracts.md` | the inside events and the published language, with JSON Schema snapshots generated from `contracts`; what a checked line promises (below) |
| `CONTRIBUTING.md` | how to build, test and propose a change (Conventional Commits) |

**Bring your own Kafka and Postgres:**

- Kafka: the topics and who may write and read each; a login per pipeline, none per app; the message size
  `ItemEvidence` needs; retention; the consumer group of each hop. TLS and SASL are fixed in the pipeline files, which an
  install copies and may edit. `KAFKA_CA_CERT` is empty for a publicly trusted certificate (tried, not supposed).
- Postgres: three databases and a login each, none of which can read another's; the `vector` extension in Story desk's;
  `migrate` before each start.
- The network: the Fetcher reads any address it is sent to and refuses none. The operator keeps it from private ones
  (a firewall or a network policy), and lets in only Sourcing's calls.
- A feed reader on a private network may refuse private addresses by default and need its own setting to read the feed.

**Metrics and alerts:** each metric's meaning in a line, and the few alerts worth having. First the heartbeat: the age of
`events_last_handled` for the `reads` topic. A tick comes every minute, so one rule covers the clock, Kafka, the hop,
Sourcing and its database. Then: reads that fail or stop, by source; items without a story after an hour; the age of the
newest story; a dead letter; model calls failing. Alert on a metric that is **absent** too. A hop's `/ready` is no sign
of life: it answers 200 while Kafka cannot be reached.

**Dead letters:** what one means (our own bug: a contract the sender broke), how to list them with their reason and
place, and how to write one back to the topic it came from, as one worked Bento example on the `hop_*` headers.

**What a checked line promises, and what not:** one line, no markup, no link or host, no mention, a bounded length. It
does **not** promise that the words are true or harmless: an instruction in plain words passes. A checked line, and the
words in a link's path, are still somebody else's text. An agent that holds tools has to treat them as data, and choosing
what to read is best done by one that holds none.

## Green when

1. Every environment variable each `*Settings` class declares appears in `docs/configuration.md`, and nothing else
   does (a test compares them).
2. The quickstart runs on a clean checkout (by hand, once, if it needs the outside network: CI then leaves it out).
3. The dead-letter example run once on the compose stack: a refused event listed, put back and handled.
4. No "interfaces §", "tech §" or "rule n" is left in code or pipelines (`git grep`).
5. A cold reader given only `README.md` can say what the project does and how to start it.

## Land

`git add -A -- <owned paths> && git commit -m 'docs: document the project for any install' -- <owned paths>`

The rewritten citations are comments in files of slices that have landed by then: the one exception to the owned paths.
