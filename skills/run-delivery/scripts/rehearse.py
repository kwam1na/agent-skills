#!/usr/bin/env python3
"""Compare a committed plan. Only an explicit terminal confirmation can pin a starting strategy."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
import time
from types import SimpleNamespace

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import preview_dashboard  # noqa: E402
import rehearsal  # noqa: E402
import run_delivery as flow  # noqa: E402

model, strategy = rehearsal.model, rehearsal.strategy


class Descriptions(SimpleNamespace):
    """Only descriptive workflow methods. Constructing Config could refresh a remote or run a harness."""
    lane_of = flow.Config.lane_of
    requirements = flow.Config.requirements
    record_apart = flow.Config.record_apart
    state_of = flow.Config.state_of


REGULAR_FILES = (b"100644 blob ", b"100755 blob ")


def entry_at(head, path):
    """Read only the committed entry. An absent charter and an unverifiable link are different cases."""
    if path.is_absolute() or not path.parts or ".." in path.parts or "\0" in str(path):
        return b""
    return model.git("ls-tree", "--full-tree", head, "--", ":(literal)" + path.as_posix())


def committed(head, path):
    model.require(not path.is_absolute() and ".." not in path.parts and path.suffix == ".md",
                  "plan", "use a repository-relative Markdown plan")
    model.require(entry_at(head, path).startswith(REGULAR_FILES), "plan", "commit the plan first")
    return model.git("cat-file", "blob", head + ":" + path.as_posix()).decode()


def finish_summary(line):
    """Keep the producer's name. Older plans may have only the outcome text and a numbered placeholder."""
    text = line["text"]
    label = line.get("label")
    label = label.strip() if isinstance(label, str) else ""
    if not label or label == line.get("id") or re.fullmatch(r"finish(?:[ ._-]+line)?[ ._-]+\d+", label, re.I):
        label = text
    return dict(text=text, label=label)


def app_checks(requirements, story, source):
    """Refer to a requirement by its position in the committed setup, without exposing private values."""
    checks = []
    for position, item in enumerate(requirements, 1):
        args = item.get("args")
        # An app-check could never supply these arguments or match these requests. Keep refusals private.
        flow.refuse_secrets(args or [])
        if any(arg.split("=", 1)[0] in flow.SPEC_FLAGS or "\0" in arg for arg in args or []):
            raise flow.Stop("Unavailable in-app arguments.")
        if (item["mode"] in ("hold", "fail") and not story.get("pinned")
                or item["mode"] == "loaded" and item.get("pattern")):
            raise flow.Stop("Incompatible in-app request.")
        check = dict(mode=item["mode"], position=position, reference=model.digest([*source, position]),
                     arguments="unrestricted" if args is None else "specified" if args else "none")
        if item.get("pattern"):
            check["request"] = story["pinned"].index(item["pattern"]) + 1
        checks.append(check)
    return checks


def missing_app_input(adapter, video):
    """Check only the declarations used to build and run the evidence, never their paths or live state."""
    def present(value):
        return isinstance(value, str) and value.strip() and "\0" not in value

    if not adapter or not isinstance(adapter, dict):
        return "adapter"
    for name in ("build", "serve", "check"):
        command = adapter.get(name)
        argv = command.get("argv") if isinstance(command, dict) else None
        if (not isinstance(argv, list) or not argv or not present(argv[0])
                or not all(isinstance(arg, str) and "\0" not in arg for arg in argv)):
            return name + " command"
    if not present(adapter["build"].get("artifact")):
        return "build output location"
    if not present(adapter.get("lock")):
        return "lock"
    if not flow.valid_port(adapter.get("port")):
        return "port"
    if video and not present(adapter.get("baseline")):
        return "video baseline"
    return None


def fixed_requirements(rows, stories, own, head, delivery):
    """Read supporting declarations without loading a harness or running an in-app check."""
    review = own.get("review", {})
    available = list(flow.MANDATED_LENSES)
    requested_only = set()
    charters = {}
    for name, spec in review.get("lenses", {}).items():
        # Config checks for every declared charter before it picks reviews for individual stories.
        charter = spec.get("charter")
        charters[name] = entry_at(head, Path(charter)) if isinstance(charter, str) else b""
        use = review.get("use", {}).get(name, spec.get("use", ["story", "plan"]))
        if "story" in use and name not in available:
            available.append(name)
            if review.get("default", {}).get(name, spec.get("default")) is False:
                requested_only.add(name)
    # Ask what this setup would require with an adapter, even if the current installation lacks one.
    config = Descriptions(stories=stories, story_lenses=available, on_request=requested_only, in_app=True)
    for subject, row in rows.items():
        story = stories[subject]
        row["requestedLenses"] = story.get("lenses", [])
        try:
            row["lenses"] = flow.default_lenses(config, subject)[0]
            if any(not charters[lens].startswith(REGULAR_FILES) for lens in row["lenses"] if lens in charters):
                row["reviewProblem"] = "Ask the lead to verify the committed charter for this review."
        except flow.Stop:
            row["lenses"] = list(flow.MANDATED_LENSES)
            row["reviewProblem"] = "Ask the lead to verify the requested story reviews."
        try:
            row["proofs"] = flow.plan_proofs(config, subject)
            row["inApp"] = app_checks(config.requirements(subject), story, (head, delivery, subject))
            video = "clip" in row["proofs"]
            if video or row["inApp"]:
                missing = missing_app_input(own.get("inApp"), video)
                if missing:
                    row["reviewProblem"] = "Ask the lead to configure the in-app " + missing + "."
        except flow.Stop:
            row["reviewProblem"] = "Verify the in-app checks with the lead."
    if not all(charters.values()):
        return "A required review charter is missing. Ask the lead to restore the project setup."
    return None


def story_sections(sections):
    """Match the preview's exact key and scope. A mention in another title isn't an assignment."""
    stories = next((body for level, name, body in sections if level == 2 and name == "Stories"), "")
    indexed = {}
    for level, name, body in flow.plan_sections(stories):
        heading = re.match(flow.STORY_HEADING, "### " + name) if level == 3 else None
        if heading:
            key = heading.group("key")
            indexed[key] = None if key in indexed else body
    return indexed


def commitments(setup, sections, built):
    """A live setup owns each collection it supplies, including an empty one. Fill only absent collections."""
    approvals = setup.get("approvals", built.get("approvals", []))
    finish = setup.get("finish", built["finish"])
    if setup and "approvals" not in setup:
        body = next((body for level, name, body in sections if level == 2 and name == "Approval handoffs"), "")
        approvals = [dict(text=item, state="waiting") for item in flow.plan_list_all(body)]
    if setup and "finish" not in setup:
        outcomes = flow.plan_finish_items(sections) or []
        if len(outcomes) > len(finish):
            # Older producers supply numbered placeholders. Newer ones can name the full set in one pass.
            if hasattr(flow, "drafted_finish"):
                finish = flow.drafted_finish(outcomes)
            else:
                finish = [*finish, *(dict(text=item) for item in outcomes[len(finish):])]
    return approvals, [finish_summary(line) for line in finish]


def read_project(head, path, delivery, own=None):
    if delivery:
        model.token(delivery, "delivery")
        setup = model.registered_document(head, f".agents/deliveries/{delivery}.json", "setup", {})
        model.require(setup.get("schemaVersion") == "delivery-flow-delivery/1" and setup.get("delivery") == delivery,
                      "delivery", "use the matching committed setup file in the lead checkout")
        path = setup["plan"]
    else:
        setup = {}
    plan = Path(path)
    text = committed(head, plan)
    slug = flow.review_slug(plan, text)
    if not slug or not re.fullmatch("[a-z][a-z0-9-]{0,62}", slug):
        slug = "plan-" + model.digest(plan.as_posix())[:20]
    config = SimpleNamespace(release=flow.GENERATION)
    # The existing reader constructs both halves in memory. Calling plan-view would publish them.
    built, seed = flow.build_preview(config, plan, text, head, "", Path(".orchestration/plan-review") / slug, None)
    problems = []
    try:
        title = flow.setup_headline(SimpleNamespace(key=delivery, headline=setup.get("headline"), plan=plan), text)
    except flow.Stop:
        title = "Outcome unconfirmed"
        problems.append("Add a plan title or provide the delivery headline to the lead.")
    # The public reader caps its output and appends the exact omissions to its outcome.
    _, capped, omissions = built["outcome"]["text"].rpartition(" This preview leaves out what is over the plan's caps: ")
    if not setup and capped:
        problems.append("Incomplete comparison. The plan preview omits " + omissions + " Check the full plan with the lead.")
    outcome = setup.get("outcome") or flow.setup_outcome(title, None, text) or dict(summary=title)
    sections = flow.plan_sections(text)
    approvals, finish = commitments(setup, sections, built)
    if setup:
        rows = {key: dict(subject=key, title=value["title"], lane=value.get("lane"), stage="unknown",
                          after=value.get("after", []), criteria=value.get("criteria", []))
                for key, value in setup["stories"].items()}
    else:
        rows = {item["subject"]: item for item in seed["planned"]}
        criteria = {item["subject"]: item["criteria"] for item in built["units"]}
        indexed = story_sections(sections)
        for subject, row in rows.items():
            row.update(criteria=criteria[subject], after=row.get("after", []))
            section = indexed.get(subject, "")
            if section is None:
                row.update(lane=None, after=[], files=[], criteria=[],
                           assignmentProblem="Ask the lead to resolve the duplicate story definitions.")
                continue
            asked = flow.plan_sentence(flow.section_body(section), "Lenses:") or ""
            row["lenses"] = re.findall(r"`([^`\n]+)`", asked)
            # A table alone doesn't supply the opening lane sentence required by setup.
            if not flow.story_plan(section):
                row["lane"] = None
    stories = setup["stories"] if setup else {subject: row.copy() for subject, row in rows.items()}
    problem = fixed_requirements(rows, stories, own or {}, head, delivery)
    if problem:
        problems.append(problem)
    return dict(plan=plan.as_posix(), text=text, delivery=slug, outcome=outcome, rows=rows, setup=setup, target=head,
                problems=problems, approvals=approvals, finish=finish)


def record_directory(setup, own, binding):
    """Use the workflow's two ordinary locations, without a Config constructor, overrides or redirects."""
    relative = Path(binding.get("state", {}).get("directory", ".orchestration/state"))
    model.require(not relative.is_absolute() and not setup.get("stateDirectory")
                  and not os.environ.get("DELIVERY_STATE"), "record", "verify this custom location")
    if not setup:
        locations = [Path.cwd() / relative]
    else:
        key = setup["delivery"]
        main = model.store().parent.resolve().parent
        pattern = own.get("laneCheckout", ".orchestration/lanes/{key}")
        work_root = binding.get("workRoot")
        work = Path(work_root).parent if work_root else Path(own.get("workDirectory", ".orchestration"))
        model.require("{key}" in pattern and not Path(pattern).is_absolute() and not pattern.startswith("~")
                      and not work.is_absolute(), "record", "verify these checkout settings")
        lead = main / flow.expand(pattern, key=key)
        model.require(Path.cwd() in (main, lead), "record", "use the originating checkout")
        paths = Descriptions(main=main, state_rel=relative, work=work, lane_checkout=lambda _: lead)
        locations = [lead / relative, paths.record_apart(key)]
        model.require(all(path.is_relative_to(main) for path in locations), "record", "verify this location")
    for directory in locations:
        for name in ("state.json", "journal.jsonl"):
            path = directory / name
            model.require(not {"..", ".git"}.intersection(path.parts) and path.resolve() == path and
                          (not path.exists() or path.is_file()), "record", "verify this record with the lead")
    return paths.state_of(key, setup) if setup else locations[0]


def live_order(project, own, binding, warnings):
    """Read the installed state validator and wait projection without opening or creating a writer lock."""
    setup, rows = project["setup"], project["rows"]
    try:
        directory = record_directory(setup, own, binding)
    except (OSError, ValueError, RuntimeError, TypeError, flow.Stop):
        warnings.append("The lead needs to verify the record location and rule out conflicting copies.")
        for row in rows.values():
            row["stage"] = "unknown"
        return None
    if not (directory / "state.json").is_file():
        if setup:
            warnings.append("No live record in this checkout. Confirm the current order with the lead.")
        return None
    reader = flow.state_reader(flow.GENERATION / flow.STATE_TOOL)
    if reader is None:
        raise ValueError("record: missing installed reader")
    try:
        state = reader.read_state(directory)
        parent = state["meta"].get("trackerParent")
        subjects = {entry["subject"] for entry in [*state.get("planned", []), *state["queue"]]}
        if not setup and not subjects.intersection(rows):
            return None
        model.require(parent == setup.get("delivery") and parent, "record", "confirm the matching delivery")
        journal = reader.read_journal(directory)
        model.require(state == reader.read_state(directory), "record", "retry after this update")
        config = Descriptions(stories=setup["stories"], plan=project["plan"],
                              shelf=SimpleNamespace(text=lambda _: project["text"]))
        filled = flow.with_plan_members(config, state.get("planned", []))
        if filled is not None:
            state = dict(state, planned=filled)
        waits = reader.waits({"state": state, "journal": journal})
    except (reader.StateError, OSError, ValueError, KeyError, TypeError):
        warnings.append("Unverified live order. Ask the lead to refresh the matching delivery record.")
        for row in rows.values():
            row["stage"] = "unknown"
        return None
    ordered = {}
    project["target"] = state["meta"].get("baseHead") or project["target"]
    for entry in [*state.get("planned", []), *state["queue"]]:
        key = entry["subject"]
        row = rows.get(key, dict(subject=key, title=entry.get("title", key), criteria=[]))
        lane = entry.get("assignedLane", entry["lane"]) if entry["stage"] == "stopped" else entry["lane"]
        row.update(stage=entry["stage"], lane=lane, after=entry.get("after", []), files=entry.get("files", []),
                   waits=[item["words"] for item in waits if item["subject"] == key])
        if entry["stage"] == "planned":
            if key not in config.stories or flow.assignment_problem(config, key, state):
                row["assignmentProblem"] = "Ask the lead to confirm the story and its lane assignment."
        if state["meta"].get("hold") and entry["stage"] == "planned":
            row["waits"].insert(0, "The lead has put this delivery on hold.")
        ordered[key] = row
    project["rows"] = {**ordered, **rows}
    return state["version"]


def settings(head):
    # Config() may evaluate a harness or refresh the remote. Rehearsal reads only descriptive setup fields.
    own = model.registered_document(head, ".agents/run-delivery.json", "setup", None)
    if own is None:
        own = model.registered_document(head, ".agents/flow.json", "setup", {})
    binding = model.registered_document(head, ".agents/orchestration.json", "binding", {})
    gates = own.get("gates")
    if gates is None:
        gates = [] if any(binding.get(k) for k in ("provider", "alwaysRun", "profiles")) else binding.get("fallback", [])
    names = [gate if isinstance(gate, str) else gate["id"] for gate in ([] if gates == "none" else gates)]
    return own, binding, names


def notification_route(own, policy_commit):
    route = flow.messaging.settings(own)
    if route["problems"]:
        return {"status": "unavailable"}
    if not route["conf"]:
        return {"status": "absent"}
    registered = model.registered_document(policy_commit, ".agents/run-delivery.json", "route", {})
    if registered.get("messaging") != own.get("messaging"):
        return {"status": "unverified"}
    return dict(status="configured", identity=model.digest(own["messaging"]),
                recipients=[entry["sender"] for entry in route["conf"]["roster"]])


def observations(source, now):
    """Only the originating lead can supply observations, outside the checkout and outside a draft."""
    slug = source["delivery"]
    try:
        snapshot = strategy.private_facts(slug + ".rehearsal")
        if snapshot is not None:
            strategy.version(snapshot, "observations", "source observedAt actor subjects",
                             "expiresAt signIn installation meter estimate notification leadWake")
            model.token(snapshot["actor"], "actor")
            if not isinstance(snapshot["subjects"], dict):
                raise ValueError()
            if snapshot["source"] != source["identity"] or not rehearsal.current(snapshot, now):
                return {}, "Refresh stale observations for this plan, host and revision."
            return snapshot, None
        # A standalone strategy file names a subject but has no proposal identity or observation time.
        # Only the strategy command can use it. A rehearsal never borrows it, even for one story.
    except (KeyError, ValueError, TypeError, AttributeError, OSError, RecursionError):
        return {}, "Ask the lead to verify the owner-private observations."
    return {}, None


def read_context(plan, host, *, delivery=None, risks=(), starting=False):
    """Collect descriptive inputs once, from the root of the originating trusted checkout."""
    model.enum(host, model.HOSTS, "host")
    model.require(model.git("rev-parse", "--show-prefix").strip() == b"", "checkout", "run from the project root")
    head = model.git("rev-parse", "--verify", "HEAD").decode().strip()
    commit = model.registered_commit()
    policy = model.registered_document(commit, ".agents/model-policy.json", "policy", model.OFF)
    rules = model.registered_document(commit, ".agents/delivery-strategy.json", "strategy", {"version": 1})
    model.validate(policy)
    strategy.settings({}, {}, policy, rules)
    own, binding, gates = settings(head)
    project = read_project(head, plan, delivery, own)
    # A conflicting lease stops Config for the entire project, including stories with no app checks.
    adapter, leases = own.get("inApp"), binding.get("leases", [])
    if adapter and leases and not any(adapter.get("lease") == lease["id"] for lease in leases):
        project["problems"].append("Ask the lead to match the in-app lease to the project binding.")
    route = notification_route(own, commit)
    warnings = list(project["problems"])
    if starting:
        model.require(delivery, "starting", "choose a committed delivery")
        directory = record_directory(project["setup"], own, binding)
        model.require(not (directory / "state.json").exists() and not (directory / "journal.jsonl").exists(),
                      "starting", "use a new delivery identity")
        for row in project["rows"].values():
            row["stage"] = "planned"
        version = None
    else:
        version = live_order(project, own, binding, warnings)
    rows = list(project["rows"].values())
    previous = {}
    for story in rows:
        story["addedRisks"] = []
        story.setdefault("waits", ["Wait for " + project["rows"].get(key, {}).get("title", key) + "."
                                   for key in story["after"]])
        lane = story["lane"]
        if lane and story["stage"] in ("planned", "building", "review"):
            if lane in previous and story["stage"] == "planned":
                story["waits"].append("The same lane has earlier work — " + previous[lane] + ".")
            previous[lane] = story["title"]
    for addition in risks:
        subject, _, risk = addition.partition("=")
        model.require(subject in project["rows"], "risk", "use a story in this plan")
        model.require(risk in model.ADVANCED | {"disputed-invariant"}, "risk", "use a recognized risk")
        additions = project["rows"][subject]["addedRisks"]
        if risk not in additions:
            additions.append(risk)
    source = dict(head=head, target=project["target"], policyCommit=commit, host=host, plan=project["plan"],
                  delivery=project["delivery"], record=delivery, version=version or 1,
                  route=route.get("identity"), generation=flow.GENERATION.name)
    # An absent record and version one are different readings even when the setup commit is unchanged.
    if starting:
        source["starting"] = True
        import program_controls
        preference = program_controls.future_default(delivery, source["plan"])
        if preference:
            source["programIntelligence"] = preference
    source["identity"] = model.digest([str(model.store().resolve()), source, version])
    now = int(time.time())
    if delivery and version is None and not starting:
        observed, unknown = {}, "Verify the live record before using private observations."
    else:
        observed, unknown = observations(source, now)
    installation = observed.get("installation", "available")
    if not Path(flow.RECEIPT).is_file():
        installation = "missing"
    elif (Path(".agent-skills/current").resolve() != flow.GENERATION
          or model.read_json(Path(flow.RECEIPT), "installation").get("generation") != flow.GENERATION.name):
        installation = "unknown"
        warnings.append("Check the active installation against this command.")
    if installation not in ("missing", "available", "unknown"):
        installation = "unknown"
    sign_in = observed.get("signIn", "unknown")
    if sign_in not in ("required", "verified", "unknown"):
        sign_in = "unknown"
    notices = rehearsal.notification(route, observed, now)
    inputs = model.digest([source, rows, {k: v for k, v in observed.items() if k != "estimate"},
                           unknown, notices, installation, sign_in, warnings])
    revision = model.digest([inputs, observed.get("estimate")])
    guards = flow.guard_ids(binding) + [row["id"] for row in binding.get("alwaysRun", [])]
    return dict(source=source, sourceRevision=revision, inputs=inputs, stories=rows, policy=policy, strategy=rules,
                observed=observed, unknown=unknown, warnings=warnings, installation=installation,
                setupProblem=next(iter(project["problems"]), None),
                signIn=sign_in, notifications=notices, gates=gates, lenses=list(flow.MANDATED_LENSES),
                guards=list(dict.fromkeys(guards)),
                outcome=project["outcome"], approvals=project["approvals"], finish=project["finish"])


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--plan", help="Committed Markdown plan in this project")
    target.add_argument("--delivery", help="Existing delivery in this lead checkout")
    parser.add_argument("--host", required=True, choices=model.HOSTS)
    parser.add_argument("--starting", action="store_true", help="Preview committed delivery setup before lead-init")
    parser.add_argument("--accept", metavar="APPROVAL_REVISION",
                        help="Confirm a starting preview in the original private terminal")
    parser.add_argument("--project", action="store_true", help="Use project settings, keeping all mandatory limits")
    parser.add_argument("--ambiguous", action="store_true", help="Keep an unclear request as a draft")
    parser.add_argument("--risk", action="append", default=[], metavar="STORY=RISK", help="Add a risk for this preview")
    parser.add_argument("--preset")
    parser.add_argument("--concurrency", type=int)
    parser.add_argument("--dashboard", action="store_true",
                        help="Pair a private local comparison from this trusted interactive terminal")
    parser.add_argument("--json", action="store_true", help="Private comparison with sources and decision details")
    for axis, options in strategy.AXES.items():
        parser.add_argument("--" + axis, help=" / ".join(options))
    args = parser.parse_args(argv)
    if args.starting and (not args.delivery or args.dashboard) or args.accept is not None and (
            not args.starting or args.json):
        parser.error("use --starting with --delivery and --accept only in the original terminal")
    choices = {key: getattr(args, key) for key in (*strategy.AXES, "preset", "concurrency")
               if getattr(args, key) is not None}
    edit = {"preferences": choices} if choices else {}
    if args.project:
        edit["useRepositorySettings"] = True
    if args.ambiguous:
        edit["ambiguous"] = True
    return args, edit


def dashboard_installation(root):
    """Verify the active bytes with the installed lifecycle's own checks, even on a separate worktree."""
    if str(flow.GENERATION) not in sys.path:
        sys.path.insert(0, str(flow.GENERATION))
    from agent_skills.generations import GenerationStore
    from agent_skills.receipt import load_receipt, version_from_receipt

    try:
        receipt = root / flow.RECEIPT
        generation = (receipt.parent / "current").resolve(strict=True)
        version = version_from_receipt(load_receipt(receipt))
        if (receipt.resolve() != receipt or generation.name != version["generation"]
                or root == Path.cwd() and generation != flow.GENERATION):
            raise ValueError()
        GenerationStore(receipt.parent, model.store().parent / "agent-skills").verify_path(generation, version)
        return version
    except (OSError, ValueError, RuntimeError) as error:
        raise ValueError("dashboard: check the installation") from error


def dashboard_context(args):
    """Verify the originating checkout independently of the plan or delivery being viewed."""
    main = model.store().parent.resolve().parent
    if Path.cwd() != main:
        # The originating checkout and lead-init's private registration must agree. A lane cannot opt itself in.
        if not args.delivery:
            raise ValueError("dashboard: use the project root")
        model.token(args.delivery, "delivery")
        head = model.git("-C", str(main), "rev-parse", "--verify", "HEAD").decode().strip()
        own, binding, _ = settings(head)
        state = record_directory({"delivery": args.delivery}, own, binding)
        path = flow.registry_path(main, args.delivery)
        model.require(path.is_file() and path.resolve() == path, "dashboard", "verify the registered lead")
        registered = model.read_json(path, "dashboard")
        branch = model.git("branch", "--show-current").decode().strip()
        if (registered.get("lead") != str(Path.cwd()) or registered.get("key") != args.delivery
                or registered.get("state") != str(state) or not branch or registered.get("base") != branch):
            raise ValueError("dashboard: verify the registered lead")
        own, binding, _ = settings(model.git("rev-parse", "--verify", "HEAD").decode().strip())
        if record_directory({"delivery": args.delivery}, own, binding) != state:
            raise ValueError("dashboard: verify the registered state")
        if dashboard_installation(Path.cwd()) != dashboard_installation(main):
            raise ValueError("dashboard: check the installation")
    else:
        dashboard_installation(main)
    return read_context(args.plan, args.host, delivery=args.delivery, risks=args.risk)


def main(argv):
    args, edit = arguments(argv)
    # A partial clone must not fetch missing objects as a side effect of a read.
    os.environ.update(GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0")
    try:
        if args.dashboard:
            if args.json:
                raise ValueError("dashboard: choose one output")
            return preview_dashboard.serve(lambda: dashboard_context(args), rehearsal, edit)
        context = read_context(args.plan, args.host, delivery=args.delivery, risks=args.risk, starting=args.starting)
        view = rehearsal.compare(context, edit)
        if args.starting:
            import admission
            view["approvalRevision"] = admission.revision(view)
            if args.accept is not None:
                try:
                    admission.accept(args, edit, context, view)
                except admission.Held as error:
                    print(str(error))
                    return 1
                print("Strategy approved for this delivery. Assignment consent and integration remain separate.")
                return 0
    except (ValueError, OSError, KeyError, TypeError, AttributeError, RecursionError, flow.Stop) as error:
        key = str(error).partition(":")[0].split(".")[0]
        reason = {
            "starting": "Use a committed delivery before initialization in the original lead checkout.",
            "dashboard": "Open the private preview in the original trusted project terminal with a verified installation. "
                         "Use the three strategy choices or project settings. Chat rehearsal is still available.",
            "plan": "Choose a committed Markdown plan under this project root.",
            "delivery": "Choose the matching setup file from the delivery's lead checkout.",
            "risk": "Use a story from this plan and a recognized risk.",
            "source": "Ask the lead to verify the trusted registration and its exact local commit.",
            "strategy": "Ask the lead to repair the registered strategy settings.",
            "policy": "Ask the lead to repair the registered model policy.",
        }.get(key, "Verify the committed plan, trusted registration and setup inputs with the lead.")
        print(json.dumps(dict(advisory=True, status="blocked", firstDecision=reason)) if args.json else reason)
        return 1
    print(json.dumps(view, indent=2) if args.json else rehearsal.describe(view))
    if args.starting and not args.json:
        print("Approval revision", view["approvalRevision"])
        print("Review this revision in the original terminal. Keep all choices and add --accept with this revision.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
