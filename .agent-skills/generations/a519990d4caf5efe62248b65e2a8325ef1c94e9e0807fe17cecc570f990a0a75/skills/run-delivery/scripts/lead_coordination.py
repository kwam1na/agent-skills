#!/usr/bin/env python3
"""Opt-in coordination on one configured forge discussion. No delivery record or publisher participates."""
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
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote_plus, urlsplit

# Earlier workflow generations have no shared account budget. Only load the installed sibling.
ORCHESTRATION = Path(__file__).resolve().parents[2] / "orchestrate-work" / "scripts"
if (ORCHESTRATION / "forge_budget.py").is_file():
    sys.path.insert(0, str(ORCHESTRATION))
    import forge_budget
else:
    forge_budget = None

LIMIT = 64
COMMENT_LIMIT = 5000
GITHUB_COM = ("github.com", 443)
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
    parser.add_argument("--repository", required=True)
    parser.add_argument("--issue", required=True, metavar="THREAD")
    parser.add_argument("--origin", help="select one of several privately trusted HTTPS origins")
    for role in ("lead", "peer"):
        parser.add_argument("--" + role, required=True, metavar="PROGRAM=ACCOUNT")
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


def parse(raw):
    def unique(pairs):
        result = dict(pairs)
        if len(pairs) != len(result):
            raise ValueError("duplicate key")
        return result

    return json.loads(raw, object_pairs_hook=unique)


def identifier(value):
    return (isinstance(value, str) and 0 < len(value) <= 512 and value.isprintable() and value == value.strip()
            and not PRIVATE.search(value))


def configured(root, repo):
    """Mirror Config's forge precedence, without importing a harness or running a repository command."""
    folder = root / ".agents"
    require(not os.environ.get("RUN_DELIVERY_CONFIG") and not os.environ.get("DELIVERY_FLOW_CONFIG"),
            "use the lead checkout's forge settings without an environment override")

    def settings(name, missing=None):
        path = folder / name
        try:
            require(not folder.is_symlink() and stat.S_ISREG(path.lstat().st_mode),
                    "use regular files for the delivery configuration")
        except FileNotFoundError:
            return missing
        value = parse(path.read_bytes())
        require(isinstance(value, dict), "check the delivery configuration")
        return value

    own = settings("run-delivery.json")
    if own is None:
        own = settings("flow.json", {})
    require(not own or own.get("schemaVersion") == "delivery-flow/1", "check the delivery settings version")
    forge = own.get("forge", {})
    forges = settings("delivery-views.json", {}).get("forges", [])
    require(isinstance(forge, dict) and isinstance(forges, list), "check the delivery forge configuration")
    origin = None
    if forges:
        first = forges[0]
        derived = dict(adapter=first["name"].lower(), repository=first["repository"])
        if derived["adapter"] == "github":
            origin = github_origin(first)
        snapshot = settings("orchestration.json", {}).get("state", {}).get("forgeSnapshot", {}).get("argv", [])
        require(isinstance(snapshot, list) and all(isinstance(item, str) for item in snapshot),
                "check the forge snapshot command")
        # The shipped parser accepts unambiguous prefixes such as --to. Never overlook a second selection.
        for word in snapshot:
            flag = word.partition("=")[0]
            if flag.startswith("--t") and "--token-env".startswith(flag) and flag != "--token-env":
                raise Held("spell out --token-env in the forge snapshot command")
        snapshot = [part for word in snapshot for part in
                    (word.split("=", 1) if word.startswith("--token-env=") else [word])]
        if "--token-env" in snapshot:
            pos = snapshot.index("--token-env") + 1
            require(snapshot.count("--token-env") == 1 and pos < len(snapshot) and snapshot[pos],
                    "select a single nonempty credential variable for the forge")
            derived["tokenEnv"] = snapshot[pos]
        for key, value in derived.items():
            require(key not in forge or forge[key] == value,
                    f"resolve the conflicting forge.{key} in the delivery settings")
        forge = {**forge, **derived}
    require(forge.get("repository") == repo and identifier(repo) and not set(repo.split("/")) & {"", ".", ".."},
            "select the repository configured for delivery")
    require(("adapter" not in forge and "argv" in forge) or identifier(forge.get("adapter")),
            "configure the delivery forge adapter or command")
    token = forge.get("tokenEnv", "")
    require(isinstance(token, str) and (not token or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", token)),
            "configure a credential variable name without an access value")
    if "argv" in forge:
        require(isinstance(forge["argv"], list) and forge["argv"], "check the configured forge.argv command")
    return dict(adapter=forge.get("adapter"), repository=repo, origin=origin, tokenEnv=token, argv=forge.get("argv"))


def outside_checkout(path, root):
    resolved = path.resolve()
    return not resolved.is_relative_to(root.resolve()) and not any(
        (parent / ".git").exists() for parent in (resolved, *resolved.parents))


def https_origin(value):
    """Compare a fixed host and effective port. Keep literal grant text for the command and writer identity."""
    if not isinstance(value, str):
        return None
    url = urlsplit(value)
    if (url.scheme == "https" and value.partition("://")[2] == url.netloc and url.hostname and url.username is None
            and value.isprintable() and not value.endswith(":") and url.port != 0 and not re.search(r"[\s\\%{}]", value)):
        return url.hostname, url.port or 443
    return None


def github_origin(first):
    """GitHub Enterprise may have the same project path and logins as the public service."""
    origins = set()
    for field in ("pullUrl", "commitUrl"):
        if field in first:
            template = first[field]
            url = urlsplit(template)
            origin = https_origin(f"{url.scheme}://{url.netloc}")
            require(template.isprintable() and origin,
                    "use a fixed HTTPS origin for the configured GitHub links")
            origins.add(origin)
    require(len(origins) <= 1, "resolve the conflicting GitHub pull and commit link origins before coordination")
    return next(iter(origins), None)


def valid_link(link, origin):
    # The adapter verifies the repository and discussion. Their URL shapes belong to the provider.
    if not link.isprintable() or re.search(r"[\s\\]", link):
        return False
    url = urlsplit(link)
    if not url.path.startswith("/") or https_origin(f"{url.scheme}://{url.netloc}") != https_origin(origin):
        return False
    return all(part.isprintable() and not PRIVATE.search(part)
               for part in map(unquote_plus, (url.path[1:], url.query, url.fragment)))


def trusted(home, root, forge, origin):
    """Select only a privately pinned command, or the explicitly configured github.com transport."""
    path = home / ".config/run-delivery/lead-coordination.json"
    selected = https_origin(origin)
    require(origin is None or selected, "select a fixed HTTPS origin without paths or credentials")
    if forge["origin"] is not None:
        require((selected or GITHUB_COM) == forge["origin"],
                "select --origin matching the configured GitHub links and privately trust its discussion command")
    field = "argv" if forge["argv"] is not None else "coordinationArgv"
    builtin = forge["adapter"] == "github" and forge["argv"] is None and selected in (None, GITHUB_COM)
    hint = (f"Check lead-coordination.md and privately trust one {field} command for this forge, repository "
            "and credential variable. Use --origin to select a trusted endpoint.")
    try:
        if builtin:
            try:
                path.lstat()
            except FileNotFoundError:
                return None  # Preserve the original named adapter and writer store.
        require(outside_checkout(home, root) and outside_checkout(path, root), hint)
        for item, kind in ((path.parent, stat.S_ISDIR), (path, stat.S_ISREG)):
            info = item.lstat()
            require(kind(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077, hint)
        grants = parse(path.read_bytes())
        if isinstance(grants, dict):
            grants = [grants]
        require(isinstance(grants, list) and all(isinstance(g, dict) for g in grants), hint)
        if builtin:
            same = [https_origin(g["origin"]) for g in grants
                    if g["adapter"] == "github" and g["repository"] == forge["repository"]]
            require(all(same), hint)
            require(not same or selected, "select --origin explicitly for this repository and its private command")
            if selected not in same:
                return None
        matches = [g for g in grants if field in g and g["repository"] == forge["repository"]
                   and g["tokenEnv"] == forge["tokenEnv"] and (selected is None or selected == https_origin(g["origin"]))
                   and (forge["adapter"] is None or forge["adapter"] == g["adapter"])
                   and (field != "argv" or g[field] == forge["argv"])]
        require(len(matches) == 1, hint)
        grant = matches[0]
        endpoint = https_origin(grant["origin"])
        require(set(grant) == {"adapter", "repository", "origin", "tokenEnv", field, "sha256"}
                and identifier(grant["adapter"]) and endpoint and forge["origin"] in (None, endpoint), hint)
        argv = grant[field]
        require(isinstance(argv, list) and argv and all(isinstance(a, str) and a.isprintable() for a in argv)
                and all("/" not in a and "\\" not in a for a in argv[1:]) and not PRIVATE.search(" ".join(argv[1:])),
                hint)
        program = Path(argv[0])
        if argv[0].startswith("~/"):
            program = home / argv[0][2:]
        require(program.is_absolute() and outside_checkout(program, root), hint)
        info = program.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid in (0, os.getuid()) and not info.st_mode & 0o022
                and os.access(program, os.X_OK), hint)
        with program.open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == grant["sha256"],
                    "verify and pin the trusted external executable before coordination")
        return {**grant, field: [str(program.resolve()), *argv[1:]]}
    except (OSError, KeyError, TypeError, ValueError, AttributeError, RuntimeError) as error:
        raise Held(hint) from error


def participant(value, transport):
    name, _, account = value.partition("=")
    require(re.fullmatch(TOKEN, name) and identifier(account), "name each program and public account as program=account")
    return name, transport.account(account)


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


class Selection:
    """A changed selection, even after the last account check, must never consume a reservation."""

    def __init__(self, args, root, home):
        self.args, self.root, self.home = args, root, home
        self.forge, self.grant = self.resolve()

    def resolve(self):
        forge = configured(self.root, self.args.repository)
        return forge, trusted(self.home, self.root, forge, self.args.origin)

    def check(self):
        try:
            if self.resolve() == (self.forge, self.grant):
                return
        except (Held, OSError, KeyError, IndexError, ValueError, TypeError, AttributeError, RuntimeError):
            pass
        raise NotCalled("The selected forge or its trust changed. Verify the configuration and read again.")


def call_github(argv, data, env, check=None):
    budget = None
    if forge_budget is not None:
        # --hostname selects github.com even if the default GitHub CLI host is different.
        account = forge_budget.github_account({**env, "GH_HOST": "github.com"})
        budget = forge_budget.Budget(*account, environ=env)
        if not budget.acquire("review", time.time() + 30).admitted:
            raise NotCalled("The GitHub request budget is on hold. Read again later.")
    try:
        if check is not None:
            check()  # The configured destination may have changed during budget admission.
        result = subprocess.run(argv, input=data, capture_output=True, timeout=30, env=env)
    except (NotCalled, OSError, subprocess.TimeoutExpired):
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


def api(endpoint, body=None, *, env=None, check=None):
    """Use the GitHub adapter's gh sign-in. Never print its diagnostics, retry a write or select another account."""
    argv = ["gh", "api", "--hostname", "github.com", "--method", "POST" if body else "GET", endpoint]
    data = None
    if body is not None:
        argv.extend(["--input", "-"])
        data = json.dumps({"body": body}, ensure_ascii=False).encode("utf-8")
    try:
        result = call_github(argv, data, env if env is not None else os.environ.copy(), check)
        if result.returncode:
            raise Uncertain("GitHub failed or limited this request. Check access and read again.")
        return parse(result.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        raise Uncertain("GitHub returned no usable response. Read again.") from error


class GitHub:
    """The original github.com issue and writer identity. All requests still pass through the shared budget."""

    def __init__(self, selection):
        self.selection = selection
        repo, args = selection.forge["repository"], selection.args
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", repo) and
                re.fullmatch(r"[0-9]+", args.issue) and int(args.issue) > 0, "select a configured GitHub issue")
        self.target = dict(repository=repo, issue=int(args.issue))
        self.endpoint = f"repos/{repo}/issues/{int(args.issue)}"
        self.link = f"https://github.com/{repo}/issues/{int(args.issue)}"
        self.env = os.environ.copy()
        token = selection.forge["tokenEnv"]
        if token:
            require(token in ("GITHUB_TOKEN", "GH_TOKEN"),
                    "use a GitHub CLI credential variable or a privately trusted discussion command")
            other = "GH_TOKEN" if token == "GITHUB_TOKEN" else "GITHUB_TOKEN"
            require(self.env.get(token, "").strip() or not self.env.get(other, "").strip(),
                    "supply the configured GitHub credential or use the stored sign-in alone for reads")
            self.env.pop(other, None)

    @staticmethod
    def account(value, *, incoming=False):
        if not incoming:
            require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", value), "check the GitHub login")
        return value.lower()

    def request(self, endpoint, body=None):
        return api(endpoint, body, env=self.env, check=self.selection.check)

    def check_author(self, author):
        require(self.env.get("GH_TOKEN", "").strip() or self.env.get("GITHUB_TOKEN", "").strip(),
                "sending requires a fixed GitHub CLI environment")
        require(self.account(self.request("user")["login"]) == author, "check the designated GitHub account")

    def post(self, author, body):
        self.request(self.endpoint + "/comments", body)

    def comments(self):
        """Even a short page in the middle must not look like silence."""
        meta = self.request(self.endpoint)
        count = meta["comments"]
        if ("pull_request" in meta or meta["html_url"] != self.link or meta["number"] != self.target["issue"]
                or type(meta["number"]) is not int or type(count) is not int or count < 0):
            raise Uncertain("Select a discussion issue on the configured repository.")
        for start in range(0, count, 100):
            rows = self.request(f"{self.endpoint}/comments?per_page=100&page={1 + start // 100}")
            if not isinstance(rows, list) or len(rows) != min(100, count - start):
                raise Uncertain("Incomplete comment history. Read again.")
            for row in rows:
                number = row["id"]
                if (type(number) is not int or number <= 0 or
                        row["html_url"] != f"{self.link}#issuecomment-{number}" or
                        row["issue_url"] != f"https://api.github.com/{self.endpoint}"):
                    raise Uncertain("Misplaced comment. Read again.")
                yield dict(id=str(number), author=row["user"]["login"], body=row["body"],
                           at=row["created_at"], permalink=row["html_url"])
        after = self.request(self.endpoint)
        if ("pull_request" in after or not identifier(meta["updated_at"]) or
                any(type(meta[k]) is not type(after[k]) or meta[k] != after[k]
                    for k in ("comments", "updated_at", "number", "html_url"))):
            raise Uncertain("The issue changed during the read. Read again.")


class External:
    """The configured forge's opt-in discussion operations. A command never runs in the checkout."""

    def __init__(self, selection):
        self.selection, self.grant = selection, selection.grant
        args = selection.args
        require(identifier(args.issue), "select a public discussion key")
        self.target = dict(adapter=self.grant["adapter"], origin=self.grant["origin"],
                           repository=self.grant["repository"], issue=args.issue)
        self.token = self.grant["tokenEnv"]
        self.env = dict(HOME=str(selection.home), PATH=os.defpath, FLOW_FORGE_REPOSITORY=self.target["repository"],
                        FLOW_FORGE_TOKEN_ENV=self.token)
        if self.token:
            require(self.token not in self.env, "use a dedicated credential variable")
            if self.token in os.environ:
                self.env[self.token] = os.environ[self.token]

    @staticmethod
    def account(value, *, incoming=False):
        return value

    def call(self, operation, **fields):
        command = self.grant.get("argv") or self.grant["coordinationArgv"]
        data = json.dumps({**self.target, **fields}).encode()
        self.selection.check()
        try:
            result = subprocess.run([*command, "coordination", operation], env=self.env, cwd=self.selection.home,
                                    input=data, capture_output=True, timeout=30)
            if result.returncode in (2, 64):
                raise Held("This command lacks coordination support. Install a trusted adapter per lead-coordination.md.")
            if result.returncode == 1:
                raise Held("The discussion command refused access. Check permissions and coordination support.")
            if result.returncode:
                raise Uncertain("The discussion service is unavailable. Check access and read again.")
            reply = parse(result.stdout)
            if not isinstance(reply, dict) or any(reply[k] != v for k, v in self.target.items()):
                raise Uncertain("The discussion response belongs to a different destination. Check the selected forge.")
            return reply
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, RecursionError) as error:
            raise Uncertain("No usable response from the discussion service. Read again.") from error

    def check_author(self, author):
        require(not self.token or self.env.get(self.token, "").strip(), "configure the selected forge credential first")
        require(self.call("identity").get("author") == author, "check the designated forge account before sending")

    def post(self, author, body):
        # The adapter must enforce this exact account at the write, even if another sign-in became active.
        self.call("post", author=author, body=body)

    def comments(self):
        result = self.call("history")
        rows, count = result["comments"], result["count"]
        if (result["complete"] is not True or type(count) is not int or not isinstance(rows, list) or len(rows) != count
                or not identifier(result["revision"]) or result["revision"] != result["afterRevision"]):
            raise Uncertain("The discussion changed or its history is incomplete. Read again.")
        for row in rows:
            if (row["repository"] != self.target["repository"] or row["issue"] != self.target["issue"]
                    or not valid_link(row["permalink"], self.target["origin"])):
                raise Uncertain("A discussion comment has an unverified destination. Check the selected thread.")
            yield row


def history(scope, transport):
    """Normalize evidence before interpreting the shared routing header. Only a full stable cut can return."""
    authors = {scope["lead"]: scope["author"], scope["peer"]: scope["peerAuthor"]}
    messages, seen, links = [], set(), set()
    previous = None
    try:
        for row in transport.comments():
            key, link, at = row["id"], row["permalink"], row["at"]
            # Both transports verify one origin. Its case or explicit default port cannot distinguish two comments.
            link_key = urlsplit(link)[2:]
            author, body = row["author"], row["body"]
            when = datetime.fromisoformat(at)
            if (not identifier(key) or key in seen or link_key in links or not identifier(author)
                    or not isinstance(body, str) or not at.isprintable() or when.tzinfo is None
                    or (previous is not None and previous > when)):
                raise Uncertain("Invalid, repeated or unordered comments. Read the complete discussion again.")
            previous = when
            seen.add(key)
            links.add(link_key)
            first = body.partition("\n")[0].removesuffix("\r")
            header = HEADER.fullmatch(first) or GROUP_REPLY.fullmatch(first)
            if not header:
                continue
            kind, sender, recipient, request = header.groups()
            ids = request.split(", ")
            if len(set(ids)) != len(ids) or {sender, recipient} != set(authors):
                continue
            if transport.account(author, incoming=True) != authors[sender]:
                continue
            commits = re.findall(rf"^Commit: ({SHA})\r?$", body, re.MULTILINE)
            messages.append(dict(kind=kind, sender=sender, recipient=recipient, request=request, author=author,
                                 permalink=link, at=at, body=body,
                                 commit=commits[0] if len(commits) == 1 else None))
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        raise Uncertain("Unreadable discussion history. Read again.") from error
    return len(seen), messages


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


def send(path, grant, args, transport):
    scope, pending = grant["scope"], grant["pending"]
    require(grant["state"] == "active", "this writer was revoked")
    body = outbound(args, scope["lead"], scope["peer"])
    key, expected = f"{args.kind} {args.request}", digest(body)
    transport.check_author(scope["author"])
    count, rows = history(scope, transport)
    if key in pending and pending[key] != expected:
        raise Uncertain("Reconcile the previous payload before changing it.")
    link = receipt(rows, scope, key, expected)
    failure = ""
    if not link and key not in pending:
        require(count < COMMENT_LIMIT, "choose a new discussion after 5,000 comments")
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
        transport.check_author(scope["author"])
        pending[key] = expected
        persist(path, grant)
        try:
            transport.post(scope["author"], body)
        except NotCalled:
            del pending[key]  # No post was attempted.
            persist(path, grant)
            raise
        except (Held, Uncertain) as error:
            failure = str(error) + " "  # Even a success response needs the same independent, complete read.
        _, observed = history(scope, transport)
        link = receipt(observed, scope, key, expected)
    if not link:
        raise Uncertain(f"{failure}No unique exact receipt. The reservation remains. Reconcile without reposting.")
    if key in pending:
        del pending[key]
        persist(path, grant)
    return dict(status="confirmed", permalink=link)


def writer(args, scope, root, home, transport):
    import fcntl

    route = [scope[k] for k in ("repository", "issue", "lead", "peer")]
    if "adapter" in scope:
        route = [scope["adapter"], scope["origin"], *route]
    folder = home / ".local/share/run-delivery/lead-coordination" / digest(json.dumps(route))
    resolved = folder.resolve()
    require(outside_checkout(resolved, root), "keep the private writer store outside every checkout")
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
        grant = parse(path.read_bytes())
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
            return send(path, grant, args, transport)
        if args.command == "reconcile":
            _, messages = history(scope, transport)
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
        selection = Selection(args, root, home)
        transport = GitHub(selection) if selection.grant is None else External(selection)
        lead, author = participant(args.lead, transport)
        peer, peer_author = participant(args.peer, transport)
        require(lead != peer, "choose two distinct leads")
        scope = dict(**transport.target, lead=lead, peer=peer, author=author, peerAuthor=peer_author)
        if args.command == "read":
            count, messages = history(scope, transport)
            return dict(status="complete", scope=scope, commentCount=count, requests=requests(messages), messages=messages)
        return writer(args, scope, root, home, transport)
    except Held as error:
        return dict(status="held", reason=str(error))
    except Uncertain as error:
        return dict(status="uncertain", reason=str(error))
    except (OSError, KeyError, IndexError, ValueError, TypeError, AttributeError, RuntimeError):
        return dict(status="held", reason="Check the configured forge, private writer grant and durable storage.")


if __name__ == "__main__":
    answer = run(sys.argv[1:], Path.cwd(), Path.home())
    print(json.dumps(answer, indent=2))
    sys.exit(1 if answer["status"] in ("held", "uncertain") else 0)
