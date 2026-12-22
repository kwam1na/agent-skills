"""One private comparison for a lead and a paired reader. This module has no execution path."""
from __future__ import annotations

import copy
import importlib.util
from pathlib import Path
import re


_path = Path(__file__).resolve().parents[2] / "compound-delivery-kernel/scripts/delivery_strategy.py"
_spec = importlib.util.spec_from_file_location("delivery_strategy", _path)
strategy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(strategy)
model = strategy.model

MAX_AGE = 300  # seconds. A lead may supply stricter expiry.
NEXT = ("Ask the lead to recheck the plan and host. Approve a new strategy in the original terminal. "
        "If the host cannot apply the settings, keep this comparison as a draft. Close to discard.")
MONITOR = "Keep the delivery open or monitor Needs you with the lead."


def current(record, now):
    observed = record.get("observedAt")
    expires = record.get("expiresAt", observed + MAX_AGE if type(observed) is int else 0)
    return (type(observed) is int and type(expires) is int
            and observed <= now < min(expires, observed + MAX_AGE))


def notification(route, observed, now):
    """A successful outbound command, an old receipt and a lead wake prove no recipient reachability."""
    proof = observed.get("notification")
    proof = proof if isinstance(proof, dict) else {}
    actor = observed.get("actor")
    status = route["status"]
    if status == "configured":
        status = "unverified"
        if (actor and actor in route["recipients"] and proof.get("recipient") == actor
                and proof.get("route") == route["identity"] and current(proof, now)):
            if proof.get("result") in ("failed", "no-listener"):
                status = proof["result"]
            elif (proof.get("result") == "reached" and proof.get("independent") is True
                  and strategy.reference(proof.get("record"))):
                status = "verified"
    elif status == "absent" and observed.get("leadWake") is True:
        status = "lead-only"
    return dict(status=status, verified=status == "verified",
                guidance="Current confirmation for this operator." if status == "verified" else MONITOR)


def amount(number):
    return type(number) in (int, float) and 0 <= number < 2**53


def money(observed, revision):
    """Keep measured spend (including zero) separate from a proposal-specific range."""
    raw = observed.get("meter")
    meter = {"status": "unavailable" if raw == "unavailable" else "unknown"}
    if (isinstance(raw, dict) and amount(raw.get("value")) and raw.get("coverage") in ("partial", "full")
            and isinstance(raw.get("unit"), str) and re.fullmatch("[A-Z]{3}", raw["unit"])):
        meter = dict(status="measured", value=raw["value"], unit=raw["unit"], coverage=raw["coverage"])
    estimate = observed.get("estimate")
    estimate = estimate if isinstance(estimate, dict) else {}
    missing = []
    for key in ("source", "coverage"):
        if not strategy.reference(estimate.get(key)) or len(estimate[key]) > 160:
            missing.append(key)
    bounds = estimate.get("range")
    if not (isinstance(bounds, list) and len(bounds) == 2 and all(map(amount, bounds)) and bounds[0] <= bounds[1]
            and isinstance(estimate.get("unit"), str) and re.fullmatch("[A-Z]{3}", estimate["unit"])):
        missing.append("range")
    if estimate and estimate.get("revision") != revision:
        missing.append("current proposal")
    if missing:
        return dict(meter=meter, estimate=None, missing=missing)
    return dict(meter=meter, estimate={k: estimate[k] for k in ("range", "unit", "source", "coverage")}, missing=[])


def subject_facts(context, story):
    """Only original, matching observations. An additional declared risk can never lower a prior floor."""
    source = context["source"]
    subject = story["subject"]
    facts = context["observed"].get("subjects", {}).get(subject)
    if facts is None:
        return None, context["unknown"] or "Ask the lead to verify the task, host capabilities and current grant."
    scope = dict(delivery=source["delivery"], subject=subject, candidate=source["head"],
                 target=source["target"], revision=source["version"])
    try:
        strategy.validate_facts(facts, {"delivery": source["delivery"], "outcome": story["title"]})
        model.requirement(facts["task"], {})
        actor = context["observed"].get("actor")
        if (facts["scope"] != scope or any(row["host"] != source["host"] for row in facts["live"])
                or "grant" in facts and actor != facts["grant"]["operator"]):
            return None, "Refresh the observations for this story, operator, revision and host."
    except (TypeError, ValueError, KeyError):
        return None, "The private story observations need to be checked by the lead."
    if set(story["addedRisks"]) - set(facts["task"]["risks"]):
        facts = copy.deepcopy(facts)
        facts["task"]["risks"] = sorted(set(facts["task"]["risks"]) | set(story["addedRisks"]))
        # The existing evidence and authority described the earlier task.
        for key in ("decisions", "grant", "retry", "evidence"):
            facts.pop(key, None)
    if source.get("programIntelligence"):
        facts = copy.deepcopy(facts)
        facts.setdefault("program", {}).setdefault("defaults", {})["intelligence"] = source["programIntelligence"]
    return facts, None


def obligations(result):
    if "choices" not in result:
        return {}
    # The resolver stops before approval evaluation when no trusted role facts exist.
    # Ask its same predicate which approvals would apply, with no approvals or grant.
    decisions = result["decisions"] if "scope" in result else strategy.decisions(result, {}, result["limits"])
    return {key: item["approvals"] for key, item in decisions.items()}


def pending_approvals(result, facts=None):
    required = obligations(result)
    if "scope" not in result:
        return required
    # Integration's missing list includes checks that can share approval names.
    # Reuse the resolver's approval predicate without touching the revision or the evidence digest.
    decisions = (strategy.decisions(dict(result, checks=[]), facts, result["limits"])
                 if facts is not None else result["decisions"])
    return {action: [key for key in keys if key in decisions[action]["missing"]]
            for action, keys in required.items()}


def coverage(result, facts):
    checks = []
    for item in result["checks"]:
        evidence = (facts or {}).get("evidence", {}).get(item["name"], {})
        state = "missing"
        if item["satisfied"]:
            state = "passed"
        elif evidence:
            state = "unverified"
            if (evidence.get("scope") == result.get("scope") and evidence.get("fresh") is True
                    and evidence.get("check") == item["name"] and evidence.get("role") == item["role"]
                    and evidence.get("result") in ("partial", "failed", "refused", "rate-limited", "timeout", "unavailable")):
                state = evidence["result"]
        checks.append(dict(name=item["name"], status=state))
    # This is only the selected strategy's obligations, never a claim about the repository suite.
    complete = checks and all(item["status"] == "passed" for item in checks)
    return dict(status="complete" if complete else "incomplete" if checks else "unknown", checks=checks)


def readiness(context, story, result, facts, unavailable):
    def answer(status, reason):
        return dict(status=status, reason=reason)

    if result["status"] == "draft":
        return answer("draft", "Clarify the intended work with the lead.")
    if "choices" not in result:
        return answer("blocked", result["issues"][0])
    if context.get("setupProblem"):
        return answer("blocked", context["setupProblem"])
    if story.get("reviewProblem"):
        return answer("unknown", story["reviewProblem"])
    if story["stage"] == "unknown":
        return answer("unknown", "The lead needs the current assignment record.")
    if story.get("assignmentProblem"):
        return answer("unknown", story["assignmentProblem"])
    if story["waits"]:
        return answer("waiting", story["waits"][0])
    for approval in context["approvals"]:
        if approval.get("blocking") is True and approval.get("state") != "done":
            return answer("blocked", "Sign-off required — " + approval["text"])
    if not story["lane"] or story["lane"] == "unassigned":
        return answer("unknown", "Ask the lead to confirm the lane and order.")
    if context["installation"] == "missing":
        return answer("unavailable", "Install the verified delivery tools for this host.")
    if context["signIn"] == "required":
        return answer("unavailable", "Sign in through the original trusted host session.")
    if context["policy"]["mode"] == "select" and context["source"]["host"] not in context["policy"]["hosts"]:
        return answer("unavailable", "This host has no approved model bindings.")
    if unavailable:
        return answer("unknown", unavailable)
    if any(not entry["fresh"] for entry in facts["live"]):
        return answer("unknown", "Refresh the host capabilities for this story.")
    roles = {row["role"]: row for row in result["roles"]}
    for row in roles.values():
        if row["status"] == "handoff":
            rejected = set(row.get("rejected", ()))
            if "unsupported-host" in rejected:
                return answer("unavailable", "This host has no approved model bindings.")
            if "unconfirmed-inheritance" in rejected:
                return answer("unknown", "Confirm the inherited model and effort on this host.")
            if rejected == {"unavailable-or-refused"}:
                return answer("unavailable", "No approved model is available. Check access with the lead.")
            return answer("blocked", "The host cannot meet the role requirements. Check the rejected choices.")
    if "executor" not in roles:
        return answer("unknown", "Verify executor capabilities for this story on this host.")
    if result["issues"]:
        for issue in result["issues"]:
            if issue.startswith("grant:"):
                return answer("unknown", "The lead needs a current grant for this exact assignment.")
            if "verify host confirmation" in issue or issue.startswith("capacity:") and "capacity" not in facts:
                return answer("unknown", issue)
            if issue.startswith("capacity:"):
                return answer("blocked", "No capacity for the required " + issue.split(":")[1] + " check.")
        return answer("blocked", result["issues"][0])
    if context["installation"] != "available" or context["signIn"] != "verified":
        return answer("unknown", "Verify the installation and sign-in in the trusted session.")
    action = result["decisions"]["assignment"]
    if not action["eligible"]:
        missing = action["missing"]
        if any(item.startswith("grant:") for item in missing):
            return answer("blocked", "The current grant does not allow this assignment.")
        return answer("asks", "Approve " + ", then ".join(approval_name(item) for item in missing) + ".")
    return answer("eligible", "Eligible for the lead to recheck before starting.")


def changes(before, after, pending=None):
    """The differences that affect the operator, retaining the full decisions alongside."""
    changed = []
    if not ("choices" in before and "choices" in after):
        return changed
    for axis in (*strategy.AXES, "permissions", "concurrency"):
        left, right = (value["choices"].get(axis, value.get(axis)) for value in (before, after))
        if left != right:
            changed.append(dict(kind=axis, before=left, after=right))
    for key in ("roles", "checks", "issues"):
        if before[key] != after[key]:
            changed.append(dict(kind=key, before=before[key], after=after[key]))
    old, new = obligations(before), obligations(after)
    for action in strategy.ACTIONS:
        if old[action] != new[action]:
            changed.append(dict(kind=action, before=old[action], after=new[action]))
    old_pending, new_pending = pending or (pending_approvals(before), pending_approvals(after))
    if old_pending != new_pending:
        changed.append(dict(kind="pendingApprovals", before=old_pending, after=new_pending))
    return changed


def minimums(context, result, floor):
    """Lower bounds only. An unobserved role has no selected model or available capacity."""
    known = {row["role"]: row["floor"] for row in result["roles"]}
    policy = context["policy"]
    rules = policy.get("roles", {}) if policy["mode"] != "off" else {}
    limits = [layer.get("floor", "fast") for layer in result.get("limits", {}).values()]
    for role in ("executor", "reviewer", "adversarial"):
        minimum = rules.get(role, {}).get("minimum", model.ROLES[role][0])
        known.setdefault(role, max([floor or "fast", minimum, *limits], key=model.CLASSES.index))
    return known


def describe_story(context, story, edit):
    if story["stage"] not in ("planned", "unknown"):
        status = "done" if story["stage"] in ("settled", "merged") else "active"
        reason = "Unchanged. Existing work keeps its original assignment."
        if story["stage"] == "stopped":
            status, reason = "blocked", "Work stopped. Ask the lead to confirm the repair on this lane."
        return dict(story, changes=[], before=None, proposal=None, asks={}, pending={},
                    readiness=dict(status=status, reason=reason))
    facts, missing = subject_facts(context, story)
    request = dict(version=1, delivery=context["source"]["delivery"], outcome=story["title"])

    def resolve(choices):
        return strategy.resolve(request | choices, facts, context["policy"], context["strategy"],
                                context["source"]["policyCommit"])

    before = resolve({})
    result = resolve(edit) if edit else before
    task = facts["task"] if facts else dict(risks=story["addedRisks"], required=[])
    floor = model.requirement(task, {})["floor"] if facts or task["risks"] else None
    risk = model.requirement(dict(risks=task["risks"], required=[]), {})["floor"] if floor else None
    live = (facts or {}).get("live", [])
    capabilities = [{k: item[k] for k in ("role", "host", "surface", "capabilities", "modelControl", "effortControl")}
                    for item in live]
    prior = pending_approvals(before, facts)
    pending = pending_approvals(result, facts) if edit else prior
    return dict(story, before=before, proposal=result, changes=changes(before, result, (prior, pending)),
                asks=obligations(result), pending=pending, raiseTo=task.get("raiseTo"), raiseReason=task.get("reason"),
                coverage=coverage(result, facts), readiness=readiness(context, story, result, facts, missing),
                riskFloor=risk, risks=task["risks"] if floor else None, observations=missing,
                minimums=minimums(context, result, floor), riskVerified=facts is not None,
                capabilities=capabilities, capacity=(facts or {}).get("capacity"),
                unverifiedRoles=sorted({"executor", "reviewer", "adversarial"} - {r["role"] for r in result["roles"]}))


def compare(context, edit=None, *, expected=None):
    """Compare an ephemeral choice against this one immutable reading. No facts in the draft."""
    edit = edit or {}
    model.fields(edit, "draft", "", "preferences useRepositorySettings ambiguous")
    stories = [describe_story(context, story, edit) for story in context["stories"]]
    revision = model.digest([context["inputs"], edit])
    stale = expected is not None and context["sourceRevision"] != expected
    titles = {row["subject"]: row["title"] for row in stories}
    for row in stories:
        reason = row["readiness"]["reason"]
        if row["readiness"]["status"] == "waiting":
            for key in row["after"]:
                if key not in titles:
                    continue
                title = titles[key]
                if reason == f"Wait for {title}.":
                    reason = f"Wait for “{title}”."
                elif reason.startswith(f"Waits for {key} to land"):
                    reason = reason.replace(f"Waits for {key} to land", f"Waits for “{title}” to land", 1)
            row["readiness"]["reason"] = reason
    ready = [row["subject"] for row in stories if row["readiness"]["status"] == "eligible"]
    limits = [row["proposal"]["concurrency"]["value"] for row in stories if row["proposal"]
              and "value" in row["proposal"].get("concurrency", {})]
    lanes = list(dict.fromkeys(row["lane"] for row in stories if row["lane"] and row["lane"] != "unassigned"))
    ceiling = min(limits) if limits else None
    active = sum(row["readiness"]["status"] == "active" for row in stories)
    if ceiling is not None and ready:
        remaining = max(0, ceiling - active)
        for row in stories:
            if row["subject"] in ready[remaining:]:
                row["readiness"] = dict(status="waiting", reason="Wait for a free slot within the concurrency limit.")
        ready = ready[:remaining]
    candidates = [row for row in stories if row["readiness"]["status"] not in ("active", "done", "eligible")]
    priority = ["draft", "blocked", "unavailable", "asks", "unknown", "waiting"]
    first = min(candidates, key=lambda row: priority.index(row["readiness"]["status"]), default=None)
    status = first["readiness"]["status"] if first else "eligible" if ready else "unchanged"
    decision = (first["title"] + " — " + first["readiness"]["reason"]
                if first else "Review the comparison with the lead.")
    if stale:
        status, decision, ready = "stale", "The source changed. Refresh and compare again.", []
        for row in stories:
            if row["readiness"]["status"] == "eligible":
                row["readiness"] = dict(status="stale", reason=decision)
    elif context.get("setupProblem"):
        status, decision, ready = "blocked", context["setupProblem"], []
    elif not stories:
        status, decision = "unknown", "Ask the lead to confirm the stories and their order."
    elif edit.get("ambiguous"):
        status, decision, ready = "draft", "Clarify the intended work with the lead.", []
    return copy.deepcopy(dict(
        version=1, advisory=True, status=status, firstDecision=decision, next=NEXT, ready=ready,
        source=context["source"], sourceRevision=context["sourceRevision"], revision=revision, stale=stale,
        outcome=context["outcome"], approvals=context["approvals"], gates=context["gates"],
        guards=context["guards"], lenses=context["lenses"], finish=context["finish"], lanes=lanes,
        concurrencyLimit=ceiling, advice="unsupported" if context["policy"]["mode"] != "select" else "unverified",
        installation=context["installation"], signIn=context["signIn"], notifications=context["notifications"],
        cost=money(context["observed"], revision), stories=stories, warnings=context["warnings"],
        presets=sorted(context["strategy"].get("presets", {})), draft=edit))


def approval_name(key):
    return {"strategy": "the strategy", "assignment": "each assignment", "integration": "integration",
            "human": "the evidence", "retry": "a retry"}.get(key, key.replace("checkpoint:", ""))


def choice_text(row):
    values = []
    for axis, choice in row["proposal"]["choices"].items():
        old, new = row["before"]["choices"][axis]["value"].capitalize(), choice["value"].capitalize()
        values.append((old + " → " if old != new else "") + new + " (" + choice["source"] + ")")
    return " · ".join(values)


def requirements(row):
    old, new = obligations(row["before"]), row["asks"]
    pending = row["pending"]
    prior = next((change["before"] for change in row["changes"] if change["kind"] == "pendingApprovals"), pending)

    def approval(action, key, prompt):
        if key not in pending[action]:
            return approval_name(key).removeprefix("the ").capitalize() + " approved."
        if key in old[action] and key not in prior[action]:
            return "Approve " + approval_name(key) + " again."
        return prompt

    lines = [approval("acceptance", "strategy", "Approve the strategy first.") if "strategy" in new["acceptance"]
             else "Autonomous work needs explicit delegation."]
    lines.extend(approval("acceptance", key, "Checkpoint — " + approval_name(key) + ".")
                 for key in new["acceptance"] if key.startswith("checkpoint:"))
    actions = ("assignment", "integration")
    if all(action in pending[action] and (action not in old[action] or action in prior[action]) for action in actions):
        lines.append("Approval needed for each assignment and the final merge.")
    else:
        for action in actions:
            previous, required = (action in asks[action] for asks in (old, new))
            label = "Each assignment" if action == "assignment" else "The final merge"
            if required:
                lines.append(approval(action, action, label + (" needs approval." if previous else " now needs approval.")))
            elif previous:
                lines.append(label + " no longer needs separate approval.")
            else:
                lines.append("No extra " + action + " approval.")
    if "human" in new["integration"]:
        lines.append(approval("integration", "human", "A person must review the evidence before integration."))
    return " ".join(lines)


def check_text(row, *, only=None, exclude=()):
    names = {"independent": "independent review of the highest-risk change",
             "adversarial": "separate adversarial assessment"}
    old = [item["name"] for item in row["before"]["checks"]]
    new = [item["name"] for item in row["proposal"]["checks"]]
    due = [item["name"] for item in row["proposal"]["checks"] if not item["satisfied"]]
    for label, checks in (("Added", [k for k in new if k not in old]),
                          ("Still required", [k for k in due if k in old]),
                          ("No longer required by this strategy", [k for k in old if k not in new])):
        checks = [k for k in checks if k not in exclude and (only is None or k == only)]
        if checks:
            yield label + " — " + ", ".join(names.get(k, k) for k in checks)


def in_app_text(item):
    # Only a setup position identifies the private variant here. Never repeat an adapter argument or URL.
    words = [item["mode"]]
    if "position" in item:
        words.insert(0, "setup check " + str(item["position"]))
    if "request" in item:
        words.append("request " + str(item["request"]))
    elif item.get("pattern"):
        words.append("pinned request")
    if "arguments" in item:
        words.append({"unrestricted": "any arguments", "none": "no arguments",
                      "specified": "specified arguments"}[item["arguments"]])
    return " · ".join(words)


def assignment_effects(rows):
    """What actually changes under this request, independently of the words used for the three controls."""
    effects = {}
    changed, minimums, questions = 0, [], []
    known = True
    for row in rows:
        proposal = row["proposal"]
        old, new = ({role["role"]: role.get("class") for role in item["roles"]}
                    for item in (row["before"], proposal))
        if any(old.get(role) and level and old[role] != level for role, level in new.items()):
            changed += 1
        if not new or old.keys() != new.keys() or not all(old.values()) or not all(new.values()):
            known = False
        if row["risks"] and row["riskFloor"]:
            minimums.append((row["title"], row["riskFloor"]))
        for change in row["changes"]:
            if change["kind"] == "assignment" and ("assignment" in change["before"]) != ("assignment" in change["after"]):
                questions.append("assignment" in change["after"])
    # Every proposed task uses the same installed policy. An observing host never applies its recommendation.
    inherited = any(row["proposal"]["execution"] == "inherited" for row in rows)
    if inherited and all(row["proposal"]["mode"] == "off" for row in rows):
        effects["intelligence"] = "Model selection is off. The usual model settings still apply."
    elif changed:
        label = "Recommended reasoning" if inherited else "Reasoning"
        effects["intelligence"] = f"{label} changes for {changed} task{'s' if changed != 1 else ''}."
    elif any("intelligence" == c["kind"] for row in rows for c in row["changes"]):
        if minimums:
            title, floor = max(minimums, key=lambda pair: model.CLASSES.index(pair[1]))
            effects["intelligence"] = f"“{title}” still requires at least {floor.capitalize()} reasoning."
        elif known:
            effects["intelligence"] = ("Recommended reasoning levels stay the same." if inherited
                                       else "The reasoning level stays the same for every proposed task.")
        else:
            effects["intelligence"] = "Some reasoning levels are unverified."
    if inherited and any(row["proposal"]["mode"] == "observe" for row in rows):
        effects["intelligence"] = effects.get("intelligence", "Recommendations only.") + " The usual model settings still apply."
    if questions and len(set(questions)) == 1:
        count = len(questions)
        text = "now need" if questions[0] else "no longer need"
        effects["autonomy"] = (f"{count} assignments {text} separate approval." if count != 1
                               else f"One assignment {text}s separate approval.")
    return effects


def assessment_change(row, name, role):
    # A host or repository obligation with the same name keeps its own scope and evidence.
    reason = "thorough" if name == "independent" else "critical"
    prior, current = (next((check for check in row[key]["checks"] if check["name"] == name), None)
                      for key in ("before", "proposal"))
    if any(c and (c["sources"] != [reason] or c["role"] != role or c["satisfied"]) for c in (prior, current)):
        return ""
    if current and any(c["name"] == name and c["status"] != "missing" for c in row["coverage"]["checks"]):
        return ""
    return next(check_text(row, only=name), "")


def presentation(view):
    """Shared prose for the local page and chat. Never collapse a story-specific approval or assessment."""
    proposals = [row for row in view["stories"] if row["proposal"] and "choices" in row["proposal"]]
    source = view["source"]
    target = (source["delivery"], source["head"], source["target"], source["version"])

    def matches(row):
        scope = row["proposal"].get("scope")
        return not scope or (scope["delivery"], scope["candidate"], scope["target"], scope["revision"]) == target

    shareable = bool(proposals) and all(map(matches, proposals))

    def common(values):
        distinct = set(values)
        return distinct.pop() if shareable and len(distinct) == 1 else ""

    rules = common(requirements(row) for row in proposals)
    if any(row["pending"] != proposals[0]["pending"] or row["asks"] != proposals[0]["asks"] for row in proposals):
        rules = ""
    shared = {}
    for name, role in strategy.EXTRA.items():
        line = common(assessment_change(row, name, role) for row in proposals)
        if line and len(proposals) > 1:
            shared[name] = line

    decision = view["firstDecision"]
    prompts = ("Approve the strategy.", "Approve the strategy, then each assignment.")
    if rules.startswith("Approve the strategy first.") and any(decision.endswith(" — " + ask) for ask in prompts):
        decision = "Approve the strategy first."
        rules = rules.removeprefix(decision).strip()
    signoffs = []
    first_blocker = True
    for item in view["approvals"]:
        if item["state"] == "done":
            continue
        if item.get("blocking") is True and first_blocker and decision.endswith(" — Sign-off required — " + item["text"]):
            first_blocker = False
            continue
        label = "Required before starting" if item.get("blocking") is True else "Sign-off pending"
        signoffs.append(label + " — " + item["text"])
    choices = common(choice_text(row) for row in proposals)
    rows = []
    for row in view["stories"]:
        state = row["readiness"]
        reason = state["reason"]
        if (reason == view["firstDecision"] or row["title"] + " — " + reason == view["firstDecision"]
                or state["status"] == "asks" and rules and reason in prompts):
            reason = ""
        proposed = row["proposal"] and "choices" in row["proposal"]
        checks = list(check_text(row, exclude=shared)) if proposed else []
        fixed = [in_app_text(item) for item in row.get("inApp", [])]
        if "clip" in row.get("proofs", []):
            fixed.append("before/after clip")
        reviews = [name.removeprefix("lens.") for name in row.get("lenses", []) if name not in view["lenses"]]
        rows.append(dict(reason=reason, checks=checks, fixed=fixed, reviews=reviews,
                         choices=choice_text(row) if proposed and not choices else "",
                         rules=requirements(row) if proposed and not rules else ""))
    return dict(first=decision, rules=rules, signoffs=signoffs, choices=choices, effects=assignment_effects(proposals),
                checks=list(shared.values()), stories=rows)


def describe(view):
    """A compact conversation, with detail available from the same private comparison."""
    display = presentation(view)
    lines = [view["outcome"]["summary"], "Advisory preview. No work will start.", display["first"]]
    lines.extend(display["signoffs"])
    if view["ready"]:
        lines.append("Ready for the lead to recheck — " + ", ".join(
            row["title"] for row in view["stories"] if row["subject"] in view["ready"]) + ".")
    else:
        lines.append("No new assignment is confirmed ready.")
    if view["lanes"]:
        count = len(view["lanes"])
        limit = view["concurrencyLimit"]
        lines.append(f"{count} lane{'s' if count != 1 else ''} planned. " +
                     (f"Known concurrency limit {limit}." if limit else "Concurrency limit unverified."))
    lines.extend(text for text in (display["choices"], display["rules"]) if text)
    lines.extend("For this delivery · " + check + "." for check in display["checks"])
    labels = {"asks": "Approval needed", "eligible": "Eligible for recheck"}
    for row, words in zip(view["stories"], display["stories"]):
        result = row["proposal"]
        state = row["readiness"]
        lane = row["lane"].replace("lane-", "Lane ") if row.get("lane") else "Lane unknown"
        label = labels.get(state["status"], state["status"].capitalize())
        reason = " — " + words["reason"] if words["reason"] else ""
        lines.append(lane + " · " + row["title"] + " · " + label + reason)
        extras = words["reviews"]
        proofs = words["fixed"]
        if extras:
            lines.append("  Additional reviews — " + ", ".join(extras) + ".")
        if proofs:
            lines.append("  Fixed in-app evidence — " + ", ".join(proofs) + ".")
        detail = []
        if result and "choices" in result:
            lines.extend("  " + text for text in (words["choices"], words["rules"]) if text)
            if any(issue.startswith("grant:") for issue in result["issues"]):
                detail.append("Authority unverified")
            elif "assign" not in result["permissions"]:
                detail.append("Assignment outside the current permissions")
            for role in result["roles"]:
                was = next((r for r in row["before"]["roles"] if role["role"] == r["role"]), {})
                previous = was.get("class")
                value = role.get("class", role["status"])
                change = previous.capitalize() + " → " if previous and previous != value else ""
                detail.append(role["role"].capitalize() + " " + change + value.capitalize() +
                              (" (" + role["model"] + ")" if "model" in role else ""))
            if row["riskFloor"] and row["risks"]:
                detail.append(", ".join(row["risks"]).capitalize() + " risk requires at least " +
                              row["riskFloor"].capitalize())
            if row["raiseTo"]:
                raised = model.CLASSES.index(row["raiseTo"]) > model.CLASSES.index(row["riskFloor"])
                wording = "Raised to " if raised else "Requested minimum "
                detail.append(wording + row["raiseTo"].capitalize() + " — " + row["raiseReason"])
            if "executor" in row["unverifiedRoles"]:
                detail.append("Executor minimum " + row["minimums"]["executor"].capitalize() +
                              (". Other risks unverified" if not row["riskVerified"] else ""))
            detail.extend(words["checks"])
            if "reviewer" in row["unverifiedRoles"]:
                detail.append("Reviewer availability unverified")
            if "adversarial" in row["unverifiedRoles"] and "reviewer" not in row["unverifiedRoles"]:
                detail.append("Adversarial reviewer availability unverified")
        if detail:
            lines.append("  " + ". ".join(detail) + ".")
    lines.append("")
    if view["advice"] == "unsupported":
        lines.append("Execution stays inherited. Extra advice is unavailable.")
    lines.append("Installation " + view["installation"] + ". Sign-in " + view["signIn"] + ".")
    if view["gates"] or view["guards"]:
        lines.append("Fixed checks — " + ", ".join(dict.fromkeys([*view["gates"], *view["guards"]])) + ".")
    lines.append("Independent correctness and adversarial review still apply.")
    cost = view["cost"]
    estimate = cost["estimate"]
    if estimate:
        low, high = estimate["range"]
        lines.append(f"Estimated {low}–{high} {estimate['unit']} from {estimate['source']} ({estimate['coverage']}).")
    else:
        lines.append("Cost unknown. Missing " + ", ".join(cost["missing"]) + ".")
    meter = cost["meter"]
    if meter["status"] == "measured":
        lines.append(f"Measured {meter['value']} {meter['unit']} ({meter['coverage']}).")
    else:
        lines.append("Meter " + meter["status"] + ".")
    notices = view["notifications"]
    lines.append("Notifications " + notices["status"] + ". " + notices["guidance"])
    lines.extend(warning for warning in view["warnings"] if warning != view["firstDecision"])
    lines.append(view["next"])
    return "\n".join("".join(c if c.isprintable() or c == "\n" else " " for c in line) for line in lines)
