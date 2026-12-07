---
title: Moving between live view pages without a loading label - Plan
type: feature
date: 2026-12-07
topic: live-view-router-mechanics
reviewSlug: live-view-router-mechanics
execution: code
status: draft
---

# Moving between live view pages without a loading label - Plan

## Goal

A reader moves between a program hub and its deliveries without seeing "Loading the hosted hub…" or "Loading hosted
progress…". A hub or a delivery page draws its content on first paint. A page the reader is about to open is already
loaded when they open it. The move from one page to the next reads as one view changing, not a blank page refilling.

These are a client router's mechanics, borrowed without a single-page app:
- data loaded with the page
- preloading on intent
- holding the current page until the next is ready
- a pending state that only appears after a delay

The operator chose this over a full client-side router on 2026-12-07. Each page stays its own document, so a page pinned
to an older renderer keeps working.

Story keys below are provisional (`RM-1` to `RM-5`). They are re-keyed to tracker items once the plan is approved.

## How pages load today

These facts were read from main at 0f927fc3.

- **Hosted viewer:** `/d/<id>` and `/p/<id>` return a fixed shell, byte for byte, built ahead of time by
  `hosted/delivery-viewer/scripts/build-assets.mjs` (`service.ts:83-89`). It is served `Cache-Control: no-store`
  under a strict content security policy (no inline script, no inline style). The shell holds a visible
  `<p class="hosted-loading">` with the loading words. The page then fetches `/<kind>/<id>/current`, then the
  snapshot, then adds the renderer script, so a first draw waits on five requests in turn (`viewer.ts`,
  `program-viewer.ts`). After that it polls every 5 seconds.
- **The shell is chosen at serve time:** the service already reads the current pointer to pick the shell. A delivery
  whose current receipt names renderer `delivery-line-map/2` gets the retained v2 shell (`renderers/index.json`).
- **Local live view:** every page is drawn by `render.py` with its record embedded as JSON blocks and its scripts
  inlined, so it draws at once and has no loading state. A member page is another live server's root, on its own
  port. To the browser, the hub and its members are separate origins.
- **Links between pages:** plain `<a href>` links (the hub's Lines rows, the crumb up and across) and Go to entries,
  which set `location.href` (`page.js:659`). Nothing preloads a link, and no page declares a view transition.
- **Pinned by tests:**
  - `viewer-routes.test.ts` checks the exact content security policy and forbids an inline script with content.
  - `program-ingestion.test.ts` compares the served shell to the built bytes.
  - `viewer.test.ts:1556` asserts the loading words.
  - The conformance suite requires "the page shell embeds no publisher data" (`suite.mjs:583`) and `no-store` on the
    shell.

## Decisions recorded here

1. **Mechanics without a single-page app** (the operator, 2026-12-07). Every page stays its own document, served as it
   is now.
2. **The served page carries its current snapshot** (proposed; the operator decides at approval). The service already
   reads the current pointer when it serves a page. It also reads the snapshot that pointer names, and writes it into
   the page as one JSON data block, with `<`, `>`, `&` and U+2028/2029 escaped. Its id is `hosted-cut`, and it carries
   the receipt and the bytes the page would otherwise fetch.
   - **Exposure:** the block holds nothing a reader of the same URL can't already fetch from `/current` and
     `snapshots/<digest>`. It holds no capability, publisher id or session.
   - **Policy:** a JSON data block is not executed, so `script-src 'self'` stands unchanged.
   - **What this changes:** the conformance rule "the page shell embeds no publisher data" becomes "the page embeds
     only its current cut, escaped, and no capability". A server implementing the protocol must then embed it.
   - **Why it matters:** this is the change that removes the first-load wait. The other mechanics (preloading,
     transitions) only hide it some of the time.
3. **Preloading through the Speculation Rules header** (proposed). Shell responses carry
   `Speculation-Rules: "/assets/<sha256>.json"`. That rules file is an immutable built asset. It prerenders same-origin
   `/d/*` and `/p/*` links with `moderate` eagerness: pointing at a link for about 200ms, or pressing it.
   - **Why the header:** the rules live outside the shell, so the content security policy and the no-inline-script rule
     both stand.
   - **Browsers:** Chromium prerenders. Other browsers ignore the header and load as now, still drawing at once by
     decision 2.
4. **Pages stay `no-store`** (proposed). Back and forward still load the page again. By decision 2, that reload draws at
   once. Taking the shell to `no-cache` for the back/forward cache is left out: it would change what a shared machine
   keeps of a capability URL.
5. **Local live views are left as they are**, apart from the shared CSS in RM-4. They already draw at once. Their
   members are separate origins, so prerendering and same-origin view transitions don't apply to them.
6. **Release:**
   - **Version:** minor. Nothing an adopter runs breaks before they redeploy their viewer; they gain the mechanics when
     they do.
   - **Candidate first:** it changes the served page's contract, so it goes out as a candidate, is applied and its
     viewer rolled out at one adopter (ESHYFT's dev-deliveries), then promoted.

## Scope

### The page carries its snapshot (RM-1)

- **Serving:** `/d/<id>` and `/p/<id>` serve their shell with the current snapshot embedded, as decision 2 describes.
- **Retained renderers:** a delivery on a retained renderer (v2) keeps its frozen shell, unchanged and without the
  block. Its page fetches as it does now.
- **Booting:** the delivery and hub viewers read `hosted-cut` first.
  - **When it validates:** the receipt passes the same checks as `/current` and the bytes pass the same checks as a
    fetched snapshot. The viewer projects it and loads the renderer at once, then polls as now, starting from that
    receipt.
  - **When it is missing or fails a check:** the page falls back to fetching, as now. A block that fails a check is
    never drawn.
- **No data yet:** a page whose delivery or program has no current cut yet is served without the block and shows its
  pending state (RM-2).
- **Size:** the embedded snapshot obeys the snapshot size limit the store already enforces. Nothing larger is
  embedded.
- **Headers:** unchanged. The page stays `no-store` under the same content security policy.
- **Pins that move:** the conformance rule (`suite.mjs:583`), the inline-script test (`viewer-routes.test.ts:32`, which
  is narrowed to executable scripts), the byte-equality tests (`program-ingestion.test.ts:24,36`, which compare the
  shell with its block removed), and the README's "Trusted browser viewer" section.

### A pending state, not a loading label (RM-2)

- **Shell markup:** both shells replace `<p class="hosted-loading">` with a skeleton of the page's own shape. For a
  delivery, that is the rail and the lines. For a hub, it is the name, the map and the strip, reusing program.css's
  `.bone`.
- **Progress bar:** a thin progress bar sits at the top of the page. It appears only after 300ms, through a CSS
  animation delay, so a page that draws sooner never shows it. Once shown, it stays at least 400ms.
- **Status:** the words stay in the status node for screen readers (`hosted-announce`), never shown on screen while
  loading. The asset-failure message ("Viewer assets unavailable…") and the unavailable and incompatible states are
  shown as now.
- **Pins that move:** `viewer.test.ts:786` and `:1556`.

### Preload on intent (RM-3)

- **Rules:** the build writes the speculation rules file as a content-addressed asset. The service adds the
  `Speculation-Rules` header to `/d/` and `/p/` shell responses, retained shells included.
- **What is preloaded:** same-origin hub and delivery links only:
  - the hub's Lines rows
  - the crumb up to the hub and across to neighbours
  - Go to entries that point at another hosted page, rendered as links so they can be matched
  - Nothing else: external forge links open a new tab and are never preloaded.
- **Background work:** a prerendered page does not poll until it is shown. The viewers start their store on
  `prerenderingchange` when `document.prerendering` is true, so a page pointed at and never opened costs one load.
  This applies to delivery and hub alike. The hub viewer gains the `pagehide`/`pageshow` stop and start the delivery
  viewer already has.

### One view changing (RM-4)

- **The transition:** hosted page CSS declares `@view-transition { navigation: auto; }`. Same-origin moves between
  `/p/` and `/d/` animate the corner (Go to and the theme switch) and the page title in place, and cross-fade the rest.
  The browser keeps the current page painted until the next one renders. With RM-1 and RM-3, that render is the
  content.
- **Reduced motion:** under `prefers-reduced-motion`, there is no animation.
- **Where it lives:** the declaration and the `view-transition-name`s go in the shared `line-map.css` and
  `program.css`. Local pages carry them too and are unaffected, because their moves are cross-origin.

### Documentation (RM-5)

- **`hosted/delivery-viewer/README.md`:** the served page, the embedded cut, speculation rules, the pending state and
  view transitions.
- **`docs/hosted-deliveries.md`:** what an adopter's viewer gains on redeploy, and the conformance change.
- **`skills/delivery-views/SKILL.md`:** how a hosted page loads and how moving between pages works.
- **`docs/solutions/`:** one note if delivery turns up a reusable learning.

## Out of scope

- A client-side router or single-page shell. Changing `no-store` or the back/forward cache (decision 4).
- Local live view navigation (decision 5).
- New page types, or changes to the snapshot or record shapes.
- Retained renderer shells' bytes: v2 is frozen.

## Finish line

All of the following, on ESHYFT's dev-deliveries viewer running the candidate, in desktop Chromium:

1. **First load:** opening the admin data layer hub, or any of its delivery pages, draws its content on first paint.
   No loading words show at any point, and the first draw makes no `/current` or snapshot request.
2. **Preloading:** pointing at a Lines row for about 200ms, then clicking it, shows that delivery's page with
   `activationStart > 0` (prerendered). The crumb back up to the hub behaves the same.
3. **The move:** moving from the hub to a delivery and back animates as one view, with the corner kept in place. With
   reduced motion, it doesn't animate.
4. **No data yet:** a page with no cut yet shows its skeleton, and the progress bar only after 300ms. Throttled to
   slow 3G, it never shows loading words.
5. **Older pages:** a retained v2 delivery page still loads and draws.
6. **Other browsers:** in a browser without speculation rules or view transitions (WebKit in the browser suite),
   items 1, 4 and 5 hold.

## Units and order

| Tier | Lane | Items, in order | Owns |
| --- | --- | --- | --- |
| 1 | 1 | RM-1 | `hosted/delivery-viewer/src/`, `hosted/delivery-viewer/scripts/build-assets.mjs`, `hosted/conformance/`, `hosted/delivery-viewer/test/`, `hosted/delivery-viewer/README.md` |
| 1 | 2 | RM-4 | `skills/delivery-views/assets/line-map.css`, `skills/delivery-views/assets/program.css`, `tests/delivery_views_page/` |
| 2 | 1 | RM-2, RM-3 | `hosted/delivery-viewer/src/viewer.css` |
| 3 | 2 | RM-5 | `docs/hosted-deliveries.md`, `skills/delivery-views/SKILL.md`, `docs/solutions/` |

RM-1, RM-2 and RM-3 share the shell markup, the service and the viewers, so they run in turn in one lane. RM-4 touches
only shared CSS, and runs beside them. Every story refreshes `provenance.lock.json` with its own outputs.

## Stories

### RM-1. Serve each hosted page with its current snapshot embedded, and boot from it

Lane 1, tier 1, not blocked. Test-first. Files: `hosted/delivery-viewer/src/core/service.ts`,
`hosted/delivery-viewer/src/viewer.ts`, `hosted/delivery-viewer/src/view-store.ts`,
`hosted/delivery-viewer/src/program-viewer.ts`, `hosted/delivery-viewer/src/program-store.ts`,
`hosted/conformance/suite.mjs`, `hosted/delivery-viewer/test/` and `hosted/delivery-viewer/README.md`.

### RM-2. Show a skeleton and a delayed progress bar while a hosted page waits, never loading words

Lane 1, tier 2, after RM-1. Test-first. Files: `hosted/delivery-viewer/scripts/build-assets.mjs`,
`hosted/delivery-viewer/src/viewer.css`, `hosted/delivery-viewer/src/viewer.ts`,
`hosted/delivery-viewer/src/program-viewer.ts` and `hosted/delivery-viewer/test/`.

### RM-3. Preload a hosted hub or delivery page when the reader points at its link

Lane 1, tier 2, after RM-1 and RM-2. Test-first. Files: `hosted/delivery-viewer/scripts/build-assets.mjs`,
`hosted/delivery-viewer/src/core/service.ts`, `hosted/delivery-viewer/src/viewer.ts`,
`hosted/delivery-viewer/src/program-viewer.ts`, `hosted/delivery-viewer/src/program-store.ts`,
`hosted/conformance/suite.mjs` and `hosted/delivery-viewer/test/`.

### RM-4. Move between hosted pages as one view changing

Lane 2, tier 1, not blocked. Test-first. Files: `skills/delivery-views/assets/line-map.css`,
`skills/delivery-views/assets/program.css`, `hosted/delivery-viewer/test/browser/navigation.spec.ts` and
`tests/delivery_views_page/`.

### RM-5. Document how hosted pages load and move

Lane 2, tier 3, after RM-1, RM-2, RM-3 and RM-4. Sensor-only. Files: `docs/hosted-deliveries.md`,
`skills/delivery-views/SKILL.md` and `docs/solutions/`.

## Test scenarios

- **RM-1, serving:**
  - A served `/d/` and `/p/` page holds one `hosted-cut` block whose receipt and bytes equal `/current` and the
    snapshot. A snapshot holding `</script>`, U+2028 or `&` comes out escaped and parses back to the same bytes.
  - A v2 delivery gets its frozen shell with no block. A delivery or program with no cut gets the shell with no block.
- **RM-1, booting:**
  - The viewer draws from the block with no request to `/current` or a snapshot before its first draw, then polls from
    that receipt.
  - A tampered block (bad digest, wrong id, wrong kind) is never drawn. The page fetches instead.
- **RM-1, conformance:** the suite's new rule fails against a planted server that embeds a capability, or that embeds
  unescaped.
- **RM-2:**
  - With the snapshot held back, the page shows the skeleton, and the bar appears after 300ms, not before.
  - No loading words are visible at any point, and the status node still announces them.
  - The asset-failure message still shows.
- **RM-3:**
  - The rules asset is content-addressed and immutable. Shell responses carry the header.
  - In Chromium, hovering a Lines row prerenders its page, and opening it activates with `activationStart > 0`.
  - A prerendered page makes no poll before activation.
  - External links never match.
- **RM-4:**
  - The CSS declares the cross-document transition, and the corner and title carry their names.
  - In Chromium, a move from hub to delivery runs a view transition (`pagereveal` with a `viewTransition`).
  - With reduced motion, none runs.
- **Everywhere:** WebKit loads hub and delivery with content on first paint and no loading words.

## Sensors

- **Hosted viewer:** `npm run typecheck`, `npm test`, `npm run test:browser` (Chromium, and WebKit for the "other
  browsers" scenario), and the conformance fast tier against the Worker and the portable server
  (`hosted.conformance`, `hosted.conformance-node`).
- **Page lane:** `tests/test_delivery_views_page.py`.
- **Corpus:** `scripts/validate-registry.py` and `scripts/update-provenance.py --check`.
- **Before the candidate:** the full suite on macOS with Python 3.11 (`--workers 4 --budget tests/suite-budget.json`).

**Shared resources:**
- **Ports:** the browser specs start their own servers on free ports.
- **Browsers:** two lanes running Playwright at once share the machine's installed browsers read-only.
- **The machine:** each lane claims slots for browser and suite runs through the delivery's `gate` and `check`, which
  serialize them by machine claim.
- **Review against the base:** lane 2's view transition spec reads lane 1's served pages, so it is checked again at the
  base once RM-1 merges.

## Approval handoffs

1. **The operator approves this plan**, including decisions 2, 3 and 4. Decision 2 changes the conformance contract.
2. **Tickets:** RM-1 to RM-5 are filed under one epic and the plan is re-keyed.
3. **Candidate rollout:** the operator approves cutting the candidate, and rolling it out on ESHYFT's viewer, before
   the finish line is checked there.
4. **Promotion:** the operator approves promoting the final.
