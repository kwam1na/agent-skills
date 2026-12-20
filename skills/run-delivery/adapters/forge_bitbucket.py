#!/usr/bin/env python3
"""run-delivery forge adapter for Bitbucket Cloud.

  candidate --key KEY [--prefix P]                       -> {"branch": P+KEY, "head": its tip} (P defaults to feature/)
  find --source BRANCH                                   -> {"url": ...} for its open PR, or {}
  open --source B --destination D --title T --body-file F -> {"url": ...}  (opened as a draft)
  get  --url URL                                          -> {"url", "state": open|merged|closed, "draft", "head", "source",
                                                              "destination"}
  reviews --url URL --head SHA                            -> {"checks": [{"name", "state": passed|failed|pending, "at",
                                                                         "doneAt"?}],
                                                              "reviews": [{"author", "account", "at", "body"}],
                                                              "approvals": [{"account", "name", "at"}],
                                                              "reports": [{"id", "result", "at", "data"}]}
  ready --url URL                                         -> {"url", "draft": false}
  retarget --url URL --destination D                      -> {"url", "destination"}
  merge --url URL --strategy merge|squash [--head SHA]    -> {"url", "state": "merged"}
  merge --source BRANCH --head SHA --strategy merge|squash [--destination D] -> {"url", "state": "merged"}

Environment: FLOW_FORGE_REPOSITORY (workspace/repo) and FLOW_FORGE_TOKEN_ENV (the name of the variable holding a
token Bitbucket accepts as a bearer token). Prints JSON on stdout; exits 1 with a message on stderr otherwise, or 75
(EX_TEMPFAIL) when the failure is transient: a timeout, a connection error, an HTTP 5xx or 429, or a 403 its
`X-RateLimit-Remaining: 0` marks as a rate limit, which a PR-review wait retries. Every call goes through the machine's
forge budget for the account the token is (forge_budget.py), reporting each answer's status, `Retry-After` and any
`X-RateLimit-*` header: it waits for admission at most FLOW_FORGE_WAIT_SECONDS (default 60), then exits 75 naming
when the budget opens, and a rate-limit answer backs off every process on the account. A call's class is its
subcommand's (`reviews` and `find` are review calls, the rest merge calls) unless FLOW_FORGE_PRIORITY names one of
merge, review or snapshot. A review's `account` is its author's `user.uuid`, which a rename doesn't change. A check's `at` is when
its status was created, and `doneAt`, once it is no longer in progress, when it was last updated: when it finished.
`candidate` is a merge queue's candidate step for the conventional branch: it prints the branch `--prefix` + `--key`
names and that branch's full tip, and refuses when no branch has that name or when several answer to it, differing
only in case, as a case-insensitive checkout would mix them. It writes four ways: it opens a pull request as a draft (a lane's open-pr), marks one ready (the lead's acceptance,
under the delivery's readyPullRequests grant), moves an open one to another base (`retarget`, the lead's move of a
running delivery onto its own integration base), and merges one (the binding's merge step), refusing a head that moved
when --head is given. `merge` prints merged only once the pull request reads merged: it reads it again every 5
seconds for at most FLOW_FORGE_MERGE_WAIT_SECONDS (default 120), following a merge answered 202 through the
merge task its Location names first, and exits 75 when it is still open then, as the forge accepted
the merge and hasn't finished it, or 1 when it reads declined or closed. A pull request already merged at --head (any
head, without --head) prints merged without merging again, and so does a --source branch with no open pull request
and one merged at --head. `retarget` refuses a pull request that is not open, and leaves one already on the destination as
it is. `merge --source` merges the branch's one open pull request at exactly `--head`, so a binding's
merge step, which knows the branch and the checked head but not the pull request, can call it; it refuses a branch
with no open pull request or with more than one. With the optional `--destination`, which a binding serving several
bases passes as `{base}`, it also refuses unless that pull request targets that branch, so a pull request retargeted to another base is never merged. Neither the token nor the Authorization value is ever printed.
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "orchestrate-work" / "scripts"))
import forge_budget  # noqa: E402

REPO = os.environ.get("FLOW_FORGE_REPOSITORY", "")
API = f"https://api.bitbucket.org/2.0/repositories/{REPO}"
STATES = {"OPEN": "open", "MERGED": "merged", "DECLINED": "closed", "SUPERSEDED": "closed"}


def token():
    return os.environ.get(os.environ.get("FLOW_FORGE_TOKEN_ENV", ""), "")


def redact(text):
    """The text without the token or the Authorization value, whatever the forge echoed. Redact before cutting."""
    secret = token()
    return text.replace(f"Bearer {secret}", "Bearer [redacted]").replace(secret, "[redacted]") if secret else text


TRANSIENT = 75  # EX_TEMPFAIL


def fail(message, code=1):
    if code == 1:
        sys.exit(redact(message))
    print(redact(message), file=sys.stderr)
    sys.exit(code)


# The budget class of each subcommand's calls; the rest are merge calls.
COMMAND_CLASS = {"reviews": "review", "find": "review"}
CALL_CLASS = "merge"
BUDGET = None


def admitted(token_value):
    """Wait for the account's forge budget to admit one call, or exit 75 naming when it opens."""
    global BUDGET
    if BUDGET is None:
        BUDGET = forge_budget.Budget("bitbucket.org", token_value)
    try:
        wait = float(os.environ.get("FLOW_FORGE_WAIT_SECONDS") or 60)
    except ValueError:
        fail(f"bitbucket: FLOW_FORGE_WAIT_SECONDS must be a number of seconds, not {os.environ['FLOW_FORGE_WAIT_SECONDS']!r}")
    admission = BUDGET.acquire(CALL_CLASS, time.time() + wait)
    if not admission.admitted:
        fail(f"bitbucket: {admission.why}", TRANSIENT)
    return BUDGET


def call(method, path, body=None):
    return answered(method, path, body)[2]


def answered(method, path, body=None):
    """The forge's answer to one call: its status, its headers and its JSON body."""
    token_value = token()
    if not REPO or not token_value:
        fail("bitbucket: set FLOW_FORGE_REPOSITORY and the token variable FLOW_FORGE_TOKEN_ENV names")
    request = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body else None,
                                     headers={"Authorization": f"Bearer {token_value}", "Content-Type": "application/json",
                                              "Accept": "application/json"})
    budget = admitted(token_value)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status, headers = getattr(response, "status", 200), dict(getattr(response, "headers", None) or {})
            budget.report(status=status, headers=headers)
            return status, headers, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        limited = budget.report(status=error.code, headers=dict(error.headers or {}))
        transient = error.code >= 500 or error.code == 429 or limited
        fail(f"bitbucket {method} {path} -> {error.code}: {redact(error.read().decode(errors='replace'))[:300]}",
             TRANSIENT if transient else 1)
    except (urllib.error.URLError, OSError) as error:  # a timeout or a connection error
        budget.report()
        fail(f"bitbucket {method} {path}: {redact(str(error))[:300]}", TRANSIENT)


# How often a merge the forge accepted is read again, and how long by default (FLOW_FORGE_MERGE_WAIT_SECONDS).
MERGE_POLL_SECONDS = 5.0
MERGE_WAIT_SECONDS = 120.0


def merge_wait():
    try:
        return float(os.environ.get("FLOW_FORGE_MERGE_WAIT_SECONDS") or MERGE_WAIT_SECONDS)
    except ValueError:
        fail("bitbucket: FLOW_FORGE_MERGE_WAIT_SECONDS must be a number of seconds, not "
             f"{os.environ['FLOW_FORGE_MERGE_WAIT_SECONDS']!r}")


def still_pending(url, deadline, wait):
    """Sleep until the next read, or exit 75 when the bound has passed: the forge accepted the merge, unfinished."""
    left = deadline - time.monotonic()
    if left <= 0:
        fail(f"bitbucket: the forge accepted the merge of {url} and hasn't finished it within {wait:g}s; it is still "
             "open, so try again", TRANSIENT)
    time.sleep(min(MERGE_POLL_SECONDS, left))


def settled(url, number, task, wait):
    """Follow a merge the forge answered: through its merge task when it answered 202 with one, until the task reads
    success, then until the pull request reads merged, every MERGE_POLL_SECONDS within `wait`."""
    deadline = time.monotonic() + wait
    if task:
        if not task.startswith(API + "/"):
            fail(f"bitbucket: the merge of {url} names a task off {API}: {task[:200]}; not confirmed")
        while True:
            status = call("GET", task[len(API):])
            said = str(status.get("task_status") or "")
            if said == "SUCCESS":
                break
            if said != "PENDING":
                reason = (status.get("error") or {}).get("message") if isinstance(status.get("error"), dict) else None
                fail(f"bitbucket: the merge of {url} failed: {reason or said.lower() or 'no task status'}; not merged")
            still_pending(url, deadline, wait)
    while True:
        state = call("GET", f"/pullrequests/{number}").get("state")
        if state == "MERGED":
            return
        if state != "OPEN":
            fail(f"bitbucket: {url} reads {str(state or 'no state').lower()} after the merge; not merged")
        still_pending(url, deadline, wait)


def describe(pr):
    return {"url": pr["links"]["html"]["href"], "state": STATES.get(pr["state"], pr["state"].lower()),
            "draft": bool(pr.get("draft")), "head": pr["source"]["commit"]["hash"], "source": pr["source"]["branch"]["name"],
            "destination": pr["destination"]["branch"]["name"]}


STRATEGIES = {"merge": "merge_commit", "squash": "squash"}
CHECK_STATES = {"SUCCESSFUL": "passed", "FAILED": "failed", "STOPPED": "failed", "INPROGRESS": "pending"}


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


def matches(head, asked):
    """Whether a head Bitbucket reports, often cut to 12 characters, is the one asked for."""
    return bool(head) and (head.startswith(asked) or asked.startswith(head))


def pr_number(url):
    match = re.fullmatch(rf"https://bitbucket\.org/{re.escape(REPO)}/pull-requests/(\d+)/?", url)
    if not match:
        fail(f"bitbucket: {url!r} is not a pull request of {REPO}")
    return match.group(1)


def pages(path):
    while path:
        page = call("GET", path)
        yield from page.get("values", [])
        path = page.get("next", "").replace(API, "") or None


def main():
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
    p.add_argument("--strategy", choices=tuple(STRATEGIES), required=True); p.add_argument("--head")
    args = parser.parse_args()
    global CALL_CLASS
    CALL_CLASS = os.environ.get("FLOW_FORGE_PRIORITY") or COMMAND_CLASS.get(args.command, "merge")
    if CALL_CLASS not in forge_budget.CLASSES:
        fail(f"bitbucket: FLOW_FORGE_PRIORITY must be one of {', '.join(forge_budget.CLASSES)}, not {CALL_CLASS!r}")
    if args.command == "candidate":
        branch = args.prefix + args.key
        query = urllib.parse.quote(f'name ~ "{branch}"')
        tips = {entry["name"]: (entry.get("target") or {}).get("hash", "")
                for entry in pages(f"/refs/branches?q={query}&pagelen=100")}
        print(json.dumps(resolve_candidate("bitbucket", branch, tips)))
    elif args.command == "find":
        query = urllib.parse.quote(f'source.branch.name="{args.source}" AND state="OPEN"')
        values = call("GET", f"/pullrequests?q={query}").get("values", [])
        print(json.dumps({"url": values[0]["links"]["html"]["href"]} if values else {}))
    elif args.command == "open":
        with open(args.body_file) as handle:
            body = handle.read()
        pr = call("POST", "/pullrequests", {"title": args.title, "description": body, "draft": True,
                                            "source": {"branch": {"name": args.source}},
                                            "destination": {"branch": {"name": args.destination}}})
        print(json.dumps({"url": pr["links"]["html"]["href"]}))
    elif args.command == "reviews":
        number = pr_number(args.url)
        checks = [{"name": s["name"], "state": CHECK_STATES.get(s["state"], s["state"].lower()), "at": s["created_on"],
                   **({"doneAt": s["updated_on"]} if s["state"] != "INPROGRESS" and s.get("updated_on") else {})}
                  for s in pages(f"/commit/{args.head}/statuses?pagelen=100")]
        reviews = [{"author": c["user"]["display_name"], "account": c["user"].get("uuid", ""), "at": c["updated_on"],
                    "body": c["content"]["raw"]}
                   for c in pages(f"/pullrequests/{number}/comments?pagelen=100")
                   if not c.get("deleted") and not c.get("inline") and not c.get("parent")]
        # Bitbucket ties no approval to a commit: an approval given at an earlier head is still listed.
        participants = call("GET", f"/pullrequests/{number}").get("participants") or []
        approvals = [{"account": (p.get("user") or {}).get("uuid", ""), "name": (p.get("user") or {}).get("display_name", ""),
                      "at": p.get("participated_on") or ""} for p in participants if p.get("approved")]
        # The Code Insights reports at exactly --head, whatever head the PR reports: id is the report's external_id,
        # result PASSED, FAILED or PENDING, at its updated_on, and data its [{title, type, value}].
        reports = [{"id": r.get("external_id", ""), "result": r.get("result") or "PENDING", "at": r.get("updated_on") or "",
                    "data": [{"title": d.get("title", ""), "type": d.get("type", ""), "value": d.get("value")}
                             for d in r.get("data") or []]}
                   for r in pages(f"/commit/{args.head}/reports")]
        print(json.dumps({"checks": checks, "reviews": reviews, "approvals": approvals, "reports": reports}))
    elif args.command == "ready":
        call("PUT", f"/pullrequests/{pr_number(args.url)}", {"draft": False})
        print(json.dumps({"url": args.url, "draft": False}))
    elif args.command == "retarget":
        number = pr_number(args.url)
        pr = call("GET", f"/pullrequests/{number}")
        if pr.get("state") != "OPEN":
            fail(f"bitbucket: {args.url} is {str(pr.get('state') or 'in no state').lower()}, not open; not retargeted")
        if ((pr.get("destination") or {}).get("branch") or {}).get("name") != args.destination:
            call("PUT", f"/pullrequests/{number}", {"destination": {"branch": {"name": args.destination}}})
        print(json.dumps({"url": args.url, "destination": args.destination}))
    elif args.command == "merge":
        if args.destination is not None and not args.source:
            fail("bitbucket: merge --destination applies only with --source; not merged")
        wait = merge_wait()
        if args.source:
            if not args.head:
                fail("bitbucket: merge --source needs --head, the head the merge is pinned to")
            query = urllib.parse.quote(f'source.branch.name="{args.source}" AND state="OPEN"')
            values = call("GET", f"/pullrequests?q={query}").get("values", [])
            if not values:
                # Merged already at this head, say by a merge that exited 75 before it read merged: done, not refused.
                query = urllib.parse.quote(f'source.branch.name="{args.source}" AND state="MERGED"')
                done = [pr for pr in call("GET", f"/pullrequests?q={query}").get("values", [])
                        if matches(((pr.get("source") or {}).get("commit") or {}).get("hash") or "", args.head)
                        and (args.destination is None
                             or ((pr.get("destination") or {}).get("branch") or {}).get("name") == args.destination)]
                if len(done) == 1:
                    print(json.dumps({"url": done[0]["links"]["html"]["href"], "state": "merged"}))
                    return
            if len(values) != 1:
                fail(f"bitbucket: {args.source} has {'no' if not values else len(values)} open pull requests, not one; "
                     "not merged")
            args.url = values[0]["links"]["html"]["href"]
        number = pr_number(args.url)
        # Bitbucket's merge takes no expected head or destination, so both are checked just before it, and a pull
        # request already merged at the head is reported merged rather than merged again.
        pr = call("GET", f"/pullrequests/{number}")
        if pr.get("state") == "MERGED":
            head = ((pr.get("source") or {}).get("commit") or {}).get("hash") or ""
            if args.head and not matches(head, args.head):
                fail(f"bitbucket: {args.url} is merged at {head[:12]}, not {args.head[:12]}; not merged again")
            print(json.dumps({"url": args.url, "state": "merged"}))
            return
        if args.head:
            head = pr["source"]["commit"]["hash"]
            if not matches(head, args.head):
                fail(f"bitbucket: {args.url} is at {head[:12]}, not {args.head[:12]}; not merged")
            if args.destination is not None:
                target = ((pr.get("destination") or {}).get("branch") or {}).get("name")
                if target != args.destination:
                    fail(f"bitbucket: {args.source}'s open pull request targets {target}, not {args.destination}; "
                         "not merged")
        status, headers, _ = answered("POST", f"/pullrequests/{number}/merge",
                                      {"merge_strategy": STRATEGIES[args.strategy], "close_source_branch": False})
        # A 202 runs the merge in the background, as a task its Location names.
        location = {key.lower(): value for key, value in headers.items()}.get("location") if status == 202 else None
        settled(args.url, number, location, wait)
        print(json.dumps({"url": args.url, "state": "merged"}))
    else:
        print(json.dumps(describe(call("GET", f"/pullrequests/{pr_number(args.url)}"))))


if __name__ == "__main__":
    main()
