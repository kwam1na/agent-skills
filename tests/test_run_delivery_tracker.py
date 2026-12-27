"""The tracker publisher (C2) and its moves (C3): every journal entry gets its ledger line, and every configured update,
move and follow-up happens once, across crashes, concurrent runs and a replaced record.

Each scenario runs against a fake Jira, served on port 0 and refusing JQL on issue properties as Jira does without an
app, through the shipped Jira adapter; the adapter-contract cases run the same scenarios against a second fake adapter
that implements only `tracker-adapter/1`, with no Jira code, and expect the same tracker.
"""

from __future__ import annotations

import contextlib
import datetime
import fcntl
import http.client
import http.server
import importlib.util
import json
import os
import re
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/run-delivery/scripts"
PUBLISHER = SCRIPTS / "tracker_publisher.py"
STATE_TOOL = ROOT / "skills/orchestrate-work/scripts/delivery_state.py"
RENDER = ROOT / "skills/orchestrate-work/scripts/render_state.py"
POSIX_ONLY = "run-delivery is POSIX-only"
EPIC = "EP-1"
# A story of the record: an update about it posts on its own ticket.
STORY_EP2 = {"subject": "EP-2", "title": "EP-2", "lane": "lane-1", "stage": "planned"}
WORKFLOW = [
    {"id": "11", "name": "Start work", "from": ["Backlog"], "to": "In Progress"},
    {"id": "21", "name": "Submit for review", "from": ["In Progress"], "to": "In Review"},
    {"id": "31", "name": "Complete", "from": ["In Review"], "to": "Done"},
    {"id": "41", "name": "Close epic", "from": None, "to": "Closed"},
    # Refining, with names the tooling assumes nothing about.
    {"id": "51", "name": "Triage", "from": ["New"], "to": "Triaged"},
    {"id": "61", "name": "Groom", "from": ["To Groom", "Triaged"], "to": "Groomed"},
]
PLAN, REVIEW = "docs/plans/facts.md", "docs/plans/facts.review.json"


def approved(key: str) -> dict:
    """A story.approved's facts for `key`: the plan holding it and its review record."""
    return {"title": f"Thing {key}", "plan": PLAN, "review": REVIEW}


def _load_publisher():
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location("tracker_publisher_under_test", PUBLISHER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.dont_write_bytecode = previous


tp = _load_publisher()


def stamp(seconds: int) -> str:
    base = datetime.datetime(2026, 11, 1, 9, 0, tzinfo=datetime.timezone.utc)
    return (base + datetime.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


KINDS = json.loads((ROOT / "skills/orchestrate-work/references/journal-kinds.json").read_text(encoding="utf-8"))
# A value of each fact type, for an entry whose own facts a case doesn't name.
SAMPLE = {
    "commit": "a" * 40, "commits": ["a" * 40], "count": 0, "round": 1, "flag": False, "seconds": 0, "exitCode": 0,
    "digest": "0" * 64, "token": "0" * 32, "instant": "2026-11-01T09:00:00Z", "log": "logs/check.log",
    "path": "src/one.txt", "paths": ["src/one.txt"], "names": [], "checks": [], "addedChecks": [], "proseList": [],
    "clips": [], "rerunResults": [], "suiteEvidence": [], "verdicts": {}, "changeRequest": "https://forge.test/pr/1",
    "url": "https://forge.test/pr/1", "base": {"ref": "origin/main", "head": "a" * 40}, "span": {"first": 1, "after": 2},
    "findings": {"P0": 0, "P1": 0, "P2": 0, "P3": 0}, "recovery": {"head": "a" * 40, "changeRequest": None},
    "carry": {"from": "b" * 40, "to": "a" * 40, "digest": "0" * 64, "baseCommits": ["c" * 40]},
    "entry": 1, "ref": "ref-1",
}


def facts_of(kind: str, subject: str | None) -> dict:
    """Facts of a kind's shape: each fact it requires, with a value of its type."""
    facts = {}
    for name, fact in KINDS["kinds"][kind]["data"].items():
        if fact.get("optional"):
            continue
        kind_of = fact["type"]
        if kind_of in SAMPLE:
            facts[name] = SAMPLE[kind_of]
        elif kind_of == "verdicts":
            facts[name] = {"lens.outcome-correctness": "approve"}
        elif "enum" in KINDS["types"][kind_of]:
            facts[name] = KINDS["types"][kind_of]["enum"][0]
        elif kind_of == "name":
            facts[name] = subject or "the delivery"
        else:  # prose
            facts[name] = f"{kind} for {subject or 'the delivery'}"
    return facts


# The fake trackers. Both keep: issues {key: {status, comments: [{text, markers}], markers: [], labels, parent,
# summary}}, the workflow, the projects, the valid token, failures to inject: [{op, ticket, status, times}], and the
# fields a create must set: {field id: name}, refused naming each one a create leaves out.

def blank_store() -> dict:
    return {"issues": {}, "projects": ["EP"], "token": "good", "failures": [], "next": 100, "calls": [], "required": {}}


def take_failure(store: dict, op: str, ticket: str | None) -> int | None:
    for rule in store["failures"]:
        if rule["op"] == op and rule.get("ticket") in (None, ticket) and rule["times"] != 0:
            rule["times"] -= 1
            return rule["status"]
    return None


def offered(store: dict, key: str) -> list[dict]:
    """The moves out of the ticket's status, as Jira lists them: never a move from another status, and never a global
    move to the status the ticket is already in."""
    status = store["issues"][key]["status"]
    return [{"id": t["id"], "name": t["name"], "to": t["to"], "offered": True} for t in WORKFLOW
            if (t["from"] is None and t["to"] != status) or (t["from"] is not None and status in t["from"])]


class _Server(http.server.ThreadingHTTPServer):
    # HTTPServer.server_bind looks up the address's host name before it listens; where reverse lookups go unanswered
    # (macOS runners) that takes about 34 seconds per server. This one names its address without a lookup, as
    # `STATIC_SERVE` in tests/test_run_delivery.py does.
    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class FakeJira:
    """Jira Cloud's REST API, as much as the adapter uses, on port 0."""

    def __init__(self) -> None:
        self.store = blank_store()
        self.lock = threading.Lock()
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def reply(self, status: int, document: object | None = None) -> None:
                body = json.dumps(document if document is not None else {}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def handle_any(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                document = json.loads(self.rfile.read(length)) if length else None
                parts = urllib.parse.urlsplit(self.path)
                query = dict(urllib.parse.parse_qsl(parts.query))
                path = urllib.parse.unquote(parts.path)
                with fake.lock:
                    status, answer = fake.answer(method, path, query, document, self.headers.get("Authorization", ""))
                self.reply(status, answer)

            def do_GET(self) -> None:
                self.handle_any("GET")

            def do_POST(self) -> None:
                self.handle_any("POST")

            def do_PUT(self) -> None:
                self.handle_any("PUT")

        self.server = _Server(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.site = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def answer(self, method: str, path: str, query: dict, document: dict | None, auth: str):
        import base64
        expected = "Basic " + base64.b64encode(f"fx-user:{self.store['token']}".encode()).decode()
        if auth != expected:
            return 401, {"errorMessages": ["unauthorized"]}
        rest = path.removeprefix("/rest/api/3/")
        issues = self.store["issues"]
        match = re.fullmatch(r"issue/([^/]+)(/.*)?", rest)
        key, tail = (match.group(1), match.group(2) or "") if match else (None, None)
        # Failures are injected per adapter operation, on the request that operation is known by.
        if rest == "issue" and method == "POST":
            op, target = "create", None
        elif rest.startswith("project/"):
            op, target = "status", rest[len("project/"):]
        elif key is not None:
            op = {("GET", ""): "status", ("GET", "/properties"): "markers", ("POST", "/comment"): "comment",
                  ("POST", "/transitions"): "transition"}.get((method, tail))
            target = key
        else:
            op = target = None
        if op:
            injected = take_failure(self.store, op, target)
            if injected:
                return injected, {"errorMessages": [f"injected {injected}"]}
        if rest.startswith("project/"):
            return (200, {"key": rest[8:]}) if rest[8:] in self.store["projects"] else (404, {})
        if rest == "search/jql":
            jql = query.get("jql", "")
            if "issue.property" in jql or "[" in jql:
                return 400, {"errorMessages": ["issue properties can't be searched without an app"]}
            label = re.search(r'labels = "([^"]+)"', jql).group(1)
            project = re.search(r'project = "([^"]+)"', jql).group(1)
            if project not in self.store["projects"]:
                return 400, {"errorMessages": [f"The value '{project}' does not exist for the field 'project'."]}
            found = [{"key": k} for k, i in issues.items() if label in i["labels"] and k.startswith(project + "-")]
            return 200, {"issues": found}
        if rest.startswith("issue/createmeta/"):
            return self.createmeta(rest[len("issue/createmeta/"):], query)
        if rest == "issue" and method == "POST":
            fields = document["fields"]
            if fields["issuetype"]["name"] not in ("Task", "Bug"):
                return 400, {"errorMessages": [], "errors": {"issuetype": "Specify a valid issue type"}}
            missing = {field: name for field, name in self.store["required"].items() if field not in fields}
            if missing:
                # As Jira refuses it: each field's id, with its message, under `errors`.
                return 400, {"errorMessages": [], "errors": {field: f"{name} is required."
                                                             for field, name in missing.items()}}
            self.store["next"] += 1
            new = f"{fields['project']['key']}-{self.store['next']}"
            issues[new] = {"status": "Backlog", "comments": [], "markers": [], "labels": fields["labels"],
                           "parent": (fields.get("parent") or {}).get("key"), "summary": fields["summary"],
                           "fields": {k: v for k, v in fields.items() if k not in JIRA_SET}}
            self.store["calls"].append(["create", new])
            return 201, {"key": new}
        if key not in issues:
            return 404, {"errorMessages": ["Issue does not exist"]}
        issue = issues[key]
        if method == "GET" and tail == "":
            return 200, {"key": key, "fields": {"status": {"name": issue["status"]}}}
        if method == "GET" and tail == "/transitions":
            listed = [{"id": t["id"], "name": t["name"], "to": {"name": t["to"]}, "isAvailable": t["offered"]}
                      for t in offered(self.store, key)]
            if query.get("includeUnavailableTransitions") != "true":
                listed = [t for t in listed if t["isAvailable"]]
            return 200, {"transitions": listed}
        if method == "POST" and tail == "/transitions":
            chosen = next((t for t in offered(self.store, key) if t["id"] == document["transition"]["id"]), None)
            if chosen is None:
                return 400, {"errorMessages": ["transition not offered"]}
            issue["status"] = chosen["to"]
            issue["markers"] += [p["key"] for p in document.get("properties", [])]
            self.store["calls"].append(["transition", key, chosen["name"]])
            return 204, {}
        if method == "GET" and tail == "/properties":
            return 200, {"keys": [{"key": k} for k in issue["markers"]]}
        if method == "PUT" and tail.startswith("/properties/"):
            name = tail[len("/properties/"):]
            if name not in issue["markers"]:
                issue["markers"].append(name)
            return 200, {}
        if method == "POST" and tail == "/comment":
            text = "\n".join("".join(part["text"] for part in para.get("content", [])) for para in document["body"]["content"])
            issue["comments"].append({"text": text, "markers": [p["key"] for p in document.get("properties", [])]})
            self.store["calls"].append(["comment", key])
            return 201, {"id": str(len(issue["comments"]))}
        if method == "GET" and tail == "/comment":
            start, size = int(query.get("startAt", 0)), int(query.get("maxResults", 50))
            page = issue["comments"][start:start + size]
            return 200, {"startAt": start, "total": len(issue["comments"]),
                         "comments": [{"properties": [{"key": m} for m in c["markers"]]} for c in page]}
        return 404, {}

    def createmeta(self, rest: str, query: dict):
        """`issue/createmeta/{project}/issuetypes` and `.../issuetypes/{id}`, as Jira Cloud answers them, a page at a
        time: Summary, Issue Type and Project required with no default, Reporter required with one, and each
        configured required field with none."""
        parts = rest.split("/")
        if parts[0] not in self.store["projects"] or parts[1:2] != ["issuetypes"]:
            return 404, {"errorMessages": ["No project could be found"]}
        self.store["calls"].append(["createmeta", rest])
        if len(parts) == 2:
            return 200, {"issueTypes": [{"id": "10001", "name": "Task"}, {"id": "10002", "name": "Bug"}],
                         "startAt": 0, "maxResults": 50, "total": 2}
        if parts[2] not in ("10001", "10002"):
            return 404, {"errorMessages": ["The issue type was not found"]}
        listed = [{"fieldId": "summary", "name": "Summary", "required": True, "hasDefaultValue": False},
                  {"fieldId": "issuetype", "name": "Issue Type", "required": True, "hasDefaultValue": False},
                  {"fieldId": "project", "name": "Project", "required": True, "hasDefaultValue": False},
                  {"fieldId": "description", "name": "Description", "required": False, "hasDefaultValue": False},
                  {"fieldId": "reporter", "name": "Reporter", "required": True, "hasDefaultValue": True},
                  *({"fieldId": field, "name": name, "required": True, "hasDefaultValue": False}
                    for field, name in self.store["required"].items())]
        start, size = int(query.get("startAt", 0)), min(int(query.get("maxResults", 50)), 2)
        return 200, {"fields": listed[start:start + size], "startAt": start, "maxResults": size, "total": len(listed)}


# The fields Jira's adapter sets on a create itself.
JIRA_SET = ("project", "summary", "issuetype", "labels", "description", "parent")


FAKE_ADAPTER = r'''
import argparse, fcntl, json, os, sys
STORE = os.environ["FAKE_TRACKER_STORE"]
WORKFLOW = json.loads(os.environ["FAKE_TRACKER_WORKFLOW"])

def fail(message, status):
    print(json.dumps({"error": message, "httpStatus": status}))
    sys.exit(3)

p = argparse.ArgumentParser()
p.add_argument("op")
for flag in ("--ticket", "--project", "--marker", "--name", "--body-file", "--title", "--parent", "--type",
             "--fields-file"):
    p.add_argument(flag)
args = p.parse_args()
with open(STORE + ".lock", "a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    store = json.load(open(STORE))
    def save():
        json.dump(store, open(STORE, "w"))
    if os.environ.get("FAKE_TRACKER_TOKEN") != store["token"]:
        fail("unauthorized", 401)
    target = args.ticket or args.project
    for rule in store["failures"]:
        if rule["status"] == "nojson" and rule["op"] == args.op and rule["times"] != 0:
            rule["times"] -= 1
            save()
            print("not json")
            sys.exit(0)
        if (rule["op"] == args.op and rule.get("ticket") in (None, target) and rule.get("name") in (None, args.name)
                and (rule.get("contains") is None or rule["contains"] in open(args.body_file).read())
                and rule["times"] != 0):
            rule["times"] -= 1
            save()
            fail(f"injected {rule['status']}", rule["status"])
    issues = store["issues"]
    def offered(key):
        status = issues[key]["status"]
        return [{"name": t["name"], "to": t["to"], "offered": True} for t in WORKFLOW
                if (t["from"] is None and t["to"] != status) or (t["from"] is not None and status in t["from"])]
    if args.op == "markers" and args.project:
        print(json.dumps({"items": [{"key": k} for k, i in issues.items()
                                    if args.marker in i["labels"] and k.startswith(args.project + "-")]}))
        sys.exit(0)
    if args.op == "status" and args.project:
        if args.project not in store["projects"]:
            fail("no such project", 404)
        print(json.dumps({"commentLimit": 32767}))
        sys.exit(0)
    if args.op == "create":
        given = json.load(open(args.fields_file)) if args.fields_file else {}
        missing = [field for field in store.get("required", {}) if field not in given]
        if missing:
            print(json.dumps({"error": "required: " + ", ".join(missing), "httpStatus": 400, "fields": missing}))
            sys.exit(3)
        store["next"] += 1
        key = f"{args.project}-{store['next']}"
        issues[key] = {"status": "Backlog", "comments": [], "markers": [], "labels": [args.marker],
                       "parent": args.parent, "summary": args.title, "fields": given}
        store["calls"].append(["create", key])
        save()
        print(json.dumps({"key": key}))
        sys.exit(0)
    if args.ticket not in issues:
        fail("no such ticket", 404)
    issue = issues[args.ticket]
    if args.op == "status":
        print(json.dumps({"status": issue["status"], "transitions": offered(args.ticket), "commentLimit": 32767}))
    elif args.op == "markers":
        found = set(issue["markers"])
        for comment in issue["comments"]:
            found |= set(comment["markers"])
        print(json.dumps({"markers": sorted(found)}))
    elif args.op == "comment":
        issue["comments"].append({"text": open(args.body_file).read()[:32767], "markers": [args.marker]})
        store["calls"].append(["comment", args.ticket])
        save()
        print("{}")
    elif args.op == "transition":
        chosen = next((t for t in offered(args.ticket) if t["name"] == args.name and t["offered"]), None)
        if chosen is None:
            fail("not offered", 400)
        issue["status"] = chosen["to"]
        issue["markers"].append(args.marker)
        store["calls"].append(["transition", args.ticket, args.name])
        save()
        print("{}")
'''


class JiraBackend:
    name = "jira"

    def __init__(self, folder: Path) -> None:
        self.jira = FakeJira()
        self.store = self.jira.store

    def close(self) -> None:
        self.jira.close()

    def adapter(self) -> dict:
        return {"adapter": "jira", "site": self.jira.site, "userEnv": "FX_TRACKER_USER", "tokenEnv": "FX_TRACKER_TOKEN"}

    def env(self) -> dict:
        return {"FX_TRACKER_USER": "fx-user", "FX_TRACKER_TOKEN": "good"}

    def edit(self):
        return contextlib.nullcontext(self.store)

    def read(self) -> dict:
        with self.jira.lock:
            return json.loads(json.dumps(self.store))


class FileBackend:
    """A tracker known only through `tracker-adapter/1`: no Jira code anywhere."""
    name = "contract-only"

    def __init__(self, folder: Path) -> None:
        self.path = folder / "tracker.json"
        self.path.write_text(json.dumps(blank_store()))
        self.script = folder / "fake_adapter.py"
        self.script.write_text(FAKE_ADAPTER)

    def close(self) -> None:
        pass

    def adapter(self) -> dict:
        return {"argv": [sys.executable, "-B", str(self.script)]}

    def env(self) -> dict:
        return {"FAKE_TRACKER_STORE": str(self.path), "FAKE_TRACKER_TOKEN": "good",
                "FAKE_TRACKER_WORKFLOW": json.dumps(WORKFLOW)}

    @contextlib.contextmanager
    def edit(self):
        store = json.loads(self.path.read_text())
        yield store
        self.path.write_text(json.dumps(store))

    def read(self) -> dict:
        return json.loads(self.path.read_text())


LINEAR_ADAPTER = ROOT / "skills/run-delivery/adapters/tracker_linear.py"
# The team's workflow: (name, type), in Linear's position order.
LINEAR_WORKFLOW = [("Triage", "triage"), ("Backlog", "backlog"), ("Todo", "unstarted"), ("In Progress", "started"),
                   ("In Review", "started"), ("Done", "completed"), ("Canceled", "canceled")]
# Set here from what Linear's API says when it refuses a longer body ("body must be shorter than or equal to 100000
# characters"), counted as JavaScript counts, not from the adapter's constant.
LINEAR_BODY_LIMIT = 100000
LINEAR_TOKEN = "lin_api_fixtureSecret0123456789"
# Each operation the adapter may send, with the variables it must carry (a dotted path reads into `input`).
LINEAR_OPERATIONS = {"Status": ["id"], "Team": ["key"], "Comments": ["id"], "Labelled": ["team", "label"],
                     "Label": ["name"], "CommentCreate": ["input.issueId", "input.body"],
                     "IssueUpdate": ["id", "input.stateId"], "IssueLabelCreate": ["input.name", "input.teamId"],
                     "IssueCreate": ["input.teamId", "input.title", "input.labelIds"]}
LINEAR_CARRIER = re.compile(r"<!-- run-delivery:(.+?) -->\s*\Z")


def linear_error(code: str, message: str | None = None) -> dict:
    """Linear's error shape, as it answers an invalid key."""
    return {"errors": [{"message": message or code.lower(), "extensions": {"code": code, "type": code.lower()}}]}


class FakeLinear:
    """Linear's GraphQL API, as much as the adapter uses, on port 0, keeping the same store as the fake Jira.

    It refuses an unknown operation or one missing a required variable, and an `Authorization` header that isn't the
    token exactly, with Linear's 401 shape. A failure rule {op, ticket, status, code, times} names a GraphQL operation:
    with `code` (or several `codes`) it answers `errors` at `status` (200 when left out); with `data`, that `data` at
    200; with neither, a bare HTTP `status`."""

    def __init__(self, token: str = LINEAR_TOKEN) -> None:
        self.store = blank_store()
        self.store["token"] = token
        self.store["labels"] = []
        self.store["requests"] = 0
        self.lock = threading.Lock()
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                document = json.loads(self.rfile.read(length) or b"null")
                with fake.lock:
                    status, answer = fake.answer(self.path, document, self.headers.get("Authorization", ""))
                body = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = _Server(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.site = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def state(self, name: str) -> dict:
        index = [n for n, _ in LINEAR_WORKFLOW].index(name)
        return {"id": f"state-{index}", "name": name, "type": LINEAR_WORKFLOW[index][1], "position": index}

    def answer(self, path: str, document: dict, auth: str):
        self.store["requests"] += 1
        if path != "/graphql":
            return 404, {}
        if auth != self.store["token"]:
            return 401, linear_error("AUTHENTICATION_ERROR", "Authentication required, not authenticated")
        operation, variables = document.get("operationName"), document.get("variables") or {}
        self.last_query = document.get("query", "")
        if operation not in LINEAR_OPERATIONS or f"query {operation}(" not in document.get("query", "") \
                and f"mutation {operation}(" not in document.get("query", ""):
            return 400, linear_error("GRAPHQL_VALIDATION_FAILED", f"unknown operation {operation}")
        for needed in LINEAR_OPERATIONS[operation]:
            value = variables
            for part in needed.split("."):
                value = value.get(part) if isinstance(value, dict) else None
            if value in (None, "", []):
                return 400, linear_error("GRAPHQL_VALIDATION_FAILED", f"{operation} needs {needed}")
        inputs = variables.get("input") or {}
        target = variables.get("id") or inputs.get("issueId") or variables.get("key") or variables.get("team")
        for rule in self.store["failures"]:
            if rule["op"] == operation and rule.get("ticket") in (None, target) and rule["times"] != 0:
                rule["times"] -= 1
                if rule.get("data") is not None:
                    return 200, {"data": rule["data"]}
                if rule.get("codes") or rule.get("code"):
                    errors = [linear_error(code, rule.get("message"))["errors"][0]
                              for code in rule.get("codes") or [rule["code"]]]
                    return rule.get("status") or 200, {"errors": errors}
                return rule["status"], {}
        issues = self.store["issues"]
        data = getattr(self, "op_" + operation)(variables, inputs, issues)
        if isinstance(data, tuple):
            return data
        return 200, {"data": data}

    def team_of(self, key: str) -> str:
        return key.rsplit("-", 1)[0]

    def op_Status(self, v, i, issues):
        issue = issues.get(v["id"])
        if issue is None:
            return 200, {"data": {"issue": None}, **linear_error("INPUT_ERROR", "Entity not found")}
        return {"issue": {"identifier": v["id"], "state": self.state(issue["status"]),
                          "team": {"states": {"nodes": [self.state(name) for name, _ in reversed(LINEAR_WORKFLOW)]}}}}

    def op_Team(self, v, i, issues):
        known = v["key"] in self.store["projects"]
        return {"teams": {"nodes": [{"id": f"team-{v['key']}", "key": v["key"]}] if known else []}}

    def op_Comments(self, v, i, issues):
        issue = issues.get(v["id"])
        if issue is None:
            return 200, linear_error("INPUT_ERROR", "Entity not found")
        size = int(re.search(r"comments\(first: (\d+)", self.last_query).group(1))
        start = int(v.get("after") or 0)
        page = issue["comments"][start:start + size]
        self.store["calls"].append(["comments-page", v["id"], start])
        return {"issue": {"comments": {"nodes": [{"body": c["text"]} for c in page],
                                       "pageInfo": {"hasNextPage": start + size < len(issue["comments"]),
                                                    "endCursor": str(start + size)}}}}

    def op_Labelled(self, v, i, issues):
        return {"issues": {"nodes": [{"identifier": k} for k, issue in issues.items()
                                     if v["label"] in issue["labels"] and self.team_of(k) == v["team"]][:10]}}

    def op_Label(self, v, i, issues):
        # A workspace label has no team.
        return {"issueLabels": {"nodes": [{"id": label["id"], "team": {"id": label["team"]} if label["team"] else None}
                                          for label in self.store["labels"] if label["name"] == v["name"]]}}

    def op_IssueLabelCreate(self, v, i, issues):
        label = {"id": f"label-{len(self.store['labels'])}", "name": i["name"], "team": i["teamId"]}
        self.store["labels"].append(label)
        return {"issueLabelCreate": {"success": True, "issueLabel": {"id": label["id"]}}}

    def op_CommentCreate(self, v, i, issues):
        if len(i["body"].encode("utf-16-le")) // 2 > LINEAR_BODY_LIMIT:
            return 200, linear_error("INVALID_INPUT", "body must be shorter than or equal to 100000 characters")
        issue = issues.get(i["issueId"])
        if issue is None:
            return 200, linear_error("INPUT_ERROR", "issue not found")
        found = LINEAR_CARRIER.search(i["body"])
        issue["comments"].append({"text": i["body"], "markers": [found.group(1)] if found else []})
        self.store["calls"].append(["comment", i["issueId"]])
        return {"commentCreate": {"success": True}}

    def op_IssueUpdate(self, v, i, issues):
        issue = issues.get(v["id"])
        state = next((name for name, _ in LINEAR_WORKFLOW if self.state(name)["id"] == i["stateId"]), None)
        if issue is None or state is None:
            return 200, linear_error("INPUT_ERROR", "Entity not found")
        issue["status"] = state
        self.store["calls"].append(["transition", v["id"], state])
        return {"issueUpdate": {"success": True}}

    def op_IssueCreate(self, v, i, issues):
        team = i["teamId"].removeprefix("team-")
        self.store["next"] += 1
        key = f"{team}-{self.store['next']}"
        names = [label["name"] for label in self.store["labels"] if label["id"] in i["labelIds"]]
        issues[key] = {"status": "Backlog", "comments": [], "markers": [], "labels": names,
                       "parent": i.get("parentId"), "summary": i["title"], "description": i.get("description"),
                       "input": dict(i)}
        self.store["calls"].append(["create", key])
        return {"issueCreate": {"success": True, "issue": {"identifier": key}}}


class LinearBackend:
    name = "linear"

    def __init__(self, folder: Path) -> None:
        self.linear = FakeLinear()
        self.store = self.linear.store

    def close(self) -> None:
        self.linear.close()

    def adapter(self) -> dict:
        return {"adapter": "linear", "site": self.linear.site, "tokenEnv": "FX_TRACKER_TOKEN"}

    def env(self) -> dict:
        return {"FX_TRACKER_TOKEN": LINEAR_TOKEN}

    def edit(self):
        return contextlib.nullcontext(self.store)

    def read(self) -> dict:
        with self.linear.lock:
            return json.loads(json.dumps(self.store))


class Delivery:
    """One delivery's record, as the render wrapper shows it, with its configuration, flow log and fake tracker."""

    def __init__(self, test: unittest.TestCase, backend_class, transitions: dict | None = None, **tracker) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="tracker-publisher-"))
        test.addCleanup(shutil.rmtree, self.tmp, True)
        self.backend = backend_class(self.tmp)
        test.addCleanup(self.backend.close)
        self.root = self.tmp / "repo"
        (self.root / ".agents").mkdir(parents=True)
        self.state_dir = self.root / ".orchestration/state"
        self.state_dir.mkdir(parents=True)
        self.flow_log = self.root / ".orchestration/flow-log"
        self.tracker = {**self.backend.adapter(), **tracker}
        if transitions is not None:
            self.tracker["transitions"] = transitions
        self.write_config()
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("RUN_DELIVERY", "DELIVERY_FLOW", "FX_TRACKER", "FAKE_TRACKER"))}
        self.env.update(self.backend.env())
        self.clock = 0
        self.epic: str | None = EPIC
        self.journal: list[dict] = []
        self.planned: list[dict] = []
        self.queue: list[dict] = []
        with self.backend.edit() as store:
            store["issues"][EPIC] = {"status": "In Progress", "comments": [], "markers": [], "labels": [],
                                     "parent": None, "summary": "The epic"}
        self.start("abc1234")

    def write_config(self) -> None:
        (self.root / ".agents/run-delivery.json").write_text(json.dumps(
            {"schemaVersion": "delivery-flow/1", "tracker": self.tracker}, indent=2) + "\n")

    # The tracker.

    def ticket(self, key: str, status: str = "Backlog") -> None:
        with self.backend.edit() as store:
            store["issues"][key] = {"status": status, "comments": [], "markers": [], "labels": [], "parent": EPIC,
                                    "summary": key}
        if not any(p["subject"] == key for p in self.planned):
            self.planned.append({"subject": key, "title": key, "lane": "lane-1", "stage": "planned"})

    def fail(self, op: str, status: int, ticket: str | None = None, times: int = 1) -> None:
        with self.backend.edit() as store:
            store["failures"].append({"op": op, "ticket": ticket, "status": status, "times": times})

    def require(self, field: str, name: str) -> None:
        """The tracker requires ``field`` on every create, as a Jira project can require Components."""
        with self.backend.edit() as store:
            store["required"][field] = name

    def comments(self, key: str) -> list[str]:
        return [c["text"] for c in self.backend.read()["issues"][key]["comments"]]

    def status(self, key: str) -> str:
        return self.backend.read()["issues"][key]["status"]

    def calls(self) -> list[list]:
        return self.backend.read()["calls"]

    # The record.

    def entry(self, kind: str, subject: str | None = None, data: dict | None = None, lane: str | None = None,
              because: list[int] | None = None, answers: list[int] | None = None) -> dict:
        """An entry of ``kind`` with its facts: ``data`` when given, else facts of the kind's shape."""
        self.clock += 10
        entry = {"id": len(self.journal) + 1, "at": stamp(self.clock), "kind": kind, "lane": lane, "subject": subject,
                 "data": facts_of(kind, subject) if data is None else data,
                 **({"because": because} if because else {}), **({"answers": answers} if answers else {})}
        self.journal.append(entry)
        return entry

    def start(self, head: str) -> dict:
        """The record's own start, the first entry: record.started on origin/main at a head."""
        return self.entry("record.started", data={"base": {"ref": "origin/main", "head": (head * 40)[:40]}})

    def start_posted(self) -> None:
        """The record's start as an earlier run posted it to the epic: its ledger line, so a case's own failures and
        crashes meet the entries it names first."""
        tp.append_ledger(self.state_dir, {"journal": 1, "init": self.init(), "outcome": "comment", "writer": "publisher",
                                          "kind": "record.started", "final": True, "ticket": EPIC, "action": "comment"})

    def followup(self, story: str, finding: str, title: str) -> dict:
        """A deferred finding filed as a follow-up: followup.filed, marked for the publisher to file."""
        entry = self.entry("followup.filed", story, {"finding": finding, "followup": f"{story}-{finding}", "title": title})
        self.mark(entry, {"story": story, "finding": finding, "title": title})
        return entry

    def lane_start(self, subject: str) -> None:
        self.clock += 10
        self.flow_log.mkdir(parents=True, exist_ok=True)
        with open(self.flow_log / f"{EPIC}.lane-starts.jsonl", "a") as log:
            log.write(json.dumps({"subject": subject, "lane": "lane-1", "at": stamp(self.clock)}) + "\n")

    def mark(self, entry: dict, followup: dict | None = None) -> None:
        tp.mark(self.flow_log, EPIC, entry["id"], followup)

    def doc(self) -> dict:
        return {"state": {"meta": {"trackerParent": self.epic}, "planned": self.planned, "queue": self.queue},
                "journal": self.journal}

    # The publisher.

    def publish(self, env: dict | None = None, wait: bool = True):
        process = subprocess.Popen([sys.executable, "-B", str(PUBLISHER), "--state-dir", str(self.state_dir),
                                    "--repo", str(self.root), *(["--delivery", EPIC] if self.epic is None else [])],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, env={**self.env, **(env or {})}, cwd=self.root)
        if not wait:
            process.stdin.write(json.dumps(self.doc()))
            process.stdin.close()
            return process
        out, err = process.communicate(json.dumps(self.doc()), timeout=120)
        return process.returncode, out + err

    def ledger(self) -> list[dict]:
        return tp.read_ledger(self.state_dir)

    def init(self) -> str:
        return tp.init_id(self.journal)

    def command_line(self, entry: dict, outcome: str = "comment", **detail) -> None:
        """A lane or lead command's own line for an entry it journalled."""
        tp.append_ledger(self.state_dir, {"journal": entry["id"], "init": self.init(), "outcome": outcome,
                                          "writer": "lane", "ticket": entry.get("subject"), **detail})

    def unreachable(self) -> None:
        """The tracker can't be reached: the adapter reports no HTTP status."""
        if self.backend.name in ("jira", "linear"):
            self.tracker["site"] = "http://127.0.0.1:9"
            self.write_config()
        else:
            self.fail("comment", None, times=-1)

    def reachable(self) -> None:
        if self.backend.name in ("jira", "linear"):
            self.tracker["site"] = self.backend.adapter()["site"]
            self.write_config()
        else:
            with self.backend.edit() as store:
                store["failures"] = []

    def lines(self, journal_id: int) -> list[dict]:
        return [line for line in self.ledger() if line["journal"] == journal_id and line["init"] == self.init()]

    def outcomes(self, journal_id: int) -> list[str]:
        return [line["outcome"] for line in self.lines(journal_id)]

    def needs_you(self, closing: bool = False) -> list[dict]:
        return tp.needs_you(self.doc(), self.state_dir, self.flow_log, EPIC, tp.settings(self.root), closing=closing)


ALL_KINDS = list(tp.kind_updates())


class Scenarios:
    """The required scenarios, each run against one fake tracker."""

    BACKEND = None

    def delivery(self, transitions: dict | None = None, **tracker) -> Delivery:
        return Delivery(self, self.BACKEND, transitions, **tracker)

    def published(self, d: Delivery, **kwargs) -> str:
        code, out = d.publish(**kwargs)
        self.assertEqual(code, 0, out)
        return out

    # Publisher.

    def test_each_kind_gets_the_guides_update_once_and_every_entry_a_line(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        posted = {}
        for kind in ALL_KINDS:
            subject = None if tp.kind_updates()[kind] and tp.kind_updates()[kind][0] == "epic" else "EP-2"
            entry = d.entry(kind, subject, lane="lane-1" if kind == "review.round" else None)
            posted[entry["id"]] = kind
            if kind == "lane.assigned":
                d.lane_start("EP-2")
        marked = d.entry("decision.recorded", "EP-2")
        d.mark(marked)
        lane_posted = d.entry("candidate.handed", "EP-2")
        d.command_line(lane_posted, action="comment")
        self.published(d)
        self.published(d)  # A second run changes nothing.
        ledger = d.ledger()
        self.assertEqual({line["journal"] for line in ledger}, {e["id"] for e in d.journal}, "every entry has a line")
        comments = d.comments("EP-2") + d.comments(EPIC)
        for entry in d.journal:
            outcomes = d.outcomes(entry["id"])
            update = tp.kind_updates()[entry["kind"]]
            if entry is lane_posted:
                self.assertEqual(outcomes, ["comment"], "a command's action line is the entry's")
            elif entry["kind"] == "decision.recorded":
                # Every decision is posted, marked or not: the registry's words say it.
                self.assertEqual(outcomes, ["comment"], entry)
            elif update is None:
                self.assertEqual(outcomes, ["skip"], entry)
            else:
                self.assertEqual(outcomes, ["comment"], entry)
                self.assertEqual(sum(f"journal entry {entry['id']} " in text for text in comments), 1, entry)
        self.assertEqual(d.journal[0]["kind"], "record.started")
        self.assertEqual(sum("journal entry 1 " in text for text in d.comments(EPIC)), 1, "the record's start posts to the epic once")
        self.assertFalse(any(f"journal entry {lane_posted['id']} " in text for text in comments))

    def test_an_entry_whose_subject_isnt_a_ticket_posts_on_the_epic_naming_it_and_never_fails(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        # A story handed off sits in the queue, not the plan: it is still a ticket of the record.
        d.ticket("EP-3")
        d.queue.append({**d.planned.pop(), "stage": "queued"})
        # A finish line's id, its resolution, and a decision on something that isn't a work item: each on the epic.
        blocked = d.entry("blocker.recorded", "acs", {"text": "the finish line's check is down"})
        resolved = d.entry("blocker.resolved", "acs", {"why": "it answers again"}, answers=[blocked["id"]])
        decided = d.entry("decision.recorded", "main-pr", {"text": "Merge it as it stands", "why": "its review covers it"})
        # A story of the record, no subject, and the epic itself: where they post today, with no line added.
        story = d.entry("blocker.recorded", "EP-2", {"text": "the API is down"})
        queued = d.entry("blocker.recorded", "EP-3", {"text": "its check is down"})
        bare = d.entry("blocker.recorded", None, {"text": "every lane waits on the operator"})
        epic = d.entry("blocker.recorded", EPIC, {"text": "the epic's scope is open"})
        self.published(d)
        on_epic, on_story, on_queued = d.comments(EPIC), d.comments("EP-2"), d.comments("EP-3")

        def posted(entry: dict, comments: list[str]) -> list[str]:
            return [text for text in comments if f"journal entry {entry['id']} " in text]

        for entry, subject in ((blocked, "acs"), (resolved, "acs"), (decided, "main-pr")):
            with self.subTest(entry=entry["kind"], subject=subject):
                self.assertEqual(d.outcomes(entry["id"]), ["comment"])
                [text] = posted(entry, on_epic)
                self.assertIn(f"About {subject}, which isn't a ticket of this delivery.", text)
                self.assertEqual([line["ticket"] for line in d.lines(entry["id"])], [EPIC])
        [text] = posted(story, on_story)
        self.assertEqual(posted(story, on_epic), [])
        self.assertEqual(posted(queued, on_epic), [])
        for entry, comments in ((story, on_story), (queued, on_queued), (bare, on_epic), (epic, on_epic)):
            with self.subTest(entry=entry["id"], subject=entry["subject"]):
                self.assertEqual(d.outcomes(entry["id"]), ["comment"])
                [text] = posted(entry, comments)
                self.assertNotIn("which isn't a ticket of this delivery", text)
        self.assertEqual([item for item in d.needs_you() if "was refused" in item["text"]], [])
        # Replayed: the same markers, so a second run posts nothing.
        self.published(d)
        self.assertEqual((d.comments(EPIC), d.comments("EP-2"), d.comments("EP-3")), (on_epic, on_story, on_queued))
        # With no epic to post on, such an entry is skipped with its reason, never failed.
        d.epic = None
        orphan = d.entry("decision.recorded", "main-pr", {"text": "Ship it", "why": "nothing is left"})
        self.published(d)
        [line] = d.lines(orphan["id"])
        self.assertEqual(line["outcome"], "skip", line)
        self.assertEqual(line["reason"], "main-pr isn't a ticket of this delivery, and the record names no epic to post on")
        self.assertEqual(d.comments(EPIC), on_epic)

    def test_a_hold_and_its_clearing_post_under_waiting_and_a_derived_wait_posts_nothing(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        d.ticket("EP-3")
        # EP-3 is ordered after EP-2, which hasn't landed: a wait every pass derives, and none posts.
        d.planned[-1]["after"] = ["EP-2"]
        self.published(d)
        self.assertEqual(d.comments("EP-3"), [])
        held = d.entry("story.held", "EP-3", {"text": "waits for the operator's call on the budget"})
        cleared = d.entry("story.unheld", "EP-3", {}, answers=[held["id"]])
        self.published(d)
        self.published(d)  # A second run changes nothing.
        comments = d.comments("EP-3")
        for entry in (held, cleared):
            self.assertEqual(d.outcomes(entry["id"]), ["comment"], entry)
            [text] = [text for text in comments if f"journal entry {entry['id']} " in text]
            self.assertIn("Waiting", text)
        self.assertIn("waits for the operator's call on the budget", comments[0])
        self.assertEqual(len(comments), 2, "only the hold and its clearing post to the ticket")

    def test_a_transient_failure_stops_the_run_and_the_next_posts_from_there(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        for n in range(2, 11):
            d.entry("finish.met", data={"finish": f"line-{n}"})
        eleven = d.entry("candidate.stopped", "EP-2")
        twelve = d.entry("candidate.merged", "EP-2")
        d.fail("comment", 503, ticket="EP-2", times=1)
        code, out = d.publish()
        self.assertEqual(code, 1, out)
        self.assertIn(f"journal entry {eleven['id']}", out)
        self.assertEqual(d.lines(eleven["id"]), [])
        self.assertEqual(d.lines(twelve["id"]), [], "nothing after a transient failure is posted in that run")
        # The lane posted entry 12 meanwhile; the next run posts only 11.
        d.command_line(twelve)
        self.published(d)
        self.assertEqual(len(d.comments("EP-2")), 1)
        self.assertIn(f"journal entry {eleven['id']} ", d.comments("EP-2")[0])
        self.assertIsNone(tp.read_error(d.state_dir), "a run that reaches the end clears the last error")

    def test_two_runs_at_once_post_each_entry_once(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        for n in range(8):
            d.entry("lease.granted", "EP-2")
        runs = [d.publish(wait=False) for _ in range(3)]
        for run in runs:
            run.wait(timeout=120)
            error = run.stderr.read()
            run.stdout.close()
            run.stderr.close()
            self.assertEqual(run.returncode, 0, error)
        self.published(d)
        self.assertEqual(len(d.comments("EP-2")), 8)
        self.assertEqual(sorted(line["journal"] for line in d.ledger()), [e["id"] for e in d.journal])

    def test_a_run_that_finds_the_ledger_held_exits_at_once(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        d.entry("lease.granted", "EP-2")
        with tp.ledger_lock(d.state_dir, wait=True):
            started = time.monotonic()
            self.published(d)
            self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(d.ledger(), [])
        self.assertEqual(d.comments("EP-2"), [])

    def test_a_crash_after_the_post_and_before_the_line_posts_nothing_again(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        d.start_posted()
        entry = d.entry("candidate.handed", "EP-2")
        code, out = d.publish(env={"TRACKER_PUBLISHER_EXIT_AFTER": "comment"})
        self.assertNotEqual(code, 0, out)
        self.assertEqual(len(d.comments("EP-2")), 1)
        self.assertEqual(d.lines(entry["id"]), [], "the crash came before the line")
        self.published(d)
        self.assertEqual(len(d.comments("EP-2")), 1, "the marker kept the retry from posting again")
        self.assertEqual(d.outcomes(entry["id"]), ["comment"])

    def test_a_refused_token_raises_needs_you_until_it_is_fixed(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        d.entry("candidate.handed", "EP-2")
        with d.backend.edit() as store:
            store["token"] = "rotated"
        code, out = d.publish()
        self.assertEqual(code, 1, out)
        # Shown, naming the entries and the last error, and holding nothing: the tracker is a mirror.
        [lag] = [item for item in d.needs_you() if item.get("lag")]
        self.assertFalse(lag["holding"], lag)
        self.assertIn("The tracker publisher hasn't posted journal entries 1, 2", lag["text"])
        self.assertIn("unauthorized", lag["text"])
        self.assertEqual([item for item in d.needs_you() if item["holding"]], [])
        with d.backend.edit() as store:
            store["token"] = "good"
        self.published(d)
        self.assertEqual(d.needs_you(), [])

    def test_a_long_entry_posts_one_comment_cut_to_the_limit(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        entry = d.entry("blocker.recorded", "EP-2", {"text": "x" * 40000})
        self.published(d)
        [text] = d.comments("EP-2")
        self.assertLessEqual(len(text), 32767)
        self.assertGreater(len(text), 32000)
        self.assertIn(f"journal entry {entry['id']}", text[-400:])

    def test_a_rejected_entry_gets_one_failed_line_and_holds_nothing_after_it(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        d.ticket("EP-3")
        rejected = d.entry("candidate.stopped", "EP-2")
        later = d.entry("candidate.handed", "EP-3")
        d.fail("comment", 400, ticket="EP-2", times=-1)
        for _ in range(3):
            self.published(d)
        self.assertEqual(d.outcomes(rejected["id"]), ["failed"])
        self.assertEqual(d.outcomes(later["id"]), ["comment"])
        self.assertEqual(len(d.journal), 3, "the publisher journals nothing")
        items = d.needs_you()
        self.assertEqual([item["holding"] for item in items], [False], items)
        self.assertIn(f"journal entry {rejected['id']}", items[0]["text"])

    def test_a_follow_up_filed_before_a_crash_is_found_by_its_label(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        d.ticket("EP-3")
        first = d.followup("EP-2", "F1", "Tidy the parser")
        code, out = d.publish(env={"TRACKER_PUBLISHER_EXIT_AFTER": "create"})
        self.assertNotEqual(code, 0, out)
        d.followup("EP-3", "F1", "Tidy the lexer")
        self.published(d)
        self.published(d)
        created = [call for call in d.calls() if call[0] == "create"]
        self.assertEqual(len(created), 2, "one follow-up per story, each once")
        labels = sorted(d.backend.read()["issues"][call[1]]["labels"][0] for call in created)
        self.assertEqual(labels, ["agent-followup-ep-2-f1", "agent-followup-ep-3-f1"])
        # A follow-up's own entry posts nothing, as the registry says: the follow-up is its own ticket.
        self.assertEqual(d.outcomes(first["id"]), ["create", "skip"])
        self.assertEqual(d.comments("EP-2"), [])

    def test_a_409_and_a_site_wide_403_are_retried_and_a_one_ticket_403_is_not(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        d.ticket("EP-3")
        conflict = d.entry("lease.granted", "EP-2")
        d.fail("comment", 409, ticket="EP-2")
        code, out = d.publish()
        self.assertEqual((code, d.lines(conflict["id"])), (1, []), out)
        self.published(d)
        self.assertEqual(d.outcomes(conflict["id"]), ["comment"])

        site = d.entry("lease.released", "EP-2")
        d.fail("comment", 403, ticket="EP-2")
        d.fail("status", 403, ticket=EPIC)
        code, out = d.publish()
        self.assertEqual((code, d.lines(site["id"])), (1, []), out)
        self.published(d)
        self.assertEqual(d.outcomes(site["id"]), ["comment"])

        alone = d.entry("lease.granted", "EP-3")
        d.fail("comment", 403, ticket="EP-3", times=-1)
        self.published(d)
        self.assertEqual(d.outcomes(alone["id"]), ["failed"])

        # A subject that isn't a ticket posts on the epic, and its refusal is judged as the epic's: the project still
        # answers, so only the epic refuses, and the entry fails rather than holding every later one.
        outside = d.entry("lease.granted", "main-pr")
        d.fail("comment", 403, ticket=EPIC, times=-1)
        d.fail("status", 403, ticket=EPIC, times=-1)
        self.published(d)
        self.assertEqual(d.outcomes(outside["id"]), ["failed"])

    def test_an_unreadable_epic_asks_the_project_whether_the_site_refuses(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        d.start_posted()
        entry = d.entry("lease.granted", "EP-2")
        d.fail("comment", 403, ticket="EP-2")
        d.fail("status", 404, ticket=EPIC)
        d.fail("status", 403, ticket="EP")
        code, out = d.publish()
        self.assertEqual((code, d.lines(entry["id"])), (1, []), out)

    def test_an_entry_whose_command_post_failed_is_posted_once_by_the_next_run(self) -> None:
        # A lane command that couldn't post writes no line and doesn't fail; the publisher posts it.
        d = self.delivery()
        d.ticket("EP-2")
        entry = d.entry("candidate.handed", "EP-2")
        self.published(d)
        self.published(d)
        self.assertEqual(d.outcomes(entry["id"]), ["comment"])
        self.assertEqual(len(d.comments("EP-2")), 1)

    # Moves.

    def test_a_move_already_made_is_skipped_and_said_to_be_someone_elses(self) -> None:
        # The tracker lists only the moves out of Done, so the configured target says where "Complete" goes.
        d = self.delivery({"lead": {"candidate.merged": ["Complete"]}, "targets": {"Complete": "Done"}})
        d.ticket("EP-2", status="Done")
        entry = d.entry("candidate.merged", "EP-2")
        self.published(d)
        self.assertEqual(d.outcomes(entry["id"]), ["skip", "comment"])
        self.assertIn("already made by someone else", d.comments("EP-2")[0])
        self.assertEqual(d.status("EP-2"), "Done")
        self.assertFalse([call for call in d.calls() if call[0] == "transition"])

    def test_a_move_not_offered_is_handled_once_and_shown(self) -> None:
        d = self.delivery({"lead": {"candidate.merged": ["Complete"]}})
        d.ticket("EP-2", status="Backlog")
        entry = d.entry("candidate.merged", "EP-2")
        for _ in range(2):
            self.published(d)
        self.assertEqual(d.outcomes(entry["id"]), ["handled", "comment"])
        self.assertEqual(len(d.journal), 2)
        items = d.needs_you()
        self.assertEqual([item["holding"] for item in items], [False])
        self.assertIn("Complete", items[0]["text"])

    def transitions(self, d: Delivery) -> list[list]:
        return [call for call in d.calls() if call[0] == "transition"]

    def test_one_refine_move_is_made_once_on_each_story_that_needs_it_and_left_to_people_elsewhere(self) -> None:
        d = self.delivery({"refine": ["Groom"], "targets": {"Groom": "Groomed"}})
        for key, status in (("EP-2", "To Groom"), ("EP-3", "Groomed"), ("EP-4", "In Progress")):
            d.ticket(key, status=status)
        entries = {key: d.entry("story.approved", key, approved(key)) for key in ("EP-2", "EP-3", "EP-4")}
        self.published(d)
        self.published(d)  # A second run moves nothing and posts nothing.
        self.assertEqual([d.status(key) for key in entries], ["Groomed", "Groomed", "In Progress"])
        self.assertEqual(len(self.transitions(d)), 1)
        self.assertEqual({key: d.outcomes(entry["id"]) for key, entry in entries.items()},
                         {"EP-2": ["transition", "comment"], "EP-3": ["skip", "comment"], "EP-4": ["handled", "comment"]})
        for key in entries:
            [comment] = d.comments(key)
            self.assertTrue(comment.startswith(f"Plan approved: The plan with {key} was approved for delivery"), comment)
            self.assertIn(f"The plan is {PLAN}; its review record is {REVIEW}", comment)
        self.assertIn('Moved with "Groom".', d.comments("EP-2")[0])
        self.assertIn("already made by someone else", d.comments("EP-3")[0])
        self.assertIn("belongs to people", d.comments("EP-4")[0])

    def test_two_refine_moves_are_walked_from_wherever_each_story_stands(self) -> None:
        d = self.delivery({"refine": ["Triage", "Groom"], "targets": {"Triage": "Triaged", "Groom": "Groomed"}})
        for key, status in (("EP-2", "New"), ("EP-3", "Triaged"), ("EP-4", "Groomed")):
            d.ticket(key, status=status)
        entries = {key: d.entry("story.approved", key, approved(key)) for key in ("EP-2", "EP-3", "EP-4")}
        self.published(d)
        self.published(d)
        self.assertEqual({d.status(key) for key in entries}, {"Groomed"})
        self.assertEqual(len(self.transitions(d)), 3)
        self.assertEqual({key: d.outcomes(entry["id"]) for key, entry in entries.items()},
                         {"EP-2": ["transition", "transition", "comment"], "EP-3": ["skip", "transition", "comment"],
                          "EP-4": ["skip", "comment"]})
        self.assertIn('Moved with "Triage".\nMoved with "Groom".', d.comments("EP-2")[0])

    def test_without_refine_a_plan_approval_posts_and_moves_nothing(self) -> None:
        d = self.delivery({"start": ["Start work"]})
        d.ticket("EP-2", status="To Groom")
        entry = d.entry("story.approved", "EP-2", approved("EP-2"))
        self.published(d)
        self.assertEqual((d.status("EP-2"), self.transitions(d), d.outcomes(entry["id"])), ("To Groom", [], ["comment"]))

    def test_a_lead_move_is_made_once(self) -> None:
        d = self.delivery({"lead": {"candidate.merged": ["Complete"], "delivery.closed": ["Close epic"]}})
        d.ticket("EP-2", status="In Review")
        d.entry("candidate.merged", "EP-2")
        d.entry("delivery.closed")
        self.published(d)
        self.published(d)
        self.assertEqual((d.status("EP-2"), d.status(EPIC)), ("Done", "Closed"))
        self.assertEqual(len([c for c in d.calls() if c[0] == "transition"]), 2)

    def test_with_lead_absent_no_later_move_is_made_and_the_update_says_so(self) -> None:
        d = self.delivery({"start": ["Start work"]})
        d.ticket("EP-2", status="In Review")
        d.entry("candidate.merged", "EP-2")
        self.published(d)
        self.assertEqual(d.status("EP-2"), "In Review")
        self.assertIn("belongs to people", d.comments("EP-2")[0])

    def test_with_start_set_the_start_move_and_update_wait_for_lane_start_and_happen_once(self) -> None:
        d = self.delivery({"start": ["Start work"]})
        d.ticket("EP-2")
        d.ticket("EP-3")
        two = d.entry("lane.assigned", "EP-2", lane="lane-1")
        three = d.entry("lane.assigned", "EP-3", lane="lane-1")
        later = d.entry("lease.granted", "EP-2")
        self.published(d)
        self.assertEqual((d.status("EP-2"), d.status("EP-3")), ("Backlog", "Backlog"))
        self.assertEqual((d.lines(two["id"]), d.lines(three["id"])), ([], []), "a waiting start writes nothing")
        self.assertEqual(d.outcomes(later["id"]), ["comment"], "later entries don't wait for it")
        self.assertEqual(d.needs_you(), [], "a start that waits isn't lag")
        self.assertIn("start never recorded", d.needs_you(closing=True)[0]["text"])
        d.lane_start("EP-2")
        self.published(d)
        self.assertEqual((d.status("EP-2"), d.status("EP-3")), ("In Progress", "Backlog"))
        d.lane_start("EP-3")
        self.published(d)
        self.published(d)
        self.assertEqual((d.status("EP-2"), d.status("EP-3")), ("In Progress", "In Progress"))
        self.assertEqual(d.outcomes(two["id"]), ["transition", "comment"])
        self.assertEqual(len([c for c in d.calls() if c[0] == "transition"]), 2)
        self.assertEqual(sum(text.startswith("Started") for text in d.comments("EP-2")), 1)

    def test_with_neither_set_no_move_is_made_and_the_update_says_so(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        d.entry("lane.assigned", "EP-2", lane="lane-1")
        d.lane_start("EP-2")
        self.published(d)
        self.assertEqual(d.status("EP-2"), "Backlog")
        self.assertIn("belongs to people", d.comments("EP-2")[0])

    def test_a_story_removed_before_its_start_never_moves(self) -> None:
        d = self.delivery({"start": ["Start work"]})
        d.ticket("EP-2")
        entry = d.entry("lane.assigned", "EP-2", lane="lane-1")
        self.published(d)
        d.planned = []
        d.entry("decision.recorded", data={"text": "EP-2 removed from the plan", "why": "Out of scope."})
        self.published(d)
        self.assertEqual(d.outcomes(entry["id"]), ["skip"])
        d.lane_start("EP-2")
        self.published(d)
        self.assertEqual(d.status("EP-2"), "Backlog")

    def test_a_story_reassigned_after_review_gets_no_second_start(self) -> None:
        d = self.delivery({"start": ["Start work"], "lead": {"candidate.handed": ["Submit for review"]}})
        d.ticket("EP-2")
        d.entry("lane.assigned", "EP-2", lane="lane-1")
        d.lane_start("EP-2")
        d.entry("candidate.handed", "EP-2")
        self.published(d)
        self.assertEqual(d.status("EP-2"), "In Review")
        again = d.entry("lane.assigned", "EP-2", lane="lane-2")
        d.lane_start("EP-2")
        self.published(d)
        self.assertEqual(d.outcomes(again["id"]), ["skip"])
        self.assertEqual(d.status("EP-2"), "In Review")
        self.assertEqual([c[2] for c in d.calls() if c[0] == "transition"], ["Start work", "Submit for review"])

    def test_a_story_moved_by_hand_and_merged_without_a_start_keeps_its_status(self) -> None:
        d = self.delivery({"start": ["Start work"]})
        d.ticket("EP-2", status="In Review")
        assigned = d.entry("lane.assigned", "EP-2", lane="lane-1")
        d.entry("candidate.handed", "EP-2")
        d.entry("candidate.merged", "EP-2")
        self.published(d)
        d.lane_start("EP-2")
        self.published(d)
        self.assertEqual(d.outcomes(assigned["id"]), ["skip"])
        self.assertIn("start never recorded", d.lines(assigned["id"])[0]["reason"])
        self.assertEqual(d.status("EP-2"), "In Review")
        self.assertEqual(d.needs_you(closing=True), [])

    def test_a_run_between_a_marked_journal_write_and_its_mark_still_posts_it_once(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        with tp.ledger_lock(d.state_dir, wait=True):
            entry = d.entry("decision.recorded", "EP-2")
            self.published(d)  # Started between the two writes: it finds the lock held and leaves the entry.
            d.mark(entry)
        self.assertEqual(d.lines(entry["id"]), [])
        self.published(d)
        self.published(d)
        self.assertEqual(d.outcomes(entry["id"]), ["comment"])
        self.assertEqual(len(d.comments("EP-2")), 1)

    def test_a_decision_is_posted_whether_or_not_it_is_marked(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        unmarked = d.entry("decision.recorded", "EP-2", {"text": "EP-2 accepted", "why": "Its checks passed."})
        change = d.entry("decision.recorded", "EP-2", {"text": "Plan change c1", "why": "The operator asked."})
        d.mark(change)
        self.published(d)
        self.assertEqual((d.outcomes(unmarked["id"]), d.outcomes(change["id"])), (["comment"], ["comment"]))
        self.assertEqual([("EP-2 accepted" in text, "Plan change c1" in text) for text in d.comments("EP-2")],
                         [(True, False), (False, True)])

    def test_after_a_replace_a_reused_journal_id_is_posted_and_a_started_story_is_not_restarted(self) -> None:
        d = self.delivery({"start": ["Start work"], "lead": {"candidate.handed": ["Submit for review"]}})
        d.ticket("EP-2")
        d.ticket("EP-3")
        d.entry("lane.assigned", "EP-2", lane="lane-1")
        d.lane_start("EP-2")
        d.entry("candidate.handed", "EP-2")
        d.entry("lease.granted", "EP-3")
        self.published(d)
        self.assertEqual(d.status("EP-2"), "In Review")
        # --replace: a fresh journal from 1 and flow log, a later init time; the old ledger is left where it was.
        shutil.rmtree(d.flow_log)
        d.journal = []
        d.clock += 1000
        d.start("def5678")
        again = d.entry("lane.assigned", "EP-2", lane="lane-1")
        three = d.entry("lane.assigned", "EP-3", lane="lane-1")
        d.lane_start("EP-2")
        d.lane_start("EP-3")
        self.published(d)
        self.assertEqual(d.outcomes(again["id"]), ["skip"], "the earlier record's start marker is on the ticket")
        self.assertEqual(d.status("EP-2"), "In Review")
        self.assertEqual(d.outcomes(three["id"]), ["transition", "comment"],
                         "a story the old record only commented on still gets its first start")
        self.assertEqual(d.status("EP-3"), "In Progress")


    def test_a_move_whose_target_the_tracker_cant_say_is_handled_not_guessed(self) -> None:
        # Without a configured target, a move not listed from the ticket's status is the people's to judge.
        d = self.delivery({"lead": {"candidate.merged": ["Complete"]}})
        d.ticket("EP-2", status="Done")
        entry = d.entry("candidate.merged", "EP-2")
        self.published(d)
        self.assertEqual(d.outcomes(entry["id"]), ["handled", "comment"])

    def test_an_entry_left_part_done_is_finished_once_with_what_it_did(self) -> None:
        d = self.delivery({"lead": {"candidate.merged": ["Complete"]}})
        d.ticket("EP-2", status="In Review")
        entry = d.entry("candidate.merged", "EP-2")
        d.fail("comment", 503, ticket="EP-2")
        code, out = d.publish()
        self.assertEqual(code, 1, out)
        self.assertEqual(d.outcomes(entry["id"]), ["transition"], "the move landed before the comment failed")
        self.assertNotIn(entry["id"], tp.covered(d.ledger(), d.init()))
        self.published(d)
        self.published(d)
        self.assertEqual(d.outcomes(entry["id"]), ["transition", "comment"])
        [text] = d.comments("EP-2")
        self.assertIn('Moved with "Complete".', text)
        self.assertEqual(len([c for c in d.calls() if c[0] == "transition"]), 1)

    def test_a_skipped_move_left_part_done_is_neither_written_twice_nor_forgotten(self) -> None:
        d = self.delivery({"lead": {"candidate.merged": ["Complete"]}, "targets": {"Complete": "Done"}})
        d.ticket("EP-2", status="Done")
        entry = d.entry("candidate.merged", "EP-2")
        d.fail("comment", 503, ticket="EP-2", times=2)
        for _ in range(2):
            self.assertEqual(d.publish()[0], 1)
        self.published(d)
        self.assertEqual(d.outcomes(entry["id"]), ["skip", "comment"])
        self.assertIn("already made by someone else", d.comments("EP-2")[0])

    def test_a_story_reassigned_before_its_start_starts_once_for_its_last_lane(self) -> None:
        for moves in ({"start": ["Start work"]}, {}):
            for between in (False, True):
                with self.subTest(moves=moves, run_between=between):
                    d = self.delivery(moves)
                    d.ticket("EP-2")
                    first = d.entry("lane.assigned", "EP-2", lane="lane-1")
                    second = d.entry("lane.assigned", "EP-2", lane="lane-2")
                    if between:
                        self.published(d)
                    d.lane_start("EP-2")
                    self.published(d)
                    self.published(d)
                    self.assertEqual(d.outcomes(first["id"]), ["skip"])
                    self.assertEqual(d.outcomes(second["id"]), ["transition", "comment"] if moves else ["comment"])
                    started = [t for t in d.comments("EP-2") if t.startswith("Started")]
                    self.assertEqual(len(started), 1)
                    self.assertIn("(lane-2)", started[0])

    def test_a_crash_after_a_move_and_before_its_line_moves_nothing_again(self) -> None:
        for moves, kind, status in (({"start": ["Start work"]}, "lane.assigned", "Backlog"),
                                    ({"lead": {"candidate.merged": ["Complete"]}}, "candidate.merged", "In Review")):
            with self.subTest(kind=kind):
                d = self.delivery(moves)
                d.ticket("EP-2", status=status)
                entry = d.entry(kind, "EP-2", lane="lane-1")
                d.lane_start("EP-2")
                code, out = d.publish(env={"TRACKER_PUBLISHER_EXIT_AFTER": "transition"})
                self.assertNotEqual(code, 0, out)
                self.assertEqual(d.lines(entry["id"]), [])
                self.published(d)
                self.assertEqual(d.outcomes(entry["id"]), ["transition", "comment"])
                self.assertTrue(d.lines(entry["id"])[0].get("found"))
                self.assertEqual(len([c for c in d.calls() if c[0] == "transition"]), 1)
                [text] = d.comments("EP-2")
                self.assertNotIn("someone else", text)

    def test_every_transient_class_is_retried_and_posted_once(self) -> None:
        for status in (423, 429, 500, None):
            with self.subTest(status=status):
                d = self.delivery()
                d.ticket("EP-2")
                entry = d.entry("lease.granted", "EP-2")
                if status is None:
                    d.unreachable()
                else:
                    d.fail("comment", status, ticket="EP-2")
                code, out = d.publish()
                self.assertEqual((code, d.lines(entry["id"])), (1, []), out)
                self.assertIn("the next run retries from there", out)
                self.assertNotIn("Traceback", out)
                if status is None:
                    d.reachable()
                self.published(d)
                self.assertEqual(d.outcomes(entry["id"]), ["comment"])
                self.assertEqual(len(d.comments("EP-2")), 1)

    def test_a_start_after_the_review_move_or_before_the_assignment_is_not_taken(self) -> None:
        d = self.delivery({"start": ["Start work"]})
        d.ticket("EP-2")
        d.ticket("EP-3")
        d.lane_start("EP-3")  # Recorded before EP-3's assignment: not its start.
        three = d.entry("lane.assigned", "EP-3", lane="lane-1")
        two = d.entry("lane.assigned", "EP-2", lane="lane-1")
        opened = d.entry("lease.granted", "EP-2")
        d.command_line(opened, "transition", move="review", transition="Submit for review")
        d.lane_start("EP-2")
        self.published(d)
        self.assertEqual(d.lines(three["id"]), [], "a start recorded before the assignment leaves it waiting")
        self.assertEqual(d.outcomes(two["id"]), ["skip"])
        self.assertEqual(d.lines(two["id"])[0]["reason"], "the story is already in review")
        self.assertEqual((d.status("EP-2"), d.status("EP-3")), ("Backlog", "Backlog"))

    def test_a_ledger_left_beside_a_replaced_record_covers_none_of_its_entries(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        d.entry("lease.granted", "EP-2")
        self.published(d)
        d.journal, d.clock = [], d.clock + 1000
        d.start("0")
        again = d.entry("lease.granted", "EP-2")
        self.published(d)
        self.assertEqual(d.outcomes(again["id"]), ["comment"])
        self.assertEqual(len(d.comments("EP-2")), 2)

    def test_the_cut_is_said_and_counted_as_the_tracker_counts(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        entry = d.entry("blocker.recorded", "EP-2", {"text": "\U0001F600" * 20000})
        self.published(d)
        [text] = d.comments("EP-2")
        self.assertLessEqual(tp.units(text), 32767)
        self.assertIn("[Cut to the tracker's 32767-character limit; the rest is in the EP-1 delivery record, "
                      f"journal entry {entry['id']}.]", text)
        self.assertEqual(d.outcomes(entry["id"]), ["comment"])

    def test_a_stopped_post_carries_what_its_failed_check_s_report_found(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        started = d.entry("check.started", "EP-2", {})
        found = {"failures": [{"id": "suite.test_alpha", "title": "Alpha", "where": {"file": "tests/a.py", "line": 7},
                               "message": "1 != 2", "cases": ["x=1"], "rerun": "pytest tests/a.py -k test_alpha"}],
                 "totals": {"ran": 30, "failed": 1}}
        failed = d.entry("check.failed", "EP-2", {"check": "suite", "timedOut": False, "failing": [], "more": 0,
                                                  "log": "logs/x-suite.log", "found": found}, because=[started["id"]])
        d.entry("candidate.stopped", "EP-2", {"reason": "check_failed", "detail": "failing checks: suite"},
                because=[failed["id"]])
        self.published(d)
        stopped = [text for text in d.comments("EP-2") if "check_failed" in text or "failing checks" in text][-1]
        self.assertIn("suite failed: 1 of 30 failed: Alpha (tests/a.py:7)", stopped)
        self.assertIn("- Alpha (tests/a.py:7): 1 != 2. Failed cases: x=1. Id `suite.test_alpha`, rerun "
                      "`pytest tests/a.py -k test_alpha`", stopped)

    def test_a_torn_ledger_line_loses_only_itself(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        first = d.entry("lease.granted", "EP-2")
        second = d.entry("lease.released", "EP-2")
        (d.state_dir / tp.LEDGER).write_text('{"journal": 1, "outc')
        self.published(d)
        self.assertEqual((d.outcomes(1), d.outcomes(first["id"]), d.outcomes(second["id"])),
                         (["comment"], ["comment"], ["comment"]))
        self.assertEqual(sum("journal entry 1 " in text for text in d.comments(EPIC)), 1, "the start posted once")

    def test_a_replaced_records_move_at_the_same_journal_id_is_still_made(self) -> None:
        d = self.delivery({"lead": {"candidate.merged": ["Complete"]}})
        d.ticket("EP-2", status="In Review")
        d.ticket("EP-3", status="In Review")
        d.entry("candidate.merged", "EP-2")
        self.published(d)
        d.journal, d.clock = [], d.clock + 1000
        d.start("0")
        again = d.entry("candidate.merged", "EP-3")
        failed = d.entry("candidate.stopped", "EP-3")
        self.published(d)
        self.assertEqual(d.outcomes(again["id"]), ["transition", "comment"])
        self.assertEqual((d.status("EP-2"), d.status("EP-3")), ("Done", "Done"))
        self.assertEqual(d.outcomes(failed["id"]), ["comment"])

    def test_needs_you_reads_only_the_current_records_lines(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        d.entry("lease.granted", "EP-2")
        d.fail("comment", 400, ticket="EP-2")
        self.published(d)
        self.assertEqual([item["holding"] for item in d.needs_you()], [False])
        d.journal, d.clock = [], d.clock + 1000
        d.start("0")
        self.published(d)
        self.assertEqual(d.needs_you(), [], "the replaced record's refusal isn't this record's")

    def test_a_handled_move_ends_its_sequence_on_a_retry_too(self) -> None:
        # "Start work" isn't offered from In Review, so "Complete" is never tried, on the retry either.
        d = self.delivery({"lead": {"candidate.merged": ["Start work", "Complete"]}})
        d.ticket("EP-2", status="In Review")
        entry = d.entry("candidate.merged", "EP-2")
        d.fail("comment", 503, ticket="EP-2")
        self.assertEqual(d.publish()[0], 1)
        self.published(d)
        self.assertEqual(d.outcomes(entry["id"]), ["handled", "comment"])
        self.assertEqual(d.status("EP-2"), "In Review")
        self.assertIn('The move "Start work" isn\'t offered from In Review', d.comments("EP-2")[0])

    def test_a_follow_up_whose_filing_failed_is_filed_once_by_the_next_run(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        d.start_posted()
        entry = d.followup("EP-2", "F3", "Later")
        d.fail("create", 503)
        self.assertEqual(d.publish()[0], 1)
        self.published(d)
        created = [call for call in d.calls() if call[0] == "create"]
        self.assertEqual(len(created), 1, created)
        self.assertEqual(d.backend.read()["issues"][created[0][1]]["labels"], ["agent-followup-ep-2-f3"])
        self.assertEqual(d.outcomes(entry["id"]), ["create", "skip"])
        self.assertEqual(d.comments("EP-2"), [])

    def test_a_reassignment_at_the_same_moment_as_the_start_takes_it(self) -> None:
        d = self.delivery({"start": ["Start work"]})
        d.ticket("EP-2")
        first = d.entry("lane.assigned", "EP-2", lane="lane-1")
        second = d.entry("lane.assigned", "EP-2", lane="lane-2")
        d.flow_log.mkdir(parents=True, exist_ok=True)
        with open(d.flow_log / f"{EPIC}.lane-starts.jsonl", "a") as log:
            log.write(json.dumps({"subject": "EP-2", "lane": "lane-2", "at": second["at"]}) + "\n")
        self.published(d)
        self.assertEqual((d.outcomes(first["id"]), d.outcomes(second["id"])), (["skip"], ["transition", "comment"]))

    # A refused create (decision 13): held, named, and filed once what it lacked is supplied.

    def held_items(self, d: Delivery, closing: bool = False) -> list[dict]:
        return [item for item in d.needs_you(closing) if item.get("held")]

    def test_a_follow_up_refused_for_a_required_field_is_held_named_and_filed_once_the_configuration_supplies_it(
            self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        d.start_posted()
        d.require("components", "Components")
        held = d.followup("EP-2", "F1", "Tidy the parser")
        later = d.entry("blocker.recorded", "EP-2", {"text": "after the follow-up"})
        self.published(d)
        [line] = d.lines(held["id"])
        self.assertEqual((line["outcome"], line.get("final")), ("held", None), "held, and not the entry's end")
        self.assertEqual([field["id"] for field in line["fields"]], ["components"])
        self.assertEqual(d.outcomes(later["id"]), ["comment"], "a later entry is never stopped by a held one")
        self.assertEqual([call for call in d.calls() if call[0] == "create"], [])
        self.assertEqual([entry["id"] for entry in tp.waiting(d.doc(), d.state_dir, d.flow_log, EPIC)[0]], [held["id"]],
                         "a held create is owed")
        # The field by its name where the tracker gives one, by its id where only the id came back.
        name = "Components" if self.BACKEND is JiraBackend else "components"
        [item] = self.held_items(d)
        self.assertFalse(item["holding"])
        self.assertIn(f"the follow-up EP-2-F1 (journal entry {held['id']}) wasn't filed: ", item["text"])
        self.assertIn(f"requires {name}", item["text"])
        self.assertIn("set `tracker.createFields.Task.components` in `.agents/run-delivery.json`, and the next pass "
                      "files it", item["text"])
        self.assertNotIn("tracker-retry", item["text"], "the record is open: the next pass files it")
        self.assertIn("tracker-retry --archive", self.held_items(d, closing=True)[0]["text"])
        with self.subTest("a second run with the same settings asks the tracker nothing for it"):
            before = (d.calls(), d.ledger())
            self.published(d)
            self.assertEqual((d.calls(), d.ledger()), before)
        with self.subTest("another follow-up type changes what the create sends: the next run tries it again"):
            d.tracker["followupType"] = "Bug"
            d.write_config()
            self.published(d)
            self.assertEqual(d.outcomes(held["id"]), ["held", "held"])
            self.assertEqual(d.lines(held["id"])[-1]["type"], "Bug")
            self.assertIn("`tracker.createFields.Bug.components`", self.held_items(d)[0]["text"])
            del d.tracker["followupType"]
        with self.subTest("the configuration supplies the field: the next run files it, once"):
            d.tracker["createFields"] = {"Task": {"components": [{"name": "Core"}]}}
            d.write_config()
            self.published(d)
            self.published(d)
            created = [call for call in d.calls() if call[0] == "create"]
            self.assertEqual(len(created), 1, created)
            made = d.backend.read()["issues"][created[0][1]]
            self.assertEqual((made["labels"], made["fields"]),
                             (["agent-followup-ep-2-f1"], {"components": [{"name": "Core"}]}))
            # A follow-up's own entry posts nothing, as the registry says: once filed, it ends as any other.
            self.assertEqual(d.outcomes(held["id"]), ["held", "held", "create", "skip"])
            self.assertEqual(self.held_items(d), [])
            self.assertEqual(tp.waiting(d.doc(), d.state_dir, d.flow_log, EPIC)[0], [])

    def test_a_held_create_whose_refusal_named_no_field_is_filed_once_its_settings_change(self) -> None:
        d = self.delivery(project="NOPE")
        d.ticket("EP-2")
        d.start_posted()
        held = d.followup("EP-2", "F1", "Tidy the parser")
        # Jira refuses the label search on a project it doesn't know; another tracker may refuse only the create.
        d.fail("create", 404)
        self.published(d)
        self.assertEqual(d.outcomes(held["id"]), ["held"])
        with d.backend.edit() as store:
            store["failures"] = []
        self.assertEqual(d.lines(held["id"])[0].get("fields"), [])
        [item] = self.held_items(d)
        self.assertIn(f"the follow-up EP-2-F1 (journal entry {held['id']}) wasn't filed: ", item["text"])
        self.assertIn("refused it: ", item["text"])
        self.assertIn("NOPE" if self.BACKEND is JiraBackend else "404", item["text"])
        self.assertNotIn("createFields", item["text"], "it names no field, so no key to set")
        self.assertIn("is retried on the next pass", item["text"])
        # The tracker would take it now, but nothing the create sends has changed: no run asks it again.
        self.published(d)
        self.assertEqual([call for call in d.calls() if call[0] == "create"], [])
        self.assertEqual(d.outcomes(held["id"]), ["held"])
        d.tracker["project"] = "EP"
        d.write_config()
        self.published(d)
        self.published(d)
        created = [call for call in d.calls() if call[0] == "create"]
        self.assertEqual(len(created), 1, created)
        self.assertTrue(created[0][1].startswith("EP-"), created)
        self.assertEqual(d.outcomes(held["id"]), ["held", "create", "skip"])
        self.assertEqual(self.held_items(d), [])


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class JiraPublisherTests(Scenarios, unittest.TestCase):
    BACKEND = JiraBackend


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class ContractOnlyPublisherTests(Scenarios, unittest.TestCase):
    """The same scenarios against an adapter that implements only `tracker-adapter/1`, with no Jira code, and
    `tracker-retry --archive`'s run over a closed delivery's archive, which the publisher makes the same through any
    adapter."""
    BACKEND = FileBackend

    # `tracker-retry --archive`: the publisher over a record the close archived while the tracker refused it.

    def closed_unposted(self) -> tuple[Delivery, Path, list[dict]]:
        """A delivery whose tracker refused every call at its close: its record and flow log copied into an archive's
        layout, as the close leaves them, with a handed-off entry, a follow-up and a merge the ledger lacks."""
        d = self.delivery()
        d.ticket("EP-2")
        d.start_posted()
        owed = [d.entry("candidate.handed", "EP-2"), d.followup("EP-2", "F1", "Tidy the parser"),
                d.entry("candidate.merged", "EP-2")]
        with d.backend.edit() as store:
            store["token"] = "rotated"
        self.assertEqual(d.publish()[0], 1)
        archive = d.tmp / "archive"
        shutil.copytree(d.state_dir, archive / "record")
        shutil.copytree(d.flow_log, archive / "flow-log")
        return d, archive, owed

    def retry(self, d: Delivery, archive: Path) -> tuple[int, list[str]]:
        return tp.retry(d.doc(), archive / "record", archive / "flow-log", EPIC, tp.settings(d.root), d.root, d.env)

    def archived_outcomes(self, d: Delivery, archive: Path, entry: dict) -> list[tuple[str, bool]]:
        return [(line["outcome"], bool(line.get("found"))) for line in tp.read_ledger(archive / "record")
                if line["journal"] == entry["id"] and line["init"] == d.init()]

    def created(self, d: Delivery) -> list[list]:
        return [call for call in d.calls() if call[0] == "create"]


    def test_a_transient_failure_of_a_follow_ups_label_search_stops_the_run_and_is_never_held(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        d.start_posted()
        entry = d.followup("EP-2", "F1", "Later")
        d.fail("markers", 503, ticket="EP")
        self.assertEqual(d.publish()[0], 1)
        self.assertEqual(d.outcomes(entry["id"]), [], "no line: the next run starts from it")
        self.published(d)
        self.assertEqual(d.outcomes(entry["id"]), ["create", "skip"])
        self.assertEqual(len([call for call in d.calls() if call[0] == "create"]), 1)

    def test_a_create_held_at_the_close_is_filed_once_by_tracker_retry(self) -> None:
        """`tracker-retry --archive` always tries a held create again: one whose settings are unchanged is filed once
        the tracker takes it, and one that lacked a field once the configuration supplies it. A second run files
        nothing."""
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec = importlib.util.spec_from_file_location("run_delivery_tracker_held", SCRIPTS / "run_delivery.py")
            rd = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(rd)
        finally:
            sys.dont_write_bytecode = previous

        def left(d: Delivery, archive: Path) -> tuple[dict, str]:
            """closed.json's `tracker` for the live record, and the close's words for it."""
            c = types.SimpleNamespace(state=d.state_dir, flow_log=d.flow_log, delivery=EPIC)
            with mock.patch.object(rd, "tracker_conf", return_value={"mode": "publisher"}):
                tracker = rd.tracker_left(c, d.doc())
            return tracker, "\n".join(rd.tracker_words(tracker, archive))

        def closed(require: bool) -> tuple[Delivery, Path, dict]:
            d = self.delivery()
            d.ticket("EP-2")
            d.start_posted()
            if require:
                d.require("components", "Components")
            else:
                d.fail("create", 404)
            held = d.followup("EP-2", "F1", "Tidy the parser")
            self.published(d)
            self.assertEqual(d.outcomes(held["id"]), ["held"])
            archive = d.tmp / "archive"
            shutil.copytree(d.state_dir, archive / "record")
            shutil.copytree(d.flow_log, archive / "flow-log")
            owed = tp.waiting(d.doc(), archive / "record", archive / "flow-log", EPIC)[0]
            self.assertEqual([entry["id"] for entry in owed], [held["id"]], "the close lists it among what it owes")
            return d, archive, held

        def filed_once(d: Delivery, archive: Path, held: dict, before: list[str]) -> None:
            code, said = self.retry(d, archive)
            self.assertEqual(code, 0, said)
            created = [call for call in d.calls() if call[0] == "create"]
            self.assertEqual(len(created), 1, created)
            self.assertIn(f"filed follow-up {created[0][1]} for journal entry {held['id']}", said)
            self.assertEqual([outcome for outcome, _ in self.archived_outcomes(d, archive, held)],
                             [*before, "create", "skip"])
            self.assertEqual(self.retry(d, archive), (0, ["nothing to post: the tracker has every entry the archive "
                                                          "holds"]))
            self.assertEqual(len([call for call in d.calls() if call[0] == "create"]), 1)

        with self.subTest("its settings unchanged, once the tracker takes it"):
            d, archive, held = closed(require=False)
            tracker, words = left(d, archive)
            self.assertEqual(tracker["held"], [{"followup": "EP-2-F1", "type": "Task", "fields": []}])
            self.assertNotIn("createFields", words, "a refusal that named no field names no key")
            self.assertNotIn("for a field it requires", words)
            filed_once(d, archive, held, ["held"])
        with self.subTest("held for a field, once the configuration supplies it"):
            d, archive, held = closed(require=True)
            # closed.json's `tracker` lists it as unfiled, naming the field, and the close's words name the key.
            tracker, words = left(d, archive)
            self.assertEqual((tracker["unposted"], tracker["unfiled"], tracker["held"]),
                             ([held["id"]], ["EP-2-F1"], [{"followup": "EP-2-F1", "type": "Task",
                                                           "fields": ["components"]}]), tracker)
            self.assertIn("set tracker.createFields.Task.components in .agents/run-delivery.json before that "
                          "tracker-retry", words)
            # "Needs you" shows it as a trackerHeld item, cleared by its filing; any other ledger line stays one.
            [item] = [rd.tracker_item(item) for item in d.needs_you() if item.get("held")]
            self.assertEqual((item["kind"], item["who"], item["holding"], "held" in item),
                             ("trackerHeld", "lead", False, False), item)
            self.assertIn("the follow-up being filed", item["clears"])
            self.assertEqual(item["fields"], {"detail": item["text"]})
            self.assertEqual(rd.tracker_item({"holding": False, "text": "refused"})["kind"], "trackerLedger")
            code, said = self.retry(d, archive)
            self.assertEqual(code, 1, said)
            self.assertIn(f"journal entry {held['id']} was held: ", "\n".join(said))
            self.assertEqual([outcome for outcome, _ in self.archived_outcomes(d, archive, held)], ["held", "held"],
                             "tried again, and held again")
            d.tracker["createFields"] = {"Task": {"components": [{"name": "Core"}]}}
            d.write_config()
            filed_once(d, archive, held, ["held", "held"])

    def test_tracker_retry_posts_what_the_archive_lacks_once_and_a_second_run_posts_nothing(self) -> None:
        d, archive, (handed, filed, merged) = self.closed_unposted()
        # The tracker still refusing: nothing is written as posted, and it says what is unposted.
        code, said = self.retry(d, archive)
        self.assertEqual(code, 1, said)
        self.assertEqual([line for line in tp.read_ledger(archive / "record") if line["journal"] != 1], [])
        self.assertIn(f"still unposted: journal entries {handed['id']}, {filed['id']}, {merged['id']}", said)
        with d.backend.edit() as store:
            store["token"] = "good"
        code, said = self.retry(d, archive)
        self.assertEqual(code, 0, said)
        for entry in (handed, merged):
            self.assertEqual(sum(f"journal entry {entry['id']} " in text for text in d.comments("EP-2")), 1, entry)
            self.assertIn(f"posted journal entry {entry['id']}: its comment on EP-2", said)
        [create] = self.created(d)
        self.assertEqual(d.backend.read()["issues"][create[1]]["labels"], ["agent-followup-ep-2-f1"])
        self.assertIn(f"filed follow-up {create[1]} for journal entry {filed['id']}", said)
        self.assertEqual(tp.waiting(d.doc(), archive / "record", archive / "flow-log", EPIC)[0], [])
        # The live record's ledger is not the archive's: it is left as the close left it.
        self.assertEqual([line["journal"] for line in d.ledger() if line.get("final")], [1])
        # Twice is once.
        comments = d.comments("EP-2")
        code, said = self.retry(d, archive)
        self.assertEqual((code, said), (0, ["nothing to post: the tracker has every entry the archive holds"]))
        self.assertEqual((d.comments("EP-2"), len(self.created(d))), (comments, 1))

    def test_tracker_retry_finds_what_the_tracker_already_has_and_posts_none_of_it_again(self) -> None:
        d, archive, (handed, filed, merged) = self.closed_unposted()
        with d.backend.edit() as store:
            store["token"] = "good"
        # The live record posts after the archive was taken, as lead-close's last render does: the archive's ledger is
        # behind the tracker, and the markers say so.
        self.published(d)
        comments = d.comments("EP-2")
        code, said = self.retry(d, archive)
        self.assertEqual(code, 0, said)
        self.assertEqual((d.comments("EP-2"), len(self.created(d))), (comments, 1))
        for entry in (handed, merged):
            self.assertEqual(self.archived_outcomes(d, archive, entry), [("comment", True)])
            self.assertIn(f"found journal entry {entry['id']}'s comment on EP-2 already: not posted again", said)
        self.assertEqual(self.archived_outcomes(d, archive, filed), [("create", True), ("skip", False)])

    def test_tracker_retry_stopped_between_the_trackers_answer_and_its_line_posts_nothing_twice(self) -> None:
        d, archive, (handed, filed, merged) = self.closed_unposted()
        with d.backend.edit() as store:
            store["token"] = "good"
        stopped = subprocess.run(
            [sys.executable, "-B", "-c", "import importlib.util, json, sys\n"
             "spec = importlib.util.spec_from_file_location('tp', sys.argv[1])\n"
             "tp = importlib.util.module_from_spec(spec); spec.loader.exec_module(tp)\n"
             "from pathlib import Path\n"
             "doc, archive, root = json.loads(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4])\n"
             "tp.retry(doc, archive / 'record', archive / 'flow-log', 'EP-1', tp.settings(root), root)\n",
             str(PUBLISHER), json.dumps(d.doc()), str(archive), str(d.root)],
            env={**d.env, "TRACKER_PUBLISHER_EXIT_AFTER": "comment"}, capture_output=True, text=True, timeout=120)
        self.assertEqual(stopped.returncode, 9, stopped.stderr)
        self.assertEqual(self.archived_outcomes(d, archive, handed), [], "stopped before its line")
        code, said = self.retry(d, archive)
        self.assertEqual(code, 0, said)
        self.assertEqual(sum(f"journal entry {handed['id']} " in text for text in d.comments("EP-2")), 1)
        self.assertEqual(self.archived_outcomes(d, archive, handed), [("comment", True)])
        self.assertEqual(len(self.created(d)), 1)

    def test_what_the_close_lists_is_what_the_ledger_lacks_on_the_seat_that_posts_and_nothing_elsewhere(self) -> None:
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec = importlib.util.spec_from_file_location("run_delivery_tracker_left", SCRIPTS / "run_delivery.py")
            rd = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(rd)
        finally:
            sys.dont_write_bytecode = previous
        d = self.delivery()
        d.ticket("EP-2")
        d.start_posted()
        filed = d.followup("EP-2", "F1", "Filed before the close")
        self.published(d)
        unfiled = d.followup("EP-2", "F2", "Refused at the close")
        merged = d.entry("candidate.merged", "EP-2")
        with d.backend.edit() as store:
            store["token"] = "rotated"
        self.assertEqual(d.publish()[0], 1)
        c = types.SimpleNamespace(state=d.state_dir, flow_log=d.flow_log, delivery=EPIC)
        shown = {**d.doc(), "state": {**d.doc()["state"], "meta": {"trackerParent": EPIC, "collab": True}}}
        with mock.patch.object(rd, "tracker_conf", return_value={"mode": "publisher"}), \
                mock.patch.object(rd, "load_state", return_value=shown):
            with mock.patch.object(rd.tracker_publisher, "posts_here", return_value=True):
                left = rd.tracker_left(c, shown)
            # A filed follow-up is not listed; the one refused at the close is, beside every entry the ledger lacks.
            self.assertEqual((left["unposted"], left["unfiled"]), ([unfiled["id"], merged["id"]], ["EP-2-F2"]), left)
            self.assertNotIn(filed["id"], left["unposted"])
            self.assertIn("unauthorized", left["error"])
            # A seat that doesn't post never wrote this ledger: it lists nothing.
            with mock.patch.object(rd.tracker_publisher, "posts_here", return_value=False):
                self.assertIsNone(rd.tracker_left(c, shown))
        with mock.patch.object(rd, "tracker_conf", return_value={"mode": "manual"}):
            self.assertIsNone(rd.tracker_left(c, shown))

    def test_tracker_retry_on_a_seat_that_did_not_hold_delivery_posts_nothing_and_says_so(self) -> None:
        d, archive, _ = self.closed_unposted()
        with d.backend.edit() as store:
            store["token"] = "good"
        with mock.patch.object(tp, "posts_here", return_value=False):
            code, said = self.retry(d, archive)
        self.assertEqual(code, 0, said)
        self.assertIn("this archive's seat didn't hold delivery", said[0])
        self.assertEqual((d.comments("EP-2"), self.created(d)), ([], []))
        self.assertEqual([line["journal"] for line in tp.read_ledger(archive / "record")], [1])


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class AdapterContractTests(unittest.TestCase):
    def run_story(self, backend) -> tuple:
        d = Delivery(self, backend, {"start": ["Start work"], "lead": {"candidate.merged": ["Submit for review"]},
                                     "targets": {"Submit for review": "In Review"}})
        d.ticket("EP-2")
        d.ticket("EP-3", status="In Review")
        d.entry("lane.assigned", "EP-2", lane="lane-1")
        d.lane_start("EP-2")
        d.entry("candidate.merged", "EP-2")
        d.entry("candidate.merged", "EP-3")
        d.followup("EP-2", "F2", "Later")
        d.entry("blocker.recorded", "EP-3", {"text": "y" * 33000})
        d.fail("comment", 400, ticket="EP-3", times=1)
        for _ in range(2):
            self.assertEqual(d.publish()[0], 0)
        store = d.backend.read()
        tracker = {key: (issue["status"], [c["text"] for c in issue["comments"]], sorted(issue["labels"]))
                   for key, issue in store["issues"].items()}
        ledger = [(line["journal"], line["outcome"], line.get("transition")) for line in d.ledger()]
        return tracker, ledger, store["calls"]

    def test_the_publisher_posts_moves_and_files_the_same_through_any_adapter(self) -> None:
        jira = self.run_story(JiraBackend)
        other = self.run_story(FileBackend)
        self.assertEqual(jira, other)



@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class JiraCreateFieldsTests(unittest.TestCase):
    """`tracker_jira.py`'s `fields`, and a create's `--fields-file` and refusal, against Jira's create metadata."""

    def setUp(self) -> None:
        self.jira = FakeJira()
        self.addCleanup(self.jira.close)
        self.jira.store["required"]["components"] = "Components"
        self.tmp = Path(tempfile.mkdtemp(prefix="tracker-jira-fields-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / "body.md").write_text("Deferred F1")

    def adapter(self, *args: str) -> tuple[int, dict]:
        environ = {key: value for key, value in os.environ.items() if not key.startswith("FX_")}
        environ.update({"FX_TRACKER_USER": "fx-user", "FX_TRACKER_TOKEN": "good"})
        done = subprocess.run([sys.executable, "-B", str(ROOT / "skills/run-delivery/adapters/tracker_jira.py"),
                               "--site", self.jira.site, "--user-env", "FX_TRACKER_USER", "--token-env",
                               "FX_TRACKER_TOKEN", *args], capture_output=True, text=True, env=environ, timeout=60)
        return done.returncode, json.loads(done.stdout)

    def create(self, *extra: str) -> tuple[int, dict]:
        return self.adapter("create", "--project", "EP", "--title", "Tidy", "--body-file", str(self.tmp / "body.md"),
                            "--marker", "agent-followup-ep-2-f1", "--type", "Task", *extra)

    def test_fields_names_only_what_a_create_needs_and_the_adapter_doesnt_set(self) -> None:
        # Summary, Issue Type and Project the adapter sets; Reporter has a default: only Components is left. The
        # metadata comes two fields a page, so the pages are followed.
        self.assertEqual(self.adapter("fields", "--project", "EP", "--type", "Task"),
                         (0, {"required": [{"id": "components", "name": "Components"}]}))
        self.jira.store["required"].clear()
        self.assertEqual(self.adapter("fields", "--project", "EP", "--type", "Bug"), (0, {"required": []}))
        code, answer = self.adapter("fields", "--project", "EP", "--type", "Epic")
        self.assertEqual((code, answer["httpStatus"]), (3, 404), answer)
        self.assertIn("no issue type Epic", answer["error"])
        self.assertEqual(self.adapter("fields", "--project", "NOPE", "--type", "Task")[1]["httpStatus"], 404)

    def test_a_create_refused_for_a_field_names_it_and_one_given_the_field_is_made_with_it(self) -> None:
        code, refused = self.create()
        self.assertEqual((code, refused["httpStatus"], refused["fields"]),
                         (3, 400, [{"id": "components", "name": "Components"}]), refused)
        self.assertIn("Components is required.", refused["error"])
        given = self.tmp / "fields.json"
        given.write_text(json.dumps({"components": [{"name": "Core"}], "customfield_10020": 3}))
        code, made = self.create("--fields-file", str(given))
        self.assertEqual(code, 0, made)
        self.assertEqual(self.jira.store["issues"][made["key"]]["fields"],
                         {"components": [{"name": "Core"}], "customfield_10020": 3})
        # A field the adapter sets itself is never taken from the file.
        given.write_text(json.dumps({"summary": "Another"}))
        code, answer = self.create("--fields-file", str(given))
        self.assertEqual(code, 3, answer)
        self.assertIn("summary", answer["error"])
        # A refusal naming only a field the adapter sets (a type the project lacks) names no field to give.
        code, answer = self.adapter("create", "--project", "EP", "--title", "Tidy", "--body-file",
                                    str(self.tmp / "body.md"), "--marker", "m", "--type", "Epic")
        self.assertEqual((code, answer["httpStatus"], "fields" in answer), (3, 400, False), answer)
        self.assertIn("Specify a valid issue type", answer["error"])


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class StoppedPostTests(unittest.TestCase):
    """The Stopped post says what each failed check's report found, and reads as before without one."""

    LOG = "logs/x-suite.log"

    def journal(self, found: dict | None) -> list[dict]:
        data = {"check": "suite", "timedOut": False, "failing": [] if found else ["suite.test_alpha"], "more": 0,
                "log": self.LOG, **({"found": found} if found is not None else {})}
        return [{"id": 1, "kind": "check.started", "lane": None, "subject": "EP-2", "data": {}},
                {"id": 2, "kind": "check.failed", "lane": None, "subject": "EP-2", "data": data, "because": [1]},
                {"id": 3, "kind": "candidate.stopped", "lane": None, "subject": "EP-2",
                 "data": {"reason": "check_failed", "detail": "failing checks: suite"}, "because": [2]}]

    def test_a_cause_without_found_adds_nothing_to_the_post(self) -> None:
        journal = self.journal(None)
        self.assertEqual(tp.found_notes(journal[2], journal), [])
        self.assertEqual(tp.found_notes(journal[1], journal), [])

    def test_a_backtick_in_an_id_or_command_never_closes_its_span(self) -> None:
        self.assertEqual(tp.code("a.b"), "`a.b`")
        self.assertEqual(tp.code("run `x` now"), "``run `x` now``")
        self.assertEqual(tp.code("``y``"), "``` ``y`` ```")
        journal = self.journal({"failures": [{"id": "t`1", "rerun": "echo ``quoted``"}]})
        [note] = tp.found_notes(journal[2], journal)
        self.assertIn("Id ``t`1``, rerun ``` echo ``quoted`` ```", note)

    def test_ten_long_failures_stay_inside_the_tracker_s_limit(self) -> None:
        failures = [{"id": "x" * 2048, "title": "t" * 200, "where": {"file": "f" * 4096, "line": 9},
                     "message": "m" * 500, "cases": ["c" * 500] * 10, "moreCases": 4, "rerun": "r" * 2048}
                    for _ in range(10)]
        journal = self.journal({"failures": failures, "more": 3, "totals": {"ran": 99, "failed": 13}})
        notes = tp.found_notes(journal[2], journal)
        text = tp.body_of(journal[2], "Stopped", notes, "EP-1", 32767)
        self.assertLessEqual(tp.units(text), 32767)
        self.assertIn("[Cut to the tracker's 32767-character limit", text)
        self.assertTrue(text.startswith("Stopped: EP-2 was stopped"), text[:80])


class TrackerSettingsTests(unittest.TestCase):
    def test_settings_refuse_bad_targets_and_name_the_moves_without_one(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="tracker-targets-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        own = lambda targets: {"tracker": {"argv": ["adapter"], "transitions": {
            "start": ["Start work"], "lead": {"candidate.merged": ["Complete"], "delivery.closed": ["Close epic"]},
            "targets": targets}}}
        self.assertIn("tracker.transitions.targets", tp.refusal(tp.settings(tmp, own({"Complete": 7}), {})))
        self.assertEqual(tp.untargeted(tp.settings(tmp, own({"Complete": "Done"}), {})), ["Close epic", "Start work"])
        self.assertEqual(tp.untargeted(tp.settings(tmp, own({}), {})), ["Close epic", "Complete", "Start work"])
        for bad in ({"lead": ["Complete"]}, {"start": "Start work"}):
            conf = tp.settings(tmp, {"tracker": {"argv": ["adapter"], "transitions": bad}}, {})
            self.assertTrue(tp.refusal(conf))
            self.assertEqual(tp.untargeted(conf), [], "a malformed tracker is refused, never read for its moves")

    def test_refine_is_a_list_of_moves_whose_last_has_a_target_and_an_intermediate_one_without_is_named(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="tracker-refine-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        conf = lambda transitions: tp.settings(tmp, {"tracker": {"argv": ["adapter"], "transitions": transitions}}, {})
        for bad in ("Groom", ["Groom", ""], [7]):
            with self.subTest(refine=bad):
                self.assertIn("tracker.transitions.refine must be a list of transition names",
                              tp.refusal(conf({"refine": bad, "targets": {"Groom": "Groomed"}})))
        refused = tp.refusal(conf({"refine": ["Triage", "Groom"], "targets": {"Triage": "Triaged"}}))
        self.assertIn("tracker.transitions.refine's last move, 'Groom', needs a tracker.transitions.targets entry",
                      refused)
        two = conf({"refine": ["Triage", "Groom"], "targets": {"Groom": "Groomed"}})
        self.assertEqual(two["problems"], [])
        self.assertEqual(tp.untargeted(two), ["Triage"], "doctor warns of the intermediate move with no target")
        self.assertEqual(conf({"refine": [], "start": ["Begin"]})["problems"], [])


    def test_create_fields_map_an_issue_type_to_fields_and_refuse_a_key_the_adapter_sets(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="tracker-create-fields-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        jira = {"adapter": "jira", "site": "https://t.test", "tokenEnv": "T"}
        linear = {"adapter": "linear"}
        conf = lambda tracker, fields: tp.settings(tmp, {"tracker": {**tracker, "createFields": fields}}, {})
        given = {"Task": {"components": [{"name": "Core"}], "customfield_10020": 3}}
        self.assertEqual((conf(jira, given)["problems"], conf(jira, given)["createFields"]), ([], given))
        self.assertEqual(tp.settings(tmp, {"tracker": jira}, {})["createFields"], {}, "none by default")
        for tracker, key in ((jira, "summary"), (jira, "issuetype"), (jira, "project"), (jira, "parent"),
                             (linear, "teamId"), (linear, "labelIds")):
            with self.subTest(adapter=tracker["adapter"], key=key):
                refused = tp.refusal(conf(tracker, {"Bug": {key: "x"}}))
                self.assertIn(f"tracker.createFields.Bug.{key}", refused)
                self.assertIn("the adapter sets it itself", refused)
        # A held create is tried again once any of what it sends changes: the project, the epic, the type or its fields.
        digest = tp.create_settings(conf(jira, given), "EP", "EP-1")
        self.assertEqual(digest, tp.create_settings(conf(jira, given), "EP", "EP-1"))
        for other in (tp.create_settings(conf(jira, given), "OTHER", "EP-1"),
                      tp.create_settings(conf(jira, given), "EP", "EP-9"),
                      tp.create_settings({**conf(jira, given), "followupType": "Bug"}, "EP", "EP-1"),
                      tp.create_settings(conf(jira, {"Task": {"components": []}}), "EP", "EP-1")):
            self.assertNotEqual(other, digest)
        # A key one adapter sets is another's to take.
        self.assertEqual(conf(linear, {"Task": {"summary": "x"}})["problems"], [])
        self.assertEqual(conf({"argv": ["own-adapter"]}, {"Task": {"summary": "x"}})["problems"], [])
        for bad, said in (([], "tracker.createFields must map issue types to objects"),
                          ({"Task": ["components"]}, "tracker.createFields.Task must be an object of field ids and values"),
                          ({"Task": {"": 1}}, "tracker.createFields.Task must be an object of field ids and values")):
            with self.subTest(bad=bad):
                self.assertIn(said, tp.refusal(conf(jira, bad)))

    def test_a_tracker_with_no_known_adapter_needs_some_publisher_unless_manual(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="tracker-unknown-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        for snapshot in (["tools/own_snapshot.py", "{parent}"], ["snapshot.py", "--kind", "other"]):
            with self.subTest(snapshot=snapshot):
                binding = {"state": {"publishers": [], "trackerSnapshot": {"argv": snapshot}}}
                conf = tp.settings(tmp, {}, binding)
                self.assertIsNone(conf["mode"])
                self.assertIn("the binding has no tracker publisher", tp.refusal(conf))
                self.assertIn("tracker.argv", tp.refusal(conf), "the fix names an adapter of its own")
                self.assertIsNone(tp.refusal(tp.settings(tmp, {"tracker": {"updates": "manual"}}, binding)))
        self.assertIsNone(tp.refusal(tp.settings(tmp, {}, {"state": {"publishers": []}})), "no tracker, no refusal")

    def test_a_jira_or_linear_snapshot_implies_its_adapter_and_needs_the_tracker_publisher_unless_manual(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="tracker-implied-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        publisher = [tp.publisher_entry(".agent-skills/current/skills/run-delivery/scripts/tracker_publisher.py")]
        rows = [(["snapshot.py", "--kind", "jira", "--site", "https://t.test", "--token-env", "T", "--user-env", "U"],
                 {"name": "jira", "site": "https://t.test", "userEnv": "U", "tokenEnv": "T"}),
                (["snapshot.py", "--kind", "linear", "--parent", "{parent}"],
                 {"name": "linear", "site": None, "tokenEnv": "LINEAR_API_KEY"}),
                (["snapshot.py", "--kind", "linear", "--site", "http://127.0.0.1:9", "--token-env", "T"],
                 {"name": "linear", "site": "http://127.0.0.1:9", "tokenEnv": "T"})]
        for snapshot, adapter in rows:
            with self.subTest(kind=adapter["name"], snapshot=snapshot):
                binding = {"state": {"publishers": [], "trackerSnapshot": {"argv": snapshot}}}
                conf = tp.settings(tmp, {}, binding)
                self.assertEqual((conf["mode"], conf["adapter"]), ("publisher", adapter))
                self.assertIn("no tracker publisher", tp.refusal(conf))
                self.assertIsNone(tp.refusal(tp.settings(tmp, {"tracker": {"updates": "manual"}}, binding)))
                binding["state"]["publishers"] = publisher
                self.assertIsNone(tp.refusal(tp.settings(tmp, {}, binding)))
        # A named adapter wins over the snapshot's kind.
        linear = {"state": {"publishers": publisher, "trackerSnapshot": {"argv": rows[1][0]}}}
        named = {"tracker": {"adapter": "jira", "site": "https://t.test", "tokenEnv": "T", "userEnv": "U"}}
        self.assertEqual(tp.settings(tmp, named, linear)["adapter"],
                         {"name": "jira", "site": "https://t.test", "userEnv": "U", "tokenEnv": "T"})
        own = tp.settings(tmp, {"tracker": {"argv": ["own-adapter"]}}, linear)["adapter"]
        self.assertEqual(own, {"name": "argv", "argv": ["own-adapter"]})

    def test_a_publisher_that_runs_nothing_is_refused_naming_the_fix_whatever_else_is_bound(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="tracker-unrunnable-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        tracker = tp.publisher_entry(".agent-skills/current/skills/run-delivery/scripts/tracker_publisher.py")
        snapshot = {"argv": ["snapshot.py", "--kind", "linear", "--parent", "{parent}", "--token-env", "T"]}
        for publishers, own in (([{"id": "tracker", "kind": "host"}], {}),
                                ([{"id": "live", "kind": "host"}, tracker], {}),
                                ([{"id": "tracker", "kind": "host"}], {"tracker": {"updates": "manual"}}),
                                ([{"id": "mirror", "kind": "store"}], {"tracker": {"updates": "manual"}}),
                                ([{"id": "nothing", "kind": None}], {})):
            with self.subTest(publishers=publishers, own=own):
                conf = tp.settings(tmp, own, {"state": {"publishers": publishers, "trackerSnapshot": snapshot}})
                refused = tp.refusal(conf)
                self.assertIn("the binding names a publisher that runs nothing", refused)
                self.assertIn(publishers[0]["id"], refused)
                fix = refused.split("; fix: ", 1)[1]
                self.assertIn("run-delivery's tracker publisher (lead-setup adds it)", fix)
                self.assertIn("export the tracker's token", fix)
        # One with an argv is a publisher like any other, whatever else it carries.
        for entry in (tracker, {**tracker, "kind": "x"}):
            with self.subTest(entry=entry):
                conf = tp.settings(tmp, {}, {"state": {"publishers": [entry], "trackerSnapshot": snapshot}})
                self.assertEqual((conf["unrunnable"], conf["publisher"], tp.refusal(conf)), ([], tracker["id"], None))

    def test_a_binding_of_the_wrong_shape_reads_as_naming_nothing(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="tracker-shape-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        for binding in ([], "x", {"state": []}, {"state": ["x"]}, {"state": "x"}, {"state": {"publishers": 5}},
                        {"state": {"trackerSnapshot": "x"}},
                        {"state": {"trackerSnapshot": {"argv": "snapshot.py --kind linear"}}},
                        {"state": {"trackerSnapshot": {"argv": ["snapshot.py", "--kind", 7, "linear"]}}},
                        {"state": {"trackerSnapshot": {"argv": ["snapshot.py", "--kind", "linear", None]}}},
                        {"state": {"publishers": [{"id": "p", "argv": "tracker_publisher.py"}, 7]}}):
            with self.subTest(binding=binding):
                conf = tp.settings(tmp, {}, binding)
                self.assertEqual((conf["mode"], conf["publisher"], conf["unrunnable"], conf["snapshot"]),
                                 (None, None, [], False))
                self.assertIsNone(tp.refusal(conf))

    def test_tracker_updates_host_is_refused_with_the_fix(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="tracker-updates-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        binding = {"state": {"publishers": [], "trackerSnapshot": {"argv": ["snapshot.py", "--kind", "linear"]}}}
        for updates in ("host", "outbox", 7):
            with self.subTest(updates=updates):
                conf = tp.settings(tmp, {"tracker": {"updates": updates}}, binding)
                refused = tp.refusal(conf)
                self.assertIn(f"tracker.updates is publisher or manual, not {updates!r}", refused)
                self.assertIn("lead-setup", refused)
                self.assertIn("fix: ", refused)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class RenderedPublisherTests(unittest.TestCase):
    def test_the_binding_runs_the_publisher_on_every_render_with_its_state_directory(self) -> None:
        d = Delivery(self, JiraBackend)
        d.ticket("EP-2")
        binding = {"state": {"directory": ".orchestration/state", "renderers": [],
                             "publishers": [tp.publisher_entry(str(PUBLISHER))]}}
        binding["state"]["publishers"][0]["argv"] += ["--repo", str(d.root)]
        (d.root / ".agents/orchestration.json").write_text(json.dumps(binding))
        state = d.state_dir
        tool = lambda *args: subprocess.run([sys.executable, "-B", str(STATE_TOOL), "--dir", str(state), *args],
                                            capture_output=True, text=True, check=True, env=d.env)
        tool("init", "--headline", "A delivery")
        version = json.loads(tool("show").stdout)["state"]["version"]
        tool("patch", "--writer", "lead", "--version", str(version), "--patch",
             json.dumps({"meta": {"trackerParent": EPIC}, "planned": [STORY_EP2]}))
        tool("journal", "--kind", "decision.recorded", "--text", "Record starts", "--why", "a test's record")
        tool("journal", "--kind", "lease.granted", "--subject", "EP-2", "--data", json.dumps({"lease": "app", "holder": "lane-1"}))
        render = lambda: subprocess.Popen([sys.executable, "-B", str(RENDER), "--dir", str(state), "--binding",
                                           str(d.root / ".agents/orchestration.json")], cwd=d.root, env=d.env,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        runs = [render(), render()]
        for run in runs:
            out, err = run.communicate(timeout=120)
            self.assertEqual(run.returncode, 0, out + err)
        out, err = render().communicate(timeout=120)
        self.assertEqual(json.loads(out)["publishers"][0]["ok"], True, out + err)
        self.assertEqual(len(d.comments("EP-2")), 1)
        self.assertEqual(sorted(line["journal"] for line in d.ledger()), [1, 2])


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class EveryTrackerPostsThroughThePublisherTests(unittest.TestCase):
    """Decision 5: no publisher runs nothing. A Linear snapshot implies Linear's adapter as a Jira one implies Jira's,
    a record an earlier generation left an outbox beside reopens with nothing re-posted, and the state tool has no
    `ack`."""

    def bind(self, d: Delivery, publishers: list, snapshot: list | None = None) -> Path:
        binding = {"state": {"directory": ".orchestration/state", "renderers": [], "publishers": publishers,
                             **({"trackerSnapshot": {"argv": snapshot}} if snapshot else {})}}
        path = d.root / ".agents/orchestration.json"
        path.write_text(json.dumps(binding))
        return path

    def record(self, d: Delivery, *entries: tuple) -> callable:
        state = d.state_dir
        tool = lambda *args: subprocess.run([sys.executable, "-B", str(STATE_TOOL), "--dir", str(state), *args],
                                            capture_output=True, text=True, check=True, env=d.env)
        tool("init", "--headline", "A delivery")
        version = json.loads(tool("show").stdout)["state"]["version"]
        tool("patch", "--writer", "lead", "--version", str(version), "--patch",
             json.dumps({"meta": {"trackerParent": EPIC}, "planned": [STORY_EP2]}))
        tool("journal", "--kind", "decision.recorded", "--text", "Record starts", "--why", "a test's record")
        for kind, subject, data in entries:
            tool("journal", "--kind", kind, "--subject", subject, "--lane", "lane-1", "--data", json.dumps(data))
        return tool

    def render(self, d: Delivery, binding: Path) -> tuple[int, dict, str]:
        done = subprocess.run([sys.executable, "-B", str(RENDER), "--dir", str(d.state_dir), "--binding", str(binding)],
                              cwd=d.root, env=d.env, capture_output=True, text=True, timeout=120)
        try:
            result = json.loads(done.stdout)
        except ValueError:
            result = {}
        return done.returncode, result, done.stdout + done.stderr

    def test_a_linear_snapshot_with_the_tracker_publisher_and_no_tracker_settings_posts_through_linear(self) -> None:
        d = Delivery(self, LinearBackend)
        d.ticket("EP-2")
        (d.root / ".agents/run-delivery.json").write_text(json.dumps({"schemaVersion": "delivery-flow/1"}) + "\n")
        publisher = tp.publisher_entry(str(PUBLISHER))
        publisher["argv"] += ["--repo", str(d.root)]
        binding = self.bind(d, [publisher], ["python3", "snapshot.py", "--kind", "linear", "--parent", "{parent}",
                                             "--site", d.backend.linear.site, "--token-env", "FX_TRACKER_TOKEN"])
        self.assertNotIn("tracker", json.loads((d.root / ".agents/run-delivery.json").read_text()))
        self.record(d, ("candidate.handed", "EP-2", {"head": "a" * 40, "checks": []}))
        code, result, out = self.render(d, binding)
        self.assertEqual((code, result["publishers"][0]["ok"]), (0, True), out)
        [text] = d.comments("EP-2")
        self.assertIn("Handed off and queued (lane-1): Lane 1 handed off EP-2", text)
        self.assertEqual(d.backend.read()["issues"]["EP-2"]["comments"][0]["markers"],
                         [tp.marker(EPIC, tp.init_id(json.loads(subprocess.run(
                             [sys.executable, "-B", str(STATE_TOOL), "--dir", str(d.state_dir), "show"],
                             capture_output=True, text=True, check=True).stdout)["journal"]), 2, "comment")])
        self.assertEqual(sorted(line["journal"] for line in d.ledger()), [1, 2])

    def test_a_binding_naming_a_publisher_that_runs_nothing_fails_validation_naming_the_fix(self) -> None:
        d = Delivery(self, LinearBackend)
        binding = self.bind(d, [{"id": "tracker", "kind": "host"}])
        self.record(d)
        code, result, out = self.render(d, binding)
        self.assertEqual((code, result.get("code")), (2, "config_invalid"), out)
        self.assertIn("runs nothing", result["error"])
        self.assertIn("fix: name the tracker publisher instead", result["error"])
        self.assertFalse((d.state_dir / "outbox").exists(), "nothing is left for anyone to post by hand")
        schema = json.loads((ROOT / "skills/orchestrate-work/references/schemas.json").read_text())
        publishers = schema["orchestration-binding/1"]["properties"]["state"]["properties"]["publishers"]
        self.assertEqual(publishers["items"]["required"], ["id", "argv"])
        self.assertIs(publishers["items"]["additionalProperties"], False, "a kind is not a field a publisher has")

    def test_ack_and_outbox_are_unknown_commands(self) -> None:
        d = Delivery(self, LinearBackend)
        self.record(d)
        for args in (["ack"], ["ack", "--version", "1", "--through", "1"], ["outbox", "--retire", "tracker"]):
            with self.subTest(args=args):
                done = subprocess.run([sys.executable, "-B", str(STATE_TOOL), "--dir", str(d.state_dir), *args],
                                      capture_output=True, text=True)
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn(f"invalid choice: '{args[0]}'", done.stderr)
        self.assertFalse((d.state_dir / "published.json").exists(), "nothing writes it")

    def test_a_record_opened_with_an_outbox_reopens_with_no_outbox_item_and_no_repost(self) -> None:
        d = Delivery(self, LinearBackend)
        d.ticket("EP-2")
        publisher = tp.publisher_entry(str(PUBLISHER))
        publisher["argv"] += ["--repo", str(d.root)]
        binding = self.bind(d, [publisher])
        tool = self.record(d, ("candidate.handed", "EP-2", {"head": "a" * 40, "checks": []}),
                           ("lease.granted", "EP-2", {"lease": "app", "holder": "lane-2"}))
        shown = json.loads(tool("show").stdout)
        # What the earlier generation left: an outbox still holding the last entry, and an ack through the first two.
        outbox = d.state_dir / "outbox" / "outbox.json"
        outbox.parent.mkdir()
        outbox.write_text(json.dumps({"version": shown["state"]["version"], "journalThrough": 3, "publisher": "tracker",
                                      "state": shown["state"], "journal": shown["journal"], "stats": {}}))
        left = outbox.read_bytes()
        (d.state_dir / "published.json").write_text(json.dumps(
            {"version": shown["state"]["version"], "journalThrough": 2, "at": shown["journal"][-1]["at"]}))
        for _ in range(2):
            code, result, out = self.render(d, binding)
            self.assertEqual((code, result["publishers"][0]["ok"]), (0, True), out)
        self.assertEqual(outbox.read_bytes(), left, "nothing reads or rewrites what it left")
        self.assertEqual([(line["journal"], line["outcome"], line.get("reason")) for line in d.ledger()],
                         [(1, "skip", "published before the tracker publisher"),
                          (2, "skip", "published before the tracker publisher"), (3, "comment", None)])
        [text] = d.comments("EP-2")
        self.assertIn("Lease granted (lane-1): lane-2 took the app lease", text)
        conf = tp.settings(d.root)
        self.assertEqual((conf["mode"], conf["unrunnable"]), ("publisher", []))
        doc = json.loads(tool("show").stdout)
        self.assertEqual(tp.needs_you(doc, d.state_dir, d.flow_log, EPIC, conf), [])
        self.assertEqual(doc["publication"], {"recoveryPending": False})


class HostModeTokenTests(unittest.TestCase):
    """Decision 5's absence pins: no shipped skill, reference or script carries the removed mode's tokens. The one
    exception is the state tool's constant naming the folder an earlier generation left, so nothing writes over it."""

    def shipped(self) -> dict[str, str]:
        return {str(path.relative_to(ROOT)): path.read_text(encoding="utf-8")
                for path in sorted((ROOT / "skills").rglob("*"))
                if path.is_file() and path.suffix in (".md", ".py", ".json", ".js", ".mjs", ".html", ".yaml", ".css")}

    def test_no_shipped_file_carries_the_removed_modes_tokens(self) -> None:
        files = self.shipped()
        self.assertIn("skills/orchestrate-work/scripts/delivery_state.py", files)
        tokens = {
            "the ack subcommand": re.compile(r"add_parser\(\s*[\"']ack[\"']"),
            "the outbox subcommand": re.compile(r"add_parser\(\s*[\"']outbox[\"']"),
            "a host publisher literal": re.compile(r"[\"']kind[\"']\s*:\s*[\"']host[\"']"),
            "a host comparison": re.compile(r"[!=]=\s*[\"']host[\"']|[\"']host[\"']\s*[!=]="),
            "the outbox file name": re.compile(r"outbox\.json"),
            "host publisher prose": re.compile(r"host[\s-]+publisher", re.IGNORECASE),
            "host outbox prose": re.compile(r"host[\s-]+outbox", re.IGNORECASE),
            "the lane prints log": re.compile(r"lane-prints"),
        }
        found = {f"{rel}: {name}" for rel, text in files.items() for name, pattern in tokens.items()
                 if pattern.search(" ".join(text.split()))}
        self.assertEqual(found, set())

    def test_the_one_named_exception_names_the_old_folder_once_in_one_module(self) -> None:
        files = self.shipped()
        holders = [rel for rel, text in files.items() if re.search(r"""^OUTBOX_DIRECTORY = ["']outbox["']""", text, re.M)]
        self.assertEqual(holders, ["skills/orchestrate-work/scripts/delivery_state.py"])
        literal = [rel for rel, text in files.items() if rel.endswith(".py") and re.search(r"""["']outbox["']""", text)]
        self.assertEqual(literal, ["skills/orchestrate-work/scripts/delivery_state.py"])
        self.assertEqual(len(re.findall(r"""["']outbox["']""", files[literal[0]])), 1)


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class RunDeliveryTrackerCommandTests(unittest.TestCase):
    """The commands' side: lead-setup binds the publisher, lead-init refuses a tracker whose updates nothing posts,
    lead-assign journals each story's own start, and lead-plan change marks its decision for the publisher."""

    @classmethod
    def setUpClass(cls) -> None:
        from tests import test_run_delivery as harness
        cls.harness = harness
        for name, value in vars(harness.installed_release()).items():
            setattr(cls, name, value)

    def fixture(self, binding: bool = False, snapshot: list | None = None, publishers: list | None = None):
        h = self.harness
        fx = h.Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        if binding:
            m = fx.main
            bound = h.doctor_binding()
            bound["state"]["publishers"] = publishers or []
            if snapshot:
                bound["state"]["trackerSnapshot"]["argv"] = snapshot
            (m / ".agents/orchestration.json").write_text(json.dumps(bound, indent=2))
            conf = json.loads((m / ".agents/run-delivery.json").read_text())
            del conf["gates"]  # The binding's fallback checks are the gates.
            (m / ".agents/run-delivery.json").write_text(json.dumps(conf, indent=2))
            h.commit(m, "FX-1: bind the repository to a Jira tracker")
            h.sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        return fx

    def journal(self, fx) -> list[dict]:
        return json.loads(self.harness.sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/delivery_state.py",
                                          "--dir", fx.tmp / "record", "show").stdout)["journal"]

    def test_lead_setup_binds_the_tracker_publisher_and_lead_init_refuses_without_it(self) -> None:
        fx = self.fixture(binding=True)
        m = fx.main
        self.harness.setup_delivery(fx)
        path = m / ".agents/orchestration.json"
        publishers = json.loads(path.read_text())["state"]["publishers"]
        self.assertEqual(publishers, [tp.publisher_entry(".agent-skills/current/skills/run-delivery/scripts/tracker_publisher.py")])
        self.assertIsNone(tp.refusal(tp.settings(m)))
        bound = path.read_text()
        path.write_text(bound.replace('"publishers": [', '"publishers": [], "was": [', 1))
        code, out = fx.flow("lead-init", cwd=m)
        self.assertEqual(code, 2, out)
        self.assertIn("the tracker has an adapter, but the binding has no tracker publisher", out)
        conf = json.loads((m / ".agents/run-delivery.json").read_text())
        (m / ".agents/run-delivery.json").write_text(json.dumps({**conf, "tracker": {**conf["tracker"], "updates": "manual"}}))
        path.write_text(bound.replace('"publishers": [', '"publishers": [], "was": [', 1).replace(', "was": [', ', "wasnt": [', 1))
        self.assertIsNone(tp.refusal(tp.settings(m)), "manual opts out")

    LINEAR_SNAPSHOT = ["python3", "-B", ".agent-skills/current/skills/delivery-views/scripts/snapshot.py", "--kind",
                       "linear", "--parent", "{parent}", "--token-env", "FX_LINEAR_KEY"]

    def test_lead_setup_on_a_linear_binding_adds_the_tracker_publisher_as_on_a_jira_one(self) -> None:
        fx = self.fixture(binding=True, snapshot=self.LINEAR_SNAPSHOT)
        m = fx.main
        self.harness.setup_delivery(fx)
        publishers = json.loads((m / ".agents/orchestration.json").read_text())["state"]["publishers"]
        self.assertEqual(publishers, [tp.publisher_entry(".agent-skills/current/skills/run-delivery/scripts/tracker_publisher.py")])
        conf = tp.settings(m)
        self.assertEqual((conf["mode"], conf["adapter"]),
                         ("publisher", {"name": "linear", "site": None, "tokenEnv": "FX_LINEAR_KEY"}))
        self.assertIsNone(tp.refusal(conf))

    def test_lead_setup_refuses_a_binding_naming_a_publisher_that_runs_nothing_and_drafts_nothing(self) -> None:
        fx = self.fixture(binding=True, snapshot=self.LINEAR_SNAPSHOT, publishers=[{"id": "tracker", "kind": "host"}])
        m = fx.main
        before = (m / ".agents/orchestration.json").read_text()
        code, out = fx.flow("lead-setup", "FX-1", "--plan", "docs/plan.md", "--base", "feature/FX-1", "--pattern",
                            self.harness.PATTERN, "--no-authority", cwd=m)
        self.assertEqual(code, 2, out)
        self.assertIn("the binding names a publisher that runs nothing (tracker", out)
        self.assertIn("fix: replace it in state.publishers with run-delivery's tracker publisher", out)
        self.assertFalse((m / ".agents/deliveries/FX-1.json").exists())
        self.assertEqual((m / ".agents/orchestration.json").read_text(), before)

    def test_doctor_names_each_field_a_follow_up_needs_that_the_configuration_doesnt_give(self) -> None:
        h = self.harness
        fx = self.fixture(binding=True, publishers=[
            tp.publisher_entry(".agent-skills/current/skills/run-delivery/scripts/tracker_publisher.py")])
        m = fx.main
        jira = FakeJira()
        self.addCleanup(jira.close)
        jira.store["required"]["components"] = "Components"
        jira.store["projects"].append("FX")
        env = {**fx.env, "FX_TRACKER_USER": "fx-user", "FX_TRACKER_TOKEN": "good"}
        conf = json.loads((m / ".agents/run-delivery.json").read_text())

        def row(tracker: dict, *flags: str) -> tuple[str, str]:
            (m / ".agents/run-delivery.json").write_text(json.dumps({**conf, "tracker": {**conf["tracker"], **tracker}},
                                                                    indent=2))
            h.commit(m, "FX-1: the tracker's settings")
            h.sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
            return h.doctor_lines(fx.flow("doctor", "--delivery", "FX-1", *flags, cwd=m, env=env)[1])[
                "tracker create fields"]

        # No tracker.project: follow-ups are filed in the delivery key's prefix, FX, and doctor asks about that.
        adapter = {"adapter": "jira", "site": jira.site, "userEnv": "FX_TRACKER_USER", "tokenEnv": "FX_TRACKER_TOKEN"}
        status, said = row(adapter)
        self.assertEqual(status, "wrong", said)
        self.assertIn("a Task follow-up in FX needs Components (components)", said)
        self.assertIn("fix: set tracker.createFields.Task.components in .agents/run-delivery.json", said)
        self.assertNotIn("Reporter", said, "it has a default")
        self.assertNotIn("Summary", said, "the adapter sets it")
        self.assertEqual(row({**adapter, "createFields": {"Task": {"components": [{"name": "Core"}]}}})[0], "ok")
        asked = len([call for call in jira.store["calls"] if call[0] == "createmeta"])
        self.assertEqual(row(adapter, "--offline"), ("skipped", "(--offline)"))
        self.assertEqual(len([call for call in jira.store["calls"] if call[0] == "createmeta"]), asked,
                         "--offline asks the tracker nothing")
        # A shipped adapter whose `fields` the tracker refuses is wrong, never skipped as an argv one's.
        status, said = row({**adapter, "project": "NOPE"})
        self.assertEqual(status, "wrong", said)
        self.assertIn("the tracker adapter's `fields` failed", said)
        # A tracker that can't be reached is a warning, not a failure: what it refuses is held and named.
        status, said = row({**adapter, "site": "http://127.0.0.1:9"})
        self.assertEqual(status, "warn", said)
        self.assertIn("couldn't be asked what a Task follow-up needs", said)
        # An adapter of the repository's own that doesn't answer `fields` leaves the row skipped.
        script = fx.tmp / "own_adapter.py"
        script.write_text("import json, sys\nprint(json.dumps({'error': 'unknown operation ' + sys.argv[1], "
                          "'httpStatus': None}))\nsys.exit(3)\n")
        status, said = row({"adapter": None, "argv": [sys.executable, "-B", str(script)], "project": "EP"})
        self.assertEqual(status, "skipped", said)
        self.assertIn("doesn't answer `fields`", said)

    def test_lead_assign_journals_each_story_and_lead_plan_change_journals_the_plan_update(self) -> None:
        h = self.harness
        fx = self.fixture()
        m = fx.main
        path = h.plan_delivery(fx)
        d = json.loads(path.read_text())
        d["stories"]["FX-3"]["lane"] = "lane-1"
        d["lanes"]["lane-1"]["owns"] = ["src/one*", "src/two*"]
        d["lanes"]["lane-2"]["owns"] = ["docs/never*"]
        path.write_text(json.dumps(d, indent=2))
        h.commit(m, "FX-1: one lane")
        h.sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        code, out = fx.flow("lead-init", cwd=m)
        self.assertEqual(code, 0, out)
        # lead-init seeds lane-1 with its first story; lane-2, with no story planned on it, journals nothing.
        assigned = lambda: [(e["subject"], e["lane"]) for e in self.journal(fx) if e["kind"] == "lane.assigned"]
        self.assertEqual(assigned(), [("FX-2", "lane-1")])
        code, out = fx.flow("lead-assign", "FX-2", "FX-3", "--lane", "lane-1", "--title", "Lane 1", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertEqual(assigned(), [("FX-2", "lane-1"), ("FX-2", "lane-1"), ("FX-3", "lane-1")])
        before = len(self.journal(fx))
        code, out = fx.flow("lead-plan", "change", "--kind", "relaxed", "--subjects", "FX-2", "--criterion", "one-fails",
                            "--text", "Thing one says it failed", "--why", "The operator eased it.", cwd=m)
        self.assertEqual(code, 0, out)
        # The change is journalled as the plan's update, its facts naming what changed; nothing is marked, since the
        # registry's words post every entry the tracker takes.
        written = self.journal(fx)[before:]
        self.assertEqual([e["kind"] for e in written], ["plan.updated"], written)
        plan = json.loads((fx.tmp / "record/plan.json").read_text())
        self.assertEqual((written[0]["subject"], written[0]["data"], written[0].get("because"), written[0].get("answers")),
                         (None, {"updated": plan["updated"], "changed": ["changes", "units"]}, None, None))
        self.assertEqual(tp.read_flow(fx.tmp / "flow-log", "FX-1", tp.MARKS), [])


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class MarkedDecisionTests(unittest.TestCase):
    def test_a_marked_decision_holds_the_ledger_lock_across_its_journal_write_and_mark(self) -> None:
        import types
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec = importlib.util.spec_from_file_location("run_delivery_under_test", SCRIPTS / "run_delivery.py")
            run_delivery = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(run_delivery)
        finally:
            sys.dont_write_bytecode = previous
        tmp = Path(tempfile.mkdtemp(prefix="tracker-mark-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        c = types.SimpleNamespace(state=tmp / "state", flow_log=tmp / "flow-log", delivery="EP-1")
        held_while_marking = []
        real_mark = run_delivery.tracker_publisher.mark

        def mark(*args, **kwargs):
            with run_delivery.tracker_publisher.ledger_lock(c.state, wait=False) as taken:
                held_while_marking.append(not taken)
            return real_mark(*args, **kwargs)

        self.addCleanup(setattr, run_delivery.tracker_publisher, "mark", real_mark)
        run_delivery.tracker_publisher.mark = mark
        with run_delivery.marked_decision(c) as written:
            with run_delivery.tracker_publisher.ledger_lock(c.state, wait=False) as taken:
                self.assertFalse(taken, "a publisher run inside the window must find the ledger held")
            written.append(7)
            self.assertEqual(tp.read_flow(c.flow_log, "EP-1", tp.MARKS), [], "the mark follows the journal write")
        self.assertEqual([m["journal"] for m in tp.read_flow(c.flow_log, "EP-1", tp.MARKS)], [7])
        self.assertEqual(held_while_marking, [True], "the mark is written while the ledger is still held")
        with run_delivery.tracker_publisher.ledger_lock(c.state, wait=False) as taken:
            self.assertTrue(taken, "released once marked")


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class LaneCommandTests(RunDeliveryTrackerCommandTests):
    """The lane's tracker steps as commands (C5): lane-start records the start the publisher's start move waits for,
    the review move follows reviewWhen, and handoff posts its own update through the ledger, or leaves it to the
    publisher when the tracker refuses it."""

    def test_lead_assign_journals_each_story_and_lead_plan_change_journals_the_plan_update(self) -> None:
        pass  # The parent's case; not repeated here.

    def test_doctor_names_each_field_a_follow_up_needs_that_the_configuration_doesnt_give(self) -> None:
        pass  # The parent's case; not repeated here.

    def test_lead_setup_binds_the_tracker_publisher_and_lead_init_refuses_without_it(self) -> None:
        pass  # The parent's case; not repeated here.

    def test_lead_setup_on_a_linear_binding_adds_the_tracker_publisher_as_on_a_jira_one(self) -> None:
        pass  # The parent's case; not repeated here.

    def test_lead_setup_refuses_a_binding_naming_a_publisher_that_runs_nothing_and_drafts_nothing(self) -> None:
        pass  # The parent's case; not repeated here.

    def lane(self, transitions: dict, review_pr: bool = False, assign: bool = True, **tracker):
        """FX-3 (lane-2) assigned, with a contract-only tracker; in-app checks off, so a hand-off needs only rounds.
        Without `assign`, FX-3 is the story lead-init seeds on lane-2, and no lead-assign follows. Built once for each
        set of settings and put back for each case: see `kept_fixture`."""
        return self.harness.kept_fixture(self, self.build_lane, transitions, review_pr=review_pr, assign=assign, **tracker)

    def build_lane(self, transitions: dict, review_pr: bool = False, assign: bool = True, **tracker):
        h = self.harness
        fx = self.fixture()
        m = fx.main
        path = h.setup_delivery(fx)
        d = json.loads(path.read_text())
        d["stories"]["FX-3"]["inApp"] = "none"
        path.write_text(json.dumps(d, indent=2))
        h.commit(m, "FX-1: FX-3 needs no in-app checks")
        h.sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        backend = FileBackend(fx.tmp)
        with backend.edit() as store:
            for key, status in (("FX-1", "In Progress"), ("FX-2", "Backlog"), ("FX-3", "Backlog")):
                store["issues"][key] = {"status": status, "comments": [], "markers": [], "labels": [], "parent": None,
                                        "summary": key}
        conf = json.loads((m / ".agents/run-delivery.json").read_text())
        conf["tracker"] = {**conf["tracker"], **backend.adapter(), **tracker, "transitions": transitions}
        if review_pr:
            conf["review"]["pr"] = {"author": "Pipeline Bot", "waitSeconds": 1}
        own = fx.tmp / "run-delivery.json"
        own.write_text(json.dumps(conf, indent=2))
        fx.env.update({"RUN_DELIVERY_CONFIG": str(own), **backend.env()})
        code, out = fx.flow("lead-init", cwd=m)
        self.assertEqual(code, 0, out)
        if assign:
            code, out = fx.flow("lead-assign", "FX-3", "--lane", "lane-2", "--title", "Lane 2", cwd=m)
            self.assertEqual(code, 0, out)
            self.assertIn("lane-start FX-3 --base feature/FX-1", out)
        return fx, backend

    def publish(self, fx) -> None:
        doc = self.harness.sh(sys.executable, "-B", STATE_TOOL, "--dir", fx.tmp / "record", "show").stdout
        done = subprocess.run([sys.executable, "-B", str(PUBLISHER), "--state-dir", str(fx.tmp / "record"),
                               "--repo", str(fx.main), "--delivery", "FX-1"], input=doc, text=True,
                              capture_output=True, env=fx.env, cwd=fx.main)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def started(self, fx) -> Path:
        code, out = fx.flow("lane-start", "FX-3", "--base", "feature/FX-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        return fx.main / "lanes/FX-3"

    def opened(self, fx, wt: Path) -> str:
        (wt / "src/two.txt").write_text("two\n")
        self.harness.commit(wt, "FX-3: two")
        code, out = fx.flow("push", "FX-3", cwd=wt)
        self.assertEqual(code, 0, out)
        body = fx.tmp / "body.md"
        body.write_text("Summary\n")
        code, out = fx.flow("open-pr", "FX-3", "--title", "FX-3: two", "--body-file", body, cwd=wt)
        self.assertEqual(code, 0, out)
        return out

    def calls(self, backend, kind: str) -> list:
        return [call for call in backend.read()["calls"] if call[0] == kind]

    # Lane start.

    def test_lane_start_makes_the_checkout_and_records_the_start_the_publisher_moves_once(self) -> None:
        fx, backend = self.lane({"start": ["Start work"]})
        self.publish(fx)
        self.assertEqual(backend.read()["issues"]["FX-3"]["status"], "Backlog", "nothing moves before lane-start")
        # The record's start posts on the epic, as the registry says; the story's ticket waits for its start.
        before = backend.read()["calls"]
        self.assertEqual(before, [["comment", "FX-1"]])
        wt = self.started(fx)
        self.assertEqual(self.harness.sh("git", "rev-parse", "--abbrev-ref", "HEAD", cwd=wt).stdout.strip(), "feature/FX-3")
        self.assertEqual(backend.read()["calls"], before, "lane-start makes no tracker call of its own")
        record = json.loads(self.harness.sh(sys.executable, "-B", STATE_TOOL, "--dir", fx.tmp / "record", "show").stdout)
        self.assertEqual({l["id"]: l["focus"] for l in record["state"]["lanes"]}["lane-2"], "FX-3: started")
        self.publish(fx)
        self.publish(fx)
        issue = backend.read()["issues"]["FX-3"]
        self.assertEqual(issue["status"], "In Progress")
        self.assertEqual(len([c for c in issue["comments"] if c["text"].startswith("Started")]), 1)
        starts = fx.tmp / "flow-log/FX-1.lane-starts.jsonl"
        before = (starts.read_text(), (fx.tmp / "record/state.json").read_text())
        code, out = fx.flow("lane-start", "FX-3", "--base", "feature/FX-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn("already started; nothing to do", out)
        self.assertEqual((starts.read_text(), (fx.tmp / "record/state.json").read_text()), before)

    def test_a_story_lead_init_seeds_is_refined_then_started_once_its_lane_starts(self) -> None:
        # Its refine move is taken as made (its target is the ticket's status), so the start move follows it.
        fx, backend = self.lane({"refine": ["Groom"], "targets": {"Groom": "Backlog"}, "start": ["Start work"]},
                                assign=False)
        journal = self.journal(fx)
        self.assertEqual([(e["kind"], e.get("subject"), e.get("lane"), e.get("data")) for e in journal
                          if e["kind"] in ("story.approved", "lane.assigned")],
                         [("story.approved", "FX-2", None, {"title": "Thing one", "plan": "docs/plan.md"}),
                          ("story.approved", "FX-3", None, {"title": "Thing two", "plan": "docs/plan.md"}),
                          ("lane.assigned", "FX-2", "lane-1", {"title": "Thing one", "seeded": True}),
                          ("lane.assigned", "FX-3", "lane-2", {"title": "Thing two", "seeded": True})])
        self.publish(fx)
        self.assertEqual(backend.read()["issues"]["FX-3"]["status"], "Backlog", "nothing starts before lane-start")
        self.started(fx)
        self.publish(fx)
        self.publish(fx)
        ledger = [(line["kind"], line.get("move"), line["outcome"]) for line in tp.read_ledger(fx.tmp / "record")
                  if line.get("ticket") == "FX-3" and line["outcome"] != "wait"]
        self.assertEqual(ledger, [("story.approved", "refine", "skip"), ("story.approved", None, "comment"),
                                  ("lane.assigned", "start", "transition"), ("lane.assigned", None, "comment")], ledger)
        issue = backend.read()["issues"]["FX-3"]
        self.assertEqual(issue["status"], "In Progress")
        self.assertEqual(len([c for c in issue["comments"] if c["text"].startswith("Started")]), 1)
        self.assertEqual(backend.read()["issues"]["FX-2"]["status"], "Backlog", "FX-2's lane hasn't started it")

    def test_lane_start_refuses_a_base_the_binding_doesnt_serve(self) -> None:
        fx, _ = self.lane({"start": ["Start work"]})
        code, out = fx.flow("lane-start", "FX-3", "--base", "release/1", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("doesn't serve the base release/1", out)
        self.assertFalse((fx.main / "lanes/FX-3").exists())

    def test_by_hand_open_pr_and_handoff_print_the_review_move_and_nothing_moves(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "pr-open"},
                                updates="manual")
        code, out = fx.flow("lane-start", "FX-3", "--base", "feature/FX-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertIn('Tracker move (your story FX-3): "Start work", with your tracker tools.', out)
        wt = fx.main / "lanes/FX-3"
        said = 'Tracker move (your story FX-3): "Submit for review", with your tracker tools.'
        self.assertIn(said, self.opened(fx, wt))
        code, out = self.handed(fx, wt)
        self.assertEqual(code, 0, out)
        self.assertIn(said, out)
        self.assertIn("Tracker post (your story): hand-off: https://forge.test/pr/1", out)
        self.assertFalse([call for call in backend.read()["calls"] if call[0] in ("transition", "comment")])

    def test_with_the_publisher_lane_start_open_pr_and_handoff_print_no_move_for_anyone_to_make(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "pr-open"})
        code, out = fx.flow("lane-start", "FX-3", "--base", "feature/FX-1", cwd=fx.main)
        self.assertEqual(code, 0, out)
        wt = fx.main / "lanes/FX-3"
        outs = [out, self.opened(fx, wt)]
        code, out = self.handed(fx, wt)
        self.assertEqual(code, 0, out)
        outs.append(out)
        for printed in outs:
            self.assertNotIn("Tracker move", printed)
            self.assertNotIn("with your tracker tools", printed)
        self.assertIn("Tracker post: posted the hand-off update on FX-3.", outs[-1])
        self.assertNotIn("Tracker post (your story", outs[0], "the publisher posts the start")
        self.assertFalse((fx.tmp / "flow-log/FX-1.lane-prints.jsonl").exists(), "no log of prints is kept")

    # Review move.

    def test_with_no_review_when_open_pr_prints_the_move_and_nothing_moves(self) -> None:
        for review_pr in (False, True):
            with self.subTest(review_pr=review_pr):
                fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"]}, review_pr=review_pr)
                wt = self.started(fx)
                out = self.opened(fx, wt)
                self.assertIn('Tracker move (your story FX-3): "Submit for review", with your tracker tools.', out)
                self.assertEqual(self.calls(backend, "transition"), [])

    def test_with_pr_open_open_pr_makes_the_review_move_once(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "pr-open"})
        wt = self.started(fx)
        self.publish(fx)
        out = self.opened(fx, wt)
        self.assertIn('Moved with "Submit for review".', out)
        self.assertEqual(backend.read()["issues"]["FX-3"]["status"], "In Review")
        body = fx.tmp / "body.md"
        code, out = fx.flow("open-pr", "FX-3", "--title", "FX-3: two", "--body-file", body, cwd=wt)
        self.assertIn("review move is already made", out)
        self.assertEqual([c[2] for c in self.calls(backend, "transition")], ["Start work", "Submit for review"])
        [line] = [l for l in tp.read_ledger(fx.tmp / "record") if l.get("move") == "review"]
        self.assertEqual((line["journal"], line["writer"], line["ticket"]), (tp.LANE_MOVE, "lane", "FX-3"))

    def test_with_gates_passed_open_pr_makes_the_move_once_the_gates_pass(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "gates-passed"})
        wt = self.started(fx)
        self.publish(fx)
        out = self.opened(fx, wt)
        self.assertIn("review move waits for the gates to pass", out)
        self.assertEqual(backend.read()["issues"]["FX-3"]["status"], "In Progress")
        code, out = fx.flow("gate", "FX-3", cwd=wt)
        self.assertEqual(code, 0, out)
        code, out = fx.flow("open-pr", "FX-3", "--title", "FX-3: two", "--body-file", fx.tmp / "body.md", cwd=wt)
        self.assertEqual(code, 0, out)
        self.assertEqual(backend.read()["issues"]["FX-3"]["status"], "In Review")

    def test_with_pipeline_green_only_pr_review_makes_the_move(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "pipeline-green"},
                                review_pr=True)
        wt = self.started(fx)
        self.publish(fx)
        out = self.opened(fx, wt)
        self.assertNotIn("Tracker move", out)
        self.assertEqual(self.calls(backend, "transition"), [["transition", "FX-3", "Start work"]])
        reviews = fx.tmp / "reviews.json"
        fx.env["FAKE_FORGE_REVIEWS"] = str(reviews)
        reviews.write_text(json.dumps({"checks": [{"name": "pipe", "state": "pending", "at": "2026-01-01T00:00:10"}],
                                       "reviews": []}))
        code, out = fx.flow("pr-review", "FX-3", cwd=wt)
        self.assertEqual(code, 2, out)
        self.assertEqual(backend.read()["issues"]["FX-3"]["status"], "In Progress")
        reviews.write_text(json.dumps({"checks": [{"name": "pipe", "state": "passed", "at": "2026-01-01T00:00:10"}],
                                       "reviews": [{"author": "Pipeline Bot", "at": "2026-01-01T00:00:30", "body": "ok"}]}))
        code, out = fx.flow("pr-review", "FX-3", cwd=wt)
        self.assertEqual(code, 0, out)
        self.assertEqual(backend.read()["issues"]["FX-3"]["status"], "In Review")

    def test_pipeline_green_without_a_pr_review_is_refused(self) -> None:
        own = {"review": {}, "tracker": {"argv": ["adapter"], "transitions": {"review": ["R"], "reviewWhen": "pipeline-green"}}}
        self.assertIn("review.pr declares none", tp.refusal(tp.settings(Path(tempfile.gettempdir()), own, {})))
        own["review"]["pr"] = {"author": "Pipeline Bot"}
        self.assertEqual(tp.settings(Path(tempfile.gettempdir()), own, {})["problems"], [])
        own["tracker"]["transitions"]["reviewWhen"] = "soon"
        self.assertIn("must be one of gates-passed, pr-open, pipeline-green", tp.refusal(tp.settings(Path("."), own, {})))

    # Hand-off.

    def reviewed(self, fx, wt: Path) -> None:
        """Everything a hand-off needs short of the hand-off itself: the gate and one approved review round."""
        h = self.harness
        (wt / ".orchestration/review/FX-3").mkdir(parents=True, exist_ok=True)
        (wt / ".orchestration/review/FX-3/context.md").write_text("- evidence")
        for argv in (("gate", "FX-3"), ("review-prepare", "FX-3", "--round", "1")):
            code, out = fx.flow(*argv, cwd=wt)
            self.assertEqual(code, 0, out)
        h.write_results(wt / ".orchestration/review/FX-3", 1, "FX-3", fx.lenses(wt))
        code, out = fx.flow("review-reduce", "FX-3", "--round", "1", cwd=wt)
        self.assertEqual(code, 0, out)

    def test_a_review_move_an_earlier_record_made_is_made_again_under_this_one(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "pr-open"})
        wt = self.started(fx)
        self.publish(fx)
        # The ledger beside this record holds a handled review move for FX-3 under an earlier record (another init).
        tp.append_ledger(fx.tmp / "record", {"journal": tp.LANE_MOVE, "init": "an-earlier-record", "outcome": "handled",
                                             "writer": "lane", "kind": "lane.review", "ticket": "FX-3", "move": "review",
                                             "transitions": ["Submit for review"]})
        out = self.opened(fx, wt)
        self.assertNotIn("review move is already made", out, "an earlier record's ledger line counted for this one")
        self.assertIn('Moved with "Submit for review".', out)
        self.assertEqual(backend.read()["issues"]["FX-3"]["status"], "In Review")

    def test_a_handoff_that_finds_its_post_already_on_the_ticket_posts_nothing_again(self) -> None:
        fx, backend = self.lane({"start": ["Start work"]})
        wt = self.started(fx)
        self.opened(fx, wt)
        self.reviewed(fx, wt)
        # The hand-off's own update is already on the ticket, as a post whose line was never written would leave it.
        journal = sorted(self.record(fx)["journal"], key=lambda e: e["id"])
        upcoming = journal[-1]["id"] + 1  # the entry the hand-off journals next
        stamp = tp.marker("FX-1", tp.init_id(journal), upcoming, "comment")
        with backend.edit() as store:
            store["issues"]["FX-3"]["markers"].append(stamp)
        code, out = fx.flow("handoff", "FX-3", "--pr", "https://forge.test/pr/1", cwd=wt)
        self.assertEqual(code, 0, out)
        [entry] = [e for e in self.record(fx)["journal"] if e["kind"] == "candidate.handed"]
        self.assertEqual(entry["id"], upcoming, "the marker wasn't the hand-off's own")
        self.assertEqual([c for c in self.calls(backend, "comment")], [], "the hand-off posted its update again")
        handed = [l for l in tp.read_ledger(fx.tmp / "record") if l.get("kind") == "candidate.handed"]
        self.assertEqual([(l["outcome"], l.get("found")) for l in handed], [("comment", True)])

    def handed(self, fx, wt: Path) -> tuple[int, str]:
        h = self.harness
        (wt / ".orchestration/review/FX-3").mkdir(parents=True, exist_ok=True)
        (wt / ".orchestration/review/FX-3/context.md").write_text("- evidence")
        code, out = fx.flow("gate", "FX-3", cwd=wt)
        self.assertEqual(code, 0, out)
        code, out = fx.flow("review-prepare", "FX-3", "--round", "1", cwd=wt)
        self.assertEqual(code, 0, out)
        h.write_results(wt / ".orchestration/review/FX-3", 1, "FX-3", fx.lenses(wt))
        code, out = fx.flow("review-reduce", "FX-3", "--round", "1", cwd=wt)
        self.assertEqual(code, 0, out)
        return fx.flow("handoff", "FX-3", "--pr", "https://forge.test/pr/1", cwd=wt)

    def test_handoff_posts_its_own_update_once_under_its_journal_entry(self) -> None:
        fx, backend = self.lane({"start": ["Start work"]})
        wt = self.started(fx)
        self.opened(fx, wt)
        code, out = self.handed(fx, wt)
        self.assertEqual(code, 0, out)
        self.assertIn("Tracker post: posted the hand-off update on FX-3.", out)
        handed = [l for l in tp.read_ledger(fx.tmp / "record") if l.get("kind") == "candidate.handed"]
        self.assertEqual([(l["outcome"], l["writer"]) for l in handed], [("comment", "lane")])
        [entry] = [e for e in self.record(fx)["journal"] if e["kind"] == "candidate.handed"]
        self.assertEqual(handed[0]["journal"], entry["id"], "the line is under the entry the hand-off journalled")
        self.publish(fx)
        self.publish(fx)
        texts = [c["text"] for c in backend.read()["issues"]["FX-3"]["comments"]]
        self.assertEqual(sum(t.startswith("Handed off and queued") for t in texts), 1)
        self.assertIn("https://forge.test/pr/1", [t for t in texts if t.startswith("Handed off")][0])

    def test_a_handoff_whose_post_is_refused_still_hands_off_and_the_publisher_posts_it_once(self) -> None:
        fx, backend = self.lane({"start": ["Start work"]})
        wt = self.started(fx)
        self.opened(fx, wt)
        with backend.edit() as store:
            store["failures"].append({"op": "comment", "ticket": "FX-3", "status": 401, "times": 1})
        code, out = self.handed(fx, wt)
        self.assertEqual(code, 0, out)
        self.assertIn("not posted", out)
        self.assertIn("**Hand-off: FX-3**", out)
        record = json.loads(self.harness.sh(sys.executable, "-B", STATE_TOOL, "--dir", fx.tmp / "record", "show").stdout)
        [entry] = [e for e in record["journal"] if e["kind"] == "candidate.handed"]
        self.assertEqual([l for l in tp.read_ledger(fx.tmp / "record") if l["journal"] == entry["id"]], [])
        self.publish(fx)
        self.publish(fx)
        texts = [c["text"] for c in backend.read()["issues"]["FX-3"]["comments"]]
        self.assertEqual(sum(t.startswith("Handed off and queued") for t in texts), 1)

    def test_a_review_move_stopped_partway_is_resumed_by_the_next_run(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review", "Complete"],
                                 "reviewWhen": "pr-open"})
        wt = self.started(fx)
        self.publish(fx)
        with backend.edit() as store:
            store["failures"].append({"op": "transition", "ticket": "FX-3", "name": "Complete", "status": 503, "times": 1})
        out = self.opened(fx, wt)
        self.assertIn("review move wasn't made", out)
        self.assertEqual(backend.read()["issues"]["FX-3"]["status"], "In Review")
        code, out = fx.flow("open-pr", "FX-3", "--title", "FX-3: two", "--body-file", fx.tmp / "body.md", cwd=wt)
        self.assertEqual(code, 0, out)
        self.assertIn('Moved with "Complete".', out)
        self.assertEqual(backend.read()["issues"]["FX-3"]["status"], "Done")
        self.assertEqual([c[2] for c in self.calls(backend, "transition")], ["Start work", "Submit for review", "Complete"])

    def test_a_review_move_refused_at_handoff_is_left_for_the_lead(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "pr-open"})
        wt = self.started(fx)
        self.publish(fx)
        with backend.edit() as store:
            store["failures"].append({"op": "transition", "ticket": "FX-3", "status": 503, "times": -1})
        self.opened(fx, wt)
        code, out = self.handed(fx, wt)
        self.assertEqual(code, 0, out)
        self.assertIn("the lead's Needs you shows it", out)
        record = json.loads(self.harness.sh(sys.executable, "-B", STATE_TOOL, "--dir", fx.tmp / "record", "show").stdout)
        conf = tp.settings(fx.main, json.loads(Path(fx.env["RUN_DELIVERY_CONFIG"]).read_text()), {})
        items = tp.needs_you(record, fx.tmp / "record", fx.tmp / "flow-log", "FX-1", conf)
        self.assertTrue(any("FX-3: its review move (Submit for review) couldn't be made at hand-off" in i["text"]
                            for i in items), items)

    def test_a_hand_off_with_lead_moves_is_left_to_the_publisher_which_moves_and_posts_once(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "lead": {"candidate.handed": ["Submit for review"]}})
        wt = self.started(fx)
        self.publish(fx)
        self.opened(fx, wt)
        code, out = self.handed(fx, wt)
        self.assertEqual(code, 0, out)
        self.assertIn("the tracker publisher posts the hand-off update, with its moves", out)
        self.publish(fx)
        self.publish(fx)
        issue = backend.read()["issues"]["FX-3"]
        self.assertEqual(issue["status"], "In Review")
        handed = [c["text"] for c in issue["comments"] if c["text"].startswith("Handed off")]
        self.assertEqual(len(handed), 1)
        self.assertIn('Moved with "Submit for review".', handed[0])

    def test_running_lane_start_again_leaves_the_lanes_focus_alone(self) -> None:
        fx, _ = self.lane({"start": ["Start work"]})
        self.started(fx)
        self.harness.sh(sys.executable, "-B", fx.main / ".agent-skills/current/skills/orchestrate-work/scripts/delivery_state.py", "--dir", fx.tmp / "record", "focus", "--lane", "lane-2",
                        "--text", "FX-3: review round 1", "--state", "reviewing")
        self.started(fx)
        record = json.loads(self.harness.sh(sys.executable, "-B", fx.main / ".agent-skills/current/skills/orchestrate-work/scripts/delivery_state.py", "--dir", fx.tmp / "record", "show").stdout)
        lane = {l["id"]: l for l in record["state"]["lanes"]}["lane-2"]
        self.assertEqual((lane["focus"], lane["state"]), ("FX-3: review round 1", "reviewing"))

    def test_lead_setup_records_review_when_or_says_it_is_unset(self) -> None:
        h = self.harness
        fx = self.fixture()
        m = fx.main
        conf = json.loads((m / ".agents/run-delivery.json").read_text())
        conf["tracker"]["transitions"] = {"review": ["Submit for review"]}
        (m / ".agents/run-delivery.json").write_text(json.dumps(conf, indent=2))
        setup = ["lead-setup", "FX-1", "--plan", "docs/plan.md", "--base", "feature/FX-1", "--pattern", h.PATTERN,
                 "--no-authority"]
        code, out = fx.flow(*setup, cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn("tracker.transitions.reviewWhen is unset", out)
        code, out = fx.flow(*setup, "--force", "--review-when", "gates-passed", cwd=m)
        self.assertEqual(code, 0, out)
        written = json.loads((m / ".agents/run-delivery.json").read_text())
        self.assertEqual(written["tracker"]["transitions"], {"review": ["Submit for review"], "reviewWhen": "gates-passed"})
        self.assertNotIn("reviewWhen is unset", out)

    def record(self, fx) -> dict:
        return json.loads(self.harness.sh(sys.executable, "-B", STATE_TOOL, "--dir", fx.tmp / "record", "show").stdout)

    def test_in_manual_mode_handoff_posts_nothing_itself(self) -> None:
        fx, backend = self.lane({"start": ["Start work"]}, updates="manual")
        wt = self.started(fx)
        self.opened(fx, wt)
        code, out = self.handed(fx, wt)
        self.assertEqual(code, 0, out)
        self.assertIn("Tracker post (your story): hand-off:", out)
        self.assertEqual(self.calls(backend, "comment"), [])

    def test_handoff_makes_a_review_move_open_pr_left_owed(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "pr-open"})
        wt = self.started(fx)
        self.publish(fx)
        with backend.edit() as store:
            store["failures"].append({"op": "transition", "ticket": "FX-3", "status": 503, "times": 1})
        out = self.opened(fx, wt)
        self.assertIn("review move wasn't made", out)
        code, out = self.handed(fx, wt)
        self.assertEqual(code, 0, out)
        self.assertEqual(backend.read()["issues"]["FX-3"]["status"], "In Review")

    def test_handoff_waits_for_the_ledger_lock_before_its_journal_write(self) -> None:
        fx, backend = self.lane({"start": ["Start work"]})
        wt = self.started(fx)
        self.opened(fx, wt)
        (wt / ".orchestration/review/FX-3").mkdir(parents=True, exist_ok=True)
        (wt / ".orchestration/review/FX-3/context.md").write_text("- evidence")
        for argv in (["gate", "FX-3"], ["review-prepare", "FX-3", "--round", "1"]):
            self.assertEqual(fx.flow(*argv, cwd=wt)[0], 0)
        self.harness.write_results(wt / ".orchestration/review/FX-3", 1, "FX-3", fx.lenses(wt))
        self.assertEqual(fx.flow("review-reduce", "FX-3", "--round", "1", cwd=wt)[0], 0)
        with tp.ledger_lock(fx.tmp / "record", wait=True):
            process = subprocess.Popen([sys.executable, "-B", str(fx.tool), "handoff", "FX-3", "--pr",
                                        "https://forge.test/pr/1"], cwd=wt, env=fx.env, text=True,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and not any(
                    e["kind"] == "review.recorded" for e in self.record(fx)["journal"]):
                time.sleep(0.2)
            time.sleep(2)
            self.assertIsNone(process.poll(), "handoff didn't wait for the ledger")
            self.assertFalse([e for e in self.record(fx)["journal"] if e["kind"] == "candidate.handed"],
                             "the hand-off was journalled outside the lock")
        out, _ = process.communicate(timeout=120)
        self.assertEqual(process.returncode, 0, out)
        self.assertEqual(sum(c["text"].startswith("Handed off") for c in backend.read()["issues"]["FX-3"]["comments"]), 1)

    def test_each_storys_review_move_is_its_own(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "pr-open"})
        d = json.loads((fx.main / ".agents/deliveries/FX-1.json").read_text())
        self.assertEqual(fx.flow("lead-assign", "FX-2", "--lane", "lane-1", "--title", "Lane 1", cwd=fx.main)[0], 0)
        wt3 = self.started(fx)
        self.assertEqual(fx.flow("lane-start", "FX-2", "--base", "feature/FX-1", cwd=fx.main)[0], 0)
        wt2 = fx.main / "lanes/FX-2"
        self.publish(fx)
        self.opened(fx, wt3)
        (wt2 / "src/one.txt").write_text("one\n")
        self.harness.commit(wt2, "FX-2: one")
        self.assertEqual(fx.flow("push", "FX-2", cwd=wt2)[0], 0)
        code, out = fx.flow("open-pr", "FX-2", "--title", "FX-2: one", "--body-file", fx.tmp / "body.md", cwd=wt2)
        self.assertEqual(code, 0, out)
        self.assertIn('Moved with "Submit for review".', out)
        issues = backend.read()["issues"]
        self.assertEqual((issues["FX-2"]["status"], issues["FX-3"]["status"]), ("In Review", "In Review"))
        self.assertTrue(d)

    def test_a_review_move_before_the_start_is_posted_waits_for_it(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "pr-open"})
        wt = self.started(fx)
        out = self.opened(fx, wt)
        self.assertIn("review move waits for its start to be posted", out)
        self.assertEqual([l for l in tp.read_ledger(fx.tmp / "record") if l.get("move") == "review"], [])
        self.publish(fx)
        code, out = fx.flow("open-pr", "FX-3", "--title", "FX-3: two", "--body-file", fx.tmp / "body.md", cwd=wt)
        self.assertEqual(code, 0, out)
        self.assertEqual(backend.read()["issues"]["FX-3"]["status"], "In Review")

    def test_a_review_move_owed_at_handoff_before_the_start_still_lets_the_start_be_made(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "pr-open"})
        wt = self.started(fx)
        self.opened(fx, wt)
        code, out = self.handed(fx, wt)
        self.assertEqual(code, 0, out)
        self.assertIn("waits for its start to be posted; the lead's Needs you shows it", out)
        self.publish(fx)
        issue = backend.read()["issues"]["FX-3"]
        self.assertEqual(issue["status"], "In Progress", "the owed review move didn't hold back the start")
        self.assertEqual(sum(c["text"].startswith("Started") for c in issue["comments"]), 1)
        conf = tp.settings(fx.main, json.loads(Path(fx.env["RUN_DELIVERY_CONFIG"]).read_text()), {})
        items = tp.needs_you(self.record(fx), fx.tmp / "record", fx.tmp / "flow-log", "FX-1", conf)
        self.assertTrue(any("FX-3: its review move (Submit for review) couldn't be made at hand-off" in i["text"]
                            for i in items), items)

    def test_a_review_move_made_or_not_offered_before_the_start_holds_the_start_back(self) -> None:
        for review, status, outcome in ((["Submit for review"], "In Review", "skip"), (["Complete"], "Backlog", "handled")):
            with self.subTest(outcome=outcome):
                fx, backend = self.lane({"start": ["Start work"], "review": review, "reviewWhen": "pr-open",
                                         "targets": {"Submit for review": "In Review"}})
                with backend.edit() as store:
                    store["issues"]["FX-3"]["status"] = status
                wt = self.started(fx)
                record = self.record(fx)
                # FX-3's last assignment, lead-assign's, after the one lead-init journaled for each lane's story.
                assigned = [e for e in record["journal"] if e["kind"] == "lane.assigned" and e["subject"] == "FX-3"][-1]
                # The start's entry already carries a line, so the review move isn't held back for it.
                with tp.ledger_lock(fx.tmp / "record", wait=True):
                    tp.append_ledger(fx.tmp / "record", {"journal": assigned["id"], "init": tp.init_id(record["journal"]),
                                                         "outcome": "skip", "writer": "publisher", "kind": "x"})
                self.opened(fx, wt)
                self.assertEqual([l["outcome"] for l in tp.read_ledger(fx.tmp / "record") if l.get("move") == "review"],
                                 [outcome])
                start = tp.Publisher(record, fx.tmp / "record", {"transitions": {}}, None, "FX-1", fx.tmp / "flow-log")
                self.assertEqual(start.start_decision(assigned), "the story is already in review")

    def test_this_records_own_review_marker_is_a_move_found_not_one_from_an_earlier_record(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "pr-open"})
        wt = self.started(fx)
        self.publish(fx)
        init = tp.init_id(self.record(fx)["journal"])
        with backend.edit() as store:
            store["issues"]["FX-3"]["status"] = "In Review"
            store["issues"]["FX-3"]["markers"].append(f"agent-delivery:FX-1:{init}:0:transition:Submit for review")
        out = self.opened(fx, wt)
        self.assertNotIn("earlier record", out)
        [line] = [l for l in tp.read_ledger(fx.tmp / "record") if l.get("move") == "review"]
        self.assertEqual((line["outcome"], line.get("found")), ("transition", True))

    def test_a_review_move_made_under_an_earlier_record_isnt_made_again(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "pr-open"})
        wt = self.started(fx)
        self.publish(fx)
        with backend.edit() as store:
            store["issues"]["FX-3"]["status"] = "In Review"
            store["issues"]["FX-3"]["markers"].append("agent-delivery:FX-1:20200101T000000000000Z:0:transition:Submit for review")
        out = self.opened(fx, wt)
        self.assertIn("made under an earlier record", out)
        self.assertEqual([c for c in self.calls(backend, "transition") if c[2] == "Submit for review"], [])
        self.assertEqual(tp.needs_you(self.record(fx), fx.tmp / "record", fx.tmp / "flow-log", "FX-1",
                                      tp.settings(fx.main, json.loads(Path(fx.env["RUN_DELIVERY_CONFIG"]).read_text()), {})),
                         [])

    def test_an_adapter_that_prints_no_json_never_fails_open_pr_or_handoff(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "pr-open"})
        wt = self.started(fx)
        self.publish(fx)
        with backend.edit() as store:
            store["failures"].append({"op": "markers", "ticket": None, "status": "nojson", "times": 3})
        out = self.opened(fx, wt)
        self.assertIn("review move wasn't made", out)
        code, out = self.handed(fx, wt)
        self.assertEqual(code, 0, out)
        self.assertIn("not posted", out)

    def test_lane_start_starts_again_after_a_reassignment(self) -> None:
        fx, _ = self.lane({"start": ["Start work"]})
        self.started(fx)
        self.assertEqual(fx.flow("lead-assign", "FX-3", "--lane", "lane-2", "--title", "Lane 2", cwd=fx.main)[0], 0)
        self.started(fx)
        starts = tp.read_flow(fx.tmp / "flow-log", "FX-1", tp.LANE_STARTS)
        self.assertEqual([s["subject"] for s in starts], ["FX-3", "FX-3"])

    def test_lane_start_refuses_a_checkout_or_branch_it_didnt_make_for_the_story(self) -> None:
        fx, _ = self.lane({"start": ["Start work"]})
        wt = self.started(fx)
        self.harness.sh("git", "switch", "-q", "-c", "elsewhere", cwd=wt)
        code, out = fx.flow("lane-start", "FX-3", "--base", "feature/FX-1", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("exists on elsewhere, not feature/FX-3", out)
        fx2, _ = self.lane({"start": ["Start work"]})
        self.harness.sh("git", "switch", "-q", "--orphan", "feature/FX-3", cwd=fx2.main)
        (fx2.main / "x.txt").write_text("x\n")
        self.harness.commit(fx2.main, "unrelated")
        self.harness.sh("git", "switch", "-q", "feature/FX-1", cwd=fx2.main)
        code, out = fx2.flow("lane-start", "FX-3", "--base", "feature/FX-1", cwd=fx2.main)
        self.assertEqual(code, 2, out)
        self.assertIn("shares no history with origin/feature/FX-1", out)

    def test_lane_start_refuses_a_checkout_started_on_another_base(self) -> None:
        fx, _ = self.lane({"start": ["Start work"]})
        wt = self.started(fx)
        recorded = Path(self.harness.sh("git", "rev-parse", "--git-path", "run-delivery/lane.json", cwd=wt).stdout.strip())
        recorded = recorded if recorded.is_absolute() else wt / recorded
        recorded.write_text(json.dumps({"base": "integration-1"}))
        code, out = fx.flow("lane-start", "FX-3", "--base", "feature/FX-1", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertIn("was started on integration-1, not feature/FX-1", out)

    def test_a_review_move_not_offered_is_handled_once(self) -> None:
        fx, backend = self.lane({"start": ["Start work"], "review": ["Complete"], "reviewWhen": "pr-open"})
        wt = self.started(fx)
        self.publish(fx)
        out = self.opened(fx, wt)
        self.assertIn("isn't offered from In Progress", out)
        code, out = fx.flow("open-pr", "FX-3", "--title", "FX-3: two", "--body-file", fx.tmp / "body.md", cwd=wt)
        self.assertIn("review move is already made", out)
        lines = [l["outcome"] for l in tp.read_ledger(fx.tmp / "record") if l.get("move") == "review"]
        self.assertEqual(lines, ["handled"])
        self.assertEqual([c for c in self.calls(backend, "transition") if c[2] == "Complete"], [])

    def test_a_failed_prepare_runs_again_on_the_next_lane_start(self) -> None:
        fx, _ = self.lane({"start": ["Start work"]})
        flag, count = fx.tmp / "fail-once", fx.tmp / "prepared"
        flag.write_text("x")
        own = Path(fx.env["RUN_DELIVERY_CONFIG"])
        conf = json.loads(own.read_text())
        conf["review"]["prepare"] = [["sh", "-c", f"if [ -f {flag} ]; then rm {flag}; exit 1; fi; echo run >> {count}"]]
        own.write_text(json.dumps(conf))
        code, out = fx.flow("lane-start", "FX-3", "--base", "feature/FX-1", cwd=fx.main)
        self.assertEqual(code, 2, out)
        self.assertEqual(tp.read_flow(fx.tmp / "flow-log", "FX-1", tp.LANE_STARTS), [], "no start before it's prepared")
        self.started(fx)
        self.started(fx)
        self.assertEqual(count.read_text(), "run\n")
        self.assertEqual(len(tp.read_flow(fx.tmp / "flow-log", "FX-1", tp.LANE_STARTS)), 1)

    # Brief.

    def test_the_brief_names_the_lane_commands_and_the_turn_rule(self) -> None:
        fx, _ = self.lane({"start": ["Start work"], "review": ["Submit for review"], "reviewWhen": "gates-passed"})
        code, out = fx.flow("lead-brief", cwd=fx.main)
        self.assertEqual(code, 0, out)
        text = (fx.main / "docs/lane-brief.md").read_text()
        self.assertIn("lane-start <key> --base feature/FX-1", text)
        self.assertNotIn("git worktree add", text)
        self.assertIn("End your turn only to hand off, to report yourself blocked, or to ask the lead.", text)
        self.assertIn("the tracker publisher makes it once `lane-start` records your start", text)
        self.assertIn("`open-pr` makes it once the PR is open and the gates pass at its head", text)
        self.assertNotIn("Post on your own story with your tracker tools: at start", text)
        own = Path(fx.env["RUN_DELIVERY_CONFIG"])
        own.write_text(json.dumps({**json.loads(own.read_text()), "tracker": {
            **json.loads(own.read_text())["tracker"], "updates": "manual"}}))
        self.assertEqual(fx.flow("lead-brief", cwd=fx.main)[0], 0)
        self.assertIn("`lane-start` prints it; make it with your tracker tools.",
                      (fx.main / "docs/lane-brief.md").read_text())


class FakeJiraBindTests(unittest.TestCase):
    """The fake Jira listens without looking up its own host name. HTTPServer.server_bind asks socket.getfqdn for the
    address's name before it listens, and where reverse lookups of a loopback address go unanswered, as on a macOS
    runner, that holds every server about 34 seconds."""

    # The loopback names a stalled lookup holds, as `STALLED_LOOKUP` in tests/test_run_delivery.py lists them.
    LOOPBACK = ("", "localhost", "127.0.0.1", "::1", "0.0.0.0", "::")

    def test_the_fake_jira_listens_at_once_when_name_lookups_stall(self) -> None:
        released = threading.Event()  # set in cleanup, so a server that waits on the lookup isn't left waiting a minute
        stalled: list[str] = []
        real_getfqdn, real_gethostbyaddr = socket.getfqdn, socket.gethostbyaddr

        def getfqdn(name: str = "") -> str:
            if name in self.LOOPBACK:
                stalled.append(name)
                released.wait(60)
            return real_getfqdn(name)

        def gethostbyaddr(address: str):
            if address in self.LOOPBACK:
                stalled.append(address)
                released.wait(60)
            return real_gethostbyaddr(address)

        patch = mock.patch.multiple(socket, getfqdn=getfqdn, gethostbyaddr=gethostbyaddr)
        patch.start()
        made: list[FakeJira] = []
        built = threading.Thread(target=lambda: made.append(FakeJira()), daemon=True)

        def stop() -> None:  # in this order: release the lookup, let the constructor finish, then close what it made
            released.set()
            built.join(70)
            patch.stop()
            for jira in made:
                jira.close()

        self.addCleanup(stop)
        started = time.monotonic()
        built.start()
        built.join(5)
        self.assertFalse(built.is_alive(), f"FakeJira() waited on the stalled lookup of {stalled}")
        server = made[0].server
        port = server.server_address[1]
        # The name the stock bind would have looked up is the address itself.
        self.assertEqual((server.server_name, server.server_port), ("127.0.0.1", port))
        with socket.create_connection(("127.0.0.1", port), timeout=max(0.1, 5 - (time.monotonic() - started))):
            pass
        # And it serves: a request without credentials gets Jira's 401, within the same 5 s.
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=max(0.1, 5 - (time.monotonic() - started)))
        try:
            connection.request("GET", "/rest/api/3/myself")
            response = connection.getresponse()
            self.assertEqual((response.status, json.loads(response.read())), (401, {"errorMessages": ["unauthorized"]}))
        finally:
            connection.close()
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(stalled, [], "the bind looked up a loopback name")


# Each failure class, once: the GraphQL operation it hits, the adapter operation that sends it, the httpStatus
# tracker_linear.py reports, and the publisher's outcome. "unreachable" is the endpoint refusing connections.
LINEAR_FAILURES = [
    # (label, rule, adapter operation, httpStatus, publisher outcome)
    ("HTTP 429", dict(op="CommentCreate", status=429), "comment", 429, "transient"),
    ("HTTP 502", dict(op="CommentCreate", status=502), "comment", 502, "transient"),
    ("another 4xx: HTTP 404", dict(op="CommentCreate", status=404), "comment", 404, "failed"),
    ("another 4xx: HTTP 400", dict(op="CommentCreate", status=400), "comment", 400, "failed"),
    ("unreachable", None, "comment", None, "transient"),
    ("rate limit at 200", dict(op="CommentCreate", code="RATELIMITED"), "comment", 429, "transient"),
    ("rate limit at HTTP 400", dict(op="CommentCreate", status=400, code="RATELIMITED"), "comment", 429, "transient"),
    ("authentication at 200", dict(op="CommentCreate", code="AUTHENTICATION_ERROR"), "comment", 401, "transient"),
    ("forbidden at 200, one ticket", dict(op="CommentCreate", code="FORBIDDEN"), "comment", 403, "failed"),
    ("forbidden at 200, the whole site", dict(op="CommentCreate", code="FORBIDDEN"), "comment", 403, "transient"),
    ("another error at 200", dict(op="CommentCreate", code="INVALID_INPUT"), "comment", 400, "failed"),
    ("status with an error at 200", dict(op="Status", code="RATELIMITED"), "status", 429, "transient"),
    ("transition to an unknown state", dict(op="IssueUpdate", code="INVALID_INPUT"), "transition", 400, "failed"),
    ("a mutation answering no success", dict(op="CommentCreate", data={"commentCreate": {"success": False}}),
     "comment", 400, "failed"),
    ("a rate limit among other errors", dict(op="CommentCreate", codes=["INVALID_INPUT", "FORBIDDEN", "RATELIMITED"]),
     "comment", 429, "transient"),
    ("forbidden among other errors", dict(op="CommentCreate", codes=["INVALID_INPUT", "FORBIDDEN"]),
     "comment", 403, "failed"),
]


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class LinearAdapterContractTests(unittest.TestCase):
    """`tracker_linear.py` against the fake Linear: each operation, each failure class, and the token kept out."""

    def setUp(self) -> None:
        self.linear = FakeLinear()
        self.addCleanup(self.linear.close)
        self.store = self.linear.store
        self.tmp = Path(tempfile.mkdtemp(prefix="tracker-linear-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.outputs: list[str] = []
        for key, status in (("EP-2", "In Progress"), ("EP-3", "Done"), ("EP-4", "Backlog")):
            self.store["issues"][key] = {"status": status, "comments": [], "markers": [], "labels": [],
                                         "parent": EPIC, "summary": key}

    def adapter(self, *args: str, env: dict | None = None, token_env: str = "FX_LINEAR",
                site: str | None = None) -> tuple[int, dict]:
        environ = {key: value for key, value in os.environ.items() if not key.startswith(("FX_", "LINEAR_"))}
        environ.update({"FX_LINEAR": LINEAR_TOKEN} if env is None else env)
        done = subprocess.run([sys.executable, "-B", str(LINEAR_ADAPTER), "--site", site or self.linear.site,
                               "--token-env", token_env, *args], capture_output=True, text=True, env=environ, timeout=60)
        self.outputs.append(done.stdout + done.stderr)
        return done.returncode, json.loads(done.stdout)

    def body(self, text: str) -> str:
        path = self.tmp / f"body-{len(self.outputs)}.md"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def inject(self, op: str, status: int | None = None, ticket: str | None = None, times: int = 1, **rule) -> None:
        self.store["failures"].append({"op": op, "ticket": ticket, "status": status, "times": times, **rule})

    def test_status_offers_only_the_current_workflow_type_or_later_and_the_move_is_made(self) -> None:
        code, answer = self.adapter("status", "--ticket", "EP-2")
        self.assertEqual(code, 0, answer)
        self.assertEqual(answer["status"], "In Progress")
        self.assertIsInstance(answer["commentLimit"], int)
        self.assertLess(answer["commentLimit"], LINEAR_BODY_LIMIT)
        offered = {t["name"]: t["offered"] for t in answer["transitions"]}
        self.assertEqual([t["name"] for t in answer["transitions"]], [name for name, _ in LINEAR_WORKFLOW],
                         "every state, in workflow order")
        self.assertTrue(all(t["to"] == t["name"] for t in answer["transitions"]))
        self.assertEqual(offered, {"Triage": False, "Backlog": False, "Todo": False, "In Progress": False,
                                   "In Review": True, "Done": True, "Canceled": True})
        # The allow side: In Progress to In Review is made, with one marker comment after the state.
        code, answer = self.adapter("transition", "--ticket", "EP-2", "--name", "In Review", "--marker", "m:review")
        self.assertEqual((code, answer), (0, {}))
        self.assertEqual(self.store["issues"]["EP-2"]["status"], "In Review")
        self.assertEqual([c for c in self.store["calls"] if c[0] != "comments-page"],
                         [["transition", "EP-2", "In Review"], ["comment", "EP-2"]])
        self.assertEqual(self.adapter("markers", "--ticket", "EP-2")[1], {"markers": ["m:review"]})
        code, answer = self.adapter("transition", "--ticket", "EP-2", "--name", "Done", "--marker", "m:done")
        self.assertEqual((code, self.store["issues"]["EP-2"]["status"]), (0, "Done"))
        # The refuse side: an earlier type is not offered, and a Done ticket offers nothing.
        code, answer = self.adapter("transition", "--ticket", "EP-4", "--name", "Triage", "--marker", "m:back")
        self.assertEqual((code, answer["httpStatus"]), (3, 400))
        self.assertEqual(self.store["issues"]["EP-4"]["status"], "Backlog")
        code, answer = self.adapter("status", "--ticket", "EP-3")
        self.assertEqual([t["name"] for t in answer["transitions"] if t["offered"]], [])
        before = list(self.store["calls"])
        code, answer = self.adapter("transition", "--ticket", "EP-3", "--name", "In Progress", "--marker", "m:start")
        self.assertEqual((code, answer["httpStatus"], self.store["calls"]), (3, 400, before),
                         "a replayed start never sends a Done ticket back")
        self.assertEqual(self.store["issues"]["EP-3"]["status"], "Done")

    def test_a_marker_on_the_second_page_of_comments_is_read_back(self) -> None:
        for n in range(150):
            self.store["issues"]["EP-2"]["comments"].append({"text": f"comment {n}", "markers": []})
        code, answer = self.adapter("comment", "--ticket", "EP-2", "--marker", "agent-delivery:EP-1:x:7:comment",
                                    "--body-file", self.body("Handed off.\nSecond line"))
        self.assertEqual((code, answer), (0, {}))
        [text] = [c["text"] for c in self.store["issues"]["EP-2"]["comments"][150:]]
        self.assertTrue(text.startswith("Handed off.\nSecond line"))
        self.assertTrue(text.endswith("<!-- run-delivery:agent-delivery:EP-1:x:7:comment -->"), text)
        code, answer = self.adapter("markers", "--ticket", "EP-2")
        self.assertEqual(answer, {"markers": ["agent-delivery:EP-1:x:7:comment"]})
        pages = [c[2] for c in self.store["calls"] if c[0] == "comments-page"]
        self.assertEqual(pages, [0, 100], "both pages, following pageInfo to the end")
        # Past MAX_PAGES pages, or with no cursor to go on from, markers refuses rather than answer in part.
        self.store["issues"]["EP-4"]["comments"] = [{"text": f"c{n}", "markers": []} for n in range(50 * 100 + 1)]
        code, answer = self.adapter("markers", "--ticket", "EP-4")
        self.assertEqual((code, "markers" in answer), (3, False), answer)
        self.assertIn("more than 50 pages", answer["error"])
        self.store["issues"]["EP-4"]["comments"] = []
        self.inject("Comments", ticket="EP-4", data={"issue": {"comments": {
            "nodes": [], "pageInfo": {"hasNextPage": True, "endCursor": None}}}})
        code, answer = self.adapter("markers", "--ticket", "EP-4")
        self.assertEqual((code, "markers" in answer), (3, False), answer)
        self.assertIn("no next page", answer["error"])
        # A marker quoted in the middle of a comment isn't one the comment carries.
        self.store["issues"]["EP-4"]["comments"].append(
            {"text": "see <!-- run-delivery:quoted --> above", "markers": []})
        self.assertEqual(self.adapter("markers", "--ticket", "EP-4")[1], {"markers": []})

    def test_a_long_comment_is_cut_to_what_linear_takes_with_its_marker_kept(self) -> None:
        for text in ("x" * 150000, "😀" * 80000):
            with self.subTest(length=len(text)):
                self.store["issues"]["EP-2"]["comments"] = []
                code, answer = self.adapter("comment", "--ticket", "EP-2", "--marker", "m:long",
                                            "--body-file", self.body(text))
                self.assertEqual((code, answer), (0, {}), "the stub refuses a body over Linear's own limit")
                [stored] = [c["text"] for c in self.store["issues"]["EP-2"]["comments"]]
                self.assertLessEqual(len(stored.encode("utf-16-le")) // 2, LINEAR_BODY_LIMIT)
                self.assertGreater(len(stored.encode("utf-16-le")) // 2, LINEAR_BODY_LIMIT - 2000)
                self.assertEqual(self.adapter("markers", "--ticket", "EP-2")[1], {"markers": ["m:long"]})

    def test_each_failure_class_maps_to_its_http_status(self) -> None:
        args = {"comment": ("comment", "--ticket", "EP-2", "--marker", "m", "--body-file", self.body("An update")),
                "status": ("status", "--ticket", "EP-2"),
                "transition": ("transition", "--ticket", "EP-2", "--name", "In Review", "--marker", "m")}
        for label, rule, operation, status, _ in LINEAR_FAILURES:
            with self.subTest(label):
                self.store["failures"] = []
                self.store["issues"]["EP-2"]["status"] = "In Progress"
                if rule:
                    self.inject(**rule, ticket="EP-2")
                before = len(self.store["issues"]["EP-2"]["comments"])
                code, answer = self.adapter(*args[operation], site="http://127.0.0.1:9" if rule is None else None)
                self.assertEqual((code, answer["httpStatus"]), (3, status), answer)
                self.assertEqual(len(self.store["issues"]["EP-2"]["comments"]), before, "no success, nothing posted")
                self.assertEqual(self.store["issues"]["EP-2"]["status"], "In Progress")
        code, answer = self.adapter("transition", "--ticket", "EP-2", "--name", "No such state", "--marker", "m")
        self.assertEqual((code, answer["httpStatus"]), (3, 400), "a state the team doesn't have is refused unsent")

    def test_the_token_comes_only_from_its_variable_and_is_never_printed(self) -> None:
        requests = self.store["requests"]
        code, answer = self.adapter("status", "--ticket", "EP-2", env={})
        self.assertEqual((code, answer["httpStatus"]), (3, None))
        self.assertIn("FX_LINEAR is not set", answer["error"])
        self.assertEqual(self.store["requests"], requests, "a missing token fails before any request")
        code, answer = self.adapter("status", "--ticket", "EP-2", env={"OTHER_KEY": LINEAR_TOKEN}, token_env="OTHER_KEY")
        self.assertEqual((code, answer["status"]), (0, "In Progress"), "a different --token-env name")
        code, answer = self.adapter("status", "--ticket", "EP-2", env={"FX_LINEAR": "Bearer " + LINEAR_TOKEN})
        self.assertEqual((code, answer["httpStatus"]), (3, 401), "the key goes as it is, never as a bearer token")
        self.inject("CommentCreate", code="INVALID_INPUT", message=f"bad key {LINEAR_TOKEN} and lin_api_someOtherKey9")
        code, answer = self.adapter("comment", "--ticket", "EP-2", "--marker", "m", "--body-file", self.body("x"))
        self.assertEqual(answer["httpStatus"], 400)
        self.assertIn("[redacted]", answer["error"])
        self.assertNotIn("lin_api_someOtherKey9", answer["error"])
        # A key of another form, which the lin_api_ pattern wouldn't catch, is taken out as the key in use.
        self.store["token"] = "oauthFixture0123"
        self.inject("CommentCreate", code="INVALID_INPUT", message="refused oauthFixture0123 for this team")
        code, answer = self.adapter("comment", "--ticket", "EP-2", "--marker", "m", "--body-file", self.body("x"),
                                    env={"FX_LINEAR": "oauthFixture0123"})
        self.assertEqual(answer["httpStatus"], 400)
        self.assertIn("refused [redacted] for this team", answer["error"])
        self.assertFalse([out for out in self.outputs if "oauthFixture0123" in out])
        self.store["token"] = LINEAR_TOKEN
        for args in (("status", "--project", "EP"), ("markers", "--ticket", "EP-2"),
                     ("create", "--project", "EP", "--title", "A follow-up", "--body-file", self.body("Later"),
                      "--marker", "agent-followup-ep-2-f1", "--parent", "EP-2")):
            self.assertEqual(self.adapter(*args)[0], 0)
        self.assertFalse([out for out in self.outputs if LINEAR_TOKEN in out], "no output carries the token")


    def test_fields_names_none_and_a_create_sets_the_given_fields_in_its_input(self) -> None:
        self.assertEqual(self.adapter("fields", "--project", "EP", "--type", "Task"), (0, {"required": []}))
        # It asks Linear nothing, so it answers with no credential at all.
        self.assertEqual(self.adapter("fields", "--project", "EP", "--type", "Task", env={}), (0, {"required": []}))
        given = self.tmp / "fields.json"
        given.write_text(json.dumps({"priority": 2, "estimate": 3}))
        code, made = self.adapter("create", "--project", "EP", "--title", "Tidy", "--body-file", self.body("F1"),
                                  "--marker", "agent-followup-ep-2-f1", "--fields-file", str(given))
        self.assertEqual(code, 0, made)
        sent = self.store["issues"][made["key"]]["input"]
        self.assertEqual((sent["priority"], sent["estimate"], sent["title"]), (2, 3, "Tidy"))

    def test_create_labels_the_item_and_markers_finds_it_by_its_label(self) -> None:
        body = self.body("Deferred F1")
        code, answer = self.adapter("create", "--project", "EP", "--title", "Tidy the parser", "--body-file", body,
                                    "--marker", "agent-followup-ep-2-f1", "--parent", "EP-2", "--type", "Bug")
        self.assertEqual(code, 0, answer)
        made = self.store["issues"][answer["key"]]
        self.assertEqual((made["labels"], made["parent"], made["summary"]),
                         (["agent-followup-ep-2-f1"], "EP-2", "Tidy the parser"))
        code, found = self.adapter("markers", "--project", "EP", "--marker", "agent-followup-ep-2-f1")
        self.assertEqual(found, {"items": [{"key": answer["key"]}]})
        # A second item with the same marker reuses the label rather than making another.
        self.adapter("create", "--project", "EP", "--title", "Again", "--body-file", body,
                     "--marker", "agent-followup-ep-2-f1")
        self.assertEqual(len(self.store["labels"]), 1)
        # A same-named label of another team isn't one this team can carry; a workspace label is.
        self.store["labels"] = [{"id": "label-other", "name": "agent-followup-x", "team": "team-OTHER"}]
        code, made = self.adapter("create", "--project", "EP", "--title", "t" * 300, "--body-file", body,
                                  "--marker", "agent-followup-x")
        self.assertEqual(code, 0, made)
        self.assertEqual([label["team"] for label in self.store["labels"]], ["team-OTHER", "team-EP"])
        self.assertEqual(len(self.store["issues"][made["key"]]["summary"]), 255, "the title is cut to 255")
        self.store["labels"] = [{"id": "label-workspace", "name": "agent-followup-y", "team": None}]
        self.adapter("create", "--project", "EP", "--title", "Workspace", "--body-file", body,
                     "--marker", "agent-followup-y")
        self.assertEqual([label["id"] for label in self.store["labels"]], ["label-workspace"])
        self.assertEqual(self.adapter("status", "--project", "NOPE")[1]["httpStatus"], 404)
        limit = self.adapter("status", "--ticket", "EP-2")[1]["commentLimit"]
        self.assertEqual(self.adapter("status", "--project", "EP")[1], {"commentLimit": limit})


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class LinearPublisherTests(unittest.TestCase):
    """The publisher through the shipped `tracker_linear.py`, as the Jira rows run through `tracker_jira.py`."""

    def delivery(self, transitions: dict | None = None, backend=LinearBackend) -> Delivery:
        return Delivery(self, backend, transitions)

    def published(self, d: Delivery) -> str:
        code, out = d.publish()
        self.assertEqual(code, 0, out)
        return out

    def inject(self, d: Delivery, op: str, status: int | None = None, ticket: str | None = None, times: int = 1,
               **rule) -> None:
        with d.backend.edit() as store:
            store["failures"].append({"op": op, "ticket": ticket, "status": status, "times": times, **rule})

    def marked(self, d: Delivery, key: str) -> list[str]:
        return [m for c in d.backend.read()["issues"][key]["comments"] for m in c["markers"]]

    def test_a_deliverys_entries_post_with_no_lead_action_each_in_the_ledger_once(self) -> None:
        d = self.delivery({"start": ["In Progress"], "lead": {"candidate.merged": ["Done"]}})
        d.ticket("EP-2")
        assigned = d.entry("lane.assigned", "EP-2", lane="lane-1")
        d.lane_start("EP-2")
        handed = d.entry("candidate.handed", "EP-2")
        merged = d.entry("candidate.merged", "EP-2")
        decision = d.entry("decision.recorded", "EP-2")
        d.mark(decision)
        self.published(d)
        self.published(d)
        self.assertEqual(d.outcomes(assigned["id"]), ["transition", "comment"])
        self.assertEqual(d.outcomes(handed["id"]), ["comment"])
        self.assertEqual(d.outcomes(merged["id"]), ["transition", "comment"])
        self.assertEqual(d.outcomes(decision["id"]), ["comment"])
        self.assertEqual(d.status("EP-2"), "Done")
        comments = d.comments("EP-2")
        for entry in (assigned, handed, merged, decision):
            self.assertEqual(sum(f"journal entry {entry['id']} " in text for text in comments), 1, entry)
        init = d.init()
        self.assertEqual(sorted(self.marked(d, "EP-2")), sorted([
            tp.marker(EPIC, init, assigned["id"], "transition:In Progress"), tp.marker(EPIC, init, assigned["id"], "comment"),
            tp.marker(EPIC, init, handed["id"], "comment"), tp.marker(EPIC, init, merged["id"], "transition:Done"),
            tp.marker(EPIC, init, merged["id"], "comment"), tp.marker(EPIC, init, decision["id"], "comment")]),
            "every action carries its marker, once")
        self.assertEqual(d.needs_you(), [])

    def test_each_failure_class_has_its_publisher_outcome(self) -> None:
        for label, rule, operation, status, outcome in LINEAR_FAILURES:
            with self.subTest(label):
                moves = {"lead": {"lease.granted": ["In Review"]}} if operation == "transition" else None
                d = self.delivery(moves)
                d.ticket("EP-2", status="In Progress")
                d.start_posted()
                entry = d.entry("lease.granted", "EP-2")
                if rule is None:
                    d.unreachable()
                else:
                    self.inject(d, ticket="EP-2", times=1 if outcome == "transient" else -1, **rule)
                if label.endswith("the whole site"):
                    self.inject(d, "Status", code="FORBIDDEN", ticket=EPIC)
                code, out = d.publish()
                if outcome == "transient":
                    self.assertEqual(code, 1, out)
                    self.assertEqual(d.lines(entry["id"]), [], "no ledger line, success or otherwise")
                    lag = [item for item in d.needs_you() if item.get("lag")]
                    self.assertEqual([item["holding"] for item in lag], [False], d.needs_you())
                    d.reachable()
                    self.published(d)
                    self.assertEqual(d.outcomes(entry["id"])[-1], "comment", "the next run retries from there")
                    self.assertEqual(len(d.comments("EP-2")), 1)
                else:
                    self.assertEqual(code, 0, out)
                    self.assertEqual(d.outcomes(entry["id"])[-1], "failed")
                    self.published(d)
                    self.assertEqual(d.outcomes(entry["id"])[-1], "failed", "never retried")
                    shown = [item for item in d.needs_you()
                             if not item["holding"] and f"journal entry {entry['id']} " in item["text"]]
                    self.assertEqual(len(shown), 1, d.needs_you())
                    self.assertEqual(d.comments("EP-2"), [])

    def test_a_failure_between_a_moves_two_calls_is_rerun_to_a_ledger_that_matches_linear(self) -> None:
        for failing in ("IssueUpdate", "CommentCreate"):
            with self.subTest(failing=failing):
                d = self.delivery({"start": ["In Progress"]})
                d.ticket("EP-2")
                entry = d.entry("lane.assigned", "EP-2", lane="lane-1")
                d.lane_start("EP-2")
                # The first CommentCreate is the move's marker: the state update has already been made.
                self.inject(d, failing, status=503, ticket="EP-2")
                code, out = d.publish()
                self.assertEqual(code, 1, out)
                self.assertEqual(d.lines(entry["id"]), [])
                self.assertEqual(d.status("EP-2"), "Backlog" if failing == "IssueUpdate" else "In Progress")
                self.published(d)
                self.published(d)
                self.assertEqual(d.status("EP-2"), "In Progress")
                move = tp.marker(EPIC, d.init(), entry["id"], "transition:In Progress")
                comment = tp.marker(EPIC, d.init(), entry["id"], "comment")
                markers = self.marked(d, "EP-2")
                if failing == "IssueUpdate":
                    self.assertEqual(d.outcomes(entry["id"]), ["transition", "comment"])
                    self.assertEqual(sorted(markers), sorted([move, comment]))
                else:
                    # Moved and unmarked reads as made by someone else: never moved again, never claimed as ours.
                    self.assertEqual(d.outcomes(entry["id"]), ["skip", "comment"])
                    self.assertEqual(markers, [comment])
                self.assertEqual(markers.count(comment), 1, "one update comment")
                self.assertEqual([c for c in d.calls() if c[0] == "transition"], [["transition", "EP-2", "In Progress"]])

    def test_a_replayed_start_on_a_done_ticket_is_handled_and_never_moves_it(self) -> None:
        d = self.delivery({"start": ["In Progress"]})
        d.ticket("EP-2", status="Done")
        entry = d.entry("lane.assigned", "EP-2", lane="lane-1")
        d.lane_start("EP-2")
        self.published(d)
        self.published(d)
        self.assertEqual(d.outcomes(entry["id"]), ["handled", "comment"])
        self.assertEqual(d.status("EP-2"), "Done")
        self.assertFalse([c for c in d.calls() if c[0] == "transition"])
        [item] = d.needs_you()
        self.assertFalse(item["holding"])
        self.assertIn("EP-2: the move \"In Progress\" isn't offered from Done", item["text"])

    def test_the_first_run_over_a_host_mode_record_skips_through_journal_through(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        posted = d.entry("candidate.handed", "EP-2")
        after = d.entry("candidate.merged", "EP-2")
        (d.state_dir / "published.json").write_text(json.dumps(
            {"version": 7, "journalThrough": posted["id"], "at": stamp(d.clock + 5)}))
        self.published(d)
        self.published(d)
        [line] = d.lines(posted["id"])
        self.assertEqual((line["outcome"], line.get("final"), line["reason"], line["writer"], line["through"]),
                         ("skip", True, "published before the tracker publisher", "publisher", posted["id"]))
        self.assertEqual(d.outcomes(after["id"]), ["comment"])
        [text] = d.comments("EP-2")
        self.assertIn(f"journal entry {after['id']} ", text)
        self.assertEqual(self.marked(d, "EP-2"), [tp.marker(EPIC, d.init(), after["id"], "comment")])
        self.assertEqual(d.lines(1)[0]["outcome"], "skip", "the record's own start is skipped as published too")

    def test_an_earlier_records_or_unreadable_published_file_is_never_taken_for_this_ones(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        entry = d.entry("candidate.handed", "EP-2")
        path = d.state_dir / "published.json"
        path.write_text("{not json")
        code, out = d.publish()
        self.assertEqual(code, 1, out)
        self.assertIn("published.json is malformed", out)
        self.assertEqual(d.ledger(), [], "nothing is seeded or posted from a file that can't be read")
        path.write_text(json.dumps({"version": 9, "journalThrough": 50, "at": stamp(-100)}))
        self.published(d)
        self.assertEqual(d.outcomes(entry["id"]), ["comment"], "acknowledged before this record began")

    def test_an_ack_at_the_records_first_moment_counts_and_a_malformed_through_stops_the_run(self) -> None:
        d = self.delivery()
        d.ticket("EP-2")
        posted = d.entry("candidate.handed", "EP-2")
        path = d.state_dir / "published.json"
        for through in (True, -1, "2"):
            with self.subTest(through=through):
                path.write_text(json.dumps({"version": 1, "journalThrough": through, "at": stamp(d.clock)}))
                code, out = d.publish()
                self.assertEqual(code, 1, out)
                self.assertIn("published.json is malformed", out)
                self.assertEqual(d.ledger(), [])
        path.write_text(json.dumps({"version": 1, "journalThrough": posted["id"], "at": d.journal[0]["at"]}))
        self.published(d)
        self.assertEqual(d.lines(posted["id"])[0]["reason"], "published before the tracker publisher")

    def test_only_the_first_run_seeds_and_a_later_ack_covers_nothing(self) -> None:
        d = self.delivery({"start": ["In Progress"]})
        d.ticket("EP-2")
        posted = d.entry("candidate.handed", "EP-2")
        path = d.state_dir / "published.json"
        path.write_text(json.dumps({"version": 3, "journalThrough": posted["id"], "at": stamp(d.clock + 1)}))
        self.published(d)
        self.assertEqual(d.lines(posted["id"])[0]["reason"], "published before the tracker publisher")
        # A host publisher beside it acknowledges past a story still waiting for its start, and past an entry a
        # transient failure held back: neither is taken for one it posted.
        assigned = d.entry("lane.assigned", "EP-2", lane="lane-1")
        held = d.entry("lease.granted", "EP-2")
        self.inject(d, "Comments", status=503, ticket="EP-2")
        self.assertEqual(d.publish()[0], 1)
        path.write_text(json.dumps({"version": 9, "journalThrough": held["id"], "at": stamp(d.clock + 1)}))
        self.published(d)
        d.lane_start("EP-2")
        self.published(d)
        self.assertEqual(d.outcomes(assigned["id"]), ["transition", "comment"])
        self.assertEqual(d.outcomes(held["id"]), ["comment"])
        self.assertEqual(d.status("EP-2"), "In Progress")
        self.assertFalse([line for line in d.ledger() if line["journal"] in (assigned["id"], held["id"])
                          and line.get("reason") == "published before the tracker publisher"])

    def test_a_record_the_publisher_began_is_never_seeded_by_a_later_ack(self) -> None:
        d = self.delivery({"start": ["In Progress"]})
        d.ticket("EP-2")
        handed = d.entry("candidate.handed", "EP-2")
        self.published(d)
        self.assertEqual(d.outcomes(handed["id"]), ["comment"])
        assigned = d.entry("lane.assigned", "EP-2", lane="lane-1")
        held = d.entry("lease.granted", "EP-2")
        self.inject(d, "Comments", status=503, ticket="EP-2")
        self.assertEqual(d.publish()[0], 1)
        self.assertEqual((d.lines(assigned["id"]), d.lines(held["id"])), ([], []), "one waits, one is held back")
        (d.state_dir / "published.json").write_text(json.dumps(
            {"version": 6, "journalThrough": held["id"], "at": stamp(d.clock + 1)}))
        self.published(d)
        d.lane_start("EP-2")
        self.published(d)
        self.assertEqual(d.outcomes(held["id"]), ["comment"])
        self.assertEqual(d.outcomes(assigned["id"]), ["transition", "comment"])
        self.assertEqual(d.status("EP-2"), "In Progress")
        self.assertFalse([line for line in d.ledger() if line.get("reason") == "published before the tracker publisher"])

    def test_a_command_line_before_the_first_run_doesnt_end_the_seeding_and_a_cut_seeding_finishes(self) -> None:
        for case in ("a lane command's line first", "a seeding cut short"):
            with self.subTest(case):
                d = self.delivery()
                d.ticket("EP-2")
                first = d.entry("candidate.handed", "EP-2")
                second = d.entry("candidate.stopped", "EP-2")
                after = d.entry("candidate.merged", "EP-2")
                (d.state_dir / "published.json").write_text(json.dumps(
                    {"version": 4, "journalThrough": second["id"], "at": stamp(d.clock + 1)}))
                if case == "a seeding cut short":
                    # A real seeding run, cut back to its first line, as a run killed after that line leaves it.
                    self.published(d)
                    ledger = d.state_dir / tp.LEDGER
                    ledger.write_text(ledger.read_text().splitlines(keepends=True)[0])
                    self.assertEqual([(line["journal"], line["writer"], line["through"]) for line in d.ledger()],
                                     [(1, "publisher", second["id"])])
                    with d.backend.edit() as store:
                        store["issues"]["EP-2"]["comments"] = []
                    # The ack the cut run read is the one it finishes with, whatever the file says now.
                    (d.state_dir / "published.json").write_text(json.dumps(
                        {"version": 5, "journalThrough": after["id"], "at": stamp(d.clock + 1)}))
                else:
                    lane = d.entry("candidate.handed", "EP-2")
                    d.command_line(lane, action="comment")
                self.published(d)
                for entry in (first, second):
                    self.assertEqual([(line["outcome"], line.get("reason")) for line in d.lines(entry["id"])],
                                     [("skip", "published before the tracker publisher")], entry)
                self.assertEqual(d.outcomes(after["id"]), ["comment"])
                self.assertEqual(len(d.comments("EP-2")), 1, "only the entry after journalThrough is posted")

    def test_no_output_log_or_ledger_line_carries_the_key(self) -> None:
        d = self.delivery({"start": ["In Progress"]})
        d.ticket("EP-2")
        d.entry("lane.assigned", "EP-2", lane="lane-1")
        d.lane_start("EP-2")
        d.entry("candidate.handed", "EP-2")
        self.inject(d, "CommentCreate", code="RATELIMITED", ticket="EP-2")
        outputs = [d.publish()[1], d.publish()[1]]
        d.entry("candidate.stopped", "EP-2")
        with d.backend.edit() as store:
            store["token"] = "lin_api_rotatedKey"
        outputs.append(d.publish()[1])
        files = [path.read_text(errors="replace") for path in d.root.rglob("*") if path.is_file()]
        self.assertTrue(any("tracker-published" in str(p) for p in d.root.rglob("*")))
        self.assertFalse([text for text in outputs + files if LINEAR_TOKEN in text])
        self.assertFalse([item for item in d.needs_you() if LINEAR_TOKEN in item["text"]])

    def test_a_move_already_made_is_skipped_with_no_needs_you_item_for_both_adapters(self) -> None:
        rows = [(JiraBackend, {"lead": {"candidate.merged": ["Complete"]}, "targets": {"Complete": "Done"}}),
                (LinearBackend, {"lead": {"candidate.merged": ["Done"]}})]
        for backend, transitions in rows:
            with self.subTest(backend=backend.name):
                d = self.delivery(transitions, backend)
                d.ticket("EP-2", status="Done")
                entry = d.entry("candidate.merged", "EP-2")
                self.published(d)
                self.published(d)
                lines = d.lines(entry["id"])
                self.assertEqual([line["outcome"] for line in lines], ["skip", "comment"])
                self.assertEqual((lines[0]["status"], lines[0]["reason"]), ("Done", "already Done: made by someone else"))
                [text] = d.comments("EP-2")
                self.assertIn("already made by someone else", text)
                self.assertEqual(d.status("EP-2"), "Done")
                self.assertFalse([call for call in d.calls() if call[0] == "transition"])
                self.assertEqual(d.needs_you(), [], "a move someone else made is nothing to do")


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class LinearSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="tracker-linear-settings-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def binding(self, *flags: str, publishers: list | None = None) -> dict:
        return {"state": {"publishers": publishers or [], "trackerSnapshot": {"argv": [
            "python3", "snapshot.py", "--kind", "linear", "--parent", "{parent}", *flags]}}}

    def test_the_linear_adapter_gives_the_publisher_with_the_snapshots_token(self) -> None:
        publisher = [tp.publisher_entry(".agent-skills/current/skills/run-delivery/scripts/tracker_publisher.py")]
        conf = tp.settings(self.tmp, {"tracker": {"adapter": "linear"}},
                           self.binding("--token-env", "FX_LINEAR", publishers=publisher))
        self.assertEqual((conf["mode"], conf["adapter"], conf["problems"]),
                         ("publisher", {"name": "linear", "site": None, "tokenEnv": "FX_LINEAR"}, []))
        self.assertIsNone(tp.refusal(conf))
        self.assertIn("no tracker publisher", tp.refusal(tp.settings(
            self.tmp, {"tracker": {"adapter": "linear"}}, self.binding("--token-env", "FX_LINEAR"))))
        bare = tp.settings(self.tmp, {"tracker": {"adapter": "linear"}}, {"state": {"publishers": publisher}})
        self.assertEqual(bare["adapter"]["tokenEnv"], "LINEAR_API_KEY")
        jira = {"state": {"publishers": publisher, "trackerSnapshot": {"argv": [
            "snapshot.py", "--kind", "jira", "--site", "https://t.test", "--token-env", "JIRA_X"]}}}
        self.assertEqual(tp.settings(self.tmp, {"tracker": {"adapter": "linear"}}, jira)["adapter"]["tokenEnv"],
                         "LINEAR_API_KEY", "a Jira snapshot's token never goes to Linear")
        named = tp.settings(self.tmp, {"tracker": {"adapter": "linear", "tokenEnv": "OWN"}}, self.binding("--token-env", "X"))
        self.assertEqual(named["adapter"]["tokenEnv"], "OWN")
        adapter = tp.Adapter(conf, self.tmp)
        self.assertEqual(adapter.prefix[2:], [str(LINEAR_ADAPTER), "--token-env", "FX_LINEAR"])

    def test_a_linear_snapshot_with_no_adapter_named_implies_the_linear_adapter(self) -> None:
        publisher = [tp.publisher_entry(".agent-skills/current/skills/run-delivery/scripts/tracker_publisher.py")]
        conf = tp.settings(self.tmp, {}, self.binding("--token-env", "FX_LINEAR", "--site", "http://127.0.0.1:9",
                                                     publishers=publisher))
        self.assertEqual((conf["mode"], conf["adapter"]),
                         ("publisher", {"name": "linear", "site": "http://127.0.0.1:9", "tokenEnv": "FX_LINEAR"}))
        self.assertIsNone(tp.refusal(conf))
        self.assertIn("no tracker publisher", tp.refusal(tp.settings(self.tmp, {}, self.binding("--token-env", "FX_LINEAR"))))
        self.assertIn("isn't one run-delivery ships (jira, linear)",
                      tp.refusal(tp.settings(self.tmp, {"tracker": {"adapter": "trello"}}, {})))


class LinearWordingTests(unittest.TestCase):
    """Decision 1: the claim that Linear is reachable only through the host is withdrawn from every file the
    run-delivery and linear profiles ship, and linear-tracker-adapter's own MCP-only rule stays word for word."""

    WITHDRAWN = ("reachable only through the host", "only through the host's connector", "host-only tracker",
                 "by this corpus's rule", "by this corpus's own rule", "linear needs a host publisher",
                 "linear is reachable only", "linear, by this corpus")

    def shipped(self) -> dict[str, str]:
        files = {}
        for profile in ("run-delivery", "linear"):
            for rel in json.loads((ROOT / f"profiles/{profile}.json").read_text(encoding="utf-8"))["expectedFiles"]:
                path = ROOT / rel
                if path.suffix in (".md", ".py", ".json", ".yaml", ".html", ".js"):
                    files[rel] = " ".join(path.read_text(encoding="utf-8").split()).casefold()
        files["catalog.json"] = " ".join((ROOT / "catalog.json").read_text(encoding="utf-8").split()).casefold()
        return files

    def test_the_withdrawn_claim_is_absent_from_every_shipped_file(self) -> None:
        files = self.shipped()
        self.assertIn("skills/run-delivery/adapters/tracker_linear.py", files)
        found = {rel: [phrase for phrase in self.WITHDRAWN if phrase in text] for rel, text in files.items()}
        self.assertEqual({rel: hits for rel, hits in found.items() if hits}, {})

    def test_the_linear_skills_mcp_only_rule_stays(self) -> None:
        skill = " ".join((ROOT / "skills/linear-tracker-adapter/SKILL.md").read_text(encoding="utf-8").split())
        self.assertIn("Use only the host's native Linear MCP capability. The adapter contract's `transportBoundary` is "
                      "exhaustive; no other provider access path is allowed.", skill)
        contract = json.loads((ROOT / "skills/linear-tracker-adapter/references/adapter-contract.json").read_text())
        self.assertIn("transportBoundary", contract)
        self.assertEqual(set(contract["transportBoundary"]["forbiddenActionMarkers"]),
                         {"direct-linear-api", "http-client-or-sdk", "command-downloader", "subprocess-or-shell-bridge",
                          "oauth-flow", "credential-token-env", "fallback-transport"})


class CarriedCheckUpdateTests(unittest.TestCase):
    def test_a_carried_check_posts_nothing_as_a_reused_one_posts_nothing(self) -> None:
        # The candidate's ticket already says it is being checked; what was carried shows in the record and the views.
        self.assertIn("check.carried", tp.kind_updates())
        self.assertIsNone(tp.kind_updates()["check.carried"])
        self.assertIsNone(tp.kind_updates()["check.reused"])


class StubAdapter:
    """A tracker that takes every comment, in this process: what was posted on which ticket, and its body."""

    def __init__(self) -> None:
        self.limits: dict[str, int] = {}
        self.posted: list[tuple[str, str]] = []

    def markers(self, ticket: str) -> set[str]:
        return set()

    def status(self, ticket: str) -> dict:
        return {}

    def call(self, *args: str) -> dict:
        ticket = args[args.index("--ticket") + 1]
        self.posted.append((ticket, Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")))
        return {}


class RegistryUpdateTests(unittest.TestCase):
    """Where an entry posts, under what heading and in what words, all come from the registry of kinds, read through
    the path a test may point at a copy: the publisher keeps no table of its own."""

    MERGED = {"kind": "candidate.merged", "subject": "EP-2", "lane": "lane-1", "data": {"head": "a" * 40}}
    STOPPED = {"kind": "candidate.stopped", "subject": "EP-2", "lane": None,
               "data": {"reason": "check_failed", "detail": "unit failed"}}

    def posted(self, *entries: dict) -> list[tuple[str, str]]:
        """What one publisher run posts for these entries, each a journal entry of a record under epic EP-1."""
        folder = Path(tempfile.mkdtemp(prefix="registry-updates-"))
        self.addCleanup(shutil.rmtree, folder, True)
        (folder / "state").mkdir()
        journal = [{"id": number, "at": f"2026-01-01T00:00:{number:02d}Z", **entry}
                   for number, entry in enumerate(entries, start=1)]
        doc = {"state": {"meta": {"trackerParent": "EP-1"}, "queue": [], "planned": [STORY_EP2]}, "journal": journal}
        adapter = StubAdapter()
        publisher = tp.Publisher(doc, folder / "state", {"transitions": {}}, adapter, "EP-1", folder / "flow-log")
        for entry in publisher.journal:
            publisher.publish(entry)
        return adapter.posted

    def planted(self, change) -> Path:
        """A copy of the registry with `change` made to its kinds, which the publisher reads in its place."""
        registry = json.loads(tp.journal_words.REGISTRY_FILE.read_text(encoding="utf-8"))
        change(registry["kinds"])
        path = Path(tempfile.mkdtemp(prefix="planted-registry-")) / "journal-kinds.json"
        self.addCleanup(shutil.rmtree, path.parent, True)
        path.write_text(json.dumps(registry), encoding="utf-8")
        return path

    def test_a_landing_and_a_stop_post_under_the_registrys_heading_in_its_words(self) -> None:
        [(merged_on, merged), (stopped_on, stopped)] = self.posted(self.MERGED, self.STOPPED)
        self.assertEqual((merged_on, stopped_on), ("EP-2", "EP-2"))
        self.assertTrue(merged.startswith(f"Merged (lane-1): EP-2 landed\n\nAt {'a' * 7}"), merged)
        self.assertTrue(stopped.startswith("Stopped: EP-2 was stopped\n\nunit failed"), stopped)

        def changed(kinds: dict) -> None:
            kinds["candidate.merged"]["tracker"]["heading"] = "Landed, by the copy"
            kinds["candidate.merged"]["words"]["head"] = {"by": "acceptanceSkipped", "cases": {}, "otherwise": "{subject} is in"}
            kinds["candidate.stopped"]["tracker"]["heading"] = "Halted, by the copy"
            kinds["candidate.stopped"]["words"]["line"] = "Because: {detail}"
        with mock.patch.object(tp.journal_words, "REGISTRY_FILE", self.planted(changed)):
            [(_, merged), (_, stopped)] = self.posted(self.MERGED, self.STOPPED)
        self.assertTrue(merged.startswith(f"Landed, by the copy (lane-1): EP-2 is in\n\nAt {'a' * 7}"), merged)
        self.assertTrue(stopped.startswith("Halted, by the copy: EP-2 was stopped\n\nBecause: unit failed"), stopped)

    def test_lead_block_and_lead_decide_say_where_an_update_about_a_subject_outside_the_record_goes(self) -> None:
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec = importlib.util.spec_from_file_location("run_delivery_where_it_posts", SCRIPTS / "run_delivery.py")
            rd = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(rd)
        finally:
            sys.dont_write_bytecode = previous
        state = {"meta": {"trackerParent": EPIC}, "planned": [STORY_EP2], "queue": []}
        said = lambda kind, subject, shown: (mock.patch.object(rd, "load_state", return_value={"state": shown}).start(),
                                             rd.where_it_posts(kind, subject))[1]
        self.addCleanup(mock.patch.stopall)
        # A story of the record, the epic, or no subject: nothing more is said.
        for subject in ("EP-2", EPIC, None):
            with self.subTest(subject=subject):
                self.assertIsNone(said("blocker.recorded", subject, state))
        self.assertEqual(said("decision.recorded", "main-pr", state),
                         f"main-pr isn't a ticket of this delivery: its tracker update posts on the epic {EPIC}, naming it")
        self.assertEqual(said("blocker.recorded", "main-pr", {**state, "meta": {}}),
                         "main-pr isn't a ticket of this delivery, and the record names no epic: no tracker update "
                         "posts for it")

    def test_each_destination_posts_where_the_registry_says_and_a_kind_with_none_posts_nothing(self) -> None:
        broken = {"kind": "base.broken", "subject": "EP-2", "lane": None, "data": {"source": "lead", "detail": "red"}}
        blocked = {"kind": "blocker.recorded", "subject": "EP-2", "lane": None, "data": {"text": "the API is down"}}
        started = {"kind": "check.started", "subject": "EP-2", "lane": None, "data": {}}
        # A person's decision, with its facts and no mark, posts as any entry does, on its story or the epic.
        decided = {"kind": "decision.recorded", "subject": "EP-2", "lane": None, "data": {"text": "Ship it", "why": "ready"}}
        posted = self.posted(self.MERGED, broken, blocked, {**blocked, "subject": None}, started, decided,
                             {**decided, "subject": None})
        self.assertEqual([(ticket, body.split(":")[0]) for ticket, body in posted],
                         [("EP-2", "Merged (lane-1)"), ("EP-1", "The delivery base is broken; the queue is stopped"),
                          ("EP-2", "Blocked"), ("EP-1", "Blocked"), ("EP-2", "Decision"), ("EP-1", "Decision")])
        # With the copy moving the stop from its ticket to nowhere, its post stops; the landing's still goes.
        def unposted(kinds: dict) -> None:
            kinds["candidate.stopped"]["tracker"] = None
        with mock.patch.object(tp.journal_words, "REGISTRY_FILE", self.planted(unposted)):
            self.assertEqual([ticket for ticket, _ in self.posted(self.MERGED, self.STOPPED)], ["EP-2"])


@unittest.skipIf(os.name == "nt", POSIX_ONLY)
class PlanApprovalJournalTests(unittest.TestCase):
    """With `transitions.refine` set, the plan's approval journals one story.approved per story: at lead-init in plan
    order, and after each later story.added, at lead-plan change and at the registration lead-brief shares. Without it,
    none."""

    @classmethod
    def setUpClass(cls) -> None:
        from tests import test_run_delivery as harness
        cls.harness = harness
        for name, value in vars(harness.installed_release()).items():
            setattr(cls, name, value)

    def fixture(self, refine: list[str] | None, review: bool = True):
        h = self.harness
        fx = h.Fixture(self.generation, self.receipt)
        self.addCleanup(fx.close)
        m = fx.main
        path = h.plan_delivery(fx)
        if review:
            (m / "docs/plan.review.json").write_text("{}\n")  # the plan's review record, beside it
        if refine is not None:
            conf = json.loads((m / ".agents/run-delivery.json").read_text())
            conf["tracker"]["transitions"] = {"refine": refine, "targets": {refine[-1]: "Groomed"}}
            (m / ".agents/run-delivery.json").write_text(json.dumps(conf, indent=2))
        h.commit(m, "FX-1: the review record and the tracker's refine moves")
        h.sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        return fx, path

    def journal(self, fx) -> list[dict]:
        return json.loads(self.harness.sh(sys.executable, "-B", fx.release / "skills/orchestrate-work/scripts/delivery_state.py",
                                          "--dir", fx.tmp / "record", "show").stdout)["journal"]

    def added_later(self, fx, path) -> list[tuple[str, str]]:
        """A story added with lead-plan change, then one added to the delivery file and registered by lead-brief: the
        kinds and subjects each journals."""
        h, m = self.harness, fx.main
        before = len(self.journal(fx))
        code, out = fx.flow("lead-plan", "change", "--kind", "added", "--subjects", "FX-4", "--title", "Thing four",
                            "--text", "Thing four works", "--why", "A lane found the gap.", "--lane", "lane-1", cwd=m)
        self.assertEqual(code, 0, out)
        h.add_story(fx, path, "FX-5", why="The operator asked for it.")
        code, out = fx.flow("lead-brief", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn("registered FX-5", out)
        return [(e["kind"], e["subject"]) for e in self.journal(fx)[before:] if e["kind"].startswith("story.")]

    def test_each_story_is_approved_at_init_in_plan_order_and_each_added_story_after_its_addition(self) -> None:
        fx, path = self.fixture(["Groom"])
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        journal = self.journal(fx)
        # Then each story lead-init seeds on a lane is assigned it, after every approval, so its start follows them.
        self.assertEqual([(e["kind"], e["subject"]) for e in journal[:5]],
                         [("record.started", None), ("story.approved", "FX-2"), ("story.approved", "FX-3"),
                          ("lane.assigned", "FX-2"), ("lane.assigned", "FX-3")])
        self.assertEqual(journal[1]["data"], {"title": "Thing one", "plan": "docs/plan.md",
                                              "review": "docs/plan.review.json"})
        self.assertEqual(self.added_later(fx, path), [("story.added", "FX-4"), ("story.approved", "FX-4"),
                                                      ("story.added", "FX-5"), ("story.approved", "FX-5")])
        approvals = [e for e in self.journal(fx) if e["kind"] == "story.approved"]
        self.assertEqual([e["data"]["title"] for e in approvals[2:]], ["Thing four", "Thing FX-5"])

    def test_lead_init_and_doctor_before_it_say_what_the_approval_will_do_to_each_story(self) -> None:
        # With no review record beside the plan, the approval names none.
        fx, path = self.fixture(["Groom"], review=False)
        h, m = self.harness, fx.main
        snapshot = fx.tmp / "record/snapshots/tracker.json"
        snapshot.parent.mkdir(parents=True)
        snapshot.write_text(json.dumps({"schemaVersion": "work-snapshot/1", "source": "tracker",
                                        "takenAt": "2026-11-19T10:00:00Z", "items": [
            {"subject": "FX-2", "state": "backlog", "status": "To Groom", "offeredTransitions": ["Groom"]},
            {"subject": "FX-3", "state": "backlog", "status": "Groomed", "offeredTransitions": ["Begin"]}]}))
        said = ['FX-2: the plan\'s approval will refine it ("Groom" from To Groom)', "FX-3: refined already (Groomed)"]
        bound = h.doctor_binding()
        bound["state"]["publishers"] = []
        (m / ".agents/orchestration.json").write_text(json.dumps(bound, indent=2))
        conf = json.loads((m / ".agents/run-delivery.json").read_text())
        del conf["gates"]  # The binding's fallback checks are the gates.
        conf["tracker"]["updates"] = "manual"  # bound to Jira's snapshot, with no publisher
        (m / ".agents/run-delivery.json").write_text(json.dumps(conf, indent=2))
        h.commit(m, "FX-1: bind the repository")
        h.sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        row = lambda: h.doctor_lines(fx.flow("doctor", "--delivery", "FX-1", "--offline", cwd=m)[1])["story readiness"]
        suffix = f"; at the plan's approval: {'; '.join(said)}"
        self.assertTrue(row()[1].endswith(suffix), row())  # with no start move
        conf["tracker"]["transitions"]["start"] = ["Begin"]
        (m / ".agents/run-delivery.json").write_text(json.dumps(conf, indent=2))
        h.commit(m, "FX-1: a start move too")
        h.sh("git", "push", "-q", "origin", "feature/FX-1", cwd=m)
        self.assertEqual(row(), ("ok", f"each of the 2 stories still planned is ready for its next start move{suffix}"))
        code, out = fx.flow("lead-init", cwd=m)
        self.assertEqual(code, 0, out)
        self.assertIn("".join(f"  refine: {line}\n" for line in said), out)
        self.assertEqual([e["data"] for e in self.journal(fx) if e["kind"] == "story.approved"],
                         [{"title": "Thing one", "plan": "docs/plan.md"}, {"title": "Thing two", "plan": "docs/plan.md"}])
        # Once the record started, the approval is journalled, and doctor no longer says what it will do, with start
        # moves or without them.
        self.assertNotIn("at the plan's approval", row()[1])
        del conf["tracker"]["transitions"]["start"]
        (m / ".agents/run-delivery.json").write_text(json.dumps(conf, indent=2))
        self.assertEqual(row(), ("ok", "lanes make no start move, so there is no readiness to check"))

    def test_without_refine_nothing_journals_a_plan_approval(self) -> None:
        fx, path = self.fixture(None)
        code, out = fx.flow("lead-init", cwd=fx.main)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.added_later(fx, path), [("story.added", "FX-4"), ("story.added", "FX-5")])
        self.assertNotIn("story.approved", [e["kind"] for e in self.journal(fx)])


class UnstartedAssignmentTests(unittest.TestCase):
    """Which running stories the supervisor's `starts` step journals a late `lane.assigned` for, read from a record
    and the flow log's starts in this process."""

    @classmethod
    def setUpClass(cls) -> None:
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec = importlib.util.spec_from_file_location("run_delivery_backfill", SCRIPTS / "run_delivery.py")
            cls.run_delivery = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.run_delivery)
        finally:
            sys.dont_write_bytecode = previous

    def unstarted(self, planned: list[dict], journal: list[dict], started: tuple = (), queue: tuple = ()) -> list[str]:
        tmp = Path(tempfile.mkdtemp(prefix="tracker-backfill-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        for key in started:
            tp.record_lane_start(tmp, "EP-1", key, "lane-1")
        c = types.SimpleNamespace(flow_log=tmp, delivery="EP-1", release=ROOT,
                                  stories={item["subject"]: {"title": item["subject"]} for item in planned},
                                  lane_of=lambda key, state=None: "lane-1")
        numbered = [{"id": number, "at": "2026-01-01T00:00:00Z", **entry} for number, entry in enumerate(journal, 1)]
        doc = {"state": {"planned": planned, "queue": list(queue)}, "journal": numbered}
        return [item["subject"] for item in self.run_delivery.unstarted_assignments(c, doc)]

    def test_only_a_running_story_with_no_assignment_round_in_flight_or_hold_is_backfilled(self) -> None:
        story = lambda key, stage="planned": {"subject": key, "lane": "lane-1", "stage": stage, "title": key}
        started = {"kind": "review.started", "subject": "EP-2", "data": {"round": 1, "head": "a" * 40,
                                                                         "lenses": ["lens.outcome-correctness"]}}
        rows = {
            "started by its lane": ([story("EP-2")], [], ("EP-2",), (), ["EP-2"]),
            "past planned with no start": ([story("EP-2", "building")], [], (), (), ["EP-2"]),
            "queued": ([story("EP-2", "building")], [], (), ({"subject": "EP-2", "stage": "pending"},), ["EP-2"]),
            "queued alone": ([], [], (), ({"subject": "EP-2", "lane": "lane-1", "stage": "pending"},), ["EP-2"]),
            "planned and never started": ([story("EP-2")], [], (), (), []),
            "assigned already": ([story("EP-2")], [{"kind": "lane.assigned", "lane": "lane-1", "subject": "EP-2",
                                                    "data": {"title": "EP-2"}}], ("EP-2",), (), []),
            "merged": ([story("EP-2", "building")], [], ("EP-2",), ({"subject": "EP-2", "stage": "merged"},), []),
            "settled": ([story("EP-2", "settled")], [], ("EP-2",), (), []),
            "a round in flight": ([story("EP-2", "building")], [started], ("EP-2",), (), []),
            "its round answered": ([story("EP-2", "building")], [started, {
                "kind": "review.round", "subject": "EP-2", "lane": "lane-1",
                "data": {"round": 1, "outcome": "aligned"}}], ("EP-2",), (), ["EP-2"]),
            "held": ([story("EP-2", "building")], [{"kind": "story.held", "subject": "EP-2",
                                                     "data": {"why": "waits"}}], ("EP-2",), (), []),
            "released": ([story("EP-2", "building")], [{"kind": "story.held", "subject": "EP-2", "data": {"why": "waits"}},
                                                       {"kind": "story.unheld", "subject": "EP-2", "data": {}}],
                         ("EP-2",), (), ["EP-2"]),
        }
        for name, (planned, journal, starts, queue, wanted) in rows.items():
            with self.subTest(name):
                self.assertEqual(self.unstarted(planned, journal, starts, queue), wanted)


class StartOwedTests(unittest.TestCase):
    """Whether a story's review move waits for its start to be posted: it does for an assignment with no ledger line,
    except one recorded late for a story with no start recorded, whose start move may never come."""

    setUpClass = classmethod(UnstartedAssignmentTests.setUpClass.__func__)  # run_delivery.py, loaded the same way

    def owed(self, backfilled: bool, started: bool, other: bool = False) -> bool:
        tmp = Path(tempfile.mkdtemp(prefix="tracker-owed-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "record").mkdir()
        if started:
            tp.record_lane_start(tmp / "flow-log", "EP-1", "EP-2", "lane-1")
        if other:
            tp.record_lane_start(tmp / "flow-log", "EP-1", "EP-3", "lane-2")
        journal = [{"id": 1, "kind": "record.started", "at": "2026-01-01T00:00:00Z", "data": {}},
                   {"id": 2, "kind": "lane.assigned", "lane": "lane-1", "subject": "EP-2", "at": "2026-01-01T00:00:01Z",
                    "data": {"title": "EP-2", **({"backfilled": True} if backfilled else {})}}]
        c = types.SimpleNamespace(state=tmp / "record", flow_log=tmp / "flow-log", delivery="EP-1")
        return self.run_delivery.start_owed(c, {"journal": journal}, "EP-2")

    def test_only_an_assignment_recorded_late_for_a_story_never_started_holds_nothing_back(self) -> None:
        for backfilled, started, wanted in ((False, False, True), (False, True, True), (True, True, True),
                                            (True, False, False)):
            with self.subTest(backfilled=backfilled, started=started):
                self.assertEqual(self.owed(backfilled, started), wanted)
        # Another story's start isn't this one's.
        self.assertFalse(self.owed(True, False, other=True))


class StartedBeforeLedgerTests(unittest.TestCase):
    """Whether lead-cleanup reads a story the resource ledger has no line for by its patterns: only when the lead
    assigned it a lane before the ledger's first line. lead-init's seed is no such assignment."""

    setUpClass = classmethod(UnstartedAssignmentTests.setUpClass.__func__)  # run_delivery.py, loaded the same way

    def test_a_story_lead_init_seeded_is_read_by_the_ledger_not_its_patterns(self) -> None:
        ledger = [{"resource": "branch", "name": "review/EP-1", "story": None, "at": "2026-01-01T00:00:05Z"}]
        assigned = lambda at, **data: {"kind": "lane.assigned", "lane": "lane-1", "subject": "EP-2", "at": at,
                                       "data": {"title": "EP-2", **data}}
        rows = {
            "assigned before the ledger": ([assigned("2026-01-01T00:00:01Z")], ledger, True),
            "assigned after it": ([assigned("2026-01-01T00:00:09Z")], ledger, False),
            "seeded before it": ([assigned("2026-01-01T00:00:01Z", seeded=True)], ledger, False),
            "seeded, then reassigned before it": ([assigned("2026-01-01T00:00:01Z", seeded=True),
                                                   assigned("2026-01-01T00:00:02Z")], ledger, True),
            "the ledger lists the story": ([assigned("2026-01-01T00:00:01Z")], [{**ledger[0], "story": "EP-2"}], False),
            "no ledger line": ([assigned("2026-01-01T00:00:01Z")], [], False),
        }
        for name, (journal, lines, wanted) in rows.items():
            with self.subTest(name), mock.patch.object(self.run_delivery, "load_state",
                                                        return_value={"journal": journal}):
                self.assertEqual(self.run_delivery.started_before_ledger("EP-2", lines), wanted)


class BackfilledStartTests(unittest.TestCase):
    """The publisher's start wait for a `lane.assigned` recorded late, for a story already running: any start recorded
    for it is its start, whenever it was recorded, and only what the journal holds after the entry skips it."""

    def decision(self, before: tuple = (), after: tuple = (), started: bool = False, planned: bool = True) -> str | None:
        tmp = Path(tempfile.mkdtemp(prefix="tracker-backfilled-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "record").mkdir()
        if started:
            tp.record_lane_start(tmp / "flow-log", "EP-1", "EP-2", "lane-1")  # now: long before the entry below
        entry = {"kind": "lane.assigned", "lane": "lane-1", "subject": "EP-2", "at": "2099-01-01T00:00:00Z",
                 "data": {"title": "EP-2", "backfilled": True}}
        story = lambda kind, data: {"kind": kind, "lane": "lane-1", "subject": "EP-2", "at": "2099-01-01T00:00:00Z",
                                    "data": data}
        journal = [{"kind": "record.started", "at": "2026-01-01T00:00:00Z", "data": {}},
                   *(story(kind, data) for kind, data in before), entry, *(story(kind, data) for kind, data in after)]
        journal = [{"id": number, **e} for number, e in enumerate(journal, 1)]
        doc = {"state": {"planned": [STORY_EP2] if planned else [], "queue": []}, "journal": journal}
        publisher = tp.Publisher(doc, tmp / "record", {"transitions": {}}, None, EPIC, tmp / "flow-log")
        return publisher.start_decision(next(e for e in journal if (e.get("data") or {}).get("backfilled")))

    def test_any_start_starts_it_and_only_what_follows_the_entry_skips_it(self) -> None:
        handed = ("candidate.handed", {"head": "a" * 40, "checks": []})
        rows = {
            "a start recorded before it": ({"started": True}, None),
            "a hand-off before it, and a start": ({"before": (handed,), "started": True}, None),
            "reassigned after it": ({"after": (("lane.assigned", {"title": "EP-2"}),), "started": True},
                                    "reassigned before it started"),
            "handed off after it, with no start": ({"after": (handed,)},
                                                    "start never recorded: the story was handed off or merged first"),
            "no start, still in the record": ({}, "wait"),
            "no start, gone from the record": ({"planned": False}, "removed before it started"),
        }
        for name, (given, wanted) in rows.items():
            with self.subTest(name):
                self.assertEqual(self.decision(**given), wanted)


class ReadinessWalkTests(unittest.TestCase):
    """Readiness walks the start moves as the publisher's `move` does: a move whose target is the item's status is
    made, and the story is ready when the item offers the first move not yet made. The tracker's own names here are
    made up; nothing in the tooling knows them."""

    TARGETS = {"Groom": "Groomed"}

    @classmethod
    def setUpClass(cls) -> None:
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec = importlib.util.spec_from_file_location("run_delivery_readiness", SCRIPTS / "run_delivery.py")
            cls.run_delivery = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.run_delivery)
            views = ROOT / "skills/delivery-views/scripts"
            spec = importlib.util.spec_from_file_location("snapshot_readiness", views / "snapshot.py")
            cls.snapshot = importlib.util.module_from_spec(spec)
            # The reader imports its own helpers, and its dataclasses look the module up by name.
            with mock.patch.object(sys, "path", [str(views), *sys.path]), \
                    mock.patch.dict(sys.modules, {"snapshot_readiness": cls.snapshot}):
                spec.loader.exec_module(cls.snapshot)
        finally:
            sys.dont_write_bytecode = previous

    def readiness(self, item: dict | None, start: list[str], targets: dict | None = None,
                  refine: list[str] | None = None, read=None) -> tuple[str, str | None]:
        transitions = {"start": start, **({"targets": targets} if targets is not None else {}),
                       **({"refine": refine} if refine is not None else {})}
        items = None if item is None else {"FX-3": {"subject": "FX-3", "title": "Three", **item}}
        rd = self.run_delivery
        with mock.patch.object(rd, "tracker_conf", lambda c: {"transitions": transitions}), \
                mock.patch.object(rd, "tracker_snapshot_items", lambda c: items):
            return (read or rd.story_readiness)(object(), "FX-3")

    def refine_outcome(self, item: dict | None, refine: list[str], targets: dict) -> str | None:
        return self.readiness(item, ["Begin"], targets, refine, read=self.run_delivery.refine_outcome)

    def test_under_one_refine_move_an_item_the_approval_can_refine_or_already_refined_is_ready(self) -> None:
        refine, targets = ["Groom"], {"Groom": "Groomed"}
        ready = lambda item: self.assertEqual(self.readiness(item, ["Begin"], targets, refine), ("ready", None))
        ready({"state": "backlog", "status": "Backlog", "offeredTransitions": ["Groom"]})
        ready({"state": "backlog", "status": "Groomed", "offeredTransitions": ["Begin"]})
        ready({"state": "backlog", "status": "Backlog"})  # a tracker that restricts no move
        self.refused(self.readiness({"state": "backlog", "status": "Backlog", "offeredTransitions": []},
                                    ["Begin"], targets, refine), "Backlog", "Groom")
        # Refined, the item goes on to its start moves.
        self.refused(self.readiness({"state": "backlog", "status": "Groomed", "offeredTransitions": []},
                                    ["Begin"], targets, refine), "Groomed", "Begin")

    def test_under_refine_an_item_offering_its_next_start_move_is_ready_as_the_publisher_would_start_it(self) -> None:
        # The approval leaves an item its refine move isn't offered from to people, and the start then moves it.
        refine, targets = ["Groom"], {"Groom": "Groomed", "Ready": "Ready for dev"}
        for item, start in (({"state": "backlog", "status": "Ready for dev", "offeredTransitions": ["Begin"]},
                             ["Ready", "Begin"]),
                            ({"state": "backlog", "status": "Backlog", "offeredTransitions": ["Begin"]}, ["Begin"])):
            with self.subTest(status=item["status"]):
                self.assertEqual(self.readiness(item, start, targets, refine), ("ready", None))

    def test_under_two_refine_moves_the_first_not_yet_made_must_be_offered(self) -> None:
        refine, targets = ["Triage", "Groom"], {"Triage": "Triaged", "Groom": "Groomed"}
        self.assertEqual(self.readiness({"state": "backlog", "status": "Triaged", "offeredTransitions": ["Groom"]},
                                        ["Begin"], targets, refine), ("ready", None))
        self.refused(self.readiness({"state": "backlog", "status": "Backlog", "offeredTransitions": ["Groom"]},
                                    ["Begin"], targets, refine), "Backlog", "Triage")

    def test_the_refine_outcome_says_what_the_plans_approval_will_do(self) -> None:
        refine, targets = ["Triage", "Groom"], {"Triage": "Triaged", "Groom": "Groomed"}
        said = lambda item: self.refine_outcome(item, refine, targets)
        self.assertEqual(said({"state": "backlog", "status": "New", "offeredTransitions": ["Triage"]}),
                         'FX-3: the plan\'s approval will refine it ("Triage" from New)')
        self.assertEqual(said({"state": "backlog", "status": "Triaged", "offeredTransitions": []}),
                         'FX-3: the plan\'s approval can\'t refine it: "Groom" isn\'t offered from Triaged')
        self.assertEqual(said({"state": "backlog", "status": "Groomed", "offeredTransitions": []}),
                         "FX-3: refined already (Groomed)")
        self.assertEqual(said({"state": "started", "status": "In Progress", "offeredTransitions": ["Stop"]}),
                         'FX-3: the plan\'s approval can\'t refine it: "Triage" isn\'t offered from In Progress')
        self.assertEqual(said({"state": "backlog", "status": "Todo"}),
                         'FX-3: the plan\'s approval will refine it ("Triage" from Todo)')
        for item in (None, {"state": "backlog"}):
            self.assertEqual(said(item), "FX-3: whether the plan's approval refines it wasn't checked: the tracker "
                                         "snapshot doesn't say")
        self.assertIsNone(self.refine_outcome({"state": "backlog", "status": "New"}, [], targets))

    def linear_item(self, state_type: str, name: str) -> dict:
        """The item `snapshot.py`'s Linear reader builds from a faked GraphQL answer for one child."""
        node = {"identifier": "FX-3", "createdAt": "2026-11-01T09:00:00.000Z", "title": "Three", "description": "",
                "state": {"type": state_type, "name": name}, "inverseRelations": {"nodes": []}}
        page = {"data": {"issue": {"createdAt": "2026-11-01T08:00:00.000Z", "children": {
            "nodes": [node], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}
        sent = []

        def transport(method, url, headers, timeout, body=None):
            sent.append(json.loads(body))
            return self.snapshot.Response(200, {}, json.dumps(page).encode())

        code, out, err = self.snapshot.run(
            ["--kind", "linear", "--parent", "FX-1", "--token-env", "FX_LINEAR_KEY", "--now", "2026-11-01T10:00:00Z"],
            environ={"FX_LINEAR_KEY": "lin_api_fixture"}, transport=transport, clock=lambda: 0.0, sleep=lambda s: None,
            cwd=None)
        self.assertEqual((code, err), (0, ""))
        self.assertIn("state { type name }", sent[0]["query"])
        [item] = json.loads(out)["items"]
        self.assertEqual((item["status"], "offeredTransitions" in item), (name, False))
        return {key: value for key, value in item.items() if key not in ("subject", "title")}

    def refused(self, outcome: tuple[str, str | None], status: str, move: str) -> None:
        self.assertEqual(outcome, ("not-ready", f'FX-3 is in {status}: "{move}" isn\'t offered; refine it first'))

    def test_a_jira_item_already_at_the_first_moves_target_is_ready_when_it_offers_the_next(self) -> None:
        item = {"state": "backlog", "status": "Groomed", "offeredTransitions": ["Begin"]}
        self.assertEqual(self.readiness(item, ["Groom", "Begin"], self.TARGETS), ("ready", None))

    def test_a_linear_item_at_a_target_or_in_backlog_is_ready_since_linear_restricts_no_move(self) -> None:
        groomed = self.linear_item("unstarted", "Groomed")
        self.assertEqual(groomed["state"], "backlog")
        for start in (["Groom"], ["Groom", "Begin"]):
            with self.subTest(start=start):
                self.assertEqual(self.readiness(groomed, start, self.TARGETS), ("ready", None))
        backlog = self.linear_item("backlog", "Backlog")
        self.assertEqual(self.readiness(backlog, ["Groom", "Begin"], self.TARGETS), ("ready", None))

    def test_a_jira_item_read_without_its_transitions_is_not_checked(self) -> None:
        outcome = self.readiness({"state": "backlog"}, ["Groom", "Begin"], self.TARGETS)
        self.assertEqual(outcome, ("not-checked", "FX-3: readiness wasn't checked: the tracker snapshot doesn't list "
                                                  "its offered moves"))

    def test_backlog_items_are_ready_only_when_they_offer_the_first_move(self) -> None:
        start = ["Groom", "Begin"]
        self.assertEqual(self.readiness({"state": "backlog", "status": "Backlog", "offeredTransitions": ["Groom"]},
                                        start, self.TARGETS), ("ready", None))
        for offered in (["Begin"], []):
            with self.subTest(offered=offered):
                self.refused(self.readiness({"state": "backlog", "status": "Backlog", "offeredTransitions": offered},
                                            start, self.TARGETS), "Backlog", "Groom")

    def test_an_item_at_the_first_target_offering_nothing_names_the_next_move(self) -> None:
        self.refused(self.readiness({"state": "backlog", "status": "Groomed", "offeredTransitions": []},
                                    ["Groom", "Begin"], self.TARGETS), "Groomed", "Begin")

    def test_an_item_with_every_move_made_is_ready(self) -> None:
        self.assertEqual(self.readiness({"state": "backlog", "status": "Groomed", "offeredTransitions": []},
                                        ["Groom"], self.TARGETS), ("ready", None))

    def test_one_start_move_with_no_target_behaves_as_before_in_each_case(self) -> None:
        start = ["Begin"]
        for targets in (self.TARGETS, None):
            with self.subTest(targets=targets):
                ready = lambda item: self.assertEqual(self.readiness(item, start, targets), ("ready", None))
                ready({"state": "backlog", "status": "Groomed", "offeredTransitions": ["Begin"]})
                ready({"state": "backlog", "status": "Backlog", "offeredTransitions": ["Begin"]})
                ready({"state": "started", "status": "In Progress", "offeredTransitions": []})
                self.refused(self.readiness({"state": "backlog", "status": "Groomed", "offeredTransitions": []},
                                            start, targets), "Groomed", "Begin")
                self.refused(self.readiness({"state": "backlog", "status": "Backlog", "offeredTransitions": ["Groom"]},
                                            start, targets), "Backlog", "Begin")
                self.assertEqual(self.readiness({"state": "backlog"}, start, targets)[0], "not-checked")
                self.assertEqual(self.readiness(None, start, targets)[0], "not-checked")
                self.assertEqual(self.readiness({"state": "backlog"}, [], targets), ("ready", None))

    def test_an_item_at_the_last_moves_target_has_the_whole_start_made_as_the_publisher_reads_it(self) -> None:
        # The publisher's move skips every move when the last one's target is the ticket's status.
        targets = {"Groom": "Groomed", "Begin": "Ready"}
        self.assertEqual(self.readiness({"state": "backlog", "status": "Ready", "offeredTransitions": ["Start"]},
                                        ["Groom", "Begin"], targets), ("ready", None))

    def test_the_walk_passes_every_leading_move_already_made(self) -> None:
        targets = {"Groom": "Groomed", "Approve": "Groomed"}
        start = ["Groom", "Approve", "Begin"]
        self.assertEqual(self.readiness({"state": "backlog", "status": "Groomed", "offeredTransitions": ["Begin"]},
                                        start, targets), ("ready", None))
        self.refused(self.readiness({"state": "backlog", "status": "Groomed", "offeredTransitions": ["Approve"]},
                                    start, targets), "Groomed", "Begin")

    def test_a_status_named_by_a_target_never_skips_a_move_that_targets_another(self) -> None:
        # As the publisher's move: a move counts as made only when its own target is the item's status.
        targets = {"Groom": "Groomed", "Begin": "Begun"}
        self.refused(self.readiness({"state": "backlog", "status": "Groomed", "offeredTransitions": ["Close"]},
                                    ["Groom", "Begin"], targets), "Groomed", "Begin")
        self.refused(self.readiness({"state": "backlog", "status": "Elsewhere", "offeredTransitions": ["Begin"]},
                                    ["Groom", "Begin"], targets), "Elsewhere", "Groom")


if __name__ == "__main__":
    unittest.main()
