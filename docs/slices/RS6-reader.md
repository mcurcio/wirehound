# RS6 · The Reader and the raw layer

**Delivers:** articles are read by a headless browser (Playwright, Chromium) in the Reader (today's Fetcher), as
passages and pictures in reading order, with text hidden by markup or computed style dropped, every picture's rendered
size and visual fingerprint, and every preview rule. Sourcing checks every picture, counts revisions by the raw rule,
applies the size bound and publishes `ArticleRead` on `articles`.

**After:** RS5. **Beside:** RS9 (disjoint packages). **Before:** RS7. **Packages:** `fetcher`, `sourcing`.

## Owns

`services/fetcher/**`, `services/sourcing/**` (a new revision of each database that needs one), the `Dockerfile`'s
Reader stage (Chromium and its fonts).

## The rules

**One port, one adapter now.** `fetcher.ports.PageReader.read(url) -> PageResult`. The `BrowserReader` adapter is the
only one built (owner, 2026-12-19: "Our own dedicated service for fetching"). Feeds, listing pages and READMEs stay on
the plain HTTP client. A page the browser cannot load is the same `FetchError` as today.

**The browser.** One Chromium per Reader process; a fresh context per page, with no stored state; scripts on; service
workers, downloads, WebRTC and permission prompts off; media, font and websocket requests aborted. The page is scrolled
to its end (placeholder at most 20 screens) so lazy pictures load. Budget per page: 20 s, then 2 s of network quiet
(placeholders). Each picture's bytes are capped (8 MiB) and never leave the Reader: only its fingerprint does.

**What is read.** trafilatura runs on the rendered DOM after every element that is not shown is removed (`display:none`,
`visibility:hidden`, zero size, entirely off screen, `aria-hidden="true"`); its text becomes the passages. Pictures
are the rendered main content's `<img>` and `<picture>` elements in document order, with the best `srcset`
candidate, natural size, `alt`, the enclosing `figcaption` and a credit (`[class*=credit]` inside the figure). The
`og:image` is added as the preview picture, at the end unless the body shows it. `text` stays the passages joined.

**Fingerprint:** a 64-bit dHash of the decoded picture (9×8 greyscale), 16 hex digits; none for an SVG or a picture
that did not load.

**Revision rule** (Sourcing). New when the passages change, when the pictures change in number or order, or when a
picture's alt, caption or credit changes. A picture whose address alone changed makes none. **Size bound:** the
serialized `ArticleRead` at most 256 KiB, cut between whole parts, `shortened` set.

**Cutover:** at its first start Sourcing re-publishes every held item as an `ArticleRead` with `reader="http"`, its
text as one passage per paragraph and its `og:image` as the only picture, so the compacted layer is whole.

## Green when

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | A fixture with a `display:none` paragraph and a CSS-class-hidden one gives neither in the passages | skip the computed-style pass: the CSS case fails |
| 2 | A lazy-loaded picture (`loading=lazy` below the fold) is in the body with its natural size | skip the scroll: the picture is missing |
| 3 | Two encodings of one photograph give fingerprints within 6 bits; two different photographs more than 20 apart | hash the address instead of the bytes: the first case fails |
| 4 | A CDN query change alone gives no new revision; a new caption does | compare pictures by address: the first case fails |
| 5 | An `http` or private-host picture is dropped, the rest of the body kept | — |
| 6 | A body over the bound is cut between parts and marked `shortened` | cut inside a passage: the test fails |
| 7 | The cutover re-publishes every held item once | — |

**Checks:** the slice checks for `services/fetcher` and `services/sourcing`.

**Deploy precondition (iac, not this repo):** the Reader runs scripts from the open web, so it is switched on only
where egress to private ranges and the install's own public address is denied, in a sandboxed runtime.
