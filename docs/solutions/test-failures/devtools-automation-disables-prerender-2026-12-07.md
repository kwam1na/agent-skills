---
title: "Chromium never activates a prerender while a DevTools client drives it, so a browser test can't prove speculation rules end to end"
date: 2026-12-07
category: test-failures
module: hosted-delivery-viewer
problem_type: test_failure
severity: medium
tags: [playwright, chromium, prerender, speculation-rules, cdp]
symptoms: "Pointing at a link the served speculation rules match, then opening it, loaded the page fresh: activationStart stayed 0 and CDP reported the prerender as Failure PrerenderingDisabledByDevTools"
root_cause: "Chromium disables prerendering whenever a DevTools protocol client is attached; Playwright in every mode, and Chrome for Testing driven over a bare CDP websocket, are such clients"
resolution_type: test_fix
---

# Chromium never activates a prerender while a DevTools client drives it, so a browser test can't prove speculation rules end to end

## Problem

The hosted viewer's pages carry speculation rules that prerender a hub or delivery link the reader points at. The
planned browser row pointed at a link, opened it, and expected the opened page to be the prerendered one
(`performance.getEntriesByType("navigation")[0].activationStart > 0`). It never was.

## Symptoms

- `activationStart` was 0 after every click, in headless shell, headed Chromium and Chrome for Testing.
- CDP `Preload.prerenderStatusUpdated` reported `Failure` with `PrerenderingDisabledByDevTools`.
- The rules themselves were fine: `Preload.ruleSetUpdated` showed the rule set parsed with no error, and
  `Preload.preloadingAttemptSourcesUpdated` listed the link as a `Prerender` candidate.

## What Didn't Work

- Other Playwright modes: headed, `channel: "chromium"`, a null viewport. Each still attaches over CDP.
- Chrome for Testing launched by hand with `--remote-debugging-port`, driven over a bare CDP websocket. With
  `Preload` and `Page` enabled it reported the same failure. With only `Runtime` and `Input` enabled, no prerender
  ran at all.

## Solution

Prove what automation can observe, and check real activation by hand on a deployed viewer:

- **Candidates:** enable CDP `Preload` and assert `Preload.preloadingAttemptSourcesUpdated` lists the links the
  served rules should match. Chromium lists every matching link as soon as the page loads, so this proves the
  rules match, not that pointing did anything.
- **Pointing:** assert that `Preload.prerenderStatusUpdated` arrives for a link only after the test points at it.
  Chromium sends that event only when it attempts a prerender, so even ending in `PrerenderingDisabledByDevTools`
  it shows that pointing triggered the attempt.
- **The page's prerender path:** force `document.prerendering` to `true` in an init script, assert the page draws
  and makes no data request while "prerendered", then set it back to `false`, dispatch `prerenderingchange`, and
  assert the read follows.
- **By hand:** in desktop Chrome with no DevTools open, point at a link for about a second, open it, then check
  `performance.getEntriesByType("navigation")[0].activationStart > 0` in the opened page's console. Opening
  DevTools before the click would disable the prerender again.

## Why This Works

The status event is Chromium's own record of an attempt, so it separates "the rules match" from "pointing started a
prerender" even though the prerender is then refused. The forced `document.prerendering` page runs the same code a
real prerender would, because the page only reads that property and the `prerenderingchange` event. What remains
unproven by automation is Chromium's own activation, which no attached client can see. Name that gap where the
mechanics are documented rather than leaving a row that can't pass.

## Prevention

- Before writing a browser row for prerendering, bfcache, or another feature DevTools can switch off, check Chromium
  allows it under CDP. Look for a `...DisabledByDevTools` reason in the feature's CDP status events.
- Keep the by-hand check in the docs next to the mechanism, with the console expression that proves it.

## Related Issues

- V26-4106 (delivery V26-4102) found this. Its plan change c1 rewrote the acceptance criterion to the observable
  rows above.
- `hosted/delivery-viewer/test/browser/preload.spec.ts` holds the rows. `hosted/delivery-viewer/README.md` and
  `docs/hosted-deliveries.md` describe the by-hand check.
