---
title: Moving between live view pages without a loading label - Plan
type: feature
date: 2026-12-07
topic: live-view-router-mechanics
reviewSlug: live-view-router-mechanics
execution: code
status: approved
approved: 2026-12-07
---

# Moving between live view pages without a loading label - Plan

## Goal

A reader moves between a program hub and its deliveries without seeing "Loading the hosted hub…" or "Loading hosted
progress…". Three things change:
- **First load:** a hub or delivery page draws its content from the data it was served with, with no request for that
  data first. Until its renderer script has run, it shows a skeleton of its own shape, never words.
- **Preloading:** a page the reader points at is loaded and drawn in the background, so opening it shows it at once.
- **Moving:** going from one page to the next reads as one view changing, not a blank page refilling.

These are a client router's mechanics, borrowed without a single-page app:
- data loaded with the page
- preloading on intent
- holding the current page until the next is ready
- a pending state that only appears after a delay

The operator chose this over a full client-side router on 2026-12-07. Each page stays its own document, so a page pinned
to an older renderer keeps working.

This plan answers epic V26-4102. Its stories are V26-4103 to V26-4107.

## How pages load today

These facts were read from main at 0f927fc3.

- **Hosted viewer:** `/d/<id>` and `/p/<id>` return a fixed shell, byte for byte, built ahead of time by
  `hosted/delivery-viewer/scripts/build-assets.mjs`. It is served `Cache-Control: no-store` under a strict content
  security policy (no inline script, no inline style).
  - The route first reads the current pointer (`service.ts:69-74`), so an id with no committed cut answers 404, as
    conformance requires ("the page before any commit", `suite.mjs:158`).
  - The shell holds a visible `<p class="hosted-loading">` with the loading words.
  - The page then fetches `/<kind>/<id>/current`, then the snapshot, checks the snapshot's digest asynchronously, and
    only then adds the renderer script. A first draw therefore waits on five requests in turn (`viewer.ts`,
    `program-viewer.ts`). After that it polls every 5 seconds.
- **Retained shells:** the service picks the shell from the current pointer's renderer. A delivery on renderer
  `delivery-line-map/2` gets the retained v2 shell (`renderers/index.json`), whose bytes and viewer are frozen.
- **The hosted line map already reads no pages:** `build-assets.mjs` patches the line map's `refreshRuns` and
  `servedLive` to return at once when the hosted store is present (`build-assets.mjs:27-34`). On a hosted page the
  renderer fetches nothing itself; every request comes from the viewer's store.
- **Local live view:** every page is drawn by `render.py` with its record embedded and its scripts inlined, so it draws
  at once and has no loading state. A member page is another live server's root, on its own port, so to the browser
  the hub and its members are separate origins.
- **Links between pages:** plain `<a href>` links (the hub's Lines rows, the crumb up and across) and Go to entries,
  which set `location.href` (`page.js:659`). Nothing preloads a link, and no page declares a view transition.
- **Pinned by tests:**
  - `viewer-routes.test.ts`:
    - the exact content security policy (`:21-23`)
    - no `https?://` in the shell (`:27`)
    - no `sourceFingerprint` and no public id (`:30-31`)
    - no inline script with content (`:32`)
    - the asset count (`:40`)
  - `program-ingestion.test.ts:24,36` compares the served shell with the built bytes.
  - `viewer.test.ts:786,1556` assert the loading words.
  - Conformance requires that "the page shell embeds no publisher data and no capability" (`suite.mjs:582-583`),
    meaning no id, title or fingerprint in the page, and `no-store` on the shell.

## Decisions recorded here

1. **Mechanics without a single-page app** (the operator, 2026-12-07). Every page stays its own document.
2. **The served page carries its current snapshot** (the operator, 2026-12-07). The service already reads the current
   pointer when it serves a page. It now also reads the snapshot that pointer names.
   - **Where it goes:** one JSON data block, `<script type="application/json" id="hosted-cut">`, whose value is exactly
     `{"receipt": <the /current body>, "snapshot": "<the stored snapshot bytes, decoded as UTF-8, as one JSON string>"}`.
   - **Why a string:** the snapshot's digest covers its exact stored bytes. A parsed value can't give those back:
     escaping rewrites characters, and JavaScript re-serializes floats and integer-like keys differently from the
     publisher's Python. The string carries the bytes unchanged.
   - **Escaping:** `<`, `>`, `&`, U+2028 and U+2029 are escaped inside the JSON text.
   - **Exposure:** the block holds nothing a reader of the same URL can't already fetch from `/current` and
     `snapshots/<digest>`. Outside the block, the page holds no id, title or fingerprint, as now.
   - **Policy:** a JSON data block is not executed, so `script-src 'self'` stands unchanged.
   - **Why it matters:** this is the change that removes the data requests from a first load. Preloading and
     transitions only hide them some of the time.
3. **Preloading through the Speculation Rules header** (the operator, 2026-12-07). A current shell's response carries
   `Speculation-Rules: "/assets/<sha256>.json"`. That rules file is an immutable built asset, served as
   `application/speculationrules+json`. It prerenders same-origin `/d/*` and `/p/*` links with `moderate` eagerness:
   pointing at a link for about 200ms, or pressing it.
   - **Why the header:** the rules live outside the shell, so the content security policy and the no-inline-script rule
     both stand.
   - **Browsers:** Chromium prerenders. Other browsers ignore the header and load as now, still drawing from the
     embedded snapshot.
   - **Retained shells are never prerendered:** the rules match by link, and a hub or delivery page can't tell a link
     to a v2 delivery from one to a current delivery. So the service answers a `/d/` request for a retained shell that
     carries `Sec-Purpose: prefetch;prerender` with a non-2xx status (503, no body), which cancels the prerender. Its
     frozen viewer would otherwise poll while hidden. A retained shell's own response carries no header either.
4. **Pages stay `no-store`** (the operator, 2026-12-07). Back and forward still load the page again, which by decision 2
   needs no data request. Taking the shell to `no-cache` for the back/forward cache is left out: it would change what a
   shared machine keeps of a capability URL.
5. **The renderer script is preloaded** with a `Link: <renderer>; rel=preload; as=script` header on a current shell's
   response. It downloads in parallel with the viewer, so the skeleton shows only for as long as the renderer takes to
   run, not to arrive. This is a header, so the shell's bytes and the content security policy are unchanged.
6. **Local live views are left as they are**, apart from the shared CSS in V26-4105 and Go to entries becoming links (V26-4106).
   They already draw at once. Their members are separate origins, so prerendering and same-origin view transitions
   don't apply to them.
7. **An id with no cut still answers 404.** No page is served before a delivery or program has committed a cut, as
   conformance requires now (`suite.mjs:158`). The pending state (V26-4104) covers a served page whose block is missing or
   fails its checks.
8. **Release:**
   - **Version:** minor. A protocol server must now embed the cut to pass conformance, but every adopter runs the
     viewer from the release's service bundle. Nothing breaks before they redeploy it, and they gain the mechanics when
     they do. No publisher, snapshot or record shape changes.
   - **Candidate first:** it changes the served page's contract, so it goes out as a candidate, is applied and its
     viewer rolled out at one adopter (ESHYFT's dev-deliveries), then promoted.

## Scope

### The page carries its snapshot (V26-4103)

- **Serving:**
  - `/d/<id>` and `/p/<id>` on a current shell serve that shell with the `hosted-cut` block (decision 2) and the
    renderer preload header (decision 5).
  - **If the snapshot read fails** for any reason, the page is served as the shell without the block, with status 200,
    never as an error. That covers a commit landing between the pointer read and the snapshot read (`not_found`) and a
    missing blob (`503`). The viewer then fetches as it does now.
  - Headers otherwise stay as they are: `no-store`, the same content security policy.
- **Retained renderers:** a delivery on a retained renderer (v2) keeps its frozen shell, unchanged, with no block and
  neither header. Its page fetches as it does now. A prerender request for it is refused (decision 3), and V26-4106 adds
  that refusal.
- **Booting:** the delivery and hub viewers read `hosted-cut` first.
  - **When it validates:**
    - The receipt passes the checks `/current` gets.
    - The viewer encodes the `snapshot` string as UTF-8 and checks its SHA-256 against the receipt's `digest` before
      parsing it, the same as a fetched snapshot.
    - The viewer then projects it and adds the renderer at once.
    - It polls as now, starting from that receipt, so its first poll fetches no snapshot while the receipt is
      unchanged.
  - **When it is missing or fails a check:** the page falls back to fetching, as now. A block that fails a check is
    never drawn.
- **Conformance** replaces "the page shell embeds no publisher data and no capability" (`suite.mjs:582-583`) with
  rules that bind both sides:
  - **The page holds the current cut:**
    - The served page holds exactly one inline script, the `hosted-cut` block.
    - Its parsed value has exactly the keys `receipt` and `snapshot`.
    - The receipt equals the `/current` body apart from `serverNow` and `stale`, which `/current` stamps per request.
      The suite already compares receipts that way.
    - Those two fields are stamped at serve time, as `/current` stamps them, and are bounded rather than skipped.
      `/current` is read just before and just after the page, and `before.serverNow <= block.receipt.serverNow <=
      after.serverNow` holds. When `before.stale` equals `after.stale`, the block's `stale` equals it too.
    - The UTF-8 encoding of the `snapshot` string equals the stored snapshot byte for byte.
  - **Outside the block:** the page holds no id, title or fingerprint.
  - **Planted servers it must fail against:**
    - one that embeds an extra key (a publisher id or a session)
    - one that embeds the stored receipt with `serverNow` frozen at commit time
    - one that serves no block while a cut exists
    - one that embeds a cut whose receipt differs from `/current`
    - one that embeds unescaped
- **Pins that move:**
  - `viewer-routes.test.ts:27`, `:30-31` and `:32`, which become checks on the page outside the block.
  - The inline-script guard (`:32`) becomes "exactly one inline script, `type="application/json"`, id `hosted-cut`". The
    same test runs the guard against planted inline scripts with no type, `type="module"` and
    `type="text/javascript"`, and the guard rejects each one.
  - `program-ingestion.test.ts:24,36`, which compare the page with its block removed to the built shell, and the block
    to the cut.
  - The conformance rule above (`suite.mjs:582-583`).

### A pending state, not a loading label (V26-4104)

- **Shell markup:** both current shells replace `<p class="hosted-loading">` with a skeleton of the page's own shape.
  For a delivery, that is the rail and the lines. For a hub, it is the name, the map and the strip, reusing
  program.css's `.bone`.
- **Progress bar:** a thin progress bar sits at the top of the page. It appears only after 300ms, through a CSS
  animation delay, so a page that draws sooner never shows it. Once shown, it stays at least 400ms.
- **Status:** the words stay in the status node for screen readers (`hosted-announce`), never shown on screen while
  loading. The asset-failure message ("Viewer assets unavailable…") and the unavailable and incompatible states are
  shown as now.
- **WebKit:** `playwright.config.ts` gains a WebKit project that runs the "Everywhere" spec (below).
- **Pins that move:** `viewer.test.ts:786` and `:1556`.

### Preload on intent (V26-4106)

- **Rules:** the build writes the speculation rules file as a content-addressed asset, served as
  `application/speculationrules+json`. The service adds the `Speculation-Rules` header to current `/d/` and `/p/` shell
  responses, never to a retained shell's (decision 3). The asset count pin (`viewer-routes.test.ts:40`) moves by one.
- **What is preloaded:** same-origin hub and delivery links:
  - the hub's Lines rows
  - the crumb up to the hub and across to neighbours
  - Go to entries that point at another page. `page.js` now renders an entry that has an `href` as a real link, so the
    rules can match it. It is still opened by Enter or a click through the page controller.
  - Nothing else: external forge links open a new tab and are never preloaded.
- **A prerendered page draws but does not poll:**
  - During prerender, the viewer boots from `hosted-cut` and runs the renderer, so the page is drawn before it is
    shown.
  - Only the store's polls and timers wait for `prerenderingchange`.
  - The hosted line map fetches nothing of its own (`build-assets.mjs:27-34`).
  - So a page pointed at and never opened costs one page load and its assets.
- **The hub viewer stops and starts like the delivery viewer:** it stops its store on `pagehide` and starts it on
  `pageshow`, as the delivery viewer already does.

### One view changing (V26-4105)

- **The transition:** the shared `line-map.css` and `program.css` declare `@view-transition { navigation: auto; }`.
  The corner (Go to and the theme switch) and the page title carry `view-transition-name`s.
  - Same-origin moves between `/p/` and `/d/` animate those in place and cross-fade the rest.
  - The browser keeps the current page painted until the next one renders. With V26-4103 and V26-4106, that render is the
    drawn page.
- **Reduced motion:** under `prefers-reduced-motion`, there is no animation.
- **Local pages** carry the same CSS and are unaffected, because their moves are cross-origin.

### Documentation (V26-4107)

- **`hosted/delivery-viewer/README.md`:** the served page, the embedded cut, the headers, the pending state and view
  transitions.
- **`docs/hosted-deliveries.md`:** what an adopter's viewer gains on redeploy, and the conformance change.
- **`skills/delivery-views/SKILL.md`:** how a hosted page loads, and how moving between pages works.
- **`docs/solutions/`:** one note if delivery turns up a reusable learning.

## Out of scope

- A client-side router or single-page shell. Changing `no-store` or the back/forward cache (decision 4).
- Serving a page for an id with no cut (decision 7).
- Local live view navigation (decision 6), beyond the shared CSS and Go to links.
- New page types, or changes to the snapshot or record shapes.
- Retained renderer shells' bytes: v2 is frozen and keeps its loading words.

## Finish line

All of the following, on ESHYFT's dev-deliveries viewer running the candidate, in desktop Chromium. The admin data
layer hub, and its delivery pages on the current renderer, are what is checked.

1. **First load:**
   - Opening the hub, or any of its current-renderer delivery pages, shows no loading words at any point.
   - Its first draw of content makes no `/current` or snapshot request.
   - Until the renderer runs, the page shows its skeleton.
2. **Preloading:**
   - Pointing at a Lines row for about 200ms, then clicking it, shows that delivery's page already drawn: `#app` holds
     the page at activation, `activationStart > 0`, and no request is made after activation before it is drawn.
   - The same holds for the crumb back up to the hub.
3. **The move:** moving from the hub to a delivery and back animates as one view, with the corner kept in place. With
   reduced motion, it doesn't animate.
4. **The pending state:** in the browser suite, a page served without its block, with its snapshot held back, shows its
   skeleton, and the progress bar only after 300ms. It never shows loading words.
5. **Older pages:** a retained v2 delivery page still loads and draws.
6. **Other browsers:** in WebKit, through the browser suite's new project, items 1 and 4 hold.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | V26-4103 | `hosted/delivery-viewer/src/`, `hosted/delivery-viewer/scripts/build-assets.mjs`, `hosted/conformance/`, `hosted/delivery-viewer/test/conformance/`, `hosted/delivery-viewer/test/viewer-routes.test.ts`, `hosted/delivery-viewer/test/program-ingestion.test.ts`, `hosted/delivery-viewer/test/viewer.test.ts`, `hosted/delivery-viewer/test/browser/hosted-viewer.spec.ts`, `hosted/delivery-viewer/test/browser/program-hub.spec.ts` |
| 1 | 2 | V26-4105 | `skills/delivery-views/assets/line-map.css`, `skills/delivery-views/assets/program.css`, `hosted/delivery-viewer/test/browser/navigation.spec.ts`, `tests/delivery_views_page/view-transition.test.mjs` |
| 2 | 1 | V26-4104, V26-4106 | `hosted/delivery-viewer/playwright.config.ts`, `hosted/delivery-viewer/test/browser/everywhere.spec.ts`, `hosted/delivery-viewer/test/browser/preload.spec.ts`, `skills/delivery-views/assets/page.js`, `tests/delivery_views_page/page-controller.test.mjs` |
| 3 | 1 | V26-4107 | `hosted/delivery-viewer/README.md`, `docs/hosted-deliveries.md`, `skills/delivery-views/SKILL.md`, `docs/solutions/` |

V26-4103, V26-4104, V26-4106 and V26-4107 share the shell markup, the service, the viewers and the README, so they run in turn in
lane 1. V26-4105 touches only shared CSS and its own specs, and runs beside them. Every story refreshes
`provenance.lock.json` for its own outputs.

## Stories

### V26-4103. Serve each hosted page with its current snapshot embedded, and boot from it

Lane 1, tier 1, not blocked. Test-first. Files: `hosted/delivery-viewer/src/core/service.ts`,
`hosted/delivery-viewer/src/viewer.ts`, `hosted/delivery-viewer/src/view-store.ts`,
`hosted/delivery-viewer/src/program-viewer.ts`, `hosted/delivery-viewer/src/program-store.ts`,
`hosted/conformance/suite.mjs`, `hosted/delivery-viewer/test/conformance/`,
`hosted/delivery-viewer/test/viewer-routes.test.ts`, `hosted/delivery-viewer/test/program-ingestion.test.ts`,
`hosted/delivery-viewer/test/viewer.test.ts`, `hosted/delivery-viewer/test/browser/hosted-viewer.spec.ts` and
`hosted/delivery-viewer/test/browser/program-hub.spec.ts`.

### V26-4104. Show a skeleton and a delayed progress bar while a hosted page waits, never loading words

Lane 1, tier 2, after V26-4103. Test-first. Files: `hosted/delivery-viewer/scripts/build-assets.mjs`,
`hosted/delivery-viewer/src/viewer.css`, `hosted/delivery-viewer/src/viewer.ts`,
`hosted/delivery-viewer/src/program-viewer.ts`, `hosted/delivery-viewer/playwright.config.ts`,
`hosted/delivery-viewer/test/viewer.test.ts` and `hosted/delivery-viewer/test/browser/everywhere.spec.ts`.

### V26-4106. Preload a hosted hub or delivery page when the reader points at its link

Lane 1, tier 2, after V26-4103 and V26-4104. Test-first. Files: `hosted/delivery-viewer/scripts/build-assets.mjs`,
`hosted/delivery-viewer/src/core/service.ts`, `hosted/delivery-viewer/src/viewer.ts`,
`hosted/delivery-viewer/src/program-viewer.ts`, `hosted/delivery-viewer/src/program-store.ts`,
`hosted/delivery-viewer/test/viewer-routes.test.ts`, `hosted/delivery-viewer/test/browser/preload.spec.ts`,
`skills/delivery-views/assets/page.js` and `tests/delivery_views_page/page-controller.test.mjs`.

### V26-4105. Move between hosted pages as one view changing

Lane 2, tier 1, not blocked. Test-first. Files: `skills/delivery-views/assets/line-map.css`,
`skills/delivery-views/assets/program.css`, `hosted/delivery-viewer/test/browser/navigation.spec.ts` and
`tests/delivery_views_page/view-transition.test.mjs`.

### V26-4107. Document how hosted pages load and move

Lane 1, tier 3, after V26-4103, V26-4104, V26-4106 and V26-4105. Sensor-only. Files: `hosted/delivery-viewer/README.md`,
`docs/hosted-deliveries.md`, `skills/delivery-views/SKILL.md` and `docs/solutions/`.

## Test scenarios

- **V26-4103, serving:**
  - A served current `/d/` and `/p/` page holds exactly one inline script. It is the `hosted-cut` block, with keys
    exactly `receipt` and `snapshot`.
  - The receipt equals the `/current` body apart from `serverNow` and `stale`. Those two are bounded by `/current` read
    just before and after the page, as the conformance rule says.
  - The UTF-8 encoding of the `snapshot` string equals the stored snapshot byte for byte.
  - Outside the block, the page holds no public id, title or fingerprint.
  - A snapshot holding `</script>`, `>`, `&`, U+2028 or U+2029 comes out escaped, and its `snapshot` string encodes
    back to the same bytes.
  - The response's renderer preload header names the same asset as the shell's renderer `src`.
  - A v2 delivery gets its frozen shell with no block and no header.
  - A commit landing between the pointer read and the snapshot read, and a missing blob, each serve the shell with
    status 200 and no block.
- **V26-4103, the inline-script guard:** it rejects planted inline scripts with no type, `type="module"` and
  `type="text/javascript"`, and accepts only the `hosted-cut` block.
- **V26-4103, booting:**
  - The viewer's first draw makes no request to `/current` or a snapshot.
  - Its first poll, with the receipt unchanged, fetches no snapshot.
  - **A stale embedded receipt:** for the delivery and the hub viewer alike, a block whose receipt is stale (`stale:
    true`, or `serverNow - sourceConfirmedAt >= 120000`) shows the stale status on its first draw, with no request.
  - **Bytes JavaScript would re-serialize differently:** the snapshot holds `&`, `</script>`, U+2028, a float written
    `1e-07`, and an integer-like key sorted after a string key, as the publisher's Python writes them (for example `"-a"` then
    `"1"`, which JavaScript reorders). That block
    validates and is drawn, with no `/current` or snapshot request. Conformance carries the same fixture.
  - A tampered block (bad digest, wrong id, wrong kind) is never drawn, and the page fetches instead.
- **V26-4103, conformance:**
  - The new rules pass against the Worker and the portable server.
  - They fail against each planted server: one embedding an extra key, one with no block while a cut exists, one
    embedding a stale cut, and one embedding unescaped.
- **V26-4104:**
  - With the block held back and the snapshot delayed, the page shows the skeleton, and the bar appears after 300ms,
    not before.
  - The bar, once shown, stays at least 400ms after the page draws.
  - No loading words are visible at any point, and the status node still announces them.
  - The asset-failure message still shows.
- **V26-4106, the rules:**
  - The rules asset is content-addressed, immutable and typed `application/speculationrules+json`.
  - It matches a same-origin `/p/` and a `/d/` href, and no external href.
  - Current shell responses carry the header, and a v2 shell's response carries none.
  - A v2 `/d/` request with `Sec-Purpose: prefetch;prerender` answers 503 with no body. The same request without it
    serves the frozen shell.
- **V26-4106, in Chromium:**
  - **From a hub Lines row, the delivery's crumb up to `/p/`, and a Go to entry pointing at a hosted page:** pointing
    prerenders the target, and opening it activates with `activationStart > 0`, `#app` already drawn, and no request
    before activation beyond the page load and its assets.
  - A prerendered page polls only after activation.
  - Pointing at a hub row for a v2 delivery makes no `/d/<id>/current` request while the reader hasn't opened it.
    Opening it loads it as now.
- **V26-4106, page.js:**
  - A Go to entry with an `href` is rendered as a link.
  - Enter and a click on it still go through the page controller (one navigation).
- **V26-4106, the hub viewer:** it stops polling on `pagehide` and resumes on `pageshow`.
- **V26-4105:**
  - On the served hub and delivery pages, the corner and the title have the computed `view-transition-name`s.
  - In Chromium with reduced motion overridden to `no-preference`, a move from hub to delivery runs a view transition
    (`pagereveal` with a `viewTransition`).
  - Under the suite's default `reduce`, none runs.
- **Everywhere (WebKit and Chromium):** hub and delivery draw their content with no data request first, and show no
  loading words.

## Sensors

- **Hosted viewer:** `npm run typecheck`, `npm test`, `npm run test:browser` (Chromium, plus the new WebKit project,
  installed with `PLAYWRIGHT_SKIP_BROWSER_GC=1 npx playwright install webkit`), and the conformance fast tier against the
  Worker and the portable server (`hosted.conformance`, `hosted.conformance-node`).
- **Page lane:** `tests/test_delivery_views_page.py`.
- **Corpus:** `scripts/validate-registry.py` and `scripts/update-provenance.py --check`.
- **Before the candidate:** the full suite on macOS with Python 3.11 (`--workers 4 --budget tests/suite-budget.json`).

**Shared resources:**
- **Ports:** the browser specs start their own servers on free ports.
- **Browsers:** the two lanes share the machine's installed Playwright browsers, read-only.
- **The machine:** each lane claims slots for browser and suite runs through the delivery's `gate` and `check`, which
  serialize them by machine claim.
- **Review against the base:** lane 2's `navigation.spec.ts` reads pages served by lane 1's viewer, so it is checked
  again at the base once V26-4103 merges.

## Approval handoffs

1. **The operator approves this plan.** They approved decisions 2 to 4 on 2026-12-07, before review, and approve the
   reviewed plan as a whole.
2. **Tickets:** V26-4103 to V26-4107 are filed under epic V26-4102, and the plan is re-keyed.
3. **Candidate rollout:** the operator approves cutting the candidate, and rolling it out on ESHYFT's viewer, before
   the finish line is checked there.
4. **Promotion:** the operator approves promoting the final.
