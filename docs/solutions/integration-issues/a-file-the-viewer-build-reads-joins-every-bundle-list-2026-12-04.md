---
title: A file the hosted viewer's build reads must join every service bundle list
date: 2026-12-04
category: integration-issues
module: hosted-delivery-viewer
problem_type: integration_issue
severity: medium
tags: [hosted, service-bundle, cut-release, merge-queue, conformance]
symptoms: "A story passes its review, gates and full suite, then the merge queue fails hosted.conformance-node with ENOENT on a schema under skills/delivery-views/references/ inside the extracted hosted-bundle"
root_cause: "The viewer's build read a new schema that the release's service bundle file list did not carry, and the lane only ever built the viewer from its own checkout"
resolution_type: config_change
---

# A file the hosted viewer's build reads must join every service bundle list

## Problem

V26-4071 added `skills/delivery-views/references/hosted-program-snapshot.schema.json`,
which the viewer's `generate-validator.mjs` reads at build time. The story passed
five review rounds, its gates and its full suite. In the merge queue,
`hosted.conformance-node` builds the viewer from the release's service bundle,
not from the checkout, and the bundle didn't carry the new schema.

## Symptoms

- `hosted.conformance-node failed: npm run build:node failed (1)`, with
  `ENOENT ... /hosted-bundle-*/extracted/skills/delivery-views/references/<new file>`.
- Every lane-side run of the viewer's tests passed, because they build from the
  working tree, where the file exists.

## What Didn't Work

- Relying on the full suite. Its Python tests don't build the viewer from the bundle.
- Adding the file to `SERVICE_ROOTS` alone. The service has five lists that move together, and tests pin them to each other.

## Solution

Add the new path in the same position to all of:

1. `SERVICE_ROOTS` in `scripts/cut-release.py`, which decides what the bundle holds.
2. The `COPY` lines in `hosted/delivery-viewer/Dockerfile`.
3. Both trigger path lists, `push` and `pull_request`, in `.github/workflows/hosted-delivery-viewer.yml`.
4. The hosted service reader's `paths` in `.agents/orchestration.json`.
5. The reviewed service reader recipe in `docs/own-deliveries.md`, and its pins in `tests/test_own_deliveries.py` `HostedServiceBoundaryTests`.

Then run the nine `hosted.*` checks through `run_delivery.py check <key> hosted.install,...,hosted.conformance-node`
before review. `hosted.conformance-node` builds the viewer from the cut bundle, as the queue does.

## Why This Works

The bundle is an explicit list, by design. It isn't derived from trigger paths or
imports, so nothing fails until something builds from the extracted bundle alone.
Running that check at lane time moves the failure from the queue to before review.

## Prevention

Any story that adds a file the viewer reads at build time, such as a schema, a
font, an asset or a fixture outside an already-listed folder, runs the
`hosted.*` checks before its first review round and names them in its hand-off.

## Related Issues

- `docs/solutions/integration-issues/hosted-service-refuses-cuts-after-a-snapshot-change-2026-11-26.md`
- V26-4066's workflow gap 246 on V26-4071, kept in its archive.
