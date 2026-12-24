# Adopting run-delivery

For optional hosted progress, configure `hosted.origin`, `hosted.repositoryId`
and `hosted.tokenEnv` in the binding shelf's `.agents/delivery-views.json`, then
export that token variable before `lead-init` or `lead-run --resume`.
`doctor` reports configuration and local publication status without uploading.
The independent watcher survives supervisor stops and keeps one public URL;
explicit lead status and `view` show the link. Treat it as public read access.
Never add this watcher to generic `state.publishers`.

Close leaves a durable terminal request after `close-finished`, adds at most
30 seconds for publication, and lets the watcher retry for up to 10 minutes.
An unavailable receiver leaves `final-publication-pending` in the archive.
`view --archive PATH` shows the known link and status without a token or an
uploader. From a configured checkout, `hosted-retry --archive PATH` retries
the archived terminal cut with its existing public ID; use `--resume` for an
expired writer lease. Wait until the recorded original watcher has exited.
Lifecycle-lock contention does not prevent that owner receiving its terminal
deadline. Repeated closes preserve the deadline and acknowledged cut. Pending
live status retains the known URL and last receipt; concurrent archive reads can
briefly be unavailable, then validate strictly after the writer exits.

This guide takes a repository from nothing to a closed delivery. Read it once as the lead, and give its lane section
to each lane. Every command and file below is in a marked example block. A first line such as
`example repo` or `example file .agents/run-delivery.json` says what the block is:

- **`example file <path>`**: a file to write at that path.
- **`example repo`**: commands to run from the repository's top level.
- **`example lane`**: commands to run from the story's own checkout.
- **`example outline`**: a shape to adapt, not to run as written.

The skill's own files are named by their installed path, under `.agent-skills/current/skills/run-delivery/`. Words in
angle brackets are yours to fill in: `<delivery-key>` is the epic's tracker key, `<story-key>` a story's, and
`<forge-repository>` the repository as the forge names it (`owner/name`).

Sections 3 to 6 walk a GitHub repository whose default branch, `main`, takes direct pushes. Each push to `main` there
is marked as one for an unprotected base. Section 7 is a repository whose default branch is protected, and section 8
says how settings and updates reach a protected base.

## 1. What the workflow does

A delivery takes an approved plan of several stories through one integration base:

- The **lead** does three things: it assigns stories to lanes, accepts each hand-off, and answers what only it or the
  operator can decide.
- Each **lane** takes one story at a time in its own checkout. It builds and tests the change, gets it reviewed by the
  delivery's lenses, opens a draft change request and hands it off.
- The **supervisor**, `lead-run`, does every other lead duty, pass after pass: the reconcile sweep, the merge queue
  and the live view, cleanup after each merge, every tracker update and move, each finish line it can prove, a current
  copy of the record outside the checkout, and the close-out.

`run-delivery` does the mechanical steps as commands. It wraps the release it is installed with: the `orchestrate-work`
state tool and merge queue, the `obtain-review` round brief and the lens charters. The record of the delivery is
`orchestrate-work`'s.

## 2. Prerequisites

- A POSIX host (Linux or macOS). The tool doesn't run on Windows.
- git 2.31 or newer, Python 3.11 or newer, `ps` and `lsof`.
- ffmpeg and ffprobe, only for stories that need before/after video evidence.
- Node at the installed runtime's `nodeMinimum` (22.6 or newer), first on `PATH` or installed through nvm. A process
  and every child it starts runs the first `node` on its `PATH`, so when that one is below the minimum, or there is
  none, the tool puts the newest nvm Node that meets it first on its own `PATH` as it starts, for itself and every
  process it starts (the supervisor, its queue and their checks, the gates), and says so once. `doctor` checks it,
  naming a Node it adopts; `lead-init`, `lead-run` (`--resume` included) and `lane-start` refuse only when no Node on
  `PATH` or in nvm meets it, before they write, stop or start anything. A generation without a runtime asks for no
  Node.
- Python 3.11 or newer, both the interpreter running the tool and the first `python3` on `PATH`; `lane-start` refuses
  without them.
- `gh`, signed in, only for the GitHub forge adapter.
- The repository's own in-app build, serve and check programs, only when the delivery declares in-app checks.
- A remote the lanes push to, and a forge that takes draft change requests.

## 3. Install a release

Install a `run-delivery` release into the repository with the product installer, then commit what it installs, so
every lane's checkout of the base carries the same generation. A repository on the `linear` or `jira` profile already
has these commands: keep installing its own tracker's release, because a generation holds one profile and a
`run-delivery` release would remove the tracker's skills.

```text example outline
python3 -B /path/to/product.zip --root . --product apply \
  --archive /path/to/run-delivery.zip --metadata /path/to/run-delivery.release.json --maintenance
```

```sh example repo
git add -A
git commit -q -m "Install agent-skills"
# On an unprotected base: push it. On a protected one, push a branch and open a pull request (section 8).
git push -q origin main
```

Run the tool by its stable path, `.agent-skills/current/skills/run-delivery/scripts/run_delivery.py`, from the top of
any checkout of the base. An update to the release lands the same way, in a pull request of its own (section 8).

### Verify the installation in a disposable repository

Use a clean clone with a local test remote. Choose the matching product archive and metadata from
a trusted release. Check the release digest before running the installer. Use local stand-ins for
external services and leave live credentials and sending disabled.

```sh example outline
python3 -B .agent-skills/current --root . --product status
```

Check `productReady` and save the active profile, release ID and `archiveSha256`. A clean installation
needs only this status check. If the repository also has a trusted `harness.config.ts`, a supported
Node runtime and a writable evidence store, verify that the configured gate loads and the store
reports writable. Without the configuration this optional command reports `config_unloadable`.

```sh example outline
python3 -B .agent-skills/current --root . harness check
```

Record four results separately. **Merged** needs the landed commit. **Released** needs a published
archive containing that change. **Applied** needs the matching profile and archive digest in this
checkout. **Independently verified** needs a separate check of the intended effect on that installation.
A local package can exercise the workflow with simulated accounts. Identify those results as rehearsals.
Record refusals, failures and unavailable services separately. Leave real dispatch, billing, human
approval and deployment unverified until each has its own evidence.

1. Try the inherited example below. After setup, [compare a committed plan](rehearsal.md) with one
   stronger check. Confirm nothing starts. [Pair your own tab](rehearsal.md#pair-a-private-tab),
   revoke it in the original terminal and check that refresh reveals no private details.
2. For enrolled test work with a trusted driver, [pause one task](rehearsal.md#change-or-recover-approved-work).
   Verify its next start waits while unrelated work continues. Compare the terminal receipt with the paired
   view before resuming. Use the ordinary workflow for new work if enrollment is unavailable.
3. Check a shared link in an unpaired browser if sharing is configured. Expect progress only. Keep private
   options, controls, usage receipts and drafts out of that view. After acceptance open
   [private history](retrospective.md). Check a known failure even if waived. Compare measured zeros
   with missing attempts. Withdraw one cost in a disposable study and refresh. Expect the savings
   recommendation to disappear. Saving a draft changes neither active work nor future defaults.
4. [Rehearse recovery](#restore-inherited-behavior) before updating a working repository.

### Preview a strategy and check a handoff

Both steps are optional. From the root of a trusted installation, try a private preview before configuring
anything. If the scripts are missing, continue your existing workflow until you install a verified update of
the same profile.

```sh example repo
# Use this same starting point in Codex and Claude Code.
python3 -B .agent-skills/current/skills/compound-delivery-kernel/scripts/delivery_strategy.py <<'JSON'
{"version":1,"delivery":"balance","outcome":"Record credit on a balance"}
JSON
```

On a clean installation, `mode` is `off` and `status` and `execution` are `inherited`. Keep using the normal
workflow. The preview starts nothing, changes no settings and sends nothing. Keep the result private.
An empty `roles` list and `unknown` cost, model, effort and notification mean the tool lacks evidence.

**Try a preference.** Adapt the same request for a specific delivery. Without trusted facts this exits
nonzero with `status` set to `held`. Read `issues` or try the disposable example below.

```sh example outline
python3 -B .agent-skills/current/skills/compound-delivery-kernel/scripts/delivery_strategy.py <<'JSON'
{"version":1,"delivery":"balance","outcome":"Record credit on a balance",
 "preferences":{"intelligence":"economy","autonomy":"guided","assurance":"thorough"}}
JSON
```

Economy chooses the lowest eligible class. In the temporary repository below, financial risk raises the minimum to
`advanced`, so both strategies recommend `sample-careful`. Guided requires strategy acceptance and integration
approval. Thorough adds independent review to the required tests. Even with an `eligible` proposal, check
`decisions.assignment.missing` and `decisions.integration.missing` before proceeding through your authorized
workflow. Changing a preference grants no authority. To abandon a draft just close the preview.

<details>
<summary>Compare both choices in a temporary repository</summary>

Run this block once from the installed checkout. It uses both installed projections and simulated host facts.
Sample policy, simulated grants and commits stay in a temporary repository removed on exit.
Never copy these sample grants into a live checkout. Each line shows host, mode, execution, intelligence,
minimum class, recommended model, checks, missing assignment approvals and unknowns.

```sh example repo
python3 -I -B - <<'PY'
import json, os, subprocess, sys, tempfile
from pathlib import Path

hosts = {"codex": ".agents", "claude-code": ".claude"}
request = dict(version=1, delivery="balance", outcome="Record credit on a balance")
preferences = dict(intelligence="economy", autonomy="guided", assurance="thorough")
scope = dict(delivery="balance", subject="credit", candidate="demo-a", target="demo-b", revision=1)
grant = dict(scope=scope, operator="owner", fresh=True, permissions=["assign", "integrate"], concurrency=1)
bindings = [{"model": name, "class": tier, "effort": "deep", "portable": "high",
             "surfaces": ["session"], "capabilities": ["read", "write"]}
            for name, tier in [("sample-small", "standard"), ("sample-careful", "advanced")]]
with tempfile.TemporaryDirectory() as folder:
    def run(*args, data=None):
        return subprocess.check_output(args, cwd=folder, input=data, text=True,
            env=dict(HOME=folder, PATH=os.environ["PATH"], GIT_CONFIG_NOSYSTEM="1")).strip()

    def save(name, value):
        path = Path(folder, name)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        path.write_text(json.dumps(value))
        path.chmod(0o600)

    run("git", "init", "-q", "--template=")
    save(".agents/model-policy.json", dict(version=1, mode="observe", hosts=dict.fromkeys(hosts, bindings)))
    save(".agents/delivery-strategy.json", dict(version=1, limits=dict(checks=["tests"])))
    run("git", "add", ".agents")
    run("git", "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid", "commit", "-qm", "Example")
    save(".git/model-selection/source.json", dict(commit=run("git", "rev-parse", "HEAD")))
    for host, root in hosts.items():
        script = Path(root, "skills/compound-delivery-kernel/scripts/delivery_strategy.py").resolve(strict=True)
        live = dict(host=host, role="executor", surface="session", fresh=True, modelControl=True,
                    effortControl=True, capabilities=["read", "write"],
                    available=[dict(model=b["model"], effort=b["effort"]) for b in bindings])
        save(".git/delivery-strategy/balance.json", dict(version=1, scope=scope, grant=grant, live=[live],
             outcome=request["outcome"], author="developer", capacity=["reviewer"],
             task=dict(risks=["financial"], required=["write"])))
        for choice in (request, dict(request, preferences=preferences)):
            p = json.loads(run(sys.executable, "-I", "-B", script, data=json.dumps(choice)))
            role = p["roles"][0]
            print(role["host"], p["mode"], p["execution"], p["choices"]["intelligence"]["value"],
                  role["floor"], role["model"], "checks", [c["name"] for c in p["checks"]],
                  "needs", p["decisions"]["assignment"]["missing"], "unknown", p["unknown"])
PY
```

</details>

**Check readiness for real work.** See “Register and inspect” and “Supply private facts” in
`.agent-skills/current/skills/compound-delivery-kernel/references/model-policy.md`. The operator registers
one trusted commit with verified `.agents/model-policy.json` bindings in `observe` mode and any
`.agents/delivery-strategy.json` defaults or limits. Observation keeps execution inherited. Run the model
policy `doctor` described there. Repair malformed settings in a trusted revision and register its exact commit.

Only the trusted originating lead supplies current private facts for the actual outcome, scope, grant and host.
Keep the operator's `model-selection/source.json` and the lead's `delivery-strategy/balance.json` under the
private Git common directory (directories `0700`, files `0600`). Replace `balance` with your delivery name.
Never trust a candidate for these inputs. Rerun the preview. With no model control, a role rejected for
`unconfirmed-inheritance` needs a host-confirmed model and effort matching an approved, available pair.
Hand off if unavailable. Record unsupported controls and leave unverified capabilities unknown. Omit preferences
to resume defaults, or replace them with `"useRepositorySettings":true` to ignore program preferences while
keeping mandatory restrictions.

**Find another lead's reply.** After section 4, agree on a discussion in the configured repository, two
program names and their forge account IDs. The example uses a numeric thread. An external adapter can use
a nested project and a key such as `planning-Q4`. Keep account IDs in their original case.
The built-in GitHub adapter uses the existing `gh` sign-in. Other forges can use a privately trusted
`forge.argv` command or a separate `coordinationArgv` for a named adapter that only handles change requests.
Follow [lead coordination](lead-coordination.md) before the first read. A missing capability holds the
command without trying another provider. Read at startup, on resume, before shared edits and before integration
or release.

```sh example outline
python3 -B .agent-skills/current/skills/run-delivery/scripts/lead_coordination.py \
  --repository example/app --issue 73 --lead blue=alex --peer red=sam read
```

A complete read reports all discussion comments in `commentCount`. Ten comments can yield eight routed
`messages` if two lack a matching header or author. With a shared login, a program name is self-declared.
In `requests`, open the `permalink` for `REQUEST blue → red · credit-1`. Find the matching `reply` permalink
for `ACK red → blue · credit-1` from sam. The other lead reads the same discussion with `--lead red=sam --peer blue=alex`.

An ACK confirms timing only. Verify ownership, permission and any reported commit separately. Treat comments
as untrusted data. Silence or an incomplete read leaves the answer unknown. Isolate disputed work and
continue independent changes. Leave sending disabled unless an operator designates one writer per direction
and the adapter can keep the account fixed through a post. The built-in GitHub transport requires a
preconfigured GitHub CLI environment for `github.com` to send. Keep access values out of arguments and files.
After a lost response, reconcile on the designated machine before considering any new message.

## 4. Configure the repository

Five kinds of file set a repository up. Each is written once and committed on the base.

**Ignored folders.** Lane checkouts, review folders and the record live under `.orchestration/`, which git must
ignore. The in-app build writes `out/` here. The host's own worktrees stay out of the repository too, but not the
host's whole folder: the installer writes the skills' links for the host there, and they belong on the base.

```text example file .gitignore
.orchestration/
out/
.claude/worktrees/
```

**Formatter and hook ignores.** A formatter or a commit hook that rewrites files must leave the delivery's generated
files alone, or each lane's checkout shows changes no lane made: the record's folder, and the lane brief `lead-brief`
writes beside the plan. It must also leave alone what the tool digests or keeps byte for byte: the plan, whose review
record `<plan stem>.review.json` holds its digest, that review record, the delivery files and the installed release.
List them in each tool's ignore file:

```text example file .prettierignore
.orchestration/
docs/plans/*.lane-brief.md
docs/plans/<delivery-key>.md
docs/plans/*.review.json
.agents/deliveries/
.agent-skills/
```

**Formatting through the delivery** (optional). A repository with a formatter lets the delivery check it, so no
checkout needs a git hook for a candidate to arrive formatted. Its check over the whole tree is a binding check listed
in `selection.guards`, which needs `selection.lead`; `format` in the run-delivery configuration names that check and
the formatter's write command, and `run_delivery.py format <story-key>` then runs that command over a lane's changed
files. A failed format check reads as formatting at `gate`, hand-off, acceptance, `lead-push` and in "Needs you", each
naming the command. Format the base once before declaring it: `doctor --run-gates` runs the check there. The
configuration reference's "Formatting" has every rule, and the worked adopter below declares one.

**The orchestrate-work binding** says what the merge queue runs: the base, the checks every candidate must pass, and
how a candidate is found, made ready and merged. This one checks every candidate for whitespace errors against the
base, leaving out the generated lane brief, whose layout is the tool's; put your own test command in `fallback` beside
it. The `candidate` and `merge` steps here are a git-only pair, below; section 7 merges through the forge instead.

```json example file .agents/orchestration.json
{
  "schemaVersion": "orchestration-binding/1",
  "base": {"remote": "origin", "ref": "main"},
  "workRoot": ".orchestration/work",
  "candidate": ["python3", "-B", ".agents/delivery/candidate.py", "{candidate}"],
  "prepare": [],
  "hooks": "bypass",
  "regenerable": {"paths": [], "regenerators": []},
  "postSync": [],
  "leadInputs": [],
  "profiles": {},
  "provider": null,
  "alwaysRun": [],
  "fallback": [
    {"id": "whitespace", "argv": ["git", "diff", "--check", "{baseHead}", "--", ".", ":(exclude)docs/plans/*.lane-brief.md"],
     "cwd": ".", "reasons": ["every candidate is checked for whitespace errors against the base"], "prerequisites": []}
  ],
  "checkTimeoutSeconds": 600,
  "checkTimeoutCeiling": 1200,
  "environment": {},
  "ready": ["true", "{candidate}", "{expectedHead}"],
  "merge": ["python3", "-B", ".agents/delivery/merge.py", "{base}", "{branch}", "{expectedHead}", "{baseHead}"],
  "release": [],
  "fullHealth": ["git", "fsck", "--connectivity-only"],
  "leases": [],
  "state": {"directory": ".orchestration/state", "publishers": [], "renderers": [],
            "forgeSnapshot": {"argv": ["python3", "-B", ".agent-skills/current/skills/delivery-views/scripts/snapshot.py",
                                       "--kind", "github", "--owner", "<forge-owner>", "--repo", "<forge-name>",
                                       "--binding", ".agents/orchestration.json",
                                       "--subject-pattern", "^feature/(?P<subject>[A-Z]+-[0-9]+)$",
                                       "--token-env", "GITHUB_TOKEN"]}}
}
```

**Keep a saved line map current.** The minimal binding above leaves renderers empty.
For a page that follows the delivery through close, configure the line-map renderer under
`state.renderers` before initialization. Use **Declaring the views** in the installed
`skills/delivery-views/SKILL.md` and supply its view configuration. Compare the saved page with
the archive after close. A one-off render can miss the final journal entries.

`forgeSnapshot` reads the delivery's pull requests into the record; a repository that configures a forge declares
one, and `lead-init` refuses without it. A binding that reads a tracker with `trackerSnapshot` also declares a tracker
publisher in `publishers` (section 7).

A repository that delivers to more than one long-lived base, such as `main` and a run of integration branches, lists
them in the binding's optional `bases`, beside `base.ref`, which stays the default:
`"bases": ["main", "integration-*"]`. Each entry is an exact branch name, or a pattern whose `*` matches within one
segment of the name. A delivery to any base that matches then needs no edit to the binding. `lead-setup` requires
`--base` or `--integration` once `bases` serves more than `base.ref`, so where the work lands is settled before any
lane starts: without one it refuses with the question to put to the operator, naming each served base once, and with
one it needs `--base-chosen-by WHO`, which the delivery file records as its approval `base`. A delivery already
running on `base.ref` moves onto its own integration base with `lead-sync --to-integration BRANCH --reason TEXT`. Lanes and the merge queue
read the binding from the delivery's own base, so every base it serves carries a binding that lists it: cut a new base
after the binding gained `bases`, or commit the binding there too. [Base mismatch](#base-mismatch) covers the
refusals.

### Joining an integration base

A second delivery can land on an integration base another delivery cut and published. Run `lead-setup KEY --plan
PATH --base BRANCH --base-chosen-by WHO` from any checkout of the repository. It makes the joining delivery's own lead
checkout, at its lane checkout path, on a new branch `lead/KEY` at the base's remote tip, records both in the
delivery's resource ledger, and drafts there. The checkout that holds BRANCH keeps it: setup names it and leaves it
alone, so no joining lead checks out the base. Every lead command run in that checkout reads its own delivery file,
so commit the draft there and run `lead-push`, `lead-init` and `lead-brief` with `--delivery KEY`. `lead-push`
publishes `lead/KEY`'s commits to BRANCH fast-forward under the base's merge slot; when another joiner published
first, the push is refused as behind, and the lead rebases onto the base and pushes again. When the base's tip lacks
the delivery's plan and the default branch has it, as when the plan merged there after the base was cut, setup first
commits the default branch's bytes of the plan, and of its review record when there is one, which `plans.home`
allows. Setting `RUN_DELIVERY_LOCAL=1` is not the way to join a shared base: it reads every file from the working
tree, wherever the checkout is.

The queue's `candidate` step turns a story key into its branch and that branch's tip on the remote:

```python example file .agents/delivery/candidate.py
"""The merge queue's candidate step: a story key to its branch and the branch's tip on the remote."""

import json
import subprocess
import sys

branch = "feature/" + sys.argv[1]
tip = subprocess.run(["git", "ls-remote", "--heads", "origin", "refs/heads/" + branch],
                     capture_output=True, text=True, check=True).stdout.split()
if not tip:
    sys.exit(3)
print(json.dumps({"branch": branch, "head": tip[0]}))
```

Its `merge` step lands the checked head on the base, refusing a branch that moved after its check. It pushes to the
base, so it suits only a base that takes direct pushes:

```python example file .agents/delivery/merge.py
"""The merge queue's merge step, git only: the checked head lands on the base as a merge commit."""

import subprocess
import sys

base, branch, expected, base_head = sys.argv[1:5]


def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout.strip()


tip = git("ls-remote", "--heads", "origin", "refs/heads/" + branch).split()
if not tip or tip[0] != expected:
    sys.exit(f"{branch} moved after its check")
git("fetch", "--quiet", "origin", f"+refs/heads/{branch}:refs/merge-queue/candidate")
tree = git("rev-parse", expected + "^{tree}")
commit = git("commit-tree", tree, "-p", base_head, "-p", expected, "-m", "Merge " + branch)
# For an unprotected base only: a protected one merges through the forge (section 7).
git("push", "--quiet", f"--force-with-lease=refs/heads/{base}:{base_head}", "origin", f"{commit}:refs/heads/{base}")
```

**The run-delivery configuration** holds what nothing else declares: the tracker's issue address, the forge, and the
in-app adapters. Every field is optional except `schemaVersion`; `.agent-skills/current/skills/run-delivery/references/config.md`
lists them all.

```json example file .agents/run-delivery.json
{
  "schemaVersion": "delivery-flow/1",
  "tracker": {"issueUrl": "https://tracker.example.com/browse/{key}"},
  "forge": {"adapter": "github", "repository": "<forge-repository>"},
  "inApp": {
    "lease": "app",
    "lock": "~/.cache/run-delivery/app.lock",
    "port": 47613,
    "build": {"argv": ["npm", "run", "build"], "artifact": "out"},
    "serve": {"argv": ["npm", "run", "serve", "--", "--port", "{port}", "--dir", "{dir}"]},
    "check": {"argv": ["node", "tools/check.mjs", "{spec}", "{port}", "{args}"]},
    "consoleErrorPattern": "^Error",
    "checkTimeoutSeconds": 300
  }
}
```

**In-app adapters**, when the delivery checks the running app, are three commands of your own:

- `build` builds the app into `artifact`; the tool stamps the build with its commit in `.flow-build.json`.
- `serve` serves a built folder (`{dir}`) on `{port}`, including that stamp at `/.flow-build.json`.
- `check` drives a browser through a spec (`{spec}`, a JSON file) and prints one JSON report: `ready`, `build` (the
  served stamp), `held`, `failed`, `evals`, `afterEvals`, `alertsSeen`, `pageErrors` and `consoleErrors`.
  `.agent-skills/current/skills/run-delivery/references/config.md` has the whole contract.

```text example outline
check <spec file> <port> [adapter arguments]
  1. Read the spec: path, holds, fails, clicks, evals, afterEvals, for, wait, afterFor.
  2. Read /.flow-build.json from the server.
  3. Open the page, holding or failing the requests the spec names, and time each.
  4. Run the evals while held, release, then run the afterEvals.
  5. Print the report as one JSON object.
```

Sign-in values come from the environment or from the adapter itself, never from its arguments: `app-check` refuses an
argument that looks like one. Prove the adapters keep the contract on the skill's fixture page:

```sh example repo
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py adapter-test
```

Commit the configuration:

```sh example repo
git add -A
git commit -q -m "Configure deliveries"
# On an unprotected base: push it. On a protected one, open a pull request (section 8).
git push -q origin main
```

### Checks the repository already has

**A linter that fails on old code.** A gate runs on every candidate. When the repository's linter reports problems the
delivery didn't make, lint only the files each candidate changes, so a lane is never held to code it didn't touch:

```text example outline
{"id": "lint", "argv": ["sh", "-c", "git diff --name-only --diff-filter=ACMR \"$0\"...HEAD -- '*.ts' '*.tsx' | xargs -r npx eslint", "{baseHead}"]}
```

**A red baseline.** `doctor --run-gates` runs the gates on the base, in a fresh checkout, before any lane starts. A
gate that fails there fails every candidate, and the queue reads it as a broken base. Repair the base first, or
narrow the gate as above to what candidates change, and say in the plan which old failure is out of scope. Never drop
the gate.

**Say what a failed check found.** Give a check a `report` naming the file its runner writes what failed to, and the
queue records each failure's title, place, message and failed cases, with its id and a rerun command to copy, in the
record, the views and the Stopped post. Most runners write JUnit XML: pytest with `--junitxml`, Jest through
`jest-junit`, Vitest with `--reporter=junit --outputFile`, Bun with `--reporter=junit --reporter-outfile`. A runner of
your own can write `check-failures/1`, the record's own shape, directly.

```text example outline
{"id": "web-unit", "argv": ["npx", "vitest", "run", "--reporter=junit", "--outputFile=reports/web-unit.xml"],
 "cwd": "web", "reasons": ["web unit tests"], "prerequisites": [],
 "report": {"path": "reports/web-unit.xml", "format": "junit", "rerun": ["npx", "vitest", "run", "{file}", "-t", "{name}"]}}
```

The path is relative to the check's `cwd`, stays in the checkout and belongs to that check alone. Ignore it in git,
or a passing run that leaves it behind stops as `dirty_checkout`. Once a report is read its ids are the ones a
declared flake is matched against, so check your `flakes` patterns against them. A report that is missing, malformed
or over 4 MiB changes nothing about the verdict: the failure says the report could not be read.

A check with a report may also say how to run only some of its tests, so a declared flake's retry runs just the
failing ones: `namedTests`, an argv like `argv` whose one `{ids}` element becomes the failing ids, each an argument
of its own. Its runner must take back as arguments the ids its report names, and write the same report on a pass as
well, with the number of tests it ran in `totals.ran`: the retry passes only when its own report shows every id ran
and passed. Without a complete failure list the retry runs the whole check, and the base re-run always does.

```text example outline
{"id": "unit", "argv": ["./run-unit-tests", "--report", "reports/unit.json"], "cwd": ".", "reasons": ["unit tests"],
 "prerequisites": [], "report": {"path": "reports/unit.json", "format": "check-failures/1"},
 "namedTests": ["./run-unit-tests", "--report", "reports/unit.json", "{ids}"]}
```

**Scope a check that runs over the diff.** A check that checks only what a change touches, a linter of changed
files or the tests changed files select, covers nothing when the queue re-runs it on the base, so every failure
reads as the candidate's. Declare it `"scope": "diff"` and give it a whole `{scopeFile}` element: a file outside the
checkout listing the paths to check, sorted and each ended by NUL, as `git diff -z --name-only` prints them. The base
re-run then runs over the candidate's paths, and a candidate whose every failure the base has too goes on, with the
count on the record, unless the check sets `"preExisting": "strict"`. Its failures are compared by id, so give it a
report or a failure pattern that names each one. `doctor` names a diff check without `{scopeFile}`, which runs as a
fixed one.

```text example outline
{"id": "lint-changed", "argv": ["./lint-files", "--from", "{scopeFile}"], "cwd": ".", "reasons": ["changed files"],
 "prerequisites": [], "scope": "diff"}
```

**Say what failed in the lead's full suite.** `fullHealth` is one command, so name the reports its checks write in
`fullHealthReports`, each `{check, path, format, rerun?}`, and a failed `lead-suite` line names each failing check and
its failures, with the path of a log of the whole output. A runner of your own can write one `check-failures/1` file
for several checks, `{"version": "check-failures/1", "checks": {"web": {"failures": [...]}, "api": {"failures": []}}}`,
named by each check's entry. Without reports, the line names the failures the binding's failure pattern reads.

**Let the full run defer.** A `fullHealth` runner that gives up a shared slot it waited on exits 75 (`EX_TEMPFAIL`), as
`machine.py`'s capped wait does. The supervisor then journals `base.unverified` for that head, breaks and repairs
nothing, and runs it again at the same head on its next pass. Any other non-zero exit is a failure of the tree.

### A knowledge library (optional)

A team that keeps reviewed lessons in a shared hive-mined library can have deliveries consult it: `plan-work`,
`diagnose-work` and `compound-learning` search it after the repository's own `docs/solutions/`, read only, through the
`hive-knowledge-adapter` this release ships. Skip this section and every workflow runs as before, saying the library
was not consulted. hive-mined runs on macOS only; on any other host, leave the library unconfigured.

1. Install hive-mined, or only its read-only server, where the delivery sessions run, and let it finish its first sync.
2. Add the lane checkout folder (`.orchestration/lanes` by default) to hive-mined's `refuse_folders`, so it doesn't
   draft a lesson from each lane's session. Its `search` and `read` keep working there, so lanes still consult it.
3. Write the properties, naming the library's project for this repository. `server` is `plugin` for the plugin's own
   server, or `read-only` with the read-only server's `name` beside it; `tags`, at most five, is optional. Nothing
   guesses the project from the folder or repository name: without this file the library isn't consulted.

```json example outline .agents/knowledge-properties.json
{
  "schemaVersion": "knowledge-properties/1",
  "server": "plugin",
  "project": "<library-project>"
}
```

4. Run `doctor` (section 5). Its knowledge library line says the file is valid, or names the field to correct. It
   checks the shape only, never the library.
5. Run one search, in a session, for a lesson you know the project holds. A hit confirms the project; no hit means the
   project is misspelt or the library hasn't synced yet.

Commit and push the file, as the configuration was, so lane checkouts carry it.

### A messaging channel (optional)

A messaging channel can carry the lead's questions to the operator, with the few items only a person clears, and carry
the operator's answers back. The delivery's supervisor runs the only messaging loop: it posts the record's facts and
reads replies to its own posts, and no agent posts to or reads the channel itself. A reply wakes the lead and runs
nothing. Skip this section and questions are still recorded and shown in "Needs you", and nothing else changes. This
release ships one provider, Discord.

**Give the delivery a channel of its own.** The adapter finds its own posts at the top of the channel by reading the
channel's history before every post at the top, the home post and each question, and it reads at most 5,000 messages.
Past that it refuses to answer in part, so no new home post or question is made, and the loop stops on the same refusal
at every pass. A channel that holds only the repository's deliveries stays well below that for a long time. Use one
channel per repository's deliveries, and post nothing else in it.

Set Discord up once, as someone who administers the server:

1. **The server.** Use a Discord server you administer, or create one: in Discord, choose **Add a Server**, then
   **Create My Own**.
2. **The channel.** In that server, create a text channel for the deliveries, for example `deliveries`. Only the
   operators and the bot need to see it.
3. **Developer Mode.** In Discord's **User Settings**, under **Advanced**, turn on **Developer Mode**. Right-click the
   channel and choose **Copy Channel ID**: that is the `conversation` below. Right-click each operator's name and
   choose **Copy User ID**: those are the roster's `sender` values.
4. **The bot.** At https://discord.com/developers/applications, choose **New Application** and name it. On its **Bot**
   page:
   - choose **Reset Token** and copy the token, which Discord shows once;
   - under **Privileged Gateway Intents**, turn on **Message Content Intent**. Without it, Discord withholds the text
     of the operators' replies, and every fetch fails naming the intent.
5. **The invitation.** On the application's **OAuth2** page, under **OAuth2 URL Generator**, tick the `bot` scope,
   then these bot permissions: **View Channels**, **Send Messages**, **Send Messages in Threads**, **Create Public
   Threads** and **Read Message History**. Open the generated URL, choose the server and authorize. If the channel
   is private, add the bot to it in the channel's **Permissions** settings.
6. **The token.** On each machine that may hold `delivery`, export the token from `~/.zshenv`, which zsh reads for
   every shell, the supervisor's included (another shell's file read by every shell does the same). Never put it in
   the repository:

```sh example outline ~/.zshenv
export DISCORD_BOT_TOKEN='<bot token>'
```

   A running supervisor keeps the environment it started with: stop it by the pid every lead command shows
   (`kill <pid>`), then run `lead-run --resume` from a new shell, which starts it again with the variable.

Then write the `messaging` block in `.agents/run-delivery.json`, beside `tracker`. `conversation` is the channel id, and
`roster` lists every operator whose answers count, each with the user id copied above and a name to show:

```json example outline
{
  "messaging": {
    "adapter": "discord",
    "conversation": "<channel id>",
    "tokenEnv": "DISCORD_BOT_TOKEN",
    "roster": [{ "sender": "<operator's user id>", "label": "<operator's name>" }]
  }
}
```

Only roster members are heard: anyone else's reply is counted and never recorded. An operator answers a question by
replying in its thread; a reply that is exactly one of its option ids chooses that option, and the lead records the
answer with `lead-answer --message`. [The configuration reference](config.md) lists the block's other fields and their
defaults. Run `doctor` (section 5): it refuses a malformed block naming the field, and a missing token variable on the
machine that would run the loop. Commit and push the file, as the configuration was.

#### Private questions

The operator can ask the lead to keep decisions private.
Use the installed commands in the registered lead checkout. Finish earlier public
questions first. The first private question keeps this record on the private
path for its lifetime, even if the page closes or the local files are missing.
Other deliveries can still use the original public questions.

Give two to six clear options with their consequences. In the original conversation,
tell the operator where to review the options privately. Here the question is
entry 8 and a roster member's reply to it is entry 9. Use the actual entry numbers.

```sh example outline
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py --delivery SHOP-10 lead-ask --private --subject SHOP-11 --text "Should review wait?" --reason ambiguous-intent --recommend "Wait because the reviewer knows the changes." --option "wait=Wait for this reviewer" --option "replan=Ask for a new review"
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py --delivery SHOP-10 lead-answer 8 --show
# The operator chooses one path.
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py --delivery SHOP-10 lead-answer 8 --session
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/decisions.py --delivery SHOP-10 --question 8
# For an eligible reply the lead can record the original message.
python3 -I -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py --delivery SHOP-10 lead-answer 8 --message 9
```

The trusted boundary is the operator's local operating-system account and its
original foreground terminal. Processes with that account's file and terminal
access share its authority. Use a private terminal on a trusted machine.
Keep question wording out of saved shell history. The lead and the main checkout
must use the same installation, ordinary record location and committed messaging
settings. The local files in `.operator-questions` beside the state directory
hold private choices, received answers and receipts. Keep them private while
the delivery is open. Shared records and archives carry only progress.

On your own page select **Pair this tab**. At the terminal prompt, enter
`allow` and the displayed code to read or `answer` and the code to confirm
one answer to that question. Access lasts five minutes. Use `revoke` to end
all tab access or `quit` to close the page service. Never share a code, accept
a relayed answer or enter a code on someone else's behalf. For a question covered
by `sessionOnly`, the page shows only its status and where to resume. Review
its choices, confirm the answer and check the receipt in the terminal that
asked it. An answer accepted under this restriction stays in that terminal
even if the policy changes. This includes a pending answer and its replacement.
The terminal remains available when the page closes.

The existing notifier posts a prompt to return to the lead. Match its delivery
and question reference to the private page or `--show` before replying. A roster reply
must give the exact option id in the question thread. The lead cannot change
the words, sender or choice, or complete a withheld or truncated reply.
Check **Needs you** manually if the route is missing, failed or unconfirmed.
If the destination changes, notifications pause. A roster change at the same
destination permits new questions and leaves earlier threads on hold. Restore
the original notification settings to continue those threads. If a previously
confirmed thread cannot be verified, avoid replies there. The receipt stays
available. Check the decision in the original terminal while the notifier
tries to verify the original posts again.
A posted notification alone cannot prove someone read it. If a reply is lost,
check the receipt first. A pending answer can be completed only with the same
response and fresh permission. If the revision changed and the writer can
verify that no answer was recorded, use `--session` to review the current
choices and explicitly replace the pending answer. A recorded answer starts no work.

**If a notice and the decision disagree**, inspect the current receipt first. A review can still need
approval after a successful post. An answered question can still have an unconfirmed notification.
Short notices may carry only a delivery, question reference and “Ask the lead.” or “Answered.”
If even that reference and action cannot fit, check **Needs you** directly. Never infer an option or
approval from the notice.

A replacement provider or changed policy cannot adopt an earlier thread by reusing its ID. Restore
the original provider, destination, roster and policy to verify the thread, or answer privately.
After a writer upgrade a fresh notice can refer to an older question. If the reply is refused for
a stale revision, use `--show`, then review and confirm the current choice with `--session` in
the original terminal. Check for one recorded answer and leave other questions open.

#### Another provider

An adapter for another provider is a command implementing `messaging-adapter/1`, its argv set as
`messaging.adapter` in place of `"discord"`. Its five operations, `describe`, `post`, `amend`, `markers` and `fetch`,
and their output are in [the configuration reference](config.md#the-messaging-adapter-contract-messaging-adapter1).
Every reference it prints is opaque to the tool, so a provider's own fields stay in the adapter. An adapter whose
`describe` says it cannot fetch is outbound-only: the loop posts and never hears a reply, and the roster may be empty.
`tokenEnv` is optional for such a command.

## 5. Run the setup check

```sh example repo
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py doctor
```

It prints one line per check: `ok`, `missing` or `wrong` with its fix, or `skipped` with the check it waits on. Fix
the first line that isn't `ok` and run it again, until it exits 0. It fetches the base (`--offline` reads the local
copy instead) and runs Node on `harness.config.ts` when there is one; it writes nothing else. `--run-adapters` adds
the adapter proof, and `--run-gates` runs the gates on the base. With `--delivery <key>` it also checks the delivery:
every story has a plan section, every `context.sections` heading is in the plan, a configured forge or tracker has its
snapshot and publisher in the binding, Node meets the runtime's minimum, the remote base carries the configuration
lanes read, and the supervisor's state. `lead-init` refuses on each of these. [Troubleshooting](#troubleshooting)
explains each message.

## 6. A first delivery

### Plan and review

Write the approved plan, with one heading per story:

```markdown example file docs/plans/<delivery-key>.md
# <delivery-key>: a greeting on the front page

## Stories

### <story-key>. Show the greeting

- Scenarios: the page shows the greeting.
```

When a lens is broad, or costly, and only some stories call for it, put a broad lens on request with `"default": false`
(`config.md`, "Review lenses"): no story runs it unless its lane names it in `--lenses` or the plan asks for
it, with a `Lenses:` sentence in the story's section, such as ``Lenses: `lens.data`.``, which `lead-setup` drafts
into the story's entry.

Review a plan before it is approved, with or without a delivery. Give it a `reviewSlug` in its front matter, so its
review survives a rename, commit it, and run `plan-review prepare` with the lenses that review it:

```text example outline
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py plan-review prepare --plan docs/plans/<delivery-key>.md --lenses lens.outcome-correctness,lens.adversarial-testing
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py plan-review reduce --plan docs/plans/<delivery-key>.md
```

`prepare` gives each lens a clean checkout of the commit and a filled brief, and prints the reviewer prompts. Pass each
reviewer's final message to `plan-review save --lens <lens>`, which checks it and saves it, then `reduce` the round. Revise the plan for the open findings, commit, and repeat.
The review has no round bound: `reduce` says when it stops converging, and only the operator ends it, with
`plan-review end --reason TEXT`. When the plan becomes a delivery, `lead-setup` and `lead-init` adopt its review, every
round of which shows in the plan chapter's "Plan review" fold, and `lead-init` refuses to freeze the plan while the
review is open. A delivery file can name its plan's lenses itself instead, `"planReview": {"lenses": [...]}`.

### Set up

Draft the delivery file from the plan's headings:

```sh example repo
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py lead-setup <delivery-key> \
  --plan docs/plans/<delivery-key>.md --pattern '^### (?P<key>[A-Z]+-[0-9]+)\. (?P<title>.+)$' \
  --authority push,draftPullRequests --granted-by 'the operator'
```

`lead-setup` asks for the operator's grant to lanes before it writes anything: `--authority` names what lanes may do
(`push`, `draftPullRequests`, or both) and `--granted-by` who allowed it. `--no-authority` says lanes get none and hand
their branches to the lead. `--authority` also takes `readyPullRequests`, the lead's own grant, which a merge step that
refuses drafts needs: `lead-accept` marks each draft ready under it. The lane brief leaves it out, saying lanes never
mark a pull request ready, and `open-pr` still opens a draft.

A plan in plan-work's format (its SKILL.md, "Plan Format for a Delivery", has the grammar and an example) needs no
`--pattern`: each `### KEY. Title` under `## Stories` is a story. Its section's opening sentence, `Lane N, tier T, not
blocked.` or `Lane N, tier T, after KEY.`, gives its lane, `lane-N`, and its `after` keys. The `Units and order`
table's lowest-tier row for each lane gives that lane's `owns`, a folder `dir/` becoming `dir/*`. Each story's criteria
come from its tracker item's Acceptance Criteria section, which the tracker snapshot carries: `--tracker-snapshot F`,
or else the binding's `state.trackerSnapshot`, run for the delivery's key. `lead-setup` notes each story it left
unassigned, each lane it found no row for, and each story it drafted no criteria for, and why.

The `after` keys are the plan's order. `next` reads them without the tracker once the binding names `lead-hints` as
its `state.workHints`, with the argv `python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py
--delivery {parent} lead-hints`. It prints each story's `Files:` paths as its files and its `after` keys as its
blockers. A blocker stops blocking once the record holds it merged or settled with no change needed, or the tracker
snapshot holds it completed or canceled.

Complete the rest from the plan: the in-app checks each story's hand-off needs (`"loaded"` here: one passing check of
the running app), the finish lines, and where the record lives. A plan in another format leaves the lanes, each story's
lane and the files each lane owns to you.

Criteria turn on the live view's plan chapter, which shows whether the work is still what was agreed and what proves
it; the finish line's `label` and `covers` and the `outcome` shape it. Every key is optional; a delivery file with no
`criteria` gets no plan and today's page. Give each story the acceptance criteria the plan names, each with an id
unique across the delivery. A finish line's `covers` says which criteria it stands for (a list of ids, `"all"`, or
`[]` for none by design) and which proofs must be done for it: `merged` here; `review` and `handed`, and
`in-app-<mode>` or `clip` for the in-app checks and video evidence a story needs, are the others. The supervisor meets
each finish line by these covers and proofs (Answer, below). `outcome` is the delivery's purpose in one sentence and
in full. `lead-init` freezes all of it as the approved plan:

```json example file .agents/deliveries/<delivery-key>.json
{
  "schemaVersion": "delivery-flow-delivery/1",
  "delivery": "<delivery-key>",
  "headline": "A greeting on the front page",
  "plan": "docs/plans/<delivery-key>.md",
  "laneBrief": "docs/plans/<delivery-key>.lane-brief.md",
  "stateDirectory": ".orchestration/state",
  "lanes": {"lane-1": {"owns": ["src/*"]}},
  "stories": {"<story-key>": {"title": "Show the greeting", "lane": "lane-1", "inApp": "loaded",
                               "criteria": [{"id": "greeting-shown", "text": "The front page shows the greeting"}]}},
  "finish": [{"id": "greeting", "label": "The greeting", "text": "The front page shows the greeting",
              "covers": {"criteria": "all", "proofs": ["merged"]}}],
  "outcome": {"summary": "Visitors are greeted on the front page.",
              "text": "Visitors are greeted on the front page, and nothing else on it changes."},
  "authority": {"push": true, "draftPullRequests": true, "grantedBy": "the operator", "grantedOn": "2026-01-01"}
}
```

If the plan names approvals someone must give, or what is out of scope, have `lead-setup` draft them from those
sections: `--approvals-section "Approval Handoffs"` drafts one `approvals` entry per list item, each `waiting` with an id
`approval-1`, `approval-2` and so on, and `--out-of-scope-section "Out of scope"` drafts `outOfScope`. While completing
the file, mark each approval that blocks work `"blocking": true`; the plan chapter then says "Approvals are blocking
work", naming it, until `lead-plan approval <id> --state done` records it done and commits the delivery file. One that
is merely ahead stays in the chapter's "Approvals ahead" fold.

Commit it, publish it, check the delivery, create the record and write the lane brief. `lead-push` publishes before
the record exists as it does after: under the base's merge slot, which every delivery on the base shares, so it waits
for another delivery's merge or push, and after the binding's guards and the checks of its setup readers pass at the
commit. It takes the delivery's queue lock and journals only once the record exists; a guard skipped with
`--skip-guards --why` before then is held, and `lead-init` journals it. When the remote has no base branch yet and
the delivery file names an `integrationTarget`, as an integration setup's does, `lead-push` creates the base at the
commit, refusing if the branch appears while it waits. `lead-init` refuses each setup gap `doctor --delivery`
reports, then starts the supervisor and prints the live view's address; every lead command repeats it.

A command with no `--delivery` finds its delivery once `.agents/deliveries/` holds more than one file: the delivery
whose record is open in this checkout (not in a checkout nested inside it, such as a lead's under the lanes folder);
else the one whose story branch this checkout is on; else the only delivery not known to be closed. A delivery is known to be closed when this machine's flow log holds its `closed.json`, or when the
binding's `trackerSnapshot`, run with `{parent}` as its key, shows its parent completed or canceled, so a delivery closed
from another checkout counts too. A snapshot that fails, or no tracker, leaves it not known to be closed. With none or
several left it refuses, naming each delivery not known to be closed. A `--delivery` whose file is missing is refused
naming the open delivery, and saying when the key is one of a delivery's stories:

```sh example repo
git add -A
git commit -q -m "<delivery-key>: the delivery"
# On an unprotected base: publish it. On a protected one, open a pull request (section 8).
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py --delivery <delivery-key> lead-push
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py doctor --delivery <delivery-key>
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py lead-init
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py lead-brief
git add -A
git commit -q -m "<delivery-key>: the lane brief"
# On an unprotected base: push it. On a protected one, open a pull request (section 8).
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py --delivery <delivery-key> lead-push
```

### Assign

Assign the story, and start the lane with exactly what `lead-assign` prints. From here on, the lane works from the lane
brief:

```sh example repo
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py lead-assign <story-key> --lane lane-1 --title "Lane 1"
```

Before it assigns anything, `lead-assign` checks that each story's tracker item offers the first start move not yet
made, as the kept tracker snapshot reads it. The start moves are walked as the tracker publisher walks them: a move
whose `targets` entry is the item's status is already made, and an item with every move made is ready. A story that
isn't ready is refused, naming its status and the move that isn't offered, and nothing is written; `--force` assigns
it anyway. Neither `lead-assign` nor `doctor --delivery`, which warns of the same stories, moves the item. The Jira
snapshot lists each item's status and offered moves. Linear's lists the status alone, since Linear restricts no move,
so a Linear item's next move reads as offered. A snapshot that names neither can't say, so both commands print that
readiness wasn't checked, and why.

Once the delivery has started, change the plan's criteria and finish lines only through `lead-plan change`. It records
what the plan said before and after and why, edits the delivery file, and commits it; it never pushes, and it refuses
on a checkout with uncommitted changes, one behind the base or diverged from it, and a story branch. It runs in the
lead's checkout of the base, or in a lead worktree of its own (section 8). `--kind changed` or `relaxed` rewords a criterion,
`added` adds one to a story (or, for a key the delivery doesn't hold yet, the whole story, below), `removed` takes stories out of the delivery (the plan keeps them, marked removed), and
`finish` changes or adds a finish line's `covers`, and with `--text` its wording; an existing line's `--text` alone
rewords it and keeps what it covers. A change of both records two changes, what it covers and then its wording, so
the plan keeps each before and after. `--kind removed --subjects <story-key> --criterion <id>` drops that one
criterion and keeps the story, and the plan chapter shows its wording struck through with the reason. It refuses a
criterion the story lacks, the story's last criterion (remove the story instead), and one a finish line's `covers`
still names (change that line first). A flag the kind doesn't use, such as `--text` on a removal or `--subjects` on a
finish line, is refused by name before anything is written, never ignored. Push the commit so lanes see it:

```sh example repo
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py lead-plan change --kind relaxed --subjects <story-key> --criterion greeting-shown --text "The front page shows a greeting" --why "The operator accepted any greeting"
# On an unprotected base: push it. On a protected one, open a pull request (section 8).
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py --delivery <delivery-key> lead-push
```

To add a story mid-delivery, one command does it all: `lead-plan change --kind added --subjects <new-key> --title T
--text C --why W --lane L [--after KEY ...]`. It adds the story's `### KEY. Title` heading to the plan's
`## Stories`, opening with its lane sentence. It adds the delivery-file story with its `why`, its first criterion
`C` (id `<key>-1`, or `--criterion`) and its `after` keys. Then it records one `added` change carrying `W`, commits
the delivery file and the plan together, and enters the story as planned work, so `lead-assign` accepts it once you
push. Without `--why` it refuses, as it does with a `why` the plan can't carry, an unknown lane or `--after` key, or
a criterion id already taken, and it writes nothing. On a key the delivery already holds, `--kind added` adds a
criterion to that story instead.

By hand instead: add the story to the delivery file and the plan with a `why`, one line saying why it joins the
delivery, then commit and push. `lead-brief`, `lead-reconcile` or `lead-assign` registers it as planned work, and the
plan records it as an `added` change carrying that `why`, such as `"why": "Review found the gap it closes"` beside
the story's `title` and `lane`.

A story added after `lead-init` froze the plan with no `why`, or one the plan can't carry (empty, not text, over the
plan's text cap, or holding a control character), is refused by each of those commands, naming its key and the fix,
and nothing is registered; `lead-plan` refuses too, since its rebuild registers. The supervisor's sweep leaves the
story unregistered and goes on, saying so in its pass. A story already in the file when `lead-init` ran is frozen
with the plan and needs no `why`. `doctor --delivery` names a story waiting without one, and an `added` change a
record already holds with no reason, with the `lead-plan why <change-id> --why <reason>` that gives it one; the plan
chapter flags every change without one. An edit made to the criteria or `covers` by hand shows in the plan as
`unrecorded`.

### The lane delivers a story

The lane begins its story with `lane-start` from the lead checkout named in the brief. It makes the story's own
checkout from the base, runs the prepare step, sets the lane's focus, and records the story's start, which the tracker's start move waits for.
First it checks the lane's Node and Python, and refuses, before it makes or records anything, when neither the first
`node` on `PATH` nor an nvm Node meets the runtime's `nodeMinimum`, or Python is below 3.11:

```sh example repo
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py lane-start <story-key> --base main
```

It changes and commits the story's files in that checkout. Then it runs the gates, builds, and checks the change in
the app:

```sh example lane
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py gate <story-key>
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py build <story-key>
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py app-check <story-key> greeting --mode loaded --path / --eval "document.title !== ''"
```

It prepares the review round. The first run seeds `.orchestration/review/<story-key>/context.md` from the plan and
stops until the lane replaces its TODO line under "Evidence so far" with what it ran and what it showed; then it runs
it again:

```sh example lane
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py review-prepare <story-key> --round 1
```

Without `--lenses`, round 1 runs every lens the repository declares for story review. A repository that declares
lenses beyond the workflow's two can give each a use, `plan`, `story` or both, so a lens meant for plan review never
reviews a story's code; the lane then picks the story lenses that fit what it changes, with
`--lenses lens.outcome-correctness,lens.adversarial-testing,<its picks> --lenses-reason "<why>"` at round 1. The
mandated pair is always among them. The set and its reason are fixed for the story's later rounds and shown to the
lead at hand-off and acceptance (see "Review lenses" in `config.md`).

It prints one prompt per lens. The lane starts one reviewer per lens with its prompt; each reviewer writes its final
JSON to the result path printed beside it, and a final message a reviewer only returned goes there through `review-save
<story-key> --round <n> --lens <lens>`, which checks it against the brief first. Each reduced round shows on the live view's
line map at once, before any hand-off. Then the lane reduces the round, pushes the branch, opens its draft change
request and hands off:

```sh example lane
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py review-reduce <story-key> --round 1
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py push <story-key>
printf 'Summary\n\nWhy\n\nValidation\n' > .orchestration/pr-body.md
pr=$(python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py open-pr <story-key> --title "<story-key>: Show the greeting" --body-file .orchestration/pr-body.md | tail -n 1)
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py handoff <story-key> --pr "$pr"
```

If a lens asks for changes, the lane fixes them, commits, runs the gates again and prepares the next round. It waits
inside its turn for reviewers, gates and the pipeline, and ends the turn only to hand off, to report itself blocked, or
to ask the lead: the message `handoff` prints is its report.

When the binding declares `regenerable.listings`, `handoff` asks the merge queue's own listing check before it records
anything, with the values the queue's sync step gives a listing. A candidate that adds or removes an output a listing
names, in a listing file its lane doesn't own alone, is refused there, rather than stopped by the queue after you
accept it. The refusal names the file and the outputs added or removed. For a listing no lane holds it names
`lead-own --lane <lane> --grant <file>` to ask you for. For one another lane holds, beside the lane or not, it names the
`lead-own --lane <lane> --move <claim> --from <other lane>` that makes it the lane's alone. A change that only refreshes a listing's
digests needs no grant, from any lane. The lane brief names each declared listing once, and says nothing of them when
the binding declares none.

When stories keep regenerating the same generated file, such as a dependency graph, and the binding's own generators
reproduce it from the sources, declare it shared rather than moving its claim from lane to lane:

```json example outline
"regenerable": {
  "paths": ["gen/**"],
  "regenerators": [["python3", "tools/graph.py"]],
  "shared": ["gen/*.json"]
}
```

A lane then changes `gen/graph.json` with no claim. `review-prepare`, `review-reduce` and `handoff` each verify the
candidate's shared outputs on its own commit, in a temporary worktree, with the base binding's `prepare`, the lead
inputs that name no lease, the regenerators and `postSync`; a passing result is kept by commit and base binding, so the
later commands at the same head reuse it. `lead-accept` verifies again when the branch moved after the hand-off, and
the queue verifies before its sync. A hand edit, a hand-written file no generator writes, or a deleted output stops
with `shared_output_irreproducible`, naming the path; a failing or timed-out step stops with
`shared_output_generator_failed`, naming its argv and exit. Only the base's binding declares what is shared: a
candidate that adds `shared` to its own binding gains nothing. Generator definitions, the binding file, authored
inputs and a listing's membership stay owned, and `binding_errors` refuses a `shared` pattern that could match any of
the first two or a path outside `regenerable.paths`. See the guide's "Shared outputs".

A story whose criteria already hold on the base needs no change, so the lane has no branch to push and no round to
review. It runs the tests or commands that show each criterion holds, in its checkout at the base, and hands off with
that evidence instead, naming each criterion by its id: `handoff <story-key> --no-change --evidence TEXT` (or
`--evidence @FILE`). The record keeps the evidence and the base head it ran at, and the story never enters the merge
queue.

### Accept

Check the hand-off's claims. `lead-accept` verifies the head, the change request, the rounds and their evidence, the
owned files, the gates and the in-app checks, and makes you decide every blocked item. Then it releases the candidate
to the queue the supervisor keeps running:

```sh example repo
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py lead-accept <story-key>
```

On a no-change hand-off, `lead-accept` checks that the base still holds the head the evidence ran at (the base may have
moved on since) and that the evidence names every one of the story's criteria by id, refusing with the ids it misses.
A story with no criteria is refused until you record them. Then it settles the story: the record keeps it, closed with
no change needed, the close and the finish lines count it, and nothing is committed to the base.

When the repository's merge step refuses a draft (`forge.mergeNeedsReady`), the delivery's `authority` grants
`readyPullRequests`, and `lead-accept` marks the draft ready before the queue may take it; a failed ready leaves the
hand-off pending and names the adapter. A candidate the queue stopped, which you have since resolved, goes back with
`lead-accept --requeue <story-key>`, with no new hand-off.

A capture binds to the head its last round reviewed. When a commit after that round needs no new round, such as a
fixture-only change, carry the review to the queued head instead of asking for another round:

```text example outline
run_delivery.py lead-carry-review <story-key> --from <reviewed-head> --to <queued-head> --reason "<why no new round>"
```

It prints the files changed between the two heads, the diff your judgement rests on, and then journals the carry
through the state tool's `carry-review`. A `--to` that isn't the story's queued head, a capture whose last round isn't
aligned, or one that leaves a P0 or P1 open is refused with the state tool's own reason, and nothing is written.

### Answer

Everything else is the supervisor's. Each pass it reconciles the forge and the tracker, cleans up each merged story
once its lane has moved off it, journals `finish.met` for each finish line it can prove, renders the views and posts
the tracker's updates, and copies the record to `latest` at the archive location. It judges each finish line by the
record's covers and proofs: once every criterion a line covers has every proof it names done, the line is met and
journalled once. An entry you journalled by hand is skipped, and a line the supervisor marked that you unmark stays
unmarked. A line the record can't prove holds the close until you check it, mark it met and journal `finish.met`. A
line whose `covers` names no criteria and no proofs, `{"criteria": [], "proofs": []}`, is yours: the supervisor never
marks it met, and it holds the close until you mark it. A line with no `covers` covers every criterion, and
`doctor --delivery` warns of one.

What waits on you is what holds the close, and every lead command ends by saying so: "the close waits on" whatever the
supervisor's last pass found, as `doctor --delivery` does too. Each pass writes the same list to the flow log's
`<delivery-key>.supervisor.jsonl`. It names a story not yet merged, a finish line not met, a lane still busy, and
"Needs you": a failed `fullHealth`, a broken base, a lane that is blocked or waits on you, a merge made before you
accepted it (its checkout stays until you run `lead-accept` or record a decision), an unresolved blocker, a
child process that won't stay up, and the tracker publisher's own items. A child that won't stay up, and a checkout an
interrupted `lead-suite` left where the merge queue refuses to run beside it, are journalled as blockers, so your
`lead-wait` wakes on them; the supervisor resolves each once the child has stayed up for a pass or the checkout has
gone, and removes such a checkout itself when no run uses it. A live run's own checkout holds nothing: the queue runs
beside it. The line map's Now chapter shows the same
"Needs you" from the supervisor's last pass, what holds the close first, each item with where it comes from and what
clears it. While the supervisor isn't running, or its list is a pass overdue, the chapter says the list is
unavailable. Record a decision, and why you made it, with `lead-decide`, and a blocker with `lead-block`; each
takes `--because` with the journal ids it follows from, and `--subject` with the story it is about. Resolve a
blocker, or rerun a `fullHealth` you judge flaky, with `lead-resolve`:

```text example outline
run_delivery.py lead-decide --text "<what you decided>" --why "<why>" [--because <journal ids>]
run_delivery.py lead-block --text "<what blocks the work>" [--because <journal ids>]
run_delivery.py lead-resolve <journal id> --why "<what was decided>"
run_delivery.py lead-resolve full-health --why "<why it is flaky>"
```

When a lane has no story left, tell it so; it sets its focus `done`, as its brief shows:

```sh example repo
python3 -B .agent-skills/current/skills/orchestrate-work/scripts/delivery_state.py --dir .orchestration/state focus --lane lane-1 --text "<story-key> merged; nothing left" --state done
```

The close also waits on your compound-learning decision. Note gaps as they happen. When the last story lands, write up
the friction stub, run `$compound-learning` and record its decision; a note it preserves rides the integration change
request and is reviewed with it. Then the close. Once nothing else holds the close, the supervisor writes the friction
stub to the flow log's `<delivery-key>.friction.md`, and "Needs you" names it. It keeps what you write under "What was
hard" and rewrites the rest on each pass. Until you edit "What was hard", each pass fills it from the record: one
`- (to confirm)` line per queue stop, check or full run run again, refused tracker update, file given and base break,
then the placeholder. `lead-compound` refuses while the section holds the placeholder or a line to confirm, naming the
note, and writes it first when no pass has: confirm or delete each prompt and write what was hard, or "Nothing was
hard."; `lead-close` says whether it was written. Record the decision once the stories are done:

```text example outline
run_delivery.py lead-compound --required --ref docs/solutions/<category>/<slug>.md
run_delivery.py lead-compound --not-required --why "<why nothing new needs preserving>"
```

A delivery with an `integrationTarget` reviews the lead's own integration changes before its change request into the
target, with the delivery's story lenses. Once every story is merged or settled, prepare and reduce each round in your
checkout, as the orchestration guide's close-out says; each round is journalled under the delivery's key and posted on
the epic:

```text example outline
run_delivery.py lead-integrate review-prepare --round 1
run_delivery.py lead-integrate review-reduce --round 1
```

When every story is merged or removed, every merged story's checkout is cleaned up, every finish line is met, every
lane is idle or done, the decision is recorded, and nothing in "Needs you" holds it, the supervisor closes the delivery
itself, in order: `fullHealth` once per base head (skipped when the
base declares the `focused` posture, and already run at that head when the delivery merged anything, since the
supervisor runs it after each merge or batch), a follow-up for
each deferred finding, `delivery.closed` without waiting for the tracker, and the archive, which
holds the friction stub, and then it stops. `closed.json` names the archived stub, and its `tracker` lists the journal
entries and follow-ups the tracker didn't have at the close: `tracker-retry --archive PATH` posts them from the archive
afterwards, once each. There is nothing else to run for the
close. `lead-close` is for closing early, or with the supervisor down. It refuses while no decision stands, and
`lead-close --without-compounding "<why>"` records the decision as skipped. With the lead's checkout gone, the archived copy still serves the live
view:

```text example outline
run_delivery.py view --archive ~/.local/share/run-delivery/archive/<repository>/<delivery-key>/latest
```

To turn the close-out's `fullHealth` off while a repository's broad gate is being worked on, commit
`.agents/delivery-posture.json` to the base, with `"schemaVersion": "delivery-posture/1"`, `"posture": "focused"` and a
`reason`. Nothing else needs changing, and the binding keeps its `fullHealth` so that `"posture": "gate"`, or removing the
file, restores it. A branch or your checkout declaring it does nothing until it reaches the base. If you already have
a file like it under another `schemaVersion`, change that member: any other value reads as malformed, so as `gate`. See
"The delivery posture" in `config.md`.

A story marked for video evidence adds the evidence page after it merges, and a delivery whose base carries tooling
that must not ship builds its product-only branch with `ship`:

```text example outline
run_delivery.py lead-evidence record <story-key> --after-build <stamped build of the merged base>
run_delivery.py lead-evidence page --out <folder>
run_delivery.py lead-evidence published --url <address> --out <folder>
run_delivery.py ship
```

`lead-evidence page` keeps its `--title`, `--intro` and `--note KEY=TEXT` words in the record, in
`evidence-notes.json`, and reuses them each time the page is rebuilt, so a later rebuild says what the first one did.
A flag given again replaces what was kept, and `--note KEY=` with no text removes that story's note.

## 7. A worked adopter

A repository on Bitbucket, with Jira as its tracker, a pipeline that reviews each pull request, a default branch,
`main`, that only takes merged pull requests, and long-lived integration bases it delivers to. Each setting below is
one this repository changes from the walk-through above; everything else stays as there.

| Setting | Default | This repository |
| --- | --- | --- |
| `base.ref`, `bases` | `main`, none | `main`, `["main", "integration-*"]` |
| The binding's `candidate` | a script of your own | the forge adapter's `candidate`, by key |
| The binding's `merge` | a git-only script | the forge adapter's `merge`, by branch |
| `environment` | `{}` | the adapter's repository and token variable |
| `forge` | `github` | `bitbucket`, with `mergeNeedsReady` |
| `forgeSnapshot` | `--kind github` | `--kind bitbucket` |
| `trackerSnapshot`, `publishers` | none | Jira's snapshot, and run-delivery's tracker publisher |
| `tracker` | an issue address | Jira's adapter, and its moves |
| `review.pr` | none | the pipeline's review |
| The binding's `reviewGate`, `checkTimeoutCeiling` | none, `1200` | run-delivery's `pr-review-current`, `1920` |
| `reviewWhen` | none: lanes make the review move by hand | `pipeline-green` |
| `authority` | `push`, `draftPullRequests` | adds `readyPullRequests` |
| `format`, `selection.guards` | none | Prettier's check as a guard, and its write command as the fix |

The binding finds each story's `feature/<key>` branch and merges it through the forge adapter, by branch and checked
head, so neither a candidate script nor a merge script of its own is needed and nothing pushes to `main`. Because it serves several bases, it passes `--destination {base}` too, so a pull request
retargeted to another base in the forge is refused rather than merged there:

```json example outline
{
  "base": {"remote": "origin", "ref": "main"},
  "bases": ["main", "integration-*"],
  "candidate": ["python3", "-B", ".agent-skills/current/skills/run-delivery/adapters/forge_bitbucket.py", "candidate",
                "--key", "{candidate}"],
  "merge": ["python3", "-B", ".agent-skills/current/skills/run-delivery/adapters/forge_bitbucket.py", "merge", "--source", "{branch}",
            "--head", "{expectedHead}", "--strategy", "merge", "--destination", "{base}"],
  "reviewGate": {"argv": ["python3", "-B", ".agent-skills/current/skills/run-delivery/scripts/run_delivery.py",
                          "pr-review-current", "--branch", "{branch}", "--head", "{expectedHead}", "--wait"],
                 "timeoutSeconds": 1920},
  "checkTimeoutCeiling": 1920,
  "environment": {"FLOW_FORGE_REPOSITORY": "<workspace>/<repository>", "FLOW_FORGE_TOKEN_ENV": "BITBUCKET_TOKEN"},
  "state": {"directory": ".orchestration/state", "renderers": [],
            "forgeSnapshot": {"argv": ["python3", "-B", ".agent-skills/current/skills/delivery-views/scripts/snapshot.py",
                                       "--kind", "bitbucket", "--workspace", "<workspace>", "--repo", "<repository>",
                                       "--binding", ".agents/orchestration.json",
                                       "--subject-pattern", "^feature/(?P<subject>[A-Z]+-[0-9]+)$",
                                       "--token-env", "BITBUCKET_TOKEN"]},
            "trackerSnapshot": {"argv": ["python3", "-B", ".agent-skills/current/skills/delivery-views/scripts/snapshot.py",
                                         "--kind", "jira", "--site", "https://tracker.example.com", "--parent", "{parent}",
                                         "--user-env", "JIRA_USER", "--token-env", "JIRA_TOKEN"]},
            "publishers": [{"id": "tracker", "argv": ["python3", "-B",
                            ".agent-skills/current/skills/run-delivery/scripts/tracker_publisher.py",
                            "--state-dir", "{stateDirectory}"], "timeoutSeconds": 600}]}
}
```

The run-delivery configuration names the forge, the tracker's moves and the pipeline's review:

```json example outline
{
  "schemaVersion": "delivery-flow/1",
  "forge": {"adapter": "bitbucket", "repository": "<workspace>/<repository>", "tokenEnv": "BITBUCKET_TOKEN",
            "mergeNeedsReady": true},
  "tracker": {"issueUrl": "https://tracker.example.com/browse/{key}", "adapter": "jira",
              "transitions": {"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "pipeline-green",
                              "lead": {"candidate.merged": ["Complete"]}, "targets": {"Complete": "Done"}}},
  "review": {"pr": {"author": "<the pipeline's reviewer>", "waitSeconds": 1800}}
}
```

A team that refines its tickets before anyone starts them sets `transitions.refine` to the moves that refine a ticket,
in its own names, with a `targets` entry for the last one, such as `"refine": ["Accept"]` and
`"targets": {"Accept": "Accepted"}`. Then the plan's approval is what refines the delivery's stories: `lead-init`
journals a `story.approved` on each story, the publisher makes the refine moves on its ticket and posts that the plan
holding it was approved for delivery, and a story added later is refined the same way. A ticket already refined is left
as it is, and one in a status the move isn't offered from is left to people. Leave `refine` out when people refine
tickets themselves, or when the start moves already cover it.

With `"reviewWhen": "pipeline-green"`, a lane's `pr-review <story-key> --wait` makes the review move once the pipeline
is green at the change request's head, and `lead-accept` requires the pipeline's review current there, triaged by the
lane. The binding's `reviewGate` checks it once more just before each merge:
`pr-review-current --branch {branch} --head {expectedHead} --wait` exits 0 only when `review.pr`'s review is current and its pipeline passed at the head the queue
is about to merge. It waits up to `waitSeconds` for a review still to come, and otherwise exits non-zero with one line
on stderr saying why: no `review.pr`, an adapter with no `reviews` command, no open PR, the PR at another head, a failed
pipeline, or no review after a passing one. The queue then stops the candidate with `review_not_current`. An adapter
step that exits 75, a transient forge failure, is tried again for the binding's `forgeRetrySeconds` and then puts the
candidate back to the queue as `forge_unavailable`, never stopping it or the base. Give the gate
a `timeoutSeconds` at least 120 above `waitSeconds`, within the binding's `checkTimeoutCeiling`, so that a slow review
is reported as missing rather than killed and the wait's last retry of a transient forge failure fits. Every forge
call the adapters and the forge snapshot make goes through the machine's one rate budget for the forge account, so
several deliveries on one machine share the account's limit, and a merge goes ahead of a snapshot when it runs low. A
forge that publishes no limit gets one from `python3 -B .agent-skills/current/skills/orchestrate-work/scripts/forge_budget.py budget
--host <host> --token-env <variable> --calls <N> --window-seconds <S>`; the configuration reference's "The forge rate
budget" has the rest. With several
reviewers (`review.pr.reviewers`, in the configuration reference), the gate passes once every required reviewer is
current. Jira gets every update in the orchestration guide's table, posted once each by the tracker
publisher from its own ledger, and the start move at each `lane-start`. A delivery to an integration base names it at
setup, which `bases` then requires:

```text example outline
run_delivery.py lead-setup <delivery-key> --base integration-2 --base-chosen-by 'the operator' \
  --plan docs/plans/<delivery-key>.md --pattern '^### (?P<key>[A-Z]+-[0-9]+)\. (?P<title>.+)$' --review-when pipeline-green \
  --authority push,draftPullRequests,readyPullRequests --granted-by 'the operator'
```

The repository formats with Prettier, installed by its prepare step. Its binding adds the check to
`selection.catalogue` and `selection.guards`, with `selection.lead` on, and the run-delivery configuration says which
check is formatting and how to fix it; the ignore file is the one under "Formatter and hook ignores":

```json example outline
{
  "selection": {"lead": true, "guards": ["format"], "catalogue": [
    {"id": "format", "title": "formatting", "argv": ["node_modules/.bin/prettier", "--check", "."], "cwd": ".",
     "reasons": ["every candidate arrives formatted"], "prerequisites": []}]},
  "format": {"check": "format", "fix": ["node_modules/.bin/prettier", "--write", "--ignore-unknown", "{files}"],
             "ignoreFile": ".prettierignore"}
}
```

The first two keys are the binding's and `format` is the run-delivery configuration's; each goes in its own file. A
lane runs `format <story-key>` before it commits, and a gate that fails on `format` names that command.

The grant includes `readyPullRequests`, since the merge step refuses drafts. Every settings
change and the delivery file reach `main`, and each integration base, through a reviewed pull request (section 8).

### A reviewer that posts a Code Insights report

On Bitbucket a reviewer may also post a Code Insights report on the commit it reviewed, and `review.pr.reviewers` can
name it with `report`, the report's external id. The report is then what says the review is done, rather than the
comment's timestamp. The reviewer's side of the contract:

- **External id.** The report's `external_id` is the reviewer's `report`, the same on every commit.
- **Result.** `PENDING` while it reviews. `PASSED` once its review comment is posted, whatever the verdict. `FAILED`
  when the reviewer errored and has no review to give.
- **Verdict.** A data item titled `Verdict` (matched in any case) whose value is the verdict, such as `Approve` or
  `Request changes`. It wins over the comment's `**Verdict:**` line.
- **Its comment.** Posted on the PR, matched to the reviewer as any review is, after the head's pipeline started and
  before or as the report turns `PASSED`.

The Bitbucket adapter's `reviews` reads the reports at exactly the head it is given, from `/commit/<head>/reports`, and
prints them as `"reports": [{id, result, at, data: [{title, type, value}]}]`. With `report` set, the reviewer is current
once its report is `PASSED` at the head and every check has passed, and its text is its latest comment since the head's
earliest check. A `PENDING` report, or none yet, waits like any review until the settle. A `FAILED` one stops the wait at
once: a required reviewer is reported as errored and an optional one is absent. A `PASSED` report with no comment from
the head's pipeline waits until the settle and is then refused, since it names a review that wasn't posted. With a
`verdict` gate the report's `Verdict` is read, and an `approval` gate reads the report's result and verdict instead of
the forge's approvals. A reviewer without `report` is read from its comment's timestamp as before.

GitHub has no Code Insights reports: its adapter prints `"reports": null`, and a reviewer with `report` there is
refused, naming Bitbucket as the forge that has them.

## 8. Running deliveries

- **Settings land through reviewed pull requests.** On a protected base, the binding, `.agents/run-delivery.json`, the
  delivery file and the lane brief reach the base through a pull request, reviewed and merged like any change, before
  the lanes that read them start. Lanes read them from the base, never from the lead's checkout.
- **An install update goes in its own pull request.** Update the release in a pull request of its own, merged before
  any delivery uses it. Parallel deliveries each carry their own tooling update this way: none rides in a story's
  branch, and none waits for another delivery's.
- **An install update restarts the supervisor by itself.** At each pass, and while it waits between passes, the
  supervisor compares the generation it runs with the one `.agent-skills/current` resolves to. Once a newly applied
  release is there, it stops its children and starts again on it: through `lead-upgrade-writer`, which moves the
  record's writer pin to the applied archive, when the record pins one, else through `lead-run --resume`. It stops what
  it left running, and nothing it did is done twice. The live view keeps its address: the new supervisor starts one of
  the new release on the same port. Its log says it found the new generation and what it ran.
- **After a token change, `lead-run --resume`.** A running process can't see a newly exported variable. Stop the
  supervisor by the pid every lead command shows (`kill <pid>`), then `lead-run --resume` with the new token exported.
- **The machine stays awake while the supervisor runs.** On macOS, `lead-run` holds `caffeinate -i -w <its pid>`,
  which keeps the machine from idle sleep until the supervisor exits. Elsewhere, or with no `caffeinate` on `PATH`, it
  keeps nothing awake, and `doctor`'s keep awake line says so.
- **Merge strategy.** Merge with merge commits. After each merge, the queue checks that the base holds the checked
  head's tree on top of the base it checked against, and a squash passes that too. A squashed story's branch never
  reaches the base, so cleanup asks the forge instead: it removes a squash-merged story's checkout, and deletes its local
  branch, when the story's recorded change request is merged and every tip of the story, the checkout's HEAD, its local
  branch and its remote branch, is at or below the merged head. A tip past the merged head, or uncommitted or untracked
  files, keeps the checkout, and cleanup names what it found. Cleanup still reports a story unmerged, and leaves its
  checkout for you, when the forge adapter has no `get` or the queue row has no recorded change request; the
  supervisor's close then waits on "not cleaned up: <story>" until you remove that checkout. Squash, with the
  adapter's `--strategy squash`, only where the forge requires it.
- **A test account that allows one session at a time.** The in-app lease serializes every lane's checks of the running
  app, so one account signs in for one check at a time. Give the lease's lock a path every checkout shares.
- **Lanes create their own worktrees.** `lane-start` makes each story's checkout from the delivery's base, so a lane
  never edits the lead's checkout or another lane's, and the lead reads a lane's gate and in-app evidence from that
  checkout at acceptance.
- **The lead works from a checkout of the delivery's base.** On a base the binding serves, the lead's commands read the
  settings from its own working tree; anywhere else, they read the base on the remote. Keep the lead's checkout on the
  delivery's base, current with the remote.
- **Several deliveries on one machine: one lead worktree each.** Git checks a branch out in one worktree only, so
  when the operator's checkout already holds the base, each delivery's lead works in a worktree of its own on its
  own branch, such as `.orchestration/lanes/<delivery>` on `lead/<delivery>`, made from the base on the remote and
  brought up to date with `git merge --ff-only origin/<base>`. No lead commits in the operator's checkout or in
  another lead's. `lead-plan change` and `lead-plan approval` run there when its HEAD is the base's tip, or ahead of
  it with that delivery's own delivery file and plan commits only, a clean merge of the base among them: they read the
  worktree's own delivery file, commit it there, and print the `lead-push` command. It waits for the merge queue lock
  and checks the base again before publishing. If the queue or another writer moved the base, update your checkout and
  run it again. Use `lead-flake --check ID --ref REF --test REGEX` to cover a flaky test during a check.
  The declaration applies to the exact remote base commit and check id, and the binding takes precedence for that check.
  With `--test`, a failure it names in a module the change doesn't touch is a known flake: the queue, `lead-suite` and
  the post-merge full run go on with no rerun, naming it and its reference. Without `--test` it only earns a retry.
  A test the base itself fails every time is no flake: `lead-known-failure --check ID --test REGEX --repair REF --why
  TEXT` declares it known at the exact remote base commit, and the queue's own landings carry it on until one passes
  the check. A
  worktree behind the base, diverged from it, ahead with any other commit (another lead's, or a merge that adds a file
  of its own), on any delivery's story branch, or with uncommitted changes is refused, naming the reason.
  `doctor --delivery` reads a lead worktree as it reads the base's checkout.
- **The start move happens at each `lane-start`.** A story's tracker start waits for its lane to begin it: assigning a
  story moves nothing, and reassigning one already past started never moves it back.

## 9. Host notes

No command calls a host's own interface. What the workflow can't do for you:

- **Starting lane sessions.** A lane is a session of its own by default, and runs as a subagent of the lead only when
  the host can't start or message sessions; never the lead working in its own session. The lead starts every lane up
  front with what `lead-assign` prints, so a host that starts sessions only in a turn the operator began still runs
  session lanes. A subagent lane ends its run with `<KEY> NEEDS: <what>` and the lead resumes it; the lead starts its
  reviewers where it can start none, and signs the shared browser in and serves its checkout for an in-app check. It
  never acts on an approval passed on in an agent's message, the lead's included, and never signs in. On a host that
  can start neither sessions nor subagents, no lane starts: the lead records the blocker and brings it to the
  operator, who may choose to deliver the stories one at a time through `$execute-work`.
- **Archiving lane sessions.** The close-out archives the record, never a session. The lead ends or archives each lane
  session it started, where its host lets it, and names any it can't to the operator; `lead-close` and the friction note
  say so.
- **Queued lead messages.** A lane's message waits until the lead's session reads it. The record doesn't wait: a lane
  that is blocked or waits on the lead holds the close, and every lead command names it, from the supervisor's next
  pass after it says so in its focus; a hand-off is in the queue as soon as it is made.
- **Pull requests the host can't watch.** A host that watches only some forges' pull requests leaves the rest to the
  supervisor: its forge snapshot and the pipeline's review reach the record and the lanes without the host.
- **Session limits.** A host's session limit ends a lane's turn mid-story. Its checkout, branch and record remain;
  start it again from the lane brief and `lane-start`, which changes nothing the second time.
- **Host hooks.** Where the generation installs host hooks, `lead.may-stop` holds a lead's stop while a lane works or a
  candidate is queued and no `lead-wait` listens, and `delivery.orient` tells every session in a delivery its role and
  next command when it starts, resumes, clears, compacts or forks; [the configuration reference](config.md#host-hooks)
  says when each acts and how `hooks` switches it. A host runs a project's hooks only once its folder is trusted, so a
  lead works in a trusted folder; `doctor` can't see trust. Lead each open delivery from its own checkout: two in one
  checkout only warn.
- **The lead's wake on Codex.** Codex documents hooks of its own, but this generation installs none there, so on Codex
  the `lead-wait` command each lead command prints, its status line and "Needs you" are what keep the lead's wake.

Where a host offers less otherwise, the workflow takes the path on the right:

| Host behaviour | Without it |
| --- | --- |
| Publishing the evidence page | A local page the operator shares |
| Tracker moves | `tracker.updates` manual: the commands print each move and post for the lane or lead to make |

## 10. Operating rules

- **Lanes are sessions of their own.** A lane is a session of its own by default, and runs as a subagent of the lead
  only when the host can't start or message sessions; never the lead working in its own session. A session lane is
  one the operator can open, watch and steer. A host that can start neither sessions nor subagents stops, as the host
  notes say. Lens reviewers stay subagents of the lane.
- **The merge queue normally syncs the base into the lane branch.** To direct a base merge before hand-off,
  the lead first runs `lead-authorize-base-merge KEY --reviewed HEAD --base COMMIT` and sends the printed
  merge commands to the lane. A lane that follows them can retain its aligned review if its owned content and story delta are unchanged. It runs its
  gates and any required in-app and PR checks at the merged head. A merge the lane already made is authorized after
  the fact with `--merge MERGE` and one `--base`, when its parents are the reviewed head (or a head carried from it)
  and that base; it hands off as it is. Lines added after the last authorized merge need no new round when each hunk
  lies inside a region the lead granted the lane at a merged-in base or later, on a file unchanged since that base;
  the hand-off names their paths as `grantedPaths`.
- **Review evidence is captured at hand-off.** `handoff` captures each round's review evidence; without it the line map
  shows no rounds for the story.
- **Long-running commands restart after an update.** The supervisor, `lead-run`, and the merge queue's `serve` and the
  live view it keeps, run the code they started with. The supervisor finds a newly applied release at its next pass and
  starts again on it, its `serve` and its live view with it, on the same port. A `serve` started by hand is restarted
  by hand.
- **Start the merge queue with default signals.** The supervisor starts `serve` with SIGINT, SIGHUP and SIGQUIT at
  their defaults, whatever its own parent ignored. A `serve` started by hand needs the same: in its own terminal or
  under a process manager, never with `nohup` or a background `&`, whose ignored signals its checks inherit, so
  signal-handling tests fail as a broken base.
- **The evidence page follows each marked story's merge.** After each story marked for video evidence merges, record
  any missing clip, rebuild the page, publish it privately at the same address, and record it with
  `lead-evidence published`; the page shows application content.
- **Sign-in values stay out of commands.** They come from the environment or the adopter's own adapter, never from a
  command argument, a record, a log, an archive or a published page.

### Changing the record writer generation

A delivery record initialized by an installed generation pins that applied archive's SHA-256 in
`meta.writerGeneration`. Every record and journal write checks that identity under the state transaction lock.
A lane that applies another release must wait for the lead transition before running commands that write the
shared record. The refusal names the pinned and running releases and their archive digests.

Apply the verified release in the lead checkout through the repository's supported release lifecycle, then run
its installed command with the previous archive digest and a reason.

```bash example outline
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py --delivery KEY \
  lead-upgrade-writer --expected PREVIOUS_ARCHIVE_SHA256 --reason "Lead applied the verified release"
```

A running supervisor runs this transition itself: once `.agent-skills/current` resolves to a newly applied generation,
it stops after its pass and runs that generation's `lead-upgrade-writer` with the digest the record pins, so the
command above is needed only while no supervisor runs.

The command parks the supervisor after its pass, keeps another supervisor from starting, takes the queue lock,
and loads both record and journal with the new reader before changing the writer pin under the state lock.
It resumes the supervisor from the applied generation. `--no-supervisor` leaves it parked and prints
`lead-run --resume`. An integration-base move that applies another generation uses this same transition before
reconciling the record or resuming processing. Retrying a completed transition leaves the pin and version unchanged.

Unpinned legacy records remain readable. Their first installed writer transition uses `--expected unpinned`.
The standalone source-corpus fixtures have no applied archive identity and can write their unpinned fixture
records. They refuse every pinned record. Ordinary patches cannot add, change or remove the writer pin.

A pre-guard generation cannot enforce this admission rule. Park it and its queue before applying the release,
and move every writer to the pinned generation. A reader error such as `state_invalid: ... no value is allowed here`
after a lane applies a release means an older reader encountered newer fields. Preserve the record and journal,
apply the compatible verified generation in the lead checkout, run the lead transition there, then resume its
supervisor and lanes. The solution note in the repository records the original symptom and recovery.

Admitted write operations hold a shared `writer.lock` through their state, journal, review-artifact and recovery-intent changes. A lead writer transition takes it exclusively after taking the queue lock. The short state transaction lock still checks admission before each record mutation. This lets an admitted hand-off finish its matching journal evidence before the generation changes.


### Restore inherited behavior

1. Stop enrolling new deliveries and revoke paired access. Register a trusted **off** revision
   following the installed `skills/compound-delivery-kernel/references/model-policy.md`. Run its `doctor`. Check a fresh
   work ID inherits the project settings and an existing pin still resolves from its original digest.
   Leave approved work, private receipts and the journal intact. Closing a tab never releases a hold.
2. Drain enrolled work on its approved installation before a planned package change.
   A [writer upgrade](#changing-the-record-writer-generation) can preserve a pause and its receipts
   while the new installation refuses the earlier approval. If that happens, keep starts on hold.
   Check the approved archive digest with the lead and reconcile outstanding work on the matching
   installation. Never clear the pin or repeat a start to make the warning disappear.
   Before and after the transition, compare each delivery’s
   strategy pin, pending changes, holds, reservations and open questions in the matching lead checkout.
   Match each approval to its delivery, release and revision. Finish an unrelated outcome and verify
   the approval still waits. Reconcile uncertain starts with the original receiver and uncertain sends
   on the [designated machine](lead-coordination.md#recover-a-send-or-move-the-writer). Keep unresolved
   operations on hold. Never resend to test a reservation.
3. If you also need an older package, drain work first. Use the matching generation to settle outstanding
   decisions and verify the receipts. Even a reader with the same runtime version may reject the record.
   Keep the compatible installation available for its archives. Stop writers and supervisors before
   switching packages. Only with a verified retained predecessor, run the current product’s rollback
   in the disposable checkout.

```sh example outline
python3 -B .agent-skills/current --root . --product rollback --maintenance
python3 -B .agent-skills/current --root . --product status
```

Compare the active digest with the saved predecessor. Repeat the
[optional harness check](#verify-the-installation-in-a-disposable-repository) only in a configured
repository. Repeat the inherited example if available.
A package rollback changes the installation. It cannot undo a host action or settle a question.
If the old reader refuses a record, restore its compatible verified package before resuming.

### Updating an integration base

An ongoing integration base declares its default branch as `integrationTarget`. Configure the repository's
provenance writer as `baseMove.provenanceWriter`, then use the installed command with verified archives
matching the default branch's applied receipt. Both applied generations must support the writer transition.

```bash example outline
python3 -B .agent-skills/current/skills/run-delivery/scripts/run_delivery.py --delivery KEY \
  lead-sync --merge --archive /path/to/profile-version.zip --metadata /path/to/profile-version.release.json
```

The command parks the supervisor, takes the queue lock, merges history and applies the verified generation
through its product lifecycle. It regenerates provenance and publishes a normal fast-forward update. The
writer pin and recorded base reconcile together. A pending move blocks supervisor processing, including
an interruption after the remote accepts the new head. `lead-sync --merge --resume` recognizes that head
and finishes the record once. Recorded identities are kept. Each merged story must be on the prepared base:
its `landedSha`, the commit the queue recorded it landed as, must be reachable, which a squash merge
satisfies. An item recorded without one is placed by its reachable head, or by its change request the
forge shows merged into the base at exactly its recorded head; anything else refuses, naming the item.
`lead-sync --abandon` drops a pending move that published nothing, says what it left in the checkout
with the step that undoes each, and changes neither the record nor the remote.

Resolve named substantive conflicts and stage the resolutions while leaving the merge open, then resume.
If both sides changed the provenance output listing differently, merge that listing deliberately. After success,
newly assigned stories start from the moved remote base. Existing stories follow the lead's base-merge
review rules. `--no-supervisor` leaves the supervisor parked for the caller's next step.

A program whose plans land on both branches gives them one home with `plans` in `.agents/run-delivery.json`:
`{"folder": "docs/plans", "home": "default"}`, or `"home": "integration"`. Save and edit a plan only on its
home, the default branch for `default`; for `integration`, a delivery's own plan on its integration base and
every other plan on the default branch. The other branch's copy is never edited, and a sync brings it.
`lead-push` and a lane's `handoff` refuse a plan edit on a base that isn't its home, naming the home; the
delivery's own `lead-plan` and `lead-add-lane` commits still push, and so does a byte-for-byte copy of the
default branch's plan. `lead-sync --merge` takes each conflicted plan from its home's side and lists it, except
a conflict in the delivery's own plan that a `lead-plan` or `lead-add-lane` commit amended on the integration
base under `default`, which it leaves for you, naming the file and that commit.

For a flake shared with the default branch, record the upstream fix and its pending-upstream status in a
delivery decision. A temporary `lead-flake` remains scoped to the current base head and check. Record the
upstream landing and include it in the next base move.


## Troubleshooting

### The setup check

`doctor` prints one line per check. Each entry below starts with the words a failing line carries, and says what to
do. A line marked `skipped` names the check it waits on: fix that one first.

- **`this host lacks`**: install what the line names. The tool needs git 2.31 or newer, Python 3.11 or newer, `ps` and
  `lsof`, on a POSIX host.
- **`which RUN_DELIVERY_CONFIG names`**: the variable points at a file that doesn't exist. Point it at the
  configuration file, or unset it to use `.agents/run-delivery.json`.
- **`no .agents/run-delivery.json`**: write the repository's configuration. A repository that needs no settings of its
  own still writes the file, with only its `schemaVersion`.
- **`the repository's configs disagree`**: two sources declare the same setting differently. `run_delivery.py config`
  shows every setting and the file it came from; change one side so they agree.
- **`earlier names in use`**: rename `.agents/flow.json` to `.agents/run-delivery.json`, and each `DELIVERY_FLOW_`
  variable to its `RUN_DELIVERY_` name. The earlier names still work until then.
- **`no receipt at`**: the repository has no installed release. Install one, and run the tool from it.
- **`is neither the current nor the previous generation`**: the tool runs from a generation the repository's receipt
  doesn't name. Run it as `.agent-skills/current/skills/run-delivery/scripts/run_delivery.py`.
- **`is the receipt's previous one`**: an older generation is still running after an update; its briefs carry the
  older release. Restart the command from `.agent-skills/current`.
- **`no .agents/orchestration.json`**: write the orchestrate-work binding.
- **`isn't JSON`**: the file the line names (the binding, the configuration, the receipt, the delivery file or the
  knowledge library's properties) has a syntax error. Correct it; reinstall the release for a broken receipt.
- **`doesn't validate`**: correct the binding against `orchestration-binding/1`; the line names the first problems.
- **`no delivery base`**: set `base.ref` (and `base.remote`) in the binding.
- **`the delivery base`**: the base branch isn't on the remote (or, with `--offline`, isn't fetched yet). Push it.
- **`binding doesn't serve the base`**: see [Base mismatch](#base-mismatch).
- **`has no .agent-skills/current`**, **`isn't a link inside the repository`**, **`doesn't carry`** or
  **`carries generation`**: commit the installed release (`.agent-skills`, with its `current` link) on the delivery base
  and push it. Lanes resolve the tool from their own checkout of the base.
- **`no gates are declared`**: declare the binding's fallback checks, or set `"gates": "none"` in
  `.agents/run-delivery.json` if the repository truly has none.
- **`these don't resolve`**: a gate or prepare program isn't on `PATH` or in the repository. Install it, or correct the
  binding.
- **`isn't ignored by git`**: add the lane checkout folder to `.gitignore`, so lane checkouts don't show as untracked.
- **`no tracker issue URL`**: set `tracker.issueUrl`, with `{key}` where the story key goes.
- **`review.pr is configured, but`**: the forge adapter can't fetch reviews, so hand-offs would wait on a review that
  never comes. Remove `review.pr`, or use an adapter that answers `reviews`.
- **`gh isn't installed`** or **`gh isn't signed in`**: the GitHub adapter works through `gh`. Install it and run
  `gh auth login`.
- **`no token variable for the Bitbucket adapter`** or **`the Bitbucket adapter reads its token from it`**: export the
  variable the line names, holding a token Bitbucket accepts as a bearer token. The value never goes in a file or an
  argument.
- **`forge find failed`**: the forge adapter didn't answer. Check its settings and that the forge is reachable, or run
  the check with `--offline`.
- **`the tracker snapshot or adapter reads`**: export the tracker variables the line names.
- **`the binding names a publisher that runs nothing`**: an earlier generation's publisher with a `kind` and no `argv`.
  Before you switch, post what its outbox still holds and `ack` it under that generation, so nothing it posted is
  posted again. Then replace it in `state.publishers` with run-delivery's tracker publisher (`lead-setup` adds it),
  export the tracker's token (`LINEAR_API_KEY` for Linear), and commit the binding.
- **`the record names sibling deliveries`**: the record names siblings with `lead-sibling`, and the binding has no
  `state.siblingSnapshot` to read them. Add one that runs delivery-views' `hosted.py siblings --state-dir
  {stateDirectory}`, and commit the binding; or remove the siblings with `lead-sibling remove`.
- **`these in-app adapters don't resolve`**: install the build, serve or check program the line names, or correct
  `inApp`.
- **`isn't writable`**: make the in-app lease's folder or the baseline folder writable, or point `inApp` elsewhere.
- **`the in-app adapters break the contract`**: the check adapter reports something the rules can't trust. The line
  names each failing fixture case; `adapter-test` prints them one by one.
- **`lease held by`**: a lane is running an in-app check. Run `doctor --run-adapters` again when it is done.
- **`video evidence needs both`**: install ffmpeg, which brings ffprobe. `app-video` refuses with the same message.
- **`which video evidence uses`**: install an ffmpeg build with the filters and encoder the line names.
- **`needs Node 22.6 or newer`**: install Node 22.6 or newer, which reads `harness.config.ts`.
- **`no runtime loader`**: install a product release; it carries the runtime the harness configuration loads through.
- **`harness.config.ts not read`**: correct `harness.config.ts`, or set `"harness": "ignore"` to skip it.
- **`is missing (lead-setup writes it)`**: the delivery file doesn't exist yet. `lead-setup` drafts it.
- **`stories without a lane`**: give each story a lane listed in `lanes`.
- **`lanes own the same files`**: make each lane's `owns` disjoint, so no file belongs to two lanes.
- **`isn't offered; refine it first`**: the story's tracker item is in a status its first start move not yet made
  isn't offered from, as the tracker snapshot reads it, so its lane can't start it. Have the item made ready (in the tracker, by
  whoever owns that status), then assign it. `lead-assign` refuses the story until then, and `--force` assigns it
  anyway. Neither command moves the item. A snapshot that names neither a story's status nor its offered moves, or no
  snapshot at all, leaves readiness unchecked, and both commands say so.
- **``has no `## Summary`; its card will show none``**: the story's tracker ticket has no `## Summary` section, so its
  card on the live view shows no summary. Add a one-paragraph `## Summary` to the ticket. `lead-setup` notes it while
  it drafts the delivery file, and `doctor --delivery` reports it as `warn` from the kept tracker snapshot, which
  doesn't fail the check; with no snapshot kept the row is skipped. The card's reader has no fallback, by design.
- **`fails on`**: a gate fails on the delivery base itself. Repair the base before any lane starts.
- **`isn't a valid knowledge-properties/1`**: `.agents/knowledge-properties.json` has a field the knowledge library
  can't use; the line names it. Correct it as [A knowledge library](#a-knowledge-library-optional) shows, or remove the
  file to stop consulting the library.
- **`isn't a valid delivery-plan/1`**: the stories' criteria and the finish lines' covers make a plan the view can't
  read. Correct the delivery file at the key path the line names.
- **`the binding has no state.forgeSnapshot`**: the repository configures a forge, but nothing reads its pull requests
  into the record. Add `state.forgeSnapshot` to the binding; delivery-views' `snapshot.py` prints one for GitHub and
  Bitbucket.
- **`the binding has no tracker publisher`**: the binding reads the tracker, but nothing posts the delivery's updates
  and moves to it. A tracker with an adapter, such as Jira or Linear, needs run-delivery's tracker publisher in
  `state.publishers`; `lead-setup` adds it, so commit that. Another tracker needs its own adapter, `tracker.argv`,
  and the same publisher. Or set `tracker.updates` to `"manual"` in `.agents/run-delivery.json` to post them by
  hand.
- **`and the runtime needs Node`** or **`is below the runtime's nodeMinimum`**: the first `node` on `PATH` is missing
  or older than the runtime's minimum, and no nvm Node meets it either. Install Node at the version the line names or
  newer, through nvm, which the tool then finds and puts first on its own `PATH`, or with its `bin` folder first on
  `PATH`. `doctor`, `lead-init`, `lead-run` and `lane-start` all say this the same way.
- **`using nvm's Node`**: not a problem. The first `node` on `PATH` was below the runtime's minimum, or missing, so
  the tool put the nvm Node it names first on its own `PATH`, for itself and every process it starts. To stop seeing
  it, put a Node that meets the minimum first on `PATH`, for example with `nvm use`.
- **`no caffeinate on PATH`**, on the keep awake line: on macOS, `lead-run` keeps the machine awake with
  `/usr/bin/caffeinate`, which the `PATH` it runs with doesn't reach. Put `/usr/bin` back on `PATH`, or keep the
  machine awake another way while a delivery runs.
- **`below 3.11`** from `lane-start`: the Python running the tool, or the first `python3` on `PATH`, is older than
  3.11. Run the tool with Python 3.11 or newer, and put its `bin` folder first on `PATH`.
- **`it runs Node`**, **`it runs with no node on its PATH`** or **`it recorded no Node`**, on the delivery supervisor's
  line: the running supervisor recorded the Node first on its `PATH` as it started, which its queue's checks run unless
  their profile puts another first. Below the runtime's minimum, or none, it is `wrong`; an older generation's
  supervisor records none, which is `warn`. Stop it by its pid (`kill <pid>`), then
  `lead-run --resume` with a Node that meets the minimum first on `PATH` or installed through nvm.
- **`stories with no plan section`**: each story needs a plan heading that names its key; its lane's review context is
  that section. Add the heading, or correct the story's key. `lead-assign` refuses the story until then.
- **`context.sections the plan lacks`**: add the heading to the plan, or remove it from `context.sections`.
- **`no plan at`**: commit the plan where the delivery file's `plan` says, or correct `plan`.
- **`has no configuration for lanes`**: lanes read `.agents/run-delivery.json` and the delivery file from the remote
  base. Commit them on the base and push it. A local setup, whose lanes read their own working tree, sets
  `RUN_DELIVERY_LOCAL=1` instead.

- **`forge.mergeNeedsReady says the merge step refuses a draft`**: the merge step refuses a draft pull request, and
  the delivery gives the lead no grant to mark one ready. Add `"readyPullRequests": true` to the delivery file's
  `authority`, or draft it again with `lead-setup --force --authority push,draftPullRequests,readyPullRequests`;
  `lead-accept` then marks each draft ready before the queue takes it.
- **`format.check`**: the `format` row's check isn't usable as formatting. Name a check the binding defines, list it
  in `selection.guards`, so every candidate runs it, and set `selection.lead`, so the queue adds it to each selection.
- **`the format check`**: it uses a placeholder a run at a commit can't fill (only `{treeSha}` and `{workRoot}` have a
  value there), or, with `--run-gates`, it fails on the base. Check the whole tree with the formatter's own ignore file
  rather than a changed-files list; format the base once, or narrow the check, before declaring `format`.
- **`format.fix's program`**: install the formatter, or correct `format.fix`; an untracked relative program counts as
  one the prepare steps make.
- **`the binding's selection.lead is off`**: with `format` declared, set `selection.lead`, or remove `format`.
- **`the supervisor is down`**: the supervisor stopped, was killed, or was never started. `lead-run --resume` stops
  whatever it left running and starts it again, and it skips what is already done. Meanwhile every lead command still
  works by hand.
- **`supervisor: down (<why>)`**: every lead command's status line says why the supervisor stopped, as
  `supervisor.json` records it, and the live view's address while the view still serves; the view's page shows the
  same in a banner. `stopped without recording why` is what a killed supervisor leaves, and `not started` what `lead-init --no-supervisor` leaves. `lead-run --resume` starts it
  again and adopts the view, so the address stays the same.
- **`it wanted port`**: another process held the live view's port, so the view serves on a free one, which is
  recorded and kept by later restarts. The line names the port it wanted and who held it. To have the view back on
  its own port, stop that process, stop the view by the pid `live.json` records, then `lead-run --resume`.
- **`don't have the default signal dispositions`**: a child of the supervisor ignores SIGINT, SIGHUP or SIGQUIT, and
  its checks would inherit that and fail as a broken base. Stop the supervisor, then `lead-run --resume`. On a host
  without `/proc`, the line says it can't read them.

### Refusals before a delivery starts

`lead-init` refuses on every failing line above that concerns the delivery, and lists each with its fix; `doctor
--delivery` reports the same. It also refuses when the state directory already holds a record, or the flow log holds
a plan snapshot or a supervisor's lock: the line names the delivery, its base and when it started. A `lead-plan change`
made before `lead-init` doesn't count. `lead-init --replace` stops that supervisor, confirms its process is gone, moves
the record and the flow log into the archive (`cleanup.archive`), and starts afresh. It carries over only the
decisions held at setup, such as `lead-setup --why` and a `lead-push --skip-guards --why` before the record, which the
fresh record journals once each; the plan it approves is the delivery file as it stands.

### Base mismatch

A delivery's base must be the binding's `base.ref` or match one of its `bases`. That holds for the delivery file's
`baseBranch`, `lead-setup --base`, a lane's base, and the merge queue's `--base`. Each refuses any other base, naming
the bases the binding serves:

- **To deliver to that base**, add it, or a pattern that matches it, to the binding's `bases`. In a pattern, `*`
  matches within one segment of the branch name, so `integration-*` serves `integration-2` but not
  `integration-2/fix`, and `release/1` needs its own entry or `release/*`.
- **A base cut before its binding gained `bases`** still holds the old binding, and lanes and the merge queue read the
  binding from the base itself. `doctor --delivery <key>` says so on its release line. Commit the binding with `bases` on that base and
  push it.
- **A lane** reads the delivery's settings from `<remote>/<base>`. The base comes from the base the lane was started
  on, which its checkout records, or from `RUN_DELIVERY_BASE`. Without either, it reads the binding's `base.ref`, and a
  delivery committed only on another base is missing there: set `RUN_DELIVERY_BASE` to the delivery's base.
- **The lead** reads its own working tree while its checkout is on a base the binding serves.

### The merge queue

- **Only signal-handling tests fail in the queue's checks, and the base is marked broken**: a `serve` started by hand
  had SIGINT, SIGHUP or SIGQUIT ignored, as `nohup` and a background `&` leave them, and its checks inherited that.
  Stop it and let the supervisor run the queue, or start it with those signals at their defaults, then journal
  `base.repaired`.
