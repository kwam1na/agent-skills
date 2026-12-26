# Agent Skills Corpus Guide

Keep this repository metadata-first while the workflow bodies are being
classified. The release surface is deterministic, profile-bound archives plus
their transactional repository lifecycle and fixed Codex and Claude Code
projections. Product generations can include a paired harness runtime. Do not add more hosts, compatibility engines, or
repository-specific overlays without a separately approved unit.

Use outcome names in durable docs and metadata. Keep ticket and plan-unit
identifiers in delivery records rather than standing source language.

`docs/solutions/` holds what past deliveries learned, one note per learning at `docs/solutions/<category>/<slug>-<YYYY-MM-DD>.md`, and is worth searching before changing a mechanism it names or writing another note.

A `candidateRef` naming a review candidate resolves, in this repository, to the
commit whose tree carries the reviewed text. For a verification round the
executor supplies that resolution beside the exact reference text, and a lens
matches the pair by exact text rather than by parsing the reference.

Cut releases at batch boundaries, not per ruling. Operator rulings
accumulate as merged text on the default branch, and one release carries
them. Tag each release with an annotated version tag, `vMAJOR.MINOR.PATCH` with
an optional `-rc.N` and no leading zeros, on a commit merged to the default branch,
usually a merge commit. Major means an adopter must act, minor is additive, and patch changes no
contract. Release ids are `<profile>-<version>`. A tag's version must be strictly
greater than every existing version tag, with a candidate below its final, and its
commit must equal or descend from the highest one's; a backport to an older line is
unsupported. Never move or reuse a release tag. A version tag that never published
may be deleted to clear that guard, which is neither. After pushing the tag, publish it
from your machine with `python3 scripts/release_channel.py publish --tag <tag>` at the repository root. It
builds the tagged tree with `cut-release` in a fresh Python 3.11 environment and publishes
a GitHub release of the same name, carrying its verified product archives, release files
and records, and the hosted delivery service bundle with its `.sha256`; that release is the channel adopters download from. A release edits no file in the repository and
needs no live tracker run. Older set-named tags remain, frozen in place with their
checked-in bytes, and are not version tags, so the publish command refuses them.

A runtime or record-shape change goes out first as a candidate, is applied in one
adopter, and is then promoted by tagging the final version on the same commit. The
final is built again, so its digests differ from the candidate's because its release
id does; an adopter verifies the final's own. See `docs/product-generation.md`.

The default branch is unprotected, and CI on it informs rather than blocks. A merge
can land on red, and it falls to whoever merges to read the result and fix what it
shows. CI does not block a release either: the publish command reads no CI result,
so it publishes whatever CI says about its commit. CI runs only
`cut-release`, on every change request and on each push to the default branch. It runs
no tests, so the full local suite before a tag is the only run of them.

Before tagging, run the full suite locally on macOS with Python 3.11. A release rests
on that run passing. Nothing else checks it, in CI or in the publish command, so it rests
on whoever tags. An earlier run at an identical tree stands in for it when run-delivery's
`lead-suite --covers <commit to tag> --system macOS --python 3.11` names one; the tag's
annotation then cites that run's commit, tree and date. A newer Python can hide what the
declared minimum shows, so a run on one doesn't count. `.python-version` pins `.venv`
to it, the version CI runs:

```bash
uv python install 3.11
python3 scripts/bootstrap-test-environment.py
.venv/bin/python scripts/run-tests.py --workers 4 --budget tests/suite-budget.json
```

That run is checked against the suite's time budget, described below, and exits 3
when every test passed and it went over. A run over its budget does not hold the
release: the tag's annotation says the run went over, and by how much. Any other exit
but 0 means the suite did not pass, and nothing is tagged, unless every failure is a
known flake: a named test that an open flake ticket names, in a test module the release
doesn't change since the previous version tag, reading no path the release changes. A
whole check or module named flaky excuses nothing. A known flake does not hold a release,
and no rerun is needed: the tag's annotation names each such failure and its ticket. Any
other failure holds the tag until it is diagnosed. No delivery's flake declaration applies
at a tag, and no tool reads the tracker for it: whoever tags checks that each ticket is open.

Windows is not validated. Its code fixes and guards stay, unproven, and CI does not
run it.

`runtimeVersion` does not identify runtime bytes: two different runtimes can declare
the same version, so compare digests. `scripts/cut-release.py` prints nothing on
success, so read its exit code and its output directory.

A green local run does not prove another operating system. Reproducing a CI failure has to clear the local environment's variables
first, keeping the runner's baseline, such as `PATH`, `HOME` and the git identity CI
configures, and setting what the workflow's own `env` block sets, because a variable
left in the session's shell can hide the failure. Never point `TMPDIR` under a checkout: every test's folders
would then sit inside the tree the tests read. A local suite run
can leave bytecode under `skills/`, and `scripts/cut-release.py` then fails with
`release.source_validation`. Clear it, then cut again:

```bash
find skills -type d -name __pycache__ -prune -exec rm -rf {} +
```

An instruction that allows a fallback gets read as permission to use it, so a ruling
that withdraws one needs a search by meaning across every skill in its profile, with
absence pins on the synonyms. A lens's follow-up does not outrank a binding ruling:
check it against the rulings before adopting it. A test for "clears and returns"
must include the case where nothing observes the clear.

When a releasable skill changes, update its catalog entry, every selected
profile, and the corresponding provenance output digest in the same change.
`scripts/cut-release.py` earns a release's qualification records against that
release's exact archives, so no record is restamped or checked in. Retained
historical qualification records keep their original bytes.

A plan's lane row for a story that adds a `tests/test_*.py` module also owns
`.agents/orchestration.json` and `tests/test_own_deliveries.py`, because the story
catalogues the module in both, as `docs/own-deliveries.md` says under "Checks". An
output of a `core` profile skill, such as `render_state.py` or a plan-work page,
holds no `https` or non-loopback `http` literal: `core.leakage` refuses one when the
registry is validated, and `python3 scripts/check-core-leakage.py` lists each it finds.

This repository runs its own deliveries through the `linear` generation it has
installed at `.agent-skills/current`, with a standing `.agents/orchestration.json`.
`docs/own-deliveries.md` says how to set a machine up, supply credentials and update
the generation. That generation is what this repository delivers with, not its
source: an edit goes in `skills/`, never under `.agent-skills/`, and reaches a
delivery only once a release holding it is applied.

The run-event command is `python3 -B .agent-skills/current --root . harness emit`,
run from the repository root. A delivery workflow reports its run through it, as
`$compound-delivery-kernel` says, into the run store `harness runs list --json`
names. The live view command is `python3 -B
.agent-skills/current/skills/orchestrate-work/scripts/render_state.py live --dir
.orchestration/state --binding .agents/orchestration.json --if-absent`: it prints
the address of this repository's standing live server, or starts one, whose front
page lists every run while no delivery record exists.

Keep JSON serialized as two-space-indented UTF-8 with a final newline. Bootstrap
the worktree-private test environment before running the sensors; a shared
editable install stores one checkout path in site-packages, so concurrent
worktrees would otherwise replace each other's imported source. Whichever `python3`
runs it, `.venv` is built with the version `.python-version` names, and rebuilt when
it was built on another. `--environment .venv-<name>` builds with the Python running
the script instead, to try a second one:

```bash
python3 scripts/bootstrap-test-environment.py
.venv/bin/python scripts/validate-registry.py
.venv/bin/python tests/test_registry.py
.venv/bin/python -m unittest discover -s tests -t . -p 'test_*.py'
```

The full suite may run through `scripts/run-tests.py` instead of
`unittest discover`; it gives the same verdict across worker processes, and a
merge check may use it the same way:

```bash
.venv/bin/python scripts/run-tests.py
```

It exits 0 when every test passed, 1 when any failed, errored, passed
unexpectedly, timed out or its worker crashed, 2 on a usage error, 3 when every
test passed and the run went over its `--budget`, 5 when no
test ran, and 130 when interrupted, after stopping every worker and what it
started. A unit that hangs is stopped after `--unit-timeout` seconds and named.
Without the option the limit is five times the slowest unit an earlier
`--timings-from` file records, at least 300 seconds, or 1800 seconds with no
usable file; `0` sets no limit.
`--timings PATH` writes what each test took, and names every discovered test, each
skipped one with its reason, and each with no result with its unit's failure.

A test that needs the repository root copies it through `tests/corpus_copy.py`,
which leaves out environments and cannot copy into itself. Several tests that each
change a copy share one `SharedCorpus`, taking it through `restored()`, so each
costs only the files it changes and none sees another's writes. A fixture's own git
repositories use `tests/quiet_git.py`. `scripts/measure-test-writes.py` shows what
each test module writes.

Mark a test class `run_serially = True`, or a module `RUN_SERIALLY = True`,
when it cannot share the machine: a fixed port, a fixed path outside its own
temporary folder, process-wide state, or a race or deadline a fraction of a
second wide.
Mark a class `run_quietly = True`, or a module
`RUN_QUIETLY = True`, when it keeps to its own folders, ports and processes but
waits on real processes within bounds a busy machine can make miss: while it
runs, at most `--quiet-workers` units run in all.

The full suite has a time budget, `tests/suite-budget.json`: how long the whole
run, the units that run alone and the slowest unit may take with `--workers 4`
on the machine it names, with nothing else running. `scripts/run-tests.py
--workers 4 --budget tests/suite-budget.json` checks a run against it. A change
that adds tests keeps the suite inside the budget: it makes its own tests
cheaper, or other tests cheaper in the same change. It never raises a number in
the budget; only the operator does, and the ceilings `tests/test_suite_budget.py`
pins move in that same change. A unit that runs alone is listed in the budget
with its reason, and that test fails until it is: a class that keeps to its own
folders, ports and processes is marked `run_quietly`, never `run_serially`. What
a test costs is mostly the processes it starts, so a new case reuses a fixture a
class already builds before it builds another.

Stop only processes you started, by the pid you recorded, and never by pattern with
`pkill` or `killall`. BSD `pkill` stops reading options at the first pattern, so one
such command, meant for a test's children, signalled other applications across the
machine.

Refresh output digests with the provenance writer rather than by hand. It
recomputes the sha256 of every output `provenance.lock.json` lists, changes
nothing else, leaves a current lock byte for byte, and restores a lock in any
other layout to canonical form; `--skill <id>` limits it
to that catalog skill's entry, and `--check` lists stale outputs and exits 1
without writing. A refusal exits 2 and writes nothing: a malformed lock, or a
listed output that is missing or outside the corpus, so adding or removing an
output stays a deliberate edit to the lock:

```bash
.venv/bin/python scripts/update-provenance.py
```

When a rebase or merge conflicts only in `provenance.lock.json`, take either
side of the lock, run the writer, then validate the registry before continuing.
The writer never adds or removes an output, so when one side added or removed a
listed output, take that side; validating the registry reports any output the
lock no longer lists. When both sides changed which outputs are listed, merge
those lists by hand first, then run the writer.

The `-t .` option enters the test package's dependency guard. Without the test
extra, that guard reports one installation failure before importing the suite.

The page-behaviour lane runs the delivery views' page scripts under Node's
built-in test runner with `jsdom`, through `tests/test_delivery_views_page.py`.
Use Node 24 via the root `.nvmrc` for development. CI qualifies the release on that version
and on the bundled runtime minimum of Node 22.6.0. The page lane is
development-only: bootstrap needs Node.js 20 or newer with npm and runs
`npm ci --ignore-scripts` against the committed `package-lock.json`, installing
into the checkout's own `node_modules/`. No release archive carries the lane's
package files.

On Windows, which is not validated (see above), use `.venv\Scripts\python.exe` for
the sensor commands.

A corpus pin asserts that its phrase is present in the whitespace-normalized
file, not that the phrase sits under any particular heading. Relocating a pinned
phrase under an unrelated heading therefore leaves its pin green, and that is the
accepted contract: the pins guard the repository's durable wording against
deletion and silent rewording, while where a rule sits is a review judgement.
Where a phrase reads off its own position, pin what it depends on, its
neighbouring text carried with it as one phrase or both the expected heading and
the forbidden deeper heading, rather than anchoring every pin in the corpus to
a heading.

Proving a corpus pin red by mutating a file `provenance.lock.json` covers takes
the digests with it. Tests build a release in `setUpClass`, in `setUp`, and in
test bodies, and every such build validates the whole source corpus first, so
mutating the pinned text alone raises `release.source_validation: source corpus
is invalid` across the suite before those assertions run. Mutate the text and
refresh that file's output digest together, so the build succeeds and the pin's
own assertion is what fails, then restore both; a red run carrying
`release.source_validation` errors is a failed proof, not a passed one.

The approved source baseline is Athena commit
`342850073464a2c9b6198d32d11475f5fa5cbe53`. It is evidence for classification
and source provenance, not permission to copy Athena policy into this corpus.
