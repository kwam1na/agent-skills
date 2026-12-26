#!/usr/bin/env python3
"""Print a delivery's tracker or forge snapshot as one ``work-snapshot/1``.

    python3 -B snapshot.py --kind jira --site <https origin> --parent <key> --user-env <name> --token-env <name>
        [--canceled-statuses "Won't Do,Duplicate"] [--blocks-link Blocks]
        [--scope "component=Mobile App" ...] [--status-state "Ready for QA=completed" ...]
        [--state-dir <state directory>] [--check]
    python3 -B snapshot.py --kind bitbucket --workspace <w> --repo <r> --binding <path> --subject-pattern <regex>
        --token-env <name> [--user-env <name>] [--since <ISO time>] [--host bitbucket.org] [--ship-key <key> ...]
    python3 -B snapshot.py --kind linear --parent <identifier> --token-env <name>
    python3 -B snapshot.py --kind github --owner <o> --repo <r> --binding <path> --subject-pattern <regex>
        --token-env <name> [--since <ISO time>] [--host github.com] [--ship-key <key> ...]
    python3 -B snapshot.py --kind bitbucket|github ... --program <program.json> [--since <ISO time>]

Every kind also takes ``--timeout-seconds`` (one deadline for the whole run)
and ``--now`` (the snapshot's time, for tests). On success the snapshot is the
only stdout and the exit code is 0; on failure stdout is empty, the exit code is
non-zero, and stderr holds one line naming the cause. Credentials come only
from the named environment variables and are sent only to the provider's own
origin; neither a token nor its encoded form is ever printed.

A forge snapshot's items carry each pull request's `sourceBranch` and `destinationBranch` when the forge names them.
Given ship keys, it also keeps every ship pull request in full, in `ships`: each one whose source branch is
`ship/<KEY>` exactly or starts `ship/<KEY>-`, with that key, and the repository's `defaultBranch`. `--program` reads a
program hub's `delivery-program/1` instead of a record: its members' keys are the ship keys, its items are empty, and
the since time, unless `--since` gives one, is the earliest first journal entry of its members' live records and
archives. A member with no key gives neither, and a program with no keyed member asks the forge nothing. A program's
window only grows, so only its ship pull requests are read and count toward the cap, and
`--ship-key` is refused beside `--program`. `release_of` reads an epic's release state from the ships, and
`releases_of` each key's, by key.

The forge kinds (`bitbucket`, `github`) take the machine's forge budget for the account their `--token-env` token is
(orchestrate-work's `forge_budget.py`), as snapshot calls: each request waits for admission within the run's
deadline and reports its answer's status and `x-ratelimit-*` headers, and a 429 waits for the budget's backoff rather
than its own `Retry-After`. A budget that stays held past the deadline fails the snapshot naming it. The tracker kinds
take no budget.

The forge kinds also keep each successful GET answer in the machine's forge answer cache, beside the budget, for
``--cache-seconds`` (default 60, at most 600): a read within that age is served from the cache with no call and no
budget, so the deliveries reading one repository share each listing page. ``--cache-seconds 0`` reads the forge and
keeps what it read. Every kind accepts the option; the tracker kinds keep nothing. A Bitbucket listing's query starts
at its since time's UTC day, so deliveries begun on the same day ask the same address, and each still keeps only the
pull requests made since its own since time.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import base64
import datetime
import email.utils
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from views_common import ConfigError, repository_root
import program as program_model

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "orchestrate-work" / "scripts"))
import forge_budget  # noqa: E402


MAX_ITEMS = 500
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_RETRIES = 2
# How many pages of a site-wide list, such as its labels, doctor's check reads before it gives up.
MAX_LIST_PAGES = 20
DEFAULT_TIMEOUT_SECONDS = 25
SUMMARY_LIMIT = 1000
COMMIT = re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$")
SHORT_HASH = re.compile(r"^[0-9a-f]{4,64}$")
JIRA_KEY = re.compile(r"^[A-Z][A-Z0-9_]*-[0-9]+$")
TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")


class Failure(Exception):
    """A refusal written never to hold a credential; its text is the stderr line."""


def _shown(value: object) -> str:
    """A provider value as a refusal quotes it: escaped, so it stays on one line. The line is capped
    only after redaction, so a cut never leaves part of a credential unmatched."""
    return repr(value)


@dataclass(frozen=True)
class Response:
    status: int
    headers: dict
    body: bytes


# method, url, headers, timeout and an optional body.
Transport = Callable[..., Response]


def _origin(url: str) -> tuple[str, str, int]:
    parts = urllib.parse.urlsplit(url)
    return parts.scheme, (parts.hostname or "").lower(), parts.port or (443 if parts.scheme == "https" else 80)


class Client:
    """JSON over HTTPS to one origin, within one deadline, retrying only what may pass on a retry."""

    def __init__(self, base: str, authorization: str, transport: Transport, deadline: float,
                 clock: Callable[[], float], sleep: Callable[[float], None], headers: dict | None = None,
                 budget: "forge_budget.Budget | None" = None, cache: "forge_budget.Cache | None" = None) -> None:
        self.origin = _origin(base)
        # A forge kind's account budget, which admits each request as a snapshot call; None for a tracker.
        self.budget = budget
        # A forge kind's kept answers, which serve a GET within their age with no call; None for a tracker.
        self.cache = cache
        self.authorization = authorization
        self.headers = headers or {"Accept": "application/json"}
        # The headers of the last answer read, for links a provider pages by.
        self.last_headers: dict = {}
        self.transport = transport
        self.deadline = deadline
        self.clock = clock
        self.sleep = sleep

    def remaining(self) -> float:
        return self.deadline - self.clock()

    def get(self, url: str, *, missing_ok: bool = False) -> object | None:
        """The JSON at ``url``; None for a 404 when ``missing_ok``. A kept answer within its age is served without a
        call."""
        if self.cache is not None and _origin(url) == self.origin:
            kept = self.cache.read(url)
            if kept is not None:
                body, link = kept
                try:
                    document = json.loads(body.decode("utf-8"))
                except (UnicodeDecodeError, ValueError, RecursionError):
                    document = None  # a kept answer that doesn't parse is read again from the forge
                else:
                    self.last_headers = {"link": link} if link else {}
                    return document
        return self.request("GET", url, missing_ok=missing_ok)

    def post(self, url: str, document: object) -> object | None:
        return self.request("POST", url, json.dumps(document).encode("utf-8"))

    def request(self, method: str, url: str, body: bytes | None = None, *, missing_ok: bool = False) -> object | None:
        asked = url
        retries = 0
        redirects = 0
        while True:
            if _origin(url) != self.origin:
                raise Failure(f"refused a request to another origin: {_shown(_origin(url)[1])}")
            remaining = self.remaining()
            if remaining <= 0:
                raise Failure("the deadline passed before the snapshot was complete")
            headers = {**self.headers, "Authorization": self.authorization}
            if body is not None:
                headers["Content-Type"] = "application/json"
            if self.budget is not None:
                admission = self.budget.acquire("snapshot", self.budget.clock() + remaining)
                if not admission.admitted:
                    raise Failure(admission.why)
                remaining = self.remaining()
                if remaining <= 0:
                    raise Failure("the deadline passed before the snapshot was complete")
            response = self.transport(method, url, headers, remaining, body)
            status = response.status
            limited = self.budget is not None and self.budget.report(status=status, headers=response.headers)
            if status in (301, 302, 303, 307, 308):
                location = response.headers.get("location")
                target = urllib.parse.urljoin(url, location) if location else None
                if target is None or _origin(target) != self.origin:
                    raise Failure("refused a redirect to another origin")
                redirects += 1
                if redirects > 5:
                    raise Failure("too many redirects")
                url = target
                continue
            if status in (401, 403) and not limited:
                raise Failure(f"the provider refused the credentials: HTTP {status}")
            if status == 404 and missing_ok:
                return None
            if status == 429 or 500 <= status <= 599 or limited:
                if retries >= MAX_RETRIES:
                    raise Failure(f"the provider kept failing: HTTP {status} after {MAX_RETRIES} retries")
                if limited:
                    # The budget holds every caller on the account until its backoff ends: its wait is this one's.
                    retries += 1
                    continue
                wait = _retry_after(response.headers.get("retry-after"), retries)
                if wait >= self.remaining():
                    raise Failure(f"HTTP {status}, and the retry would pass the deadline")
                self.sleep(wait)
                retries += 1
                continue
            if status != 200:
                raise Failure(f"the provider answered HTTP {status}")
            if self.remaining() <= 0:
                raise Failure("the deadline passed before the snapshot was complete")
            self.last_headers = response.headers
            try:
                document = json.loads(response.body.decode("utf-8"))
            except (UnicodeDecodeError, ValueError, RecursionError):
                raise Failure("the provider's answer was not JSON") from None
            if self.cache is not None and method == "GET":
                self.cache.write(asked, response.body, response.headers)
            return document


def _retry_after(value: str | None, retries: int) -> float:
    if value is None:
        return float(retries + 1)
    try:
        seconds = float(value)
    except ValueError:
        try:
            moment = email.utils.parsedate_to_datetime(value)
            seconds = (moment - datetime.datetime.now(datetime.timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            seconds = float(retries + 1)
    return max(0.0, seconds) if seconds == seconds else 0.0


def urllib_transport(method: str, url: str, headers: dict, timeout: float, body: bytes | None = None) -> Response:
    """The network: one request, redirects left to the client, the body read within a bound."""

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):  # noqa: ANN002, ANN003
            return None

    opener = urllib.request.build_opener(NoRedirect)
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        response = opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        response = error
    except (urllib.error.URLError, OSError) as error:
        reason = getattr(error, "reason", error)
        raise Failure(f"could not reach {urllib.parse.urlsplit(url).hostname}: {type(reason).__name__}") from None
    ends = time.monotonic() + timeout
    with response:
        # The socket timeout bounds each read; this bounds the whole body.
        body = bytearray()
        while True:
            if time.monotonic() > ends:
                raise Failure("the deadline passed while the provider was answering")
            chunk = response.read(65536)
            if not chunk:
                break
            body.extend(chunk)
            if len(body) > MAX_RESPONSE_BYTES:
                raise Failure("the provider's answer was over 16 MiB")
        return Response(response.status, {key.lower(): value for key, value in response.headers.items()},
                        bytes(body))


def _forge_budget(host: str, environ: dict, token_env: str, clock: Callable[[], float],
                  sleep: Callable[[float], None]) -> "forge_budget.Budget":
    """The forge account's budget, on the run's own clock carried onto the wall clock the budget is kept in."""
    wall, started = time.time(), clock()
    return forge_budget.Budget(host, environ.get(token_env or "") or None, clock=lambda: wall + (clock() - started),
                               sleep=sleep)


def _forge_cache(host: str, environ: dict, token_env: str, seconds: float,
                 clock: Callable[[], float]) -> "forge_budget.Cache":
    """The forge account's kept answers, on the run's own clock carried onto the wall clock they are kept in."""
    wall, started = time.time(), clock()
    return forge_budget.Cache(host, environ.get(token_env or "") or None, seconds,
                              clock=lambda: wall + (clock() - started))


def _credential(environ: dict, name: str | None) -> str:
    value = environ.get(name or "")
    if not value:
        raise Failure(f"the environment variable {name} is not set")
    return value


def _authorization(environ: dict, token_env: str, user_env: str | None) -> str:
    token = _credential(environ, token_env)
    if user_env is None:
        return f"Bearer {token}"
    pair = f"{_credential(environ, user_env)}:{token}".encode("utf-8")
    return "Basic " + base64.b64encode(pair).decode("ascii")


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value:
        raise Failure(f"{where} is missing")
    return value


def _check_cap(count: int) -> None:
    if count >= MAX_ITEMS:
        raise Failure(f"the listing reached the cap of {MAX_ITEMS} items")


def _shorten(text: str) -> str:
    text = "\n".join(line.strip() for line in text.splitlines()).strip()
    characters = list(text)
    if len(characters) <= SUMMARY_LIMIT:
        return text
    return "".join(characters[:SUMMARY_LIMIT - 1]).rstrip() + "…"


# Jira Cloud

BLOCK_NODES = frozenset({"paragraph", "heading", "listItem", "blockquote", "codeBlock", "panel", "tableCell",
                         "tableHeader", "rule", "mediaSingle"})


def flatten_adf(node: object) -> str:
    """Plain text of an Atlassian Document Format tree: blocks on their own lines."""
    lines: list[str] = []
    current: list[str] = []

    def end_line() -> None:
        if current:
            lines.append("".join(current))
            current.clear()

    def walk(value: object) -> None:
        if not isinstance(value, dict):
            return
        kind = value.get("type")
        attrs = value.get("attrs") if isinstance(value.get("attrs"), dict) else {}
        if kind == "text" and isinstance(value.get("text"), str):
            current.append(value["text"])
        elif kind == "hardBreak":
            end_line()
        elif kind in ("mention", "emoji", "status", "date") and isinstance(attrs.get("text"), str):
            current.append(attrs["text"])
        elif kind == "inlineCard" and isinstance(attrs.get("url"), str):
            current.append(attrs["url"])
        content = value.get("content")
        if isinstance(content, list):
            for child in content:
                walk(child)
        if kind in BLOCK_NODES:
            end_line()

    walk(node)
    end_line()
    return "\n".join(line for line in lines if line.strip())


JIRA_STATES = {"new": "backlog", "indeterminate": "started", "done": "completed"}
TRACKER_STATES = ("backlog", "started", "completed", "canceled")
SCOPE_KINDS = ("component", "label", "prefix")
# A summary's own marker, for --scope prefix=: a bracketed tag, as "[Backend]", or one word and a colon, as "Mobile:".
LEADING_MARKER = re.compile(r"^\s*(\[[^\]\n]+\]|[^\s:\[\]]+:)")


def _scopes(values: list[str] | None) -> list[tuple[str, str]]:
    """Each --scope "<kind>=<value>" as (kind, value)."""
    scopes = []
    for value in values or []:
        kind, equals, wanted = value.partition("=")
        kind, wanted = kind.strip(), wanted.strip()
        if not equals or kind not in SCOPE_KINDS or not wanted:
            raise Failure(f"usage: --scope takes <kind>=<value>, with kind one of {', '.join(SCOPE_KINDS)}: "
                          f"{_shown(value)}")
        scopes.append((kind, wanted))
    return scopes


def _status_states(values: list[str] | None, canceled: set[str]) -> dict[str, str]:
    """Each --status-state "<status name>=<state>" as a map; the last = splits, so a name may hold one."""
    mapped: dict[str, str] = {}
    for value in values or []:
        name, equals, state = value.rpartition("=")
        name, state = name.strip(), state.strip()
        if not equals or not name or state not in TRACKER_STATES:
            raise Failure(f"usage: --status-state takes <status name>=<state>, with state one of "
                          f"{', '.join(TRACKER_STATES)}: {_shown(value)}")
        if mapped.get(name, state) != state:
            raise Failure(f"usage: --status-state maps {_shown(name)} twice, to {mapped[name]} and {state}")
        if name in canceled and state != "canceled":
            raise Failure(f"usage: {_shown(name)} is in --canceled-statuses and mapped to {state} by --status-state")
        mapped[name] = state
    return mapped


def _listed(state_dir: str | None, cwd: Path | None) -> set[str]:
    """The subjects the delivery's own plan lists, from plan.json in the state directory; none without one.

    The delivery file wins over the tracker: a story it lists stays in scope whatever the tracker marks it with."""
    if not state_dir:
        return set()
    try:
        base = Path(state_dir)
        path = (base if base.is_absolute() else repository_root(cwd) / base) / "plan.json"
        if not path.is_file():
            return set()
        plan = json.loads(path.read_text(encoding="utf-8"))
        units = plan["units"]
        subjects = {unit["subject"] for unit in units}
    except (ConfigError, OSError, UnicodeDecodeError, ValueError, KeyError, TypeError, RecursionError) as error:
        raise Failure(f"the plan could not be read through --state-dir {state_dir}: {type(error).__name__}") from None
    if not all(isinstance(subject, str) and subject for subject in subjects):
        raise Failure("the plan lists a subject that is not text")
    return subjects


def _marks(key: str, fields: dict, kinds: set[str]) -> dict[str, list[str]]:
    """The values of each scoped kind a child carries: its components, its labels, its summary's marker."""
    marks: dict[str, list[str]] = {}
    if "component" in kinds:
        components = fields.get("components")
        if components is None:
            components = []
        if not isinstance(components, list):
            raise Failure(f"{_shown(key)}'s components are not a list")
        marks["component"] = [_text(entry.get("name") if isinstance(entry, dict) else None,
                                    f"{_shown(key)}'s component name") for entry in components]
    if "label" in kinds:
        labels = fields.get("labels")
        if labels is None:
            labels = []
        if not isinstance(labels, list):
            raise Failure(f"{_shown(key)}'s labels are not a list")
        marks["label"] = [_text(label, f"{_shown(key)}'s label") for label in labels]
    if "prefix" in kinds:
        found = LEADING_MARKER.match(fields.get("summary") or "")
        marks["prefix"] = [found.group(1)] if found else []
    return marks


def _in_scope(fields: dict, marks: dict[str, list[str]], scopes: list[tuple[str, str]]) -> bool:
    summary = (fields.get("summary") or "").lstrip().casefold()
    for kind, wanted in scopes:
        if kind == "prefix" and summary.startswith(wanted.casefold()):
            return True
        if kind != "prefix" and wanted in marks[kind]:
            return True
    return False


def jira_snapshot(args: argparse.Namespace, environ: dict, transport: Transport, deadline: float,
                  clock: Callable[[], float], sleep: Callable[[float], None], cwd: Path | None = None) -> dict:
    site = args.site.rstrip("/")
    if _origin(site)[0] != "https" or not _origin(site)[1] or urllib.parse.urlsplit(site).path:
        raise Failure("--site must be an https origin, such as https://example.atlassian.net")
    if not JIRA_KEY.match(args.parent):
        raise Failure("usage: --parent must be an issue key, such as APP-10")
    client = Client(site, _authorization(environ, args.token_env, args.user_env), transport, deadline, clock, sleep)
    canceled = {name.strip() for name in (args.canceled_statuses or "").split(",") if name.strip()}
    scopes = _scopes(args.scope)
    mapped = _status_states(args.status_state, canceled)
    kinds = {kind for kind, _ in scopes}
    listed = _listed(args.state_dir, cwd) if scopes else set()
    issues: list[dict] = []
    token = None
    while True:
        # The transitions say which moves each issue's status offers, so readiness can be read from the snapshot.
        query = {"jql": f"parent = {args.parent}",
                 "fields": "summary,description,status,issuelinks" + (",components,labels" if scopes else ""),
                 "expand": "transitions", "maxResults": "100"}
        if token:
            query["nextPageToken"] = token
        page = client.get(f"{site}/rest/api/3/search/jql?{urllib.parse.urlencode(query)}")
        if not isinstance(page, dict) or not isinstance(page.get("issues"), list):
            raise Failure("the search answer holds no issues list")
        issues.extend(page["issues"])
        _check_cap(len(issues))
        token = page.get("nextPageToken")
        if page.get("isLast") is True or not token:
            break
        if not isinstance(token, str):
            raise Failure("the search answer's nextPageToken is not text")
    keys = set()
    for issue in issues:
        key = _text(issue.get("key") if isinstance(issue, dict) else None, "an issue's key")
        if key in keys:
            raise Failure(f"the search listed {_shown(key)} twice")
        keys.add(key)
    items = []
    outside = []
    for issue in issues:
        key = issue["key"]
        fields = issue.get("fields")
        if not isinstance(fields, dict):
            raise Failure(f"{_shown(key)} has no fields")
        state, name = _jira_state(key, fields, canceled, mapped)
        item = {"subject": key, "title": _text(fields.get("summary"), f"{_shown(key)}'s summary"), "state": state}
        transitions = issue.get("transitions")
        if isinstance(transitions, list):
            # Only with the issue's transitions expanded: its own status name and the moves offered from it.
            item["status"] = name
            item["offeredTransitions"] = list(dict.fromkeys(
                move["name"] for move in transitions
                if isinstance(move, dict) and isinstance(move.get("name"), str) and move["name"]))
        description = fields.get("description")
        if args.sections and "description" in fields:
            item["sections"] = sections_of_adf(description)
        if description is not None:
            summary = _shorten(flatten_adf(description))
            if summary:
                item["summary"] = summary
            criteria = criteria_of_adf(description)
            if criteria is not None:
                item["criteria"] = criteria
        blockers = []
        links = fields.get("issuelinks")
        if not isinstance(links, list):
            raise Failure(f"{_shown(key)}'s issue links are missing or not a list")
        for link in links:
            if not isinstance(link, dict):
                continue
            kind = link.get("type") if isinstance(link.get("type"), dict) else {}
            inward = link.get("inwardIssue") if isinstance(link.get("inwardIssue"), dict) else None
            blocker = inward.get("key") if inward else None
            if kind.get("name") == args.blocks_link and blocker in keys and blocker != key and blocker not in blockers:
                blockers.append(blocker)
        if blockers:
            item["blockedBy"] = blockers
        if scopes:
            # In scope when the delivery's plan lists it or it matches any --scope; outside when it carries a value of
            # a scoped kind and matches none; unmarked, and still in scope, when it carries no such value at all. An
            # outside child keeps its summary and blockers, for work of this delivery the tracker files elsewhere.
            marks = _marks(key, fields, kinds)
            unmarked = not any(marks.values())
            if not unmarked and key not in listed and not _in_scope(fields, marks, scopes):
                outside.append({**{field: item[field] for field in ("subject", "title", "state", "summary", "blockedBy")
                                   if field in item},
                                "status": name, "marks": {kind: values for kind, values in marks.items() if values}})
                continue
            if unmarked:
                item["unmarked"] = True
        items.append(item)
    # The search lists the children only: the parent's own status is read once, by its key. A read that fails, as
    # one the credentials may not reach or one answered with something other than JSON, leaves the parent's state
    # unknown and the children's snapshot stands: the record needs those, and nothing then says the parent closed.
    # A JSON answer with no fields object, or a status category it doesn't know, still fails.
    try:
        answer = client.get(f"{site}/rest/api/3/issue/{urllib.parse.quote(args.parent)}?fields=status"
                            + (",description" if args.outcome else ""), missing_ok=True)
    except Failure:
        answer = None
    snapshot = {"source": "tracker", "items": items}
    if scopes:
        snapshot["outside"] = outside
    if mapped:
        snapshot["statusStates"] = mapped
    if answer is not None:
        fields = answer.get("fields") if isinstance(answer, dict) else None
        if not isinstance(fields, dict):
            raise Failure(f"{_shown(args.parent)} has no fields")
        snapshot["parent"] = {"subject": args.parent, "state": _jira_state(args.parent, fields, canceled, mapped)[0]}
        said = outcome_of_adf(fields.get("description")) if args.outcome else None
        if said:
            snapshot["parent"]["outcome"] = said
    if args.check:
        return jira_check(args, client, site, snapshot, scopes, mapped)
    return snapshot


def _pages(client: "Client", url: str, where: str) -> list:
    """Every value of an offset-paged Jira list, such as the site's labels."""
    values: list = []
    for _ in range(MAX_LIST_PAGES):
        page = client.get(f"{url}?{urllib.parse.urlencode({'startAt': len(values), 'maxResults': 1000})}")
        if not isinstance(page, dict) or not isinstance(page.get("values"), list):
            raise Failure(f"the {where} answer holds no values list")
        values.extend(page["values"])
        if page.get("isLast") is not False or not page["values"]:
            return values
    raise Failure(f"the {where} list runs past {MAX_LIST_PAGES} pages")


def jira_check(args: argparse.Namespace, client: "Client", site: str, snapshot: dict,
               scopes: list[tuple[str, str]], mapped: dict[str, str]) -> dict:
    """What doctor reports about --scope and --status-state, in place of the snapshot: each value or status the project
    doesn't know, the In Progress statuses --status-state leaves to their category, and the in-scope children that
    carry no value of a scoped kind."""
    project = urllib.parse.quote(args.parent.rsplit("-", 1)[0])
    unknown: list[str] = []
    wanted = {kind: [value for scoped, value in scopes if scoped == kind] for kind in ("component", "label")}
    if wanted["component"]:
        answer = client.get(f"{site}/rest/api/3/project/{project}/components")
        if not isinstance(answer, list):
            raise Failure("the project's components answer is not a list")
        names = {entry.get("name") for entry in answer if isinstance(entry, dict)}
        unknown += [f"component {value}" for value in wanted["component"] if value not in names]
    if wanted["label"]:
        labels = set(_pages(client, f"{site}/rest/api/3/label", "labels"))
        unknown += [f"label {value}" for value in wanted["label"] if value not in labels]
    unmapped: list[str] = []
    if mapped:
        answer = client.get(f"{site}/rest/api/3/project/{project}/statuses")
        if not isinstance(answer, list):
            raise Failure("the project's statuses answer is not a list")
        statuses: dict[str, str] = {}
        for kind in answer:
            for status in (kind.get("statuses") if isinstance(kind, dict) else None) or []:
                category = status.get("statusCategory") if isinstance(status, dict) else None
                if isinstance(status, dict) and isinstance(status.get("name"), str) and isinstance(category, dict):
                    statuses.setdefault(status["name"], category.get("key"))
        unknown += [f"status {name}" for name in mapped if name not in statuses]
        unmapped = sorted(name for name, category in statuses.items()
                          if category == "indeterminate" and name not in mapped)
    unmarked = [item["subject"] for item in snapshot["items"] if item.get("unmarked")] if scopes else []
    return {"check": "tracker-scope/1", "unknown": unknown, "unmapped": unmapped, "unmarked": unmarked}


def _jira_state(key: str, fields: dict, canceled: set[str], mapped: dict[str, str] | None = None) -> tuple[str, str]:
    """An issue's state, and its status's own name: a status --status-state maps by name, else one named as canceled,
    else its status category."""
    status = fields.get("status")
    category = status.get("statusCategory") if isinstance(status, dict) else None
    category_key = category.get("key") if isinstance(category, dict) else None
    name = status.get("name") if isinstance(status, dict) else None
    if not isinstance(name, str) or not isinstance(category_key, str):
        raise Failure(f"{_shown(key)} has no status or status category")
    if mapped and name in mapped:
        return mapped[name], name
    if name in canceled:
        return "canceled", name
    if category_key in JIRA_STATES:
        return JIRA_STATES[category_key], name
    raise Failure(f"{_shown(key)} has a status category the snapshot does not know: {_shown(category_key)}")


# Bitbucket Cloud

BITBUCKET_API = "https://api.bitbucket.org"
BITBUCKET_STATES = {"OPEN": "open", "MERGED": "merged", "DECLINED": "closed", "SUPERSEDED": "closed"}
# Lower ranks win: an open request, then a merged one, then any other.
RANK = {"open": 0, "draft": 0, "merged": 1, "closed": 2}


def _moment(value: object, where: str) -> datetime.datetime:
    if not isinstance(value, str) or not TIME.match(value):
        raise Failure(f"{where} is not a time")
    try:
        moment = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise Failure(f"{where} is not a time") from None
    return moment.astimezone(datetime.timezone.utc)


def _record(binding: str, cwd: Path | None, since: str | None,
            state_dir: str | None = None) -> tuple[set[str], datetime.datetime]:
    """The subjects the record holds, and the since time: ``since`` when given, else the time of the
    record's first journal entry. The record is ``state_dir`` when given, else the binding's."""
    try:
        root = repository_root(cwd)
        if state_dir:
            directory = root / state_dir
        else:
            bound = json.loads((root / binding).read_text(encoding="utf-8"))
            directory = root / bound["state"]["directory"]
        state = json.loads((directory / "state.json").read_text(encoding="utf-8"))
        subjects = {item["subject"] for item in state.get("queue", []) + state.get("planned", [])}
        subjects |= set(state.get("tickets", {}))
        subjects |= {item["id"] for item in state.get("followups", [])}
        first = None
        if not since:
            with (directory / "journal.jsonl").open(encoding="utf-8") as journal:
                line = journal.readline()
            # Only an empty journal has no first entry: a damaged first line is an unreadable record.
            first = json.loads(line)["at"] if line else None
    except (ConfigError, OSError, UnicodeDecodeError, ValueError, KeyError, TypeError, AttributeError,
            RecursionError) as error:
        source = f"--state-dir {state_dir}" if state_dir else f"--binding {binding}"
        raise Failure(f"the record could not be read through {source}: {type(error).__name__}") from None
    if not all(isinstance(subject, str) and subject for subject in subjects):
        raise Failure("the record holds a subject that is not text")
    if since:
        return subjects, _moment(since, "--since")
    if first is None:
        # A new record's journal is empty until its first entry.
        raise Failure("the record's journal has no entry to take the since time from: pass --since")
    return subjects, _moment(first, "the journal's first entry")


def bitbucket_snapshot(args: argparse.Namespace, environ: dict, transport: Transport, deadline: float,
                       clock: Callable[[], float], sleep: Callable[[float], None], cwd: Path | None) -> dict:
    try:
        pattern = re.compile(args.subject_pattern)
    except re.error:
        raise Failure("--subject-pattern does not compile") from None
    host = args.host.lower()
    keys, started, program = _ship_keys(args, cwd)
    if program:
        subjects, since = set(), _moment(args.since, "--since") if args.since else started
        if since is None or not keys:
            return {"source": "forge", "items": [], "ships": []}
    else:
        subjects, since = _record(args.binding, cwd, args.since, args.state_dir)
    client = Client(BITBUCKET_API, _authorization(environ, args.token_env, args.user_env), transport, deadline,
                    clock, sleep, budget=_forge_budget(host, environ, args.token_env, clock, sleep),
                    cache=_forge_cache(host, environ, args.token_env, args.cache_seconds, clock))
    repository = f"{urllib.parse.quote(args.workspace, safe='')}/{urllib.parse.quote(args.repo, safe='')}"
    base = f"{BITBUCKET_API}/2.0/repositories/{repository}"
    default_branch = None
    if keys or program:
        about = client.get(base)
        main = about.get("mainbranch") if isinstance(about, dict) else None
        default_branch = _branch(main.get("name") if isinstance(main, dict) else None)
        if default_branch is None:
            raise Failure("the repository names no default branch")
    # The query starts at the since time's UTC day, so deliveries begun that day ask one address and share its
    # answer; the exact since time still filters below.
    day = since.astimezone(datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    query = urllib.parse.urlencode(
        [("q", f"created_on >= {day.strftime('%Y-%m-%dT%H:%M:%S+00:00')}"), ("pagelen", "50"),
         *(("state", state) for state in BITBUCKET_STATES)])
    url: str | None = f"{base}/pullrequests?{query}"
    pulls: list[dict] = []
    while url:
        page = client.get(url)
        if not isinstance(page, dict) or not isinstance(page.get("values"), list):
            raise Failure("the pull request answer holds no values list")
        values = page["values"]
        if program:
            # A program's window only grows: only its ship pull requests are kept, and only they count toward the cap.
            values = [pull for pull in values if not isinstance(pull, dict) or ship_key(_source_branch(pull), keys)]
        pulls.extend(values)
        _check_cap(len(pulls))
        url = page.get("next")
        if url is not None and not isinstance(url, str):
            raise Failure("the pull request answer's next link is not text")
    chosen: dict[str, tuple[dict, str, datetime.datetime]] = {}
    ships: list[dict] = []
    for pull in pulls:
        if not isinstance(pull, dict):
            raise Failure("a pull request is not an object")
        number = pull.get("id")
        where = f"pull request {_shown(number)}"
        raw_state = pull.get("state")
        if raw_state not in BITBUCKET_STATES:
            raise Failure(f"{where} is in a state the snapshot does not know: {_shown(raw_state)}")
        state = BITBUCKET_STATES[raw_state]
        if state == "open" and pull.get("draft") is True:
            state = "draft"
        title = _text(pull.get("title"), f"{where}'s title")
        if _moment(pull.get("created_on"), f"{where}'s created_on") < since:
            continue
        updated = _moment(pull.get("updated_on"), f"{where}'s updated_on")
        branch = _source_branch(pull)
        shipped = ship_key(branch, keys)
        if shipped:
            destination = pull.get("destination") if isinstance(pull.get("destination"), dict) else {}
            target = destination.get("branch") if isinstance(destination.get("branch"), dict) else {}
            links = pull.get("links") if isinstance(pull.get("links"), dict) else {}
            html = links.get("html") if isinstance(links.get("html"), dict) else {}
            ships.append(_ship(shipped, title, state, branch, target.get("name"), where, html.get("href"), host))
        subject = None
        for text in (title, branch):
            match = pattern.search(text) if isinstance(text, str) else None
            if match and match.group(0) in subjects:
                subject = match.group(0)
                break
        if subject is None:
            continue
        current = chosen.get(subject)
        if current is None or (RANK[state], -updated.timestamp()) < (RANK[current[1]], -current[2].timestamp()):
            chosen[subject] = (pull, state, updated)
    items = []
    for subject in sorted(chosen):
        pull, state, _ = chosen[subject]
        item = {"subject": subject, "title": pull["title"], "state": state}
        for field, side in (("sourceBranch", "source"), ("destinationBranch", "destination")):
            end = pull.get(side) if isinstance(pull.get(side), dict) else {}
            named = _branch(end["branch"].get("name")) if isinstance(end.get("branch"), dict) else None
            if named:
                item[field] = named
        links = pull.get("links") if isinstance(pull.get("links"), dict) else {}
        html = links.get("html") if isinstance(links.get("html"), dict) else {}
        href = html.get("href")
        if isinstance(href, str) and _origin(href) == ("https", host, 443):
            item["changeRequest"] = href
        source = pull.get("source") if isinstance(pull.get("source"), dict) else {}
        commit = source.get("commit") if isinstance(source.get("commit"), dict) else {}
        short = commit.get("hash")
        if isinstance(short, str) and SHORT_HASH.match(short):
            resolved = client.get(f"{base}/commit/{short}", missing_ok=True)
            full = resolved.get("hash") if isinstance(resolved, dict) else None
            if isinstance(full, str) and COMMIT.match(full) and full.startswith(short):
                item["head"] = full
        items.append(item)
    return _forge(items, ships, keys, program, default_branch)


# Ship pull requests: the epics' release states

SHIP_PREFIX = "ship/"
DEV_ALT = "dev-alt-"


def ship_key(branch: object, keys) -> str | None:
    """The key whose ship branch `branch` is, `ship/<KEY>` exactly or `ship/<KEY>-...`, or None."""
    if not isinstance(branch, str) or not branch.startswith(SHIP_PREFIX):
        return None
    rest = branch[len(SHIP_PREFIX):]
    # The longest key first, though no key of the form KEY-N can begin another's ship branch.
    return next((key for key in sorted(keys, key=len, reverse=True) if rest == key or rest.startswith(key + "-")),
                None)


def release_of(ships: list[dict], key: str, default_branch: str | None) -> dict:
    """An epic's release state from a snapshot's ships, as {"state", "branch", "waiting"}. Merged into the default
    branch: On main, whatever else exists. Otherwise merged into a `dev-alt-*` branch: In QA, with that branch, the
    latest merged when several. Merged into any other branch, or not merged: a null state. `branch` is null unless
    In QA. `waiting` is true for any open or draft ship pull request, beside whatever state the merged ones give."""
    own = [ship for ship in ships if ship.get("key") == key]
    merged = [ship for ship in own if ship.get("state") == "merged"]
    waiting = any(ship.get("state") in ("open", "draft") for ship in own)
    if default_branch and any(ship.get("destinationBranch") == default_branch for ship in merged):
        return {"state": "On main", "branch": None, "waiting": waiting}
    qa = [ship for ship in merged if str(ship.get("destinationBranch", "")).startswith(DEV_ALT)
          and len(ship["destinationBranch"]) > len(DEV_ALT)]
    if qa:
        latest = max(qa, key=lambda ship: (ship.get("mergedAt") or "", _dev_alt_order(ship["destinationBranch"])))
        return {"state": "In QA", "branch": latest["destinationBranch"], "waiting": waiting}
    return {"state": None, "branch": None, "waiting": waiting}


def _dev_alt_order(branch: str) -> tuple:
    """A dev-alt branch's place: a numbered one by its number (dev-alt-10 after dev-alt-9), after any named one."""
    suffix = branch[len(DEV_ALT):]
    return (1, int(suffix), "") if suffix.isdigit() else (0, 0, suffix)


def releases_of(snapshot: dict, keys) -> dict[str, dict]:
    """Each key's release state, by key, from a forge snapshot's `ships` and `defaultBranch`; a snapshot without them
    gives every key a null state, not waiting."""
    ships = snapshot.get("ships") or []
    default_branch = snapshot.get("defaultBranch")
    return {key: release_of(ships, key, default_branch) for key in keys}


def _ship(key: str, title: str, state: str, source: str, destination: object, where: str, href: object, host: str,
          merged_at: str | None = None) -> dict:
    """One ship pull request, kept in full."""
    if not isinstance(destination, str) or not destination:
        raise Failure(f"{where} is a ship pull request that names no destination branch")
    ship = {"key": key, "title": title, "state": state, "sourceBranch": source, "destinationBranch": destination}
    if isinstance(href, str) and _origin(href) == ("https", host, 443):
        ship["changeRequest"] = href
    if merged_at:
        ship["mergedAt"] = merged_at
    return ship


def _ships_sorted(ships: list[dict]) -> list[dict]:
    return sorted(ships, key=lambda ship: (ship["key"], ship["sourceBranch"], ship["destinationBranch"],
                                           ship.get("changeRequest", ""), ship["state"], ship["title"]))


def _branch(value: object) -> str | None:
    """A branch name a forge gave, or None when it gave none."""
    return value if isinstance(value, str) and value else None


def _source_branch(pull: dict) -> object:
    """A Bitbucket pull request's source branch name, as given."""
    source = pull.get("source") if isinstance(pull.get("source"), dict) else {}
    return source["branch"].get("name") if isinstance(source.get("branch"), dict) else None


def _program(path: str, cwd: Path | None) -> tuple[list[str], datetime.datetime | None]:
    """A program hub's member keys, and the earliest first journal entry of those members' live records and archives,
    or None when none has one yet. A member with no key has no ship branch, so it gives neither."""
    try:
        given = Path(path)
        document = json.loads((given if given.is_absolute() else repository_root(cwd) / given).read_text(
            encoding="utf-8"))
    except (ConfigError, OSError, UnicodeDecodeError, ValueError, RecursionError) as error:
        raise Failure(f"the program could not be read through --program {path}: {type(error).__name__}") from None
    try:
        program_model.validate(document)
    except (program_model.ProgramError, TypeError, AttributeError, KeyError) as error:
        said = str(error) if isinstance(error, program_model.ProgramError) else type(error).__name__
        raise Failure(f"--program {path} is no delivery-program/1 program: {said}") from None
    keys, starts = [], []
    for line in document["lines"]:
        if not line["member"] or line["key"] is None:  # a planning card or preview no row names can have no key
            continue
        keys.append(line["key"])
        if line["found"]["source"] not in ("record", "archive"):
            continue
        try:
            with (Path(line["found"]["path"]) / "journal.jsonl").open(encoding="utf-8") as journal:
                first = journal.readline()
            at = json.loads(first)["at"] if first else None
        except (OSError, UnicodeDecodeError, ValueError, KeyError, TypeError, RecursionError) as error:
            raise Failure(f"{line['key']}'s {line['found']['source']} journal could not be read: "
                          f"{type(error).__name__}") from None
        if at is not None:
            starts.append(_moment(at, f"{line['key']}'s first journal entry"))
    return keys, min(starts) if starts else None


def _ship_keys(args: argparse.Namespace, cwd: Path | None) -> tuple[list[str], datetime.datetime | None, bool]:
    """The ship keys, the since time a program gives (None for a record), and whether the run is a program's."""
    if not args.program:
        return list(args.ship_key or []), None, False
    keys, since = _program(args.program, cwd)
    return sorted(set(keys)), since, True


# Linear

LINEAR_API = "https://api.linear.app/graphql"
LINEAR_PAGE_SIZE = 100
# A duplicate is closed as another issue's copy, so it reads as canceled; a type not listed here is refused.
LINEAR_STATES = {"triage": "backlog", "backlog": "backlog", "unstarted": "backlog", "started": "started",
                 "completed": "completed", "canceled": "canceled", "duplicate": "canceled"}
# Linear's personal keys: any of them in a refusal is taken out, not only the one in use.
LINEAR_KEY = re.compile(r"lin_api_[A-Za-z0-9]+", re.IGNORECASE)
LINEAR_QUERY = f"""query Children($parent: String!, $after: String) {{
  issue(id: $parent) {{
    createdAt
    state {{ type }}
    children(first: {LINEAR_PAGE_SIZE}, after: $after) {{
      nodes {{
        identifier
        createdAt
        title
        description
        state {{ type name }}
        inverseRelations(first: 50) {{ nodes {{ type issue {{ identifier }} }} }}
      }}
      pageInfo {{ hasNextPage endCursor }}
    }}
  }}
}}"""
# A follow-up often opens with where it came from; its summary says what the work is.
PROVENANCE = re.compile(r"^(Deferred from|Proposed by|Filed by|These are the|Split out of|Moved from)\b", re.ASCII)
# JavaScript's whitespace, which its \s and trim() share: the summary is read as the
# tracker command it ports read it, so Python's own whitespace set is not used.
JS_SPACE = "\t\n\v\f\r    -     　﻿"
JS_SPACE_CHARS = "\t\n\v\f\r   " + "".join(map(chr, range(0x2000, 0x200b))) \
    + "    　﻿"
# The longest paragraph the summary's patterns read: past it they would take far longer
# than the deadline allows, and only the first SUMMARY_LIMIT characters are kept anyway.
MAX_SUMMARY_SOURCE = 8 * SUMMARY_LIMIT


def summary_of(description: object, heading_title: str = "Summary") -> str | None:
    """A ticket's summary: the first paragraph under its "## Summary" heading, as plain text,
    within the snapshot's bound; None when there is no such paragraph. Another title reads the
    same way under its own heading, as an epic's "## Outcome"."""
    lines = (description if isinstance(description, str) else "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    fenced = False
    heading = -1
    for index, line in enumerate(lines):
        # A heading inside a fenced code block is code, not the ticket's heading.
        if re.match(f"^[{JS_SPACE}]*(```|~~~)", line):
            fenced = not fenced
        if not fenced and re.match(f"^##[{JS_SPACE}]*{re.escape(heading_title)}[{JS_SPACE}]*$", line.strip(JS_SPACE_CHARS),
                                   re.IGNORECASE | re.ASCII):
            heading = index
            break
    if heading < 0:
        return None
    # The section's paragraphs, each its lines, up to the next heading.
    blocks: list[list[str]] = [[]]
    for line in lines[heading + 1:]:
        if re.match(f"^#{{1,6}}[{JS_SPACE}]", line.strip(JS_SPACE_CHARS)):
            break
        if not line.strip(JS_SPACE_CHARS):
            if blocks[-1]:
                blocks.append([])
            continue
        blocks[-1].append(line)
    blocks = [block for block in blocks if block]
    if not blocks:
        return None
    paragraph = [LIST_MARKER.sub("", line, count=1) for line in blocks[0]]
    # A paragraph that leads in to a list, ending in a colon, goes on with the list's items, whether the list starts
    # on the next line or after a blank one, up to the first paragraph that is neither an item nor an indented
    # continuation of one; with no list after it, the next paragraph is the summary when it is prose; otherwise (code,
    # fenced or indented four spaces, a table, a quote, HTML, or nothing) the lead-in stands.
    lead = next((n for n, line in enumerate(blocks[0]) if LIST_MARKER.match(line)), len(blocks[0]))
    if lead and " ".join(blocks[0][:lead]).rstrip(JS_SPACE_CHARS + "*_`").endswith(":"):
        listed = blocks[0][lead:]
        for block in blocks[1:]:
            continues = listed and re.match(f"^[{JS_SPACE}]+[^{JS_SPACE}]", block[0])
            if not (LIST_MARKER.match(block[0]) or continues):
                break
            listed = listed + block
        if not listed and len(blocks) > 1 and not LIST_MARKER.match(blocks[1][0]) \
                and not re.match(f"^(?: {{4}}|\t|[{JS_SPACE}]*(?:```|~~~|\\||>|<[A-Za-z!/]))", blocks[1][0]):
            paragraph = [LIST_MARKER.sub("", line, count=1) for line in blocks[1]]
        elif listed:
            items: list[str] = []
            for line in listed:
                if LIST_MARKER.match(line):
                    items.append(LIST_MARKER.sub("", line, count=1).strip(JS_SPACE_CHARS))
                else:  # a wrapped item goes on
                    items[-1] += " " + line.strip(JS_SPACE_CHARS)
            said = [re.sub(f"[{JS_SPACE}]*[.;,]+$", "", item) for item in items]
            paragraph = blocks[0][:lead] + ["; ".join(item for item in said if item) + "."]
    text = " ".join(paragraph)[:MAX_SUMMARY_SOURCE]
    text = re.sub(r"</?[A-Za-z][^>]*>", "", text)
    text = re.sub(f"!?\\[((?:[^[\\]]|\\[[^\\]]*\\])+)\\]\\((?:[^(){JS_SPACE}]|\\([^()]*\\))*\\)", r"\1", text)
    text = re.sub(r"`|\*\*|(?<!\w)_|_(?!\w)", "", text, flags=re.ASCII)
    text = re.sub(f"[{JS_SPACE}]+", " ", text).strip(JS_SPACE_CHARS)
    while PROVENANCE.match(text):
        following = re.search(f"\\.[{JS_SPACE}]+(?=[A-Z`])", text)
        if not following:
            break
        text = text[following.end():]
    if not text:
        return None
    if len(text) <= SUMMARY_LIMIT:
        return text
    head = text[:SUMMARY_LIMIT]
    cut = head.rfind(". ")
    # The ported command measured the cut in UTF-16 units.
    if cut >= 0 and len(head[:cut].encode("utf-16-le")) // 2 > 80:
        return head[:cut + 1]
    return text[:SUMMARY_LIMIT - 1] + "…"


# An item's acceptance criteria: at most this many, each at most this long, as work-snapshot/1 holds them.
CRITERIA_LIMIT, CRITERION_LIMIT = 50, 600
CRITERIA_HEADING = re.compile(f"^#{{2,3}}[{JS_SPACE}]*Acceptance[{JS_SPACE}]+Criteria[{JS_SPACE}]*:?$", re.IGNORECASE | re.ASCII)
LIST_MARKER = re.compile(f"^[{JS_SPACE}]*(?:[-*+]|[0-9]+[.)])[{JS_SPACE}]+")


def _criterion(text: str) -> str | None:
    """One criterion as plain text on one line, with the summary's markup removed, shortened past its bound."""
    text = re.sub(r"</?[A-Za-z][^>]*>", "", text[:8 * CRITERION_LIMIT])
    text = re.sub(f"!?\\[((?:[^[\\]]|\\[[^\\]]*\\])+)\\]\\((?:[^(){JS_SPACE}]|\\([^()]*\\))*\\)", r"\1", text)
    text = re.sub(r"`|\*\*|(?<!\w)_|_(?!\w)", "", text, flags=re.ASCII)
    text = re.sub(f"[{JS_SPACE}]+", " ", text).strip(JS_SPACE_CHARS)
    if not text:
        return None
    return text if len(text) <= CRITERION_LIMIT else text[:CRITERION_LIMIT - 1].rstrip() + "…"


def _criteria(entries: list[str]) -> list[str] | None:
    found = [criterion for entry in entries if (criterion := _criterion(entry))]
    return found[:CRITERIA_LIMIT] or None


def criteria_of(description: object) -> list[str] | None:
    """A ticket's acceptance criteria: each item of the list under its "## Acceptance Criteria" heading, in order,
    or each paragraph there when it holds no list; None when there is no such heading or it holds nothing."""
    lines = (description if isinstance(description, str) else "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    fenced, heading = False, -1
    for index, line in enumerate(lines):
        if re.match(f"^[{JS_SPACE}]*(```|~~~)", line):
            fenced = not fenced
        if not fenced and CRITERIA_HEADING.match(line.strip(JS_SPACE_CHARS)):
            heading = index
            break
    if heading < 0:
        return None
    items: list[list[str]] = []
    paragraphs: list[list[str]] = [[]]
    listed = False
    for line in lines[heading + 1:]:
        bare = line.strip(JS_SPACE_CHARS)
        if re.match(f"^#{{1,6}}[{JS_SPACE}]", bare):
            break
        if not bare:
            if paragraphs[-1]:
                paragraphs.append([])
            continue
        if LIST_MARKER.match(line):
            listed = True
            items.append([LIST_MARKER.sub("", line, count=1)])
        elif listed and items:
            items[-1].append(line)  # a list item's continuation line
        else:
            paragraphs[-1].append(line)
    return _criteria([" ".join(item) for item in items] if listed else [" ".join(lines) for lines in paragraphs])


def criteria_of_adf(document: object) -> list[str] | None:
    """The same from an Atlassian Document Format description: the list items, or else the paragraphs, between an
    "Acceptance Criteria" heading and the next heading."""
    blocks = document.get("content") if isinstance(document, dict) else None
    if not isinstance(blocks, list):
        return None
    start = next((index for index, block in enumerate(blocks)
                  if isinstance(block, dict) and block.get("type") == "heading"
                  and CRITERIA_HEADING.match("## " + flatten_adf(block).strip())), None)
    if start is None:
        return None
    items, paragraphs = [], []
    for block in blocks[start + 1:]:
        if not isinstance(block, dict) or block.get("type") == "heading":
            break
        if block.get("type") in ("orderedList", "bulletList"):
            items += [" ".join(flatten_adf(item).split("\n")) for item in block.get("content") or []
                      if isinstance(item, dict) and item.get("type") == "listItem"]
        elif block.get("type") == "paragraph":
            paragraphs.append(" ".join(flatten_adf(block).split("\n")))
    return _criteria(items or paragraphs)


# An item's sections: at most this many level-2 heading titles, each at most this long, as work-snapshot/1 holds them.
SECTIONS_LIMIT, SECTION_LIMIT = 100, 200
# Asks for sections and the parent's outcome, as --sections and --outcome do: lead-setup sets it when it runs the
# binding's snapshot command, which a record's sync never does, so a record written by a generation from before those
# fields never reads one.
SECTIONS_ENV = "AGENT_SKILLS_SNAPSHOT_SECTIONS"


def _section(title: str) -> str | None:
    title = re.sub(f"[{JS_SPACE}]+", " ", title).strip(JS_SPACE_CHARS)
    if not title:
        return None
    return title if len(title) <= SECTION_LIMIT else title[:SECTION_LIMIT - 1].rstrip() + "…"


def sections_of(description: object) -> list[str]:
    """A ticket body's level-2 heading titles, trimmed, in order, leaving out a heading inside a fenced code block."""
    lines = (description if isinstance(description, str) else "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    fenced, found = False, []
    for line in lines:
        if re.match(f"^[{JS_SPACE}]*(```|~~~)", line):
            fenced = not fenced
            continue
        heading = re.match(f"^ {{0,3}}##[{JS_SPACE}]+(.*?)(?:[{JS_SPACE}]+#+)?[{JS_SPACE}]*$", line) if not fenced else None
        if heading and (title := _section(heading.group(1))):
            found.append(title)
    return found[:SECTIONS_LIMIT]


def sections_of_adf(document: object) -> list[str]:
    """The same from an Atlassian Document Format description: its level-2 headings, outside code blocks."""
    found: list[str] = []

    def walk(node: object) -> None:
        if not isinstance(node, dict) or node.get("type") == "codeBlock":
            return
        attrs = node.get("attrs") if isinstance(node.get("attrs"), dict) else {}
        if node.get("type") == "heading" and attrs.get("level") == 2:
            if (title := _section(flatten_adf(node))):
                found.append(title)
            return
        for child in node.get("content") or [] if isinstance(node.get("content"), list) else []:
            walk(child)

    walk(document)
    return found[:SECTIONS_LIMIT]


def outcome_of_adf(document: object) -> str | None:
    """An epic's outcome from an Atlassian Document Format description: the first paragraph after its level-2
    "Outcome" heading, as plain text within the summary's bound; None without one."""
    blocks = document.get("content") if isinstance(document, dict) else None
    if not isinstance(blocks, list):
        return None
    start = next((index for index, block in enumerate(blocks) if isinstance(block, dict)
                  and block.get("type") == "heading" and (block.get("attrs") or {}).get("level") == 2
                  and flatten_adf(block).strip() == "Outcome"), None)
    if start is None:
        return None
    for block in blocks[start + 1:]:
        if not isinstance(block, dict) or block.get("type") == "heading":
            return None
        if block.get("type") == "paragraph" and (text := _shorten(" ".join(flatten_adf(block).split()))):
            return text
    return None


def _linear_parent(key: str, issue: dict, outcome: bool = False) -> dict | None:
    """The parent's own state, as the children's are read; none when the answer doesn't give it. Asked for, its
    outcome too: the first paragraph under its "## Outcome", read as a summary is."""
    state = issue.get("state")
    kind = state.get("type") if isinstance(state, dict) else None
    if kind is None:
        return None
    if kind not in LINEAR_STATES:
        raise Failure(f"{_shown(key)} has a state type the snapshot does not know: {_shown(kind)}")
    said = summary_of(issue.get("description"), "Outcome") if outcome else None
    return {"subject": key, "state": LINEAR_STATES[kind], **({"outcome": said} if said else {})}


def linear_snapshot(args: argparse.Namespace, environ: dict, transport: Transport, deadline: float,
                    clock: Callable[[], float], sleep: Callable[[float], None]) -> dict:
    # A personal key goes in the Authorization header as it is. --site names Linear's API origin, as run-delivery's
    # Linear adapter reads it from this command, so the reads and the writes reach the same place.
    if args.site:
        parts = urllib.parse.urlsplit(args.site)
        loopback = parts.hostname in ("127.0.0.1", "localhost", "::1")
        # The key goes in the clear to whatever this names: never over plain HTTP off this machine.
        if (parts.scheme != "https" and not (parts.scheme == "http" and loopback)) or parts.path not in ("", "/") \
                or parts.query or parts.fragment:
            raise Failure("usage: --site must be an https origin, such as https://api.linear.app")
    api = f"{args.site.rstrip('/')}/graphql" if args.site else LINEAR_API
    client = Client(api, _credential(environ, args.token_env), transport, deadline, clock, sleep)
    items: list[dict] = []
    seen: set[str] = set()
    cursors: set[str] = set()
    after = None
    parent: dict | None = None
    while True:
        # Asked for the epic's outcome, the query reads the parent's description too.
        query = LINEAR_QUERY.replace("    state { type }\n", "    state { type }\n    description\n", 1) \
            if args.outcome else LINEAR_QUERY
        answer = client.post(api, {"query": query, "variables": {"parent": args.parent, "after": after}})
        if not isinstance(answer, dict):
            raise Failure("Linear's answer could not be read")
        errors = answer.get("errors")
        if errors:
            messages = [error.get("message") if isinstance(error, dict) else None for error in errors] \
                if isinstance(errors, list) else [None]
            raise Failure("Linear refused: " + "; ".join(_shown(message or "error") for message in messages))
        data = answer.get("data")
        issue = data.get("issue") if isinstance(data, dict) else None
        if issue is None:
            raise Failure(f"the tracker has no issue {_shown(args.parent)}")
        if parent is None:
            parent = _linear_parent(args.parent, issue, args.outcome)
        try:
            children = issue["children"]
            nodes = children["nodes"]
            page = children["pageInfo"]
            for node in nodes:
                if client.remaining() <= 0:
                    raise Failure("the deadline passed before the snapshot was complete")
                identifier = _text(node["identifier"], "a child's identifier")
                # A child listed on two pages is kept once, as the tracker first listed it.
                if identifier in seen:
                    continue
                seen.add(identifier)
                state = LINEAR_STATES.get(node["state"]["type"])
                if state is None:
                    raise Failure(f"{_shown(identifier)} has a state type the snapshot does not know: "
                                  f"{_shown(node['state']['type'])}")
                blockers: list[str] = []
                for relation in node["inverseRelations"]["nodes"]:
                    if relation["issue"] is None:
                        continue
                    blocker = _text(relation["issue"]["identifier"], f"a blocker of {_shown(identifier)}")
                    # A child blocked by the parent itself is no dependency the record can hold.
                    if relation["type"] == "blocks" and blocker not in (identifier, args.parent) \
                            and blocker not in blockers:
                        blockers.append(blocker)
                item = {"subject": identifier, "title": _text(node["title"], f"{_shown(identifier)}'s title")}
                summary = summary_of(node.get("description"))
                if summary is not None:
                    item["summary"] = summary
                criteria = criteria_of(node.get("description"))
                if criteria is not None:
                    item["criteria"] = criteria
                if args.sections and "description" in node:
                    item["sections"] = sections_of(node["description"])
                item["state"] = state
                # The state's own name, for readiness to read beside the move targets; an answer without one gives none.
                if node["state"].get("name") is not None:
                    item["status"] = _text(node["state"]["name"], f"{_shown(identifier)}'s state name")
                if blockers:
                    item["blockedBy"] = blockers
                items.append(item)
                _check_cap(len(items))
            has_next = page["hasNextPage"]
            after = page.get("endCursor")
            if not isinstance(has_next, bool):
                raise TypeError("hasNextPage")
        except (KeyError, TypeError, AttributeError):
            raise Failure("Linear's answer is not the shape of a children listing") from None
        if has_next is not True:
            return {"source": "tracker", "items": items, **({"parent": parent} if parent else {})}
        # A page that names no new place to go on from would be read forever.
        if not isinstance(after, str) or not after or after in cursors:
            raise Failure(f"Linear gave no next page for the children of {_shown(args.parent)}")
        cursors.add(after)


# GitHub

GITHUB_API = "https://api.github.com"
GITHUB_HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
GITHUB_RANK = {"open": 0, "draft": 0, "merged": 1, "closed": 2}
LINK_NEXT = re.compile(r'<([^>]+)>\s*;\s*rel="next"')


def _named_subjects(title: str) -> list[str]:
    """The subjects a title opens with, as ``[A-1]: ...``, ``[A-1, A-2]: ...`` or ``A-1: ...``."""
    named = re.match(r"^\[([^\]]+)\]", title.strip()) or re.match(r"^([^\s:\[\]]+):\s", title.strip())
    return [part for part in re.split(r"[\s,]+", named.group(1)) if part] if named else []


def github_snapshot(args: argparse.Namespace, environ: dict, transport: Transport, deadline: float,
                    clock: Callable[[], float], sleep: Callable[[float], None], cwd: Path | None) -> dict:
    try:
        pattern = re.compile(args.subject_pattern)
    except re.error:
        raise Failure("--subject-pattern does not compile") from None
    host = args.host.lower()
    keys, started, program = _ship_keys(args, cwd)
    if program:
        subjects, since = set(), _moment(args.since, "--since") if args.since else started
        if since is None or not keys:
            return {"source": "forge", "items": [], "ships": []}
    else:
        subjects, since = _record(args.binding, cwd, args.since, args.state_dir)
    client = Client(GITHUB_API, f"Bearer {_credential(environ, args.token_env)}", transport, deadline, clock, sleep,
                    headers=GITHUB_HEADERS, budget=_forge_budget(host, environ, args.token_env, clock, sleep),
                    cache=_forge_cache(host, environ, args.token_env, args.cache_seconds, clock))
    repository = f"{urllib.parse.quote(args.owner, safe='')}/{urllib.parse.quote(args.repo, safe='')}"
    default_branch = None
    if keys or program:
        about = client.get(f"{GITHUB_API}/repos/{repository}")
        default_branch = _branch(about.get("default_branch") if isinstance(about, dict) else None)
        if default_branch is None:
            raise Failure("the repository names no default branch")
    query = urllib.parse.urlencode({"state": "all", "sort": "created", "direction": "desc", "per_page": "100"})
    url: str | None = f"{GITHUB_API}/repos/{repository}/pulls?{query}"
    chosen: dict[str, tuple[dict, str, str]] = {}
    ships: list[dict] = []
    count = 0
    read: set[str] = set()
    while url:
        if url in read:
            raise Failure("the pull request listing named a page it had already given")
        read.add(url)
        page = client.get(url)
        if not isinstance(page, list):
            raise Failure("the pull request answer is not a list")
        reached_since = False
        for pull in page:
            if not isinstance(pull, dict):
                raise Failure("a pull request is not an object")
            where = f"pull request {_shown(pull.get('number'))}"
            if _moment(pull.get("created_at"), f"{where}'s created_at") < since:
                # Newest first: everything after this was made before the since time too.
                reached_since = True
                continue
            head = pull.get("head") if isinstance(pull.get("head"), dict) else {}
            shipped = ship_key(head.get("ref"), keys)
            if program and not shipped:
                # A program's window only grows: only its ship pull requests are read, and only they count.
                continue
            # Only pull requests in the window count toward the cap.
            count += 1
            _check_cap(count)
            raw_state = pull.get("state")
            if raw_state == "open":
                state = "draft" if pull.get("draft") is True else "open"
            elif raw_state == "closed":
                state = "merged" if pull.get("merged_at") else "closed"
            else:
                raise Failure(f"{where} is in a state the snapshot does not know: {_shown(raw_state)}")
            title = _text(pull.get("title"), f"{where}'s title")
            # The latest of a kind by when it merged or closed, not by a later comment.
            when = pull.get("merged_at") or pull.get("closed_at") or pull.get("updated_at")
            when_moment = _moment(when, f"{where}'s merged_at, closed_at or updated_at").isoformat()
            if shipped:
                target = pull.get("base") if isinstance(pull.get("base"), dict) else {}
                merged_at = _moment(pull["merged_at"], f"{where}'s merged_at").strftime("%Y-%m-%dT%H:%M:%S.%fZ") \
                    if state == "merged" else None
                ships.append(_ship(shipped, title, state, head["ref"], target.get("ref"), where, pull.get("html_url"),
                                   host, merged_at))
            for subject in _named_subjects(title):
                if subject not in subjects or not pattern.search(subject):
                    continue
                current = chosen.get(subject)
                if current is None or GITHUB_RANK[state] < GITHUB_RANK[current[1]] or (
                        GITHUB_RANK[state] == GITHUB_RANK[current[1]] and when_moment > current[2]):
                    chosen[subject] = (pull, state, when_moment)
        if reached_since:
            break
        link = client.last_headers.get("link") or ""
        following = LINK_NEXT.search(link)
        if following is None and 'rel="next"' in link:
            raise Failure("the pull request listing's next link could not be read")
        url = following.group(1) if following else None
    items = []
    for subject in sorted(chosen):
        pull, state, _ = chosen[subject]
        item = {"subject": subject, "title": pull["title"], "state": state}
        if state == "merged":
            item["mergedAt"] = _moment(pull["merged_at"], "merge time").strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        href = pull.get("html_url")
        if isinstance(href, str) and _origin(href) == ("https", host, 443):
            item["changeRequest"] = href
        head = pull.get("head")
        for field, end in (("sourceBranch", head), ("destinationBranch", pull.get("base"))):
            named = _branch(end.get("ref")) if isinstance(end, dict) else None
            if named:
                item[field] = named
        sha = head.get("sha") if isinstance(head, dict) else None
        # A head that is not a full commit, such as a deleted fork's, is left out.
        if isinstance(sha, str) and COMMIT.match(sha):
            item["head"] = sha
        items.append(item)
    return _forge(items, ships, keys, program, default_branch)


def _forge(items: list[dict], ships: list[dict], keys: list[str], program: bool, default_branch: str | None) -> dict:
    """A forge snapshot: its items and, when it was given ship keys, its ships and the default branch."""
    if not (keys or program):
        return {"source": "forge", "items": items}
    return {"source": "forge", "items": items, "ships": _ships_sorted(ships), "defaultBranch": default_branch}


# Command line


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # One line, never the usage block.
        raise Failure(f"usage: {message}")


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(description="Print a delivery's tracker or forge snapshot.", add_help=False)
    parser.add_argument("--kind", required=True, choices=("jira", "bitbucket", "linear", "github"))
    parser.add_argument("--timeout-seconds", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument("--cache-seconds", type=float, default=forge_budget.CACHE_SECONDS)
    parser.add_argument("--now")
    parser.add_argument("--token-env", required=True)
    parser.add_argument("--user-env")
    parser.add_argument("--site")
    parser.add_argument("--parent")
    parser.add_argument("--canceled-statuses")
    parser.add_argument("--blocks-link", default="Blocks")
    parser.add_argument("--scope", action="append")
    parser.add_argument("--status-state", action="append")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--workspace")
    parser.add_argument("--repo")
    parser.add_argument("--binding")
    parser.add_argument("--state-dir")
    parser.add_argument("--subject-pattern")
    parser.add_argument("--since")
    parser.add_argument("--owner")
    parser.add_argument("--host")
    parser.add_argument("--ship-key", action="append")
    parser.add_argument("--program")
    parser.add_argument("--sections", action="store_true",
                        help="give each tracker item its body's level-2 heading titles, as lead-setup checks them")
    parser.add_argument("--outcome", action="store_true",
                        help="give the parent its `## Outcome` paragraph, as lead-setup drafts the outcome from it")
    return parser


REQUIRED = {"jira": ("site", "parent", "user_env"), "bitbucket": ("workspace", "repo", "binding", "subject_pattern"),
            "linear": ("parent",), "github": ("owner", "repo", "binding", "subject_pattern")}
# The web host a forge's change request links are kept on, unless --host names another.
HOSTS = {"bitbucket": "bitbucket.org", "github": "github.com"}


def run(argv: list[str], *, environ: dict, transport: Transport = urllib_transport,
        clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
        cwd: Path | None = None) -> tuple[int, str, str]:
    """The exit code, stdout and stderr of one snapshot."""
    credentials: list[str] = []
    secrets: list[str] = []
    try:
        args = _parser().parse_args(argv)
        # lead-setup's ask, in the environment, is for both of its fields.
        args.sections = args.sections or environ.get(SECTIONS_ENV) == "1"
        args.outcome = args.outcome or environ.get(SECTIONS_ENV) == "1"
        # Whatever a provider echoes back, the token never reaches stdout, and
        # neither the token nor the user reaches stderr.
        token = environ.get(args.token_env or "")
        user = environ.get(args.user_env or "") if args.user_env else None
        encode = lambda text: base64.b64encode(text.encode("utf-8")).decode("ascii")  # noqa: E731
        if token:
            credentials = [token, encode(token)] + ([encode(f"{user}:{token}")] if user else [])
        secrets = sorted(credentials + ([user, encode(user)] if user else []), key=len, reverse=True)
        for name in ("ship_key", "program"):
            if args.kind not in HOSTS and getattr(args, name):
                raise Failure(f"usage: --{name.replace('_', '-')} is for --kind bitbucket and github only")
        if args.program and args.state_dir:
            raise Failure("usage: --state-dir reads a record, and --program reads a program instead: give one")
        if args.program and args.ship_key:
            raise Failure("usage: --program names its members' keys as the ship keys: give no --ship-key with it")
        for name in REQUIRED[args.kind]:
            if name == "binding" and args.program:
                continue
            if not getattr(args, name):
                raise Failure(f"usage: --{name.replace('_', '-')} is required for --kind {args.kind}")
        if not 0 < args.timeout_seconds <= 600:
            raise Failure("usage: --timeout-seconds must be above 0 and at most 600")
        if not 0 <= args.cache_seconds <= forge_budget.CACHE_MOST:
            raise Failure(f"usage: --cache-seconds must be from 0 to {forge_budget.CACHE_MOST:g}")
        now = _moment(args.now, "--now") if args.now else datetime.datetime.now(datetime.timezone.utc)
        deadline = clock() + args.timeout_seconds
        args.host = args.host or HOSTS.get(args.kind)
        for name in ("scope", "status_state", "check"):
            if args.kind != "jira" and getattr(args, name):
                raise Failure(f"usage: --{name.replace('_', '-')} is for --kind jira only")
        if args.kind == "jira":
            document = jira_snapshot(args, environ, transport, deadline, clock, sleep, cwd)
        elif args.kind == "bitbucket":
            document = bitbucket_snapshot(args, environ, transport, deadline, clock, sleep, cwd)
        elif args.kind == "linear":
            document = linear_snapshot(args, environ, transport, deadline, clock, sleep)
        else:
            document = github_snapshot(args, environ, transport, deadline, clock, sleep, cwd)
        snapshot = document if "check" in document else {"takenAt": now.strftime("%Y-%m-%dT%H:%M:%SZ"), **document}
        try:
            json.dumps(snapshot, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError:
            raise Failure("the provider's text holds a character that is not Unicode") from None
        out = json.dumps(snapshot, ensure_ascii=True, sort_keys=True) + "\n"
        if any(credential in out for credential in credentials):
            raise Failure("the provider's answer holds a credential")
        return 0, out, ""
    except Failure as failure:
        text = " ".join(str(failure).split())
        for secret in secrets:
            text = text.replace(secret, "[redacted]")
        text = LINEAR_KEY.sub("[redacted]", text)
        return 1, "", f"snapshot: {text[:300]}\n"
    except Exception as error:  # Only the type: an exception's text may hold what it was given.
        return 1, "", f"snapshot: unexpected failure ({type(error).__name__})\n"


def main() -> int:
    code, out, err = run(sys.argv[1:], environ=dict(os.environ))
    sys.stdout.buffer.write(out.encode("ascii"))
    sys.stderr.buffer.write(err.encode("utf-8", errors="backslashreplace"))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
