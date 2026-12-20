#!/usr/bin/env python3
"""run-delivery forge adapter for GitHub, through the `gh` CLI (which keeps its own sign-in).

  candidate --key KEY [--prefix P]                       -> {"branch": P+KEY, "head": its tip} (P defaults to feature/)
  find --source BRANCH                                   -> {"url": ...} for its open PR, or {}
  open --source B --destination D --title T --body-file F -> {"url": ...}  (opened as a draft)
  get  --url URL                                          -> {"url", "state": open|merged|closed, "draft", "head", "source",
                                                              "destination"}
  reviews --url URL --head SHA                            -> {"checks": [{"name", "state": passed|failed|pending, "at",
                                                                         "doneAt"?}],
                                                              "reviews": [{"author", "account", "at", "body"}],
                                                              "approvals": [{"account", "name", "at", "commit"}],
                                                              "reports": null}
  ready --url URL                                         -> {"url", "draft": false}
  retarget --url URL --destination D                      -> {"url", "destination"}
  merge --url URL --strategy merge|squash [--head SHA]    -> {"url", "state": "merged"}
  merge --source BRANCH --head SHA --strategy merge|squash [--destination D] -> {"url", "state": "merged"}

Environment: FLOW_FORGE_REPOSITORY (owner/name). Prints JSON on stdout; exits 1 with a message on stderr otherwise, or
75 (EX_TEMPFAIL) when gh's failure is transient: a timeout, a connection error, an HTTP 5xx or 429, or a rate limit
(gh saying "API rate limit exceeded" or "secondary rate limit", REST or GraphQL), which a PR-review wait retries.
Every gh call goes through the machine's forge budget for the account gh uses (forge_budget.py: GH_TOKEN, else
GITHUB_TOKEN, else gh's own sign-in): it waits for admission at most FLOW_FORGE_WAIT_SECONDS (default 60), then exits
75 naming when the budget opens, and a rate limit gh reports backs off every process on the account. A call's class is
its subcommand's (`reviews` and `find` are review calls, the rest merge calls) unless FLOW_FORGE_PRIORITY names one of
merge, review or snapshot. A review's `account` is its author's login. A check's `doneAt` is its completedAt, once it
has a real one (an unfinished check run reports 0001-01-01).
`candidate` is a merge queue's candidate step for the conventional branch: it prints the branch `--prefix` + `--key`
names and that branch's tip, and refuses when no branch has that name or when several answer to it, differing only in
case, as a case-insensitive checkout would mix them. It writes four ways: it opens a pull request as a draft (a lane's open-pr), marks one ready (the lead's acceptance,
under the delivery's readyPullRequests grant), moves an open one to another base (`retarget`, the lead's move of a
running delivery onto its own integration base), and merges one (the binding's merge step), refusing a head that moved
when --head is given. `merge` prints merged only once the pull request reads merged: it reads it again every 5
seconds for at most FLOW_FORGE_MERGE_WAIT_SECONDS (default 120), and exits 75 when it is still open then, as the forge accepted
the merge and hasn't finished it, or 1 when it reads declined or closed. A pull request already merged at --head (any
head, without --head) prints merged without merging again, and so does a --source branch with no open pull request
and one merged at --head. `retarget` refuses a pull request that is not open, and leaves one already on the destination as
it is. `merge --source` merges the branch's one open pull request at exactly `--head`, so a binding's
merge step, which knows the branch and the checked head but not the pull request, can call it; it refuses a branch
with no open pull request or with more than one. With the optional `--destination`, which a binding serving several
bases passes as `{base}`, it also refuses unless that pull request targets that branch, so a pull request retargeted to another base is never merged. A token gh reads from the environment is never printed.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "orchestrate-work" / "scripts"))
import forge_budget  # noqa: E402

REPO = os.environ.get("FLOW_FORGE_REPOSITORY", "")


def redact(text):
    """The text without any token gh reads from the environment, whatever gh echoed. Redact before cutting."""
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"):
        if os.environ.get(name):
            text = text.replace(os.environ[name], "[redacted]")
    return text


TRANSIENT = 75  # EX_TEMPFAIL
# What gh says on a failure worth trying again: an HTTP 5xx or 429, a timeout, or a connection that failed.
TRANSIENT_SAID = re.compile(r"\bHTTP (5\d\d|429)\b|timed? ?out|timeout|connection (refused|reset)|could not connect|"
                            r"dial tcp|no such host|network is unreachable|unexpected EOF|TLS handshake", re.IGNORECASE)


def fail(message, code=1):
    if code == 1:
        sys.exit(redact(message))
    print(redact(message), file=sys.stderr)
    sys.exit(code)


# What gh says on a rate-limit answer, REST or GraphQL: an ordinary 403 ("Resource not accessible") is a refusal.
RATE_LIMITED = re.compile(r"\bHTTP 429\b|API rate limit exceeded|secondary rate limit", re.IGNORECASE)
# The budget class of each subcommand's calls; the rest are merge calls.
COMMAND_CLASS = {"reviews": "review", "find": "review"}
CALL_CLASS = "merge"
BUDGET = None


def gh_failed(said):
    """Exit for a gh failure: 75 when it is transient or a rate limit, else 1."""
    fail(said, TRANSIENT if TRANSIENT_SAID.search(said) or RATE_LIMITED.search(said) else 1)


def budgeted(argv, label):
    """One gh call through the account's forge budget: admitted first, its answer reported after."""
    global BUDGET
    if BUDGET is None:
        BUDGET = forge_budget.Budget(*forge_budget.github_account(os.environ))
    try:
        wait = float(os.environ.get("FLOW_FORGE_WAIT_SECONDS") or 60)
    except ValueError:
        fail(f"github: FLOW_FORGE_WAIT_SECONDS must be a number of seconds, not {os.environ['FLOW_FORGE_WAIT_SECONDS']!r}")
    admission = BUDGET.acquire(CALL_CLASS, time.time() + wait)
    if not admission.admitted:
        fail(f"github: {admission.why}", TRANSIENT)
    done = subprocess.run(argv, text=True, capture_output=True)
    if done.returncode != 0:
        said = redact(done.stderr.strip())
        limited = RATE_LIMITED.search(said)
        BUDGET.report(limited=bool(limited), reason=f"gh: {limited.group(0)}" if limited else "")
        gh_failed(f"{label}: {said[-300:]}")
    BUDGET.report(status=200)
    return done.stdout


def gh_api(path):
    """A `gh api` call, which names its repository in the path rather than through --repo."""
    return budgeted(["gh", "api", path], "gh api")


def gh(*args):
    return budgeted(["gh", *args, "--repo", REPO], f"gh {args[0]} {args[1]}")


# A check run's conclusion, or a status context's state, as the pipeline review reads it.
CHECK_STATES = {"SUCCESS": "passed", "NEUTRAL": "passed", "SKIPPED": "passed", "FAILURE": "failed", "ERROR": "failed",
                "CANCELLED": "failed", "TIMED_OUT": "failed", "ACTION_REQUIRED": "failed", "STARTUP_FAILURE": "failed"}


def finished(entry):
    """Whether a rollup entry has finished: a real completedAt, not the zero time an unfinished check run reports."""
    return bool(entry.get("completedAt")) and not entry["completedAt"].startswith("0001-")


def resolve_candidate(forge, branch, tips):
    """The candidate step's answer from the forge's branches and their tips: exactly the one named, at a full hash."""
    answering = sorted(name for name in tips if name.lower() == branch.lower())
    if len(answering) > 1:
        fail(f"{forge}: {len(answering)} branches on {REPO} answer to {branch} ({', '.join(answering)}), not one; "
             "not resolved")
    if branch not in tips:
        fail(f"{forge}: no branch {branch} on {REPO}; not resolved")
    if not re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", tips[branch]):
        fail(f"{forge}: {branch}'s tip {tips[branch]!r} is not a full commit hash; not resolved")
    return {"branch": branch, "head": tips[branch]}


# How often a merge the forge accepted is read again, and how long by default (FLOW_FORGE_MERGE_WAIT_SECONDS).
MERGE_POLL_SECONDS = 5.0
MERGE_WAIT_SECONDS = 120.0


def merge_wait(forge):
    try:
        return float(os.environ.get("FLOW_FORGE_MERGE_WAIT_SECONDS") or MERGE_WAIT_SECONDS)
    except ValueError:
        fail(f"{forge}: FLOW_FORGE_MERGE_WAIT_SECONDS must be a number of seconds, not "
             f"{os.environ['FLOW_FORGE_MERGE_WAIT_SECONDS']!r}")


def settled(forge, url, read, deadline, wait):
    """Read the pull request until it reads merged, every MERGE_POLL_SECONDS until `deadline` (on the monotonic
    clock): exit 75 when it is still open then, as the forge accepted the merge and hasn't finished it, and 1 when it
    reads anything else."""
    while True:
        state = read()
        if state == "MERGED":
            return
        if state != "OPEN":
            fail(f"{forge}: {url} reads {str(state or 'no state').lower()} after the merge; not merged")
        left = deadline - time.monotonic()
        if left <= 0:
            fail(f"{forge}: the forge accepted the merge of {url} and hasn't finished it within {wait:g}s; it is still "
                 "open, so try again", TRANSIENT)
        time.sleep(min(MERGE_POLL_SECONDS, left))


def pull_request(url):
    if not re.fullmatch(rf"https://github\.com/{re.escape(REPO)}/pull/\d+/?", url):
        fail(f"github: {url!r} is not a pull request of {REPO}")
    return url


def main():
    if not REPO:
        fail("github: set FLOW_FORGE_REPOSITORY (owner/name)")
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("candidate"); p.add_argument("--key", required=True); p.add_argument("--prefix", default="feature/")
    p = sub.add_parser("find"); p.add_argument("--source", required=True)
    p = sub.add_parser("open"); p.add_argument("--source", required=True); p.add_argument("--destination", required=True)
    p.add_argument("--title", required=True); p.add_argument("--body-file", required=True)
    p = sub.add_parser("get"); p.add_argument("--url", required=True)
    p = sub.add_parser("reviews"); p.add_argument("--url", required=True); p.add_argument("--head", required=True)
    p = sub.add_parser("ready"); p.add_argument("--url", required=True)
    p = sub.add_parser("retarget"); p.add_argument("--url", required=True); p.add_argument("--destination", required=True)
    p = sub.add_parser("merge"); target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("--url"); target.add_argument("--source")
    p.add_argument("--destination", help="with --source: the branch the pull request must target")
    p.add_argument("--strategy", choices=("merge", "squash"), required=True); p.add_argument("--head")
    args = parser.parse_args()
    global CALL_CLASS
    CALL_CLASS = os.environ.get("FLOW_FORGE_PRIORITY") or COMMAND_CLASS.get(args.command, "merge")
    if CALL_CLASS not in forge_budget.CLASSES:
        fail(f"github: FLOW_FORGE_PRIORITY must be one of {', '.join(forge_budget.CLASSES)}, not {CALL_CLASS!r}")
    if args.command == "candidate":
        branch = args.prefix + args.key
        # Every head, in one answer: GitHub matches a ref prefix with its case, and a branch that differs from this one
        # only in its prefix's case answers to the name too.
        refs = json.loads(gh_api(f"repos/{REPO}/git/matching-refs/heads/"))
        tips = {ref["ref"][len("refs/heads/"):]: (ref.get("object") or {}).get("sha", "") for ref in refs
                if ref.get("ref", "").lower().startswith("refs/heads/" + args.prefix.lower())}
        print(json.dumps(resolve_candidate("github", branch, tips)))
    elif args.command == "find":
        found = json.loads(gh("pr", "list", "--head", args.source, "--state", "open", "--json", "url"))
        print(json.dumps({"url": found[0]["url"]} if found else {}))
    elif args.command == "open":
        url = gh("pr", "create", "--draft", "--head", args.source, "--base", args.destination, "--title", args.title,
                 "--body-file", args.body_file).strip().splitlines()[-1]
        print(json.dumps({"url": url}))
    elif args.command == "reviews":
        pr = json.loads(gh("pr", "view", pull_request(args.url), "--json", "headRefOid,reviews,statusCheckRollup"))
        # The rollup is the pull request's current head's: at any other head nothing has run yet.
        rollup = (pr.get("statusCheckRollup") or []) if pr["headRefOid"].startswith(args.head) else []
        checks = [{"name": entry.get("name") or entry.get("context") or "",
                   "state": CHECK_STATES.get(entry.get("conclusion") or entry.get("state") or "", "pending"),
                   "at": entry.get("completedAt") or entry.get("startedAt") or "",
                   **({"doneAt": entry["completedAt"]} if finished(entry) else {})} for entry in rollup]
        reviews = [{"author": (entry.get("author") or {}).get("login", ""),
                    "account": (entry.get("author") or {}).get("login", ""), "at": entry.get("submittedAt", ""),
                    "body": entry.get("body", "")} for entry in pr.get("reviews") or []]
        # An approval is an account's latest deciding review, when it is APPROVED, tied to the commit it was given at:
        # a later CHANGES_REQUESTED withdraws it, as GitHub counts it, and a dismissed one is DISMISSED already.
        deciding = {}
        for entry in sorted(pr.get("reviews") or [], key=lambda entry: entry.get("submittedAt") or ""):
            if entry.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                deciding[(entry.get("author") or {}).get("login", "")] = entry
        approvals = [{"account": login, "name": (entry.get("author") or {}).get("name") or login,
                      "at": entry.get("submittedAt", ""), "commit": (entry.get("commit") or {}).get("oid", "")}
                     for login, entry in deciding.items() if entry.get("state") == "APPROVED"]
        # GitHub has no Code Insights reports: null, not empty, so a reviewer with `report` is refused, not waited on.
        print(json.dumps({"checks": checks, "reviews": reviews, "approvals": approvals, "reports": None}))
    elif args.command == "ready":
        gh("pr", "ready", pull_request(args.url))
        print(json.dumps({"url": args.url, "draft": False}))
    elif args.command == "retarget":
        pr = json.loads(gh("pr", "view", pull_request(args.url), "--json", "state,baseRefName"))
        if pr.get("state") != "OPEN":
            fail(f"github: {args.url} is {pr.get('state', 'in no state').lower()}, not open; not retargeted")
        if pr.get("baseRefName") != args.destination:
            gh("pr", "edit", args.url, "--base", args.destination)
        print(json.dumps({"url": args.url, "destination": args.destination}))
    elif args.command == "merge":
        url = args.url
        if args.destination is not None and not args.source:
            fail("github: merge --destination applies only with --source; not merged")
        wait = merge_wait("github")

        def state_of(url):
            return json.loads(gh("pr", "view", pull_request(url), "--json", "state,headRefOid"))

        if args.source:
            if not args.head:
                fail("github: merge --source needs --head, the head the merge is pinned to")
            found = json.loads(gh("pr", "list", "--head", args.source, "--state", "open", "--json", "url,baseRefName"))
            if not found:
                # Merged already at this head, say by a merge that exited 75 before it read merged: done, not refused.
                merged = json.loads(gh("pr", "list", "--head", args.source, "--state", "merged", "--json",
                                       "url,headRefOid,baseRefName"))
                done = [entry for entry in merged if (entry.get("headRefOid") or "").startswith(args.head)
                        and (args.destination is None or entry.get("baseRefName") == args.destination)]
                if len(done) == 1:
                    print(json.dumps({"url": done[0]["url"], "state": "merged"}))
                    return
            if len(found) != 1:
                fail(f"github: {args.source} has {'no' if not found else len(found)} open pull requests, not one; "
                     "not merged")
            target = found[0].get("baseRefName")
            if args.destination is not None and target != args.destination:
                fail(f"github: {args.source}'s open pull request targets {target}, not {args.destination}; not merged")
            url = found[0]["url"]
        else:
            before = state_of(url)
            if before.get("state") == "MERGED":
                head = before.get("headRefOid") or ""
                if args.head and not head.startswith(args.head):
                    fail(f"github: {url} is merged at {head[:12]}, not {args.head[:12]}; not merged again")
                print(json.dumps({"url": url, "state": "merged"}))
                return
        guard = ["--match-head-commit", args.head] if args.head else []
        gh("pr", "merge", pull_request(url), f"--{args.strategy}", *guard)
        settled("github", url, lambda: state_of(url).get("state"), time.monotonic() + wait, wait)
        print(json.dumps({"url": url, "state": "merged"}))
    else:
        pr = json.loads(gh("pr", "view", pull_request(args.url), "--json",
                           "url,state,isDraft,headRefOid,headRefName,baseRefName"))
        print(json.dumps({"url": pr["url"], "state": {"OPEN": "open", "MERGED": "merged"}.get(pr["state"], "closed"),
                          "draft": bool(pr.get("isDraft")), "head": pr["headRefOid"], "source": pr["headRefName"],
                          "destination": pr["baseRefName"]}))


if __name__ == "__main__":
    main()
