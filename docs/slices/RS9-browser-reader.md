# RS9 · The browser Reader

**Delivers:** the Reader renders articles in a headless browser, one page per pod, and returns passages and pictures in
reading order, with visibility decided from layout, pictures' fingerprints and every preview rule, and a typed reason
for a wall. Built beside RS6 to RS8; switched on per install with READER=browser once its fence is in place.

**After:** RS5. **Beside:** RS6, RS7, RS8. **Packages:** `fetcher` (the Reader), `sourcing` (robots.txt, host parking).

## The rules

**Isolation.** A fresh Chromium in a killable child process per page, its profile on tmpfs; one page per pod; no
credentials and no data held. Trackers and ads are blocked (EasyList, EasyPrivacy); an honest user agent, no stealth.

**robots.txt** (owner, 2026-12-20: honour it). Sourcing reads each host's robots.txt for wirehound's reader token,
cached 24 hours; a disallowed article is not fetched and is `unreadable: robots`, told from its titles.

**Snapshot** at `domcontentloaded` plus up to 3 s for pictures, never at network idle; a hard 25 s deadline that counts
waiting for a slot; `busy` when no slot frees within 2 s.

**Visibility** from one DOM snapshot with layout and paint order: text inside its clip, opacity at least 0.1, font
at least 6 px, contrast at least 1.5:1, nothing opaque painted over it; `data-nosnippet` text left out.

**Pictures:** `currentSrc` at a 1600 px viewport and pixel ratio 2; `og:image` loaded in the same context; under 200
px on the short side, linked thumbnails, SVG and pictures in `aside` or `nav` left out. Hashed in an isolated child
with pixel limits and a format allowlist: full and centre dHash and entropy.

**Walls:** `paywall`, `consent-wall`, `bot-wall`, `sign-in`, from `cf-mitigated`, consent overlays and schema.org
`isAccessibleForFree`; a host with 3 walls in a row is parked for 24 hours.

**Deploy precondition (iac):** its own Kata SandboxNamespace (`wirehound-reader`) admitting only Sourcing, a
`runtime_class_name` on its Deployment, egress only through the Squid proxy with the house's own address refused,
about 2.5 Gi per pod, each proven by a fence smoke Job.

## Green when

| # | Criterion | Mutation probe |
|---|---|---|
| 1 | One probe per hiding technique (display, visibility, opacity, clip-path, scale(0), tiny type, same colour, covered, offscreen) drops the text | skip that check |
| 2 | Page B read after a hostile page A comes out unchanged | reuse one browser |
| 3 | A 16:9 and a 1:1 crop of one photograph fingerprint within 6 bits by the centre hash | hash the full picture only |
| 4 | A robots.txt disallow gives `unreadable: robots` and no fetch | skip robots.txt |
| 5 | A consent overlay is a `consent-wall`, not an article | treat any body as readable |
| 6 | A beaconing page is snapshotted within its deadline | wait for network idle |
