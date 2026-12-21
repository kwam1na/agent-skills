#!/usr/bin/env python3
"""Opt-in coordination on one GitHub issue. No delivery record, dispatcher or publisher participates."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import socket
import stat
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

# Earlier workflow generations have no shared account budget. Only load the installed sibling.
ORCHESTRATION = Path(__file__).resolve().parents[2] / "orchestrate-work" / "scripts"
if (ORCHESTRATION / "forge_budget.py").is_file():
    sys.path.insert(0, str(ORCHESTRATION))
    import forge_budget
else:
    forge_budget = None

LIMIT = 64
COMMENT_LIMIT = 5000
TOKEN = r"[a-z0-9][a-z0-9_-]{0,63}"
KINDS = ("REQUEST", "ACK", "CONFLICT", "LANDED")
HEADER = re.compile(rf"({'|'.join(KINDS)}) ({TOKEN}) → ({TOKEN}) · ({TOKEN})")
GROUP_REPLY = re.compile(rf"(ACK|CONFLICT) ({TOKEN}) → ({TOKEN}) · ({TOKEN}(?:, {TOKEN})+)")
SHA = r"[a-f0-9]{40}(?:[a-f0-9]{24})?"
ACCESS_FIELD = r"(?:password|passwd|token|secret|(?:api|private|access)[-_ ]?key|credential|authorization|cookie)"
PRIVATE = re.compile(
    r"gh[pousr]_|github_pat_|\bbearer\s+|"
    rf"{ACCESS_FIELD}[a-z0-9_-]*['\"]?\s*[:=]|"
    rf"(?<![a-z0-9_-])--?[a-z0-9_-]*{ACCESS_FIELD}[a-z0-9_-]*\s+\S|"
    r"(?:^|[^a-z0-9_.-])(?:~?/|[a-z]:[\\/]|\\\\)|"
    r"(?:^|[^a-z0-9_.-])\.(?:\.|env|git|orchestration|ssh|aws|npmrc|netrc)(?=[.\\/\s]|$)",
    re.IGNORECASE,
)


class Held(Exception):
    """A local precondition did not hold."""


class Uncertain(Exception):
    """The forge could not prove the outcome."""


def require(condition, message):
    if not condition:
        raise Held(message)


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def options(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--repository", required=True, metavar="OWNER/NAME")
    parser.add_argument("--issue", required=True, type=int)
    for role in ("lead", "peer"):
        parser.add_argument("--" + role, required=True, metavar="PROGRAM=LOGIN")
    subs = parser.add_subparsers(dest="command", required=True)
    for name in ("read", "identify", "revoke", "reconcile"):
        subs.add_parser(name)
    subs.add_parser("transfer").add_argument("--writer", required=True)
    send = subs.add_parser("send", allow_abbrev=False)
    send.add_argument("kind", choices=KINDS)
    send.add_argument("request")
    send.add_argument("--path", action="append", default=[])
    send.add_argument("--timing")
    send.add_argument("--commit")
    send.add_argument("--note")
    return parser.parse_args(argv)


def configured(root, repo):
    """Read the lead's forge setting without loading a harness or invoking a checkout's adapter."""
    folder = root / ".agents"
    views = folder / "delivery-views.json"
    settings = folder / "run-delivery.json"
    if not settings.exists():
        settings = folder / "flow.json"
    forges = json.loads(views.read_bytes()).get("forges", []) if views.exists() else []
    own = json.loads(settings.read_bytes()).get("forge", {}) if settings.exists() else {}
    require(not os.environ.get("RUN_DELIVERY_CONFIG") and not os.environ.get("DELIVERY_FLOW_CONFIG") and
            not own.get("argv"), "use the built-in GitHub adapter in the lead checkout")
    adapter, repository = own.get("adapter"), own.get("repository")
    if forges:
        first = forges[0]
        require(first["name"].lower() == "github" and first["repository"] == repo,
                "select the GitHub repository configured for delivery")
        adapter, repository = own.get("adapter", "github"), own.get("repository", repo)
    require(adapter == "github" and repository == repo, "configure the same GitHub repository for delivery")


def participant(value):
    name, _, login = value.partition("=")
    require(re.fullmatch(TOKEN, name) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", login),
            "name each program and its GitHub login as program=login")
    return name, login.lower()


def outbound(args, sender, peer):
    require(re.fullmatch(TOKEN, args.request), "use a short, stable request id")
    require(len(args.path) <= 20, "name at most twenty repository paths")
    fields = [sender, peer, args.request, *args.path, args.timing, args.note]
    require(not any(PRIVATE.search(value) for value in fields if value), "remove private paths and access values")
    lines = [f"{args.kind} {sender} → {peer} · {args.request}", ""]
    for path in args.path:
        require(re.fullmatch(r"[A-Za-z0-9_.*/-]{1,240}", path) and
                not set(path.split("/")) & {"", ".", ".."},
                "name only public repository-relative paths")
        lines.append("Path: " + path)
    for field, value in (("Timing", args.timing), ("Note", args.note)):
        if value is not None:
            require(value.strip() and value.isprintable() and len(value) <= 500,
                    "use one short public line without private values")
            lines.append(f"{field}: {value}")
    if args.commit is not None:
        require(re.fullmatch(SHA, args.commit), "supply a full commit hash")
        lines.append("Commit: " + args.commit)
    require((args.kind != "LANDED" or args.commit) and len(lines) > 2,
            "include public details and a full commit for LANDED")
    return "\n".join(lines)


class NotCalled(Uncertain):
    """The transport never ran because admission was refused."""


def call_github(argv, data, env):
    budget = None
    if forge_budget is not None:
        # --hostname selects github.com even if the default GitHub CLI host is different.
        account = forge_budget.github_account({**env, "GH_HOST": "github.com"})
        budget = forge_budget.Budget(*account, environ=env)
        if not budget.acquire("review", time.time() + 30).admitted:
            raise NotCalled("The GitHub request budget is on hold. Read again later.")
    try:
        result = subprocess.run(argv, input=data, capture_output=True, timeout=30, env=env)
    except (OSError, subprocess.TimeoutExpired):
        if budget is not None:
            budget.report()
        raise
    if budget is not None:
        if result.returncode:
            limited = re.search(rb"\bHTTP 429\b|API rate limit exceeded|secondary rate limit",
                                result.stderr, re.IGNORECASE)
            budget.report(limited=bool(limited))
        else:
            budget.report(status=200)
    return result


def api(endpoint, body=None, *, env=None):
    """Use the GitHub adapter's gh sign-in. Never print its diagnostics, retry a write or select another account."""
    argv = ["gh", "api", "--hostname", "github.com", "--method", "POST" if body else "GET", endpoint]
    data = None
    if body is not None:
        argv.extend(["--input", "-"])
        data = json.dumps({"body": body}, ensure_ascii=False).encode("utf-8")
    try:
        result = call_github(argv, data, env if env is not None else os.environ.copy())
        if result.returncode:
            raise Uncertain("GitHub failed or limited this request. Check access and read again.")
        return json.loads(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        raise Uncertain("GitHub returned no usable response. Read again.") from error


def history(scope, *, env=None):
    """Read a complete, stable cut. Even a short page in the middle must not look like silence."""
    repo, issue = scope["repository"], scope["issue"]
    endpoint = f"repos/{repo}/issues/{issue}"
    link = f"https://github.com/{repo}/issues/{issue}"
    authors = {scope["lead"]: scope["author"], scope["peer"]: scope["peerAuthor"]}
    messages = []
    seen = set()
    try:
        meta = api(endpoint, env=env)
        count = meta["comments"]
        if ("pull_request" in meta or meta["html_url"] != link or meta["number"] != issue or
                type(count) is not int or count < 0):
            raise Uncertain("Select a discussion issue on the configured repository.")
        for start in range(0, count, 100):
            rows = api(f"{endpoint}/comments?per_page=100&page={1 + start // 100}", env=env)
            if not isinstance(rows, list) or len(rows) != min(100, count - start):
                raise Uncertain("Incomplete comment history. Read again.")
            for row in rows:
                number, author, body = row["id"], row["user"]["login"], row["body"]
                if (type(number) is not int or number <= 0 or number in seen or
                        row["html_url"] != f"{link}#issuecomment-{number}" or
                        row["issue_url"] != f"https://api.github.com/{endpoint}"):
                    raise Uncertain("Duplicate or misplaced comment. Read again.")
                seen.add(number)
                first = body.partition("\n")[0].removesuffix("\r")
                header = HEADER.fullmatch(first) or GROUP_REPLY.fullmatch(first)
                if not header:
                    continue
                kind, sender, recipient, request = header.groups()
                ids = request.split(", ")
                if len(set(ids)) != len(ids):
                    continue
                if {sender, recipient} != set(authors) or author.lower() != authors[sender]:
                    continue
                commits = re.findall(rf"^Commit: ({SHA})\r?$", body, re.MULTILINE)
                messages.append(dict(kind=kind, sender=sender, recipient=recipient, request=request, author=author,
                                     permalink=row["html_url"], at=row["created_at"], body=body,
                                     commit=commits[0] if len(commits) == 1 else None))
        after = api(endpoint, env=env)
        if any(meta[k] != after[k] for k in ("comments", "updated_at", "number", "html_url")):
            raise Uncertain("The issue changed during the read. Read again.")
    except (KeyError, TypeError, AttributeError) as error:
        raise Uncertain("Unreadable issue history. Read again.") from error
    return count, messages


def requests(messages):
    """Only replies following a request in the opposite direction can answer it. Keep corrections in history."""
    groups = defaultdict(list)
    for message in messages:
        sender, recipient = message["sender"], message["recipient"]
        if message["kind"] == "REQUEST":
            groups[(sender, recipient, message["request"])].append(message)
        else:
            # A shared reply is one comment. Route it only to earlier requests in the opposite direction.
            for request in message["request"].split(", "):
                prior = groups.get((recipient, sender, request))
                if prior:
                    prior.append(message)
    found = []
    for (sender, recipient, request), rows in groups.items():
        originals = [m for m in rows if m["kind"] == "REQUEST"]
        following = rows[1:]
        responses = [m for m in following if m["kind"] in ("ACK", "CONFLICT")]
        landings = [dict(commit=m["commit"], permalink=m["permalink"]) for m in following if m["kind"] == "LANDED"]
        commits = {row["commit"] for row in landings}
        landing = "reported" if landings else "unreported"
        if len(originals) != 1 or None in commits or len(commits) != len(landings):
            landing, landings = "uncertain", []
        timing, reply = "unanswered", None
        if len(originals) != 1 or len(responses) > 1:
            timing = "uncertain"
        elif responses:
            timing = "acknowledged" if responses[0]["kind"] == "ACK" else "conflict"
            reply = responses[0]["permalink"]
        found.append(dict(sender=sender, recipient=recipient, request=request, timing=timing, reply=reply,
                          permalink=originals[0]["permalink"], landing=landing, landings=landings))
    return found


def receipt(messages, scope, key, expected):
    """A routing header is insufficient. A later landing can name a different commit under the same header."""
    kind, request = key.split()
    matching = [m for m in messages if m["sender"] == scope["lead"] and m["kind"] == kind and
                m["request"] == request]
    exact = [m for m in matching if digest(m["body"]) == expected]
    sender = scope["lead"] if kind == "REQUEST" else scope["peer"]
    thread = next((r for r in requests(messages) if r["sender"] == sender and r["request"] == request), None)
    if not thread or thread["timing"] == "uncertain" or len(exact) != 1:
        return None
    link = exact[0]["permalink"]
    if link in (thread["permalink"], thread["reply"]) or any(row["permalink"] == link for row in thread["landings"]):
        return link
    return None


def persist(path, record):
    """A crash at any point before a confirmed receipt must leave the reservation in place."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        try:
            stream.write((json.dumps(record, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(stream.name, path)
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(stream.name).unlink(missing_ok=True)


def send(path, grant, args):
    scope, pending = grant["scope"], grant["pending"]
    require(grant["state"] == "active", "this writer was revoked")
    body = outbound(args, scope["lead"], scope["peer"])
    key, expected = f"{args.kind} {args.request}", digest(body)
    # On github.com a preconfigured CLI environment takes precedence over the switchable stored sign-in.
    env = os.environ.copy()
    require(env.get("GH_TOKEN", "").strip() or env.get("GITHUB_TOKEN", "").strip(),
            "sending requires a fixed GitHub CLI environment")
    require(api("user", env=env)["login"].lower() == scope["author"], "check the designated GitHub account")
    count, rows = history(scope, env=env)
    if key in pending and pending[key] != expected:
        raise Uncertain("Reconcile the previous payload before changing it.")
    link = receipt(rows, scope, key, expected)
    if not link and key not in pending:
        require(count < COMMENT_LIMIT, "choose a new issue after 5,000 comments")
        threads = requests(rows)
        if args.kind != "REQUEST":
            thread = next((r for r in threads if r["sender"] == scope["peer"] and r["request"] == args.request), None)
            require(thread, "select an incoming request")
            if thread["timing"] == "uncertain" or (args.kind in ("ACK", "CONFLICT") and thread["reply"]):
                raise Uncertain("The request already has a response or is ambiguous. Check the thread.")
            if args.kind == "LANDED" and thread["landing"] == "uncertain":
                raise Uncertain("Resolve the conflicting landing reports before sending.")
            opposite = "CONFLICT" if args.kind == "ACK" else "ACK"
            if args.kind in ("ACK", "CONFLICT") and f"{opposite} {args.request}" in pending:
                raise Uncertain("Reconcile the previous reply before changing it.")
        prior = [m for m in rows if m["sender"] == scope["lead"] and m["kind"] == args.kind and
                 m["request"] == args.request]
        if prior and (args.kind != "LANDED" or any(m["commit"] == args.commit for m in prior)):
            raise Uncertain("This identity already has a different or ambiguous message. Check the thread.")
        require(len(pending) < LIMIT, "pending store full. Reconcile earlier sends first")
        # Finish the preflight before reserving. A failed account lookup leaves every older reservation intact.
        require(api("user", env=env)["login"].lower() == scope["author"], "the active GitHub account changed")
        pending[key] = expected
        persist(path, grant)
        try:
            api(f"repos/{scope['repository']}/issues/{scope['issue']}/comments", body, env=env)
        except NotCalled:
            del pending[key]  # No post was attempted.
            persist(path, grant)
            raise
        except Uncertain:
            pass  # Even a success response needs the same independent, complete read.
        _, observed = history(scope, env=env)
        link = receipt(observed, scope, key, expected)
    if not link:
        raise Uncertain("No unique exact receipt. The reservation remains. Reconcile without reposting.")
    if key in pending:
        del pending[key]
        persist(path, grant)
    return dict(status="confirmed", permalink=link)


def writer(args, scope, root, home):
    import fcntl

    route = [scope[k] for k in ("repository", "issue", "lead", "peer")]
    folder = home / ".local/share/run-delivery/lead-coordination" / digest(json.dumps(route))
    resolved = folder.resolve()
    require(not resolved.is_relative_to(root.resolve()) and
            not any((parent / ".git").exists() for parent in (resolved, *resolved.parents)),
            "keep the private writer store outside every checkout")
    if args.command == "identify":
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = folder.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
            "use a private writer directory owned by this account")
    path = folder / "writer.json"
    lock = os.open(folder, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        # No command chooses its own grant. Bind the operator's designation to a unique local store even when two
        # machines have the same login, hostname and home path. Never replace a lost identity under an existing grant.
        marker = folder / "identity.json"
        if args.command == "identify" and not marker.exists() and not path.exists():
            persist(marker, secrets.token_hex(32))
        require(stat.S_ISREG(marker.lstat().st_mode), "restore the original local identity")
        nonce = json.loads(marker.read_bytes())
        require(re.fullmatch("[a-f0-9]{64}", nonce), "restore the original local identity")
        identity = digest(json.dumps([socket.gethostname(), os.getuid(), str(resolved), info.st_ino, nonce]))
        initial = dict(version=1, scope=scope, writer=identity, state="active", successor=None, pending={})
        if args.command == "identify":
            return dict(status="identified", writer=identity, file=str(path),
                        template=None if path.exists() else initial)
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
                "use a private writer grant owned by this account")
        grant = json.loads(path.read_bytes())
        require(set(grant) == set(initial) and grant["scope"] == scope and grant["writer"] == identity and
                grant["version"] == 1 and grant["state"] in ("active", "revoked", "transferred"),
                "use the designated machine, store and lead pair")
        pending = grant["pending"]
        require(isinstance(pending, dict) and len(pending) <= LIMIT and
                all(re.fullmatch(rf"({'|'.join(KINDS)}) {TOKEN}", k) and re.fullmatch(r"[0-9a-f]{64}", v)
                    for k, v in pending.items()), "restore the complete pending record")
        if grant["state"] == "transferred":
            # A lost transfer response is recoverable only for its original successor.
            require(args.command == "transfer" and grant["successor"] == args.writer and not pending,
                    "this writer has transferred its grant")
            return dict(status="transferred", grant={**initial, "writer": args.writer})
        require(grant["successor"] is None, "restore the original writer grant")
        if args.command == "send":
            return send(path, grant, args)
        if args.command == "reconcile":
            _, messages = history(scope)
            links = {k: receipt(messages, scope, k, value) for k, value in pending.items()}
            grant["pending"] = {k: value for k, value in pending.items() if not links[k]}
            persist(path, grant)
            return dict(status="uncertain" if grant["pending"] else "confirmed", receipts=links)
        if args.command == "revoke":
            grant["state"] = "revoked"
            persist(path, grant)
            return dict(status="revoked", pending=len(pending))
        require(grant["state"] == "revoked" and not pending, "revoke and reconcile this writer before transfer")
        require(re.fullmatch("[a-f0-9]{64}", args.writer) and args.writer != identity, "identify a replacement store")
        grant.update(state="transferred", successor=args.writer)
        persist(path, grant)
        return dict(status="transferred", grant={**initial, "writer": args.writer})
    finally:
        os.close(lock)


def run(argv, root, home):
    args = options(argv)
    try:
        require(os.name == "posix", "coordination requires a POSIX host")
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", args.repository) and
                args.repository.split("/")[1] not in (".", "..") and args.issue > 0, "select a repository and issue")
        configured(root, args.repository)
        lead, author = participant(args.lead)
        peer, peer_author = participant(args.peer)
        require(lead != peer, "choose two distinct leads")
        scope = dict(repository=args.repository, issue=args.issue, lead=lead, peer=peer,
                     author=author, peerAuthor=peer_author)
        if args.command == "read":
            count, messages = history(scope)
            return dict(status="complete", scope=scope, commentCount=count, requests=requests(messages), messages=messages)
        return writer(args, scope, root, home)
    except Held as error:
        return dict(status="held", reason=str(error))
    except Uncertain as error:
        return dict(status="uncertain", reason=str(error))
    except (OSError, KeyError, IndexError, ValueError, TypeError, AttributeError):
        return dict(status="held", reason="Check the configured forge, private writer grant and durable storage.")


if __name__ == "__main__":
    answer = run(sys.argv[1:], Path.cwd(), Path.home())
    print(json.dumps(answer, indent=2))
    sys.exit(1 if answer["status"] in ("held", "uncertain") else 0)
