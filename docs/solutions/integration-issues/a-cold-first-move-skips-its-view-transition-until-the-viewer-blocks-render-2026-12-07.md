---
title: "A cold first move skips its cross-document view transition until the page's viewer script blocks render"
date: 2026-12-07
category: integration-issues
module: hosted-delivery-viewer
problem_type: integration_issue
severity: medium
tags: [view-transitions, chromium, render-blocking, playwright, http-cache]
symptoms: "Moving from the hub to a delivery page ran its view transition only when the delivery's stylesheet or viewer script was already cached; cold, the page appeared with viewTransition null and logged 'ViewTransition opt-in disabled'"
root_cause: "With both the stylesheet and the deferred viewer script cold, Chromium revealed the new page before it had applied the @view-transition opt-in, and aborted the transition"
resolution_type: code_fix
---

# A cold first move skips its cross-document view transition until the page's viewer script blocks render

## Problem

The hosted pages' stylesheets opt into cross-document view transitions (`@view-transition { navigation: auto; }`).
Moving from the hub to a delivery page transitioned only when the delivery's assets were already in the HTTP cache,
so a reader's first move onto any delivery page, the one most likely to be noticed, jumped instead.

## Symptoms

- On the new page, `viewTransition` was `null` (read from `pagereveal`) and the console logged
  `InvalidStateError: Transition was aborted because of invalid state. ViewTransition opt-in disabled`.
- It happened in headless shell and in full Chromium, and only with the delivery's stylesheet and viewer script
  both cold. A move from a delivery back to the hub transitioned.

## What Didn't Work

- Moving `@view-transition` out of its `prefers-reduced-motion` media query: still skipped.
- Reproducing it on a minimal page with a cold large stylesheet and a cold deferred script: it transitioned, so the
  trigger is specific to the real shell and viewer together.
- Bisecting each asset warm, two or three runs each, all consistent: warming only the stylesheet fixed it, and so
  did warming only the viewer script. Warming only the renderer did not. Aborting the viewer request fixed it, and
  delaying it 400ms brought the skip back.

## Solution

Mark the viewer script render-blocking in both shells, delivery and hub
(`hosted/delivery-viewer/scripts/build-assets.mjs`):

```html
<script defer blocking="render" src="/assets/<sha>.js" data-renderer="/assets/<sha>.js"></script>
```

Three of three cold runs then transitioned. The first paint lands about 27–34ms after the response instead of
about 17ms, which is the cost: the page's first paint now waits for that small, immutable, content-addressed script.

## Why This Works

A render-blocking script holds the page's first reveal until it has loaded, so the stylesheet that carries the
opt-in has applied by the time Chromium decides whether the transition runs. Without it, a deferred script still in
flight let Chromium reveal the page in a state where the opt-in wasn't in effect, and the transition was aborted.
The bisection fits this. Either warm asset shortens the window, and a delayed viewer reopens it.

## Prevention

- Test a cross-document view transition on a cold first move, not only after a warm-up navigation. Every
  transition test that visits the target first proves only the warm case.
- Playwright's `context.route` and `page.route` disable the HTTP cache for the routed context, so a spec that
  proxies its pages always runs cold. That's useful for this case, but a spec that means to test a warm move has to
  serve the pages directly.
- When an opt-in lives in a stylesheet and a page has deferred scripts, consider `blocking="render"` on the script
  the first frame depends on, and record the first-paint cost.

## Related Issues

- V26-4105 (delivery V26-4102) found it while adding the view transitions. The delivery record took the shell change
  into V26-4104 as its decision 33.
- `hosted/delivery-viewer/README.md` ("How a page loads") documents the attribute and its cost.
