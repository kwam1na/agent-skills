"""Rehearse one proposed delivery. This reader neither accepts a proposal nor dispatches work."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import sys

# Do not import a policy module from the invoking repository.
_spec = importlib.util.spec_from_file_location("model_policy", Path(__file__).resolve().with_name("model_policy.py"))
model = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(model)
require, fields, enum = model.require, model.fields, model.enum

AXES = {"intelligence": ("economy", "balanced", "quality"),
        "autonomy": ("supervised", "guided", "autonomous"),
        "assurance": ("standard", "thorough", "critical")}
REASONS = {"economy": "required-minimum", "balanced": "role-target", "quality": "strongest-eligible"}
PERMISSIONS = ("assign", "integrate", "retry", "delegate")
ACTIONS = ("acceptance", "assignment", "integration", "retry")
EXTRA = {"independent": "reviewer", "adversarial": "adversarial"}


def version(document, label, required="", optional=""):
    fields(document, label, "version " + required, optional)
    require(type(document["version"]) is int and document["version"] == 1, label + ".version", "use 1")


def name(value, label):
    require(isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", value),
            label, "use a short lowercase identifier")


def count(value, label):
    require(type(value) is int and 1 <= value <= 1024, label, "choose a concurrency limit from 1 to 1024")


def intent(request):
    version(request, "request", "delivery outcome", "preferences ambiguous useRepositorySettings")
    name(request["delivery"], "delivery")
    outcome = request["outcome"]
    require(isinstance(outcome, str) and outcome.strip() and outcome.isprintable() and len(outcome) <= 240,
            "outcome", "describe the intended change in one short line")
    require(type(request.get("ambiguous", False)) is bool, "ambiguous", "use true or false")
    inherit = request.get("useRepositorySettings", False)
    require(type(inherit) is bool and not (inherit and request.get("preferences")), "useRepositorySettings",
            "choose repository settings or delivery preferences")


def preferences(data, label, presets=None):
    optional = " ".join(AXES) + " concurrency"
    if presets is not None:
        optional += " preset"
    if label == "delivery":
        optional += " permissions"
    fields(data, label, "", optional)
    model.items(data.get("permissions", []), "permissions", PERMISSIONS)
    if "preset" in data:
        require(isinstance(data["preset"], str) and data["preset"] in presets, label + ".preset",
                "choose a registered preset")
    if "concurrency" in data:
        count(data["concurrency"], label + ".concurrency")
    for axis in AXES:
        if axis in data:
            enum(data[axis], AXES[axis], label + "." + axis)


def validate_limits(data, label):
    fields(data, label, "", "permissions concurrency floor assurance checks checkpoints")
    model.items(data.get("permissions", []), label + ".permissions", PERMISSIONS)
    if "concurrency" in data:
        count(data["concurrency"], label + ".concurrency")
    enum(data.get("floor", "fast"), model.CLASSES, label + ".floor")
    enum(data.get("assurance", "standard"), AXES["assurance"], label + ".assurance")
    for key in ("checks", "checkpoints"):
        values = data.get(key, [])
        require(isinstance(values, list) and len(values) <= 64, label + "." + key, "list at most 64 obligations")
        for value in values:
            name(value, label + "." + key)
        require(len(set(values)) == len(values), label + "." + key, "remove duplicate names")


def validate_scope(scope):
    fields(scope, "scope", "delivery subject candidate target revision")
    name(scope["delivery"], "scope.delivery")
    for key in ("subject", "candidate", "target"):
        model.token(scope[key], "scope." + key)
    require(type(scope["revision"]) is int and scope["revision"] > 0, "scope.revision",
            "use the current positive assignment revision")


def validate_facts(facts, request):
    version(facts, "facts", "scope outcome author task live",
            "grant program limits capacity confirmation evidence decisions retry")
    scope = facts["scope"]
    validate_scope(scope)
    require(scope["delivery"] == request["delivery"] and facts["outcome"] == request["outcome"],
            "scope", "refresh the trusted facts for this delivery and outcome")
    model.token(facts["author"], "author")
    fields(facts["task"], "task", "risks required", "raiseTo reason")
    require(isinstance(facts["live"], list) and 1 <= len(facts["live"]) <= len(model.ROLES),
            "live", "supply current capabilities for each role")
    for launch in facts["live"]:
        model.validate_launch(launch)
    require(len({row["role"] for row in facts["live"]}) == len(facts["live"]), "live", "list each role once")
    confirmation = facts.get("confirmation", {})
    fields(confirmation, "confirmation", "", "model effort notification")
    require(all(type(v) is bool for v in confirmation.values()), "confirmation", "use verified support flags")
    model.items(facts.get("capacity", []), "capacity", ("reviewer", "adversarial", "human"))
    if "grant" in facts:
        grant = facts["grant"]
        fields(grant, "grant", "scope operator fresh permissions concurrency")
        validate_scope(grant["scope"])
        model.token(grant["operator"], "grant.operator")
        require(type(grant["fresh"]) is bool, "grant.fresh", "use true or false")
        model.items(grant["permissions"], "grant.permissions", PERMISSIONS)
        count(grant["concurrency"], "grant.concurrency")
    for key in ("evidence", "decisions"):
        rows = facts.get(key, {})
        require(isinstance(rows, dict) and len(rows) <= 256, key, "use a bounded record per obligation")
        for identity, row in rows.items():
            model.token(identity, key)
            allowed = "scope actor fresh result "
            allowed += "check role record independent attestation" if key == "evidence" else "revision evidenceDigest"
            fields(row, key, "", allowed)
            if "scope" in row:
                validate_scope(row["scope"])
    if "retry" in facts:
        retry = facts["retry"]
        fields(retry, "retry", "accepted revision failure attempts")
        require(isinstance(retry["revision"], str) and re.fullmatch(r"[a-f0-9]{64}", retry["revision"]),
                "retry.revision", "supply the accepted proposal revision")
        require(type(retry["accepted"]) is bool and type(retry["attempts"]) is int and retry["attempts"] >= 0,
                "retry", "supply acceptance and a nonnegative previous attempt count")
        enum(retry["failure"], ("temporary", "permanent", "uncertain"), "retry.failure")


def settings(request, facts, policy, strategy):
    version(strategy, "strategy", "", "defaults limits presets")
    presets = strategy.get("presets", {})
    require(isinstance(presets, dict) and len(presets) <= 32, "presets", "define at most 32 combinations")
    for key, value in presets.items():
        name(key, "preset")
        preferences(value, "preset")
        require(value, "preset", "specify at least one preference")
    program = facts.get("program", {})
    fields(program, "program", "", "defaults limits")
    limits = {"repository": strategy.get("limits", {}), "program": program.get("limits", {}),
              "host": facts.get("limits", {})}
    for origin, rules in limits.items():
        validate_limits(rules, origin + ".limits")
    choices = {
        "intelligence": dict(value=policy.get("posture", "balanced") if policy["mode"] != "off" else "balanced",
                             source="model-policy" if policy["mode"] != "off" else "inherited"),
        "autonomy": dict(value="supervised", source="inherited"),
        "assurance": dict(value="standard", source="inherited"),
    }
    for origin, layer in (("repository", strategy.get("defaults", {})), ("program", program.get("defaults", {})),
                          ("delivery", request.get("preferences", {}))):
        preferences(layer, origin, presets)
        if origin == "program" and request.get("useRepositorySettings"):
            continue
        for key, value in presets.get(layer.get("preset"), {}).items():
            choices[key] = dict(value=value, source=origin, preset=layer["preset"])
        for key in (*AXES, "concurrency"):
            if key in layer:
                choices[key] = dict(value=layer[key], source=origin)
    return choices, limits


def constrain(request, facts, choices, limits, issues):
    grant = facts.get("grant", {})
    valid = grant.get("fresh") is True and grant["scope"] == facts["scope"]
    if not valid:
        issues.append("grant: obtain current operator authority for this exact scope")
    ceilings = {name: row["concurrency"] for name, row in limits.items() if "concurrency" in row}
    authority = {"grant": grant["permissions"] if valid else []}
    if valid:
        ceilings["grant"] = grant["concurrency"]
    authority.update({key: rules["permissions"] for key, rules in limits.items() if "permissions" in rules})
    permissions = set(PERMISSIONS).intersection(*authority.values())
    if "permissions" in request.get("preferences", {}):
        requested = request["preferences"]["permissions"]
        if not set(requested) <= permissions:
            issues.append("permissions: remove the request for authority outside the current grant and limits")
        authority["delivery"] = requested
        permissions.intersection_update(requested)
    concurrency = choices.pop("concurrency", {})
    if ceilings:
        source = min(ceilings, key=ceilings.get)
        if concurrency.get("value", 0) > ceilings[source]:
            issues.append(f"concurrency: request at most {ceilings[source]} under the {source} limit")
            concurrency = {}
        if not concurrency:
            concurrency.update(value=ceilings[source], source=source)
    concurrency["limits"] = ceilings
    floors = {origin: rules.get("assurance", "standard") for origin, rules in limits.items()}
    rank = AXES["assurance"].index
    origin = max(floors, key=lambda key: rank(floors[key]))
    if rank(floors[origin]) > rank(choices["assurance"]["value"]):
        if choices["assurance"]["source"] != "inherited":
            issues.append(f"assurance: keep at least {floors[origin]} under the {origin} requirement")
        choices["assurance"] = dict(value=floors[origin], source=origin, reason="mandatory")
    return concurrency, sorted(permissions), authority


def inherited_assignment(live, result, issues):
    """Check known host conflicts without assuming a model class for an unregistered pair."""
    rejected = []
    if not live["fresh"]:
        rejected.append("surface-or-isolation")
    available = live["available"]
    if "inherited" in live:
        available = [pair for pair in available if pair == live["inherited"]]
    if not available:
        rejected.append("unavailable-or-refused")
    if "pin" in live:
        if (not live["modelControl"] or "resume" in live) and "inherited" not in live:
            rejected.append("unconfirmed-inheritance")
        elif not any(row["model"] == live["pin"] for row in available):
            rejected.append("operator-pin")
    if not set(result["required"]).issubset(live["capabilities"]):
        rejected.append("capabilities")
    if model.CLASSES.index(result["floor"]) > model.CLASSES.index(live.get("ceiling", "frontier")):
        rejected.append("class-limit")
    if not rejected:
        return dict(result, status="inherited", reason="selection-off")
    optional = live["role"] == "explorer" and live.get("optional")
    if not optional:
        issues.append(f"{live['role']}: resolve inherited host constraints ({', '.join(rejected)})")
    return dict(result, status="skip" if optional else "handoff", reason="no-eligible-binding", rejected=rejected)


def assignment(live, task, limits, policy, intelligence, unknown, issues):
    role = live["role"]
    minimum = model.ROLES[role][0]
    if policy["mode"] != "off":
        minimum = policy.get("roles", {}).get(role, {}).get("minimum", minimum)
    floors = {"role": minimum, "risk": task["floor"], "host": live.get("floor", "fast")}
    if "raiseTo" in task:
        floors["raise"] = task["raiseTo"]
    for origin, limit in limits.items():
        if "floor" in limit:
            floors[origin + "-limit"] = limit["floor"]
    floor = max(floors.values(), key=model.CLASSES.index)
    required = sorted({"read", *live.get("required", []), *task["required"]})
    result = dict(role=role, host=live["host"], surface=live["surface"], floor=floor, floors=floors,
                  risks=task["risks"], required=required, reason=REASONS[intelligence])
    if "raiseTo" in task:
        result["raiseReason"] = task["reason"]
    if policy["mode"] == "off":
        return inherited_assignment(live, result, issues)
    launch = dict(live, floor=floor, required=required)
    decision = model.resolve(dict(policy, posture=intelligence), launch, advisory=True)
    result.update(required=decision["requested"]["capabilities"], rejected=decision["rejected"])
    if decision["status"] != "selected":
        result.update(status=decision["status"], reason=decision["reason"])
        if decision["status"] != "skip":
            issues.append(f"{role}: check the available pairs, capabilities, effort and class requirements")
        return result
    expected = decision["expected"]
    result.update(status="recommended", model=expected["model"], effort=expected["effort"],
                  portable=decision["portable"], disposition=decision["selected"]["disposition"],
                  bindingDigest=decision["selected"]["bindingDigest"])
    result["class"] = decision["assessment"]
    if expected["effort"] is None:
        unknown.add("effort")
    if decision["requireConfirmed"] and unknown.intersection(("model", "effort")):
        issues.append(f"{role}: verify host confirmation of model and effort")
    return result


def reference(value):
    """Reject malformed evidence references before comparing identities."""
    return isinstance(value, str) and bool(value) and value.isprintable() and value == value.strip()


def assessments(facts, limits, assurance):
    required = {}
    for source, rules in limits.items():
        for check in rules.get("checks", []):
            required.setdefault(check, []).append(source)
    if assurance in ("thorough", "critical"):
        required.setdefault("independent", []).append("thorough")
    if assurance == "critical":
        required.setdefault("adversarial", []).append("critical")
    checks, records = [], {}
    for check, sources in required.items():
        role = EXTRA.get(check, "command")
        proof = facts.get("evidence", {}).get(check, {})
        valid = (proof.get("scope") == facts["scope"] and proof.get("check") == check and proof.get("fresh") is True and
                 proof.get("role") == role and proof.get("result") == "passed" and
                 reference(proof.get("record")))
        if role != "command":
            valid = (valid and proof.get("independent") is True and
                     reference(proof.get("actor")) and proof["actor"] != facts["author"] and
                     reference(proof.get("attestation")))
            if check == "adversarial" and "independent" in required:
                other = facts.get("evidence", {}).get("independent", {})
                valid = valid and all(proof[key] != other.get(key) for key in ("actor", "record", "attestation"))
        if valid:
            records[check] = proof
        checks.append(dict(name=check, role=role, sources=sources, satisfied=valid))
    return checks, model.digest(records)


def decisions(result, facts, limits):
    autonomy = result["choices"]["autonomy"]["value"]
    critical = result["choices"]["assurance"]["value"] == "critical"
    permissions = result["permissions"]

    def approved(key):
        record = facts.get("decisions", {}).get(key, {})
        operator = facts.get("grant", {}).get("operator")
        return (operator is not None and record.get("actor") == operator and record.get("fresh") is True
                and record.get("result") == "approved" and record.get("scope") == facts["scope"]
                and record.get("revision") == result["revision"] and
                (key != "human" or record.get("evidenceDigest") == result["evidenceDigest"]))

    required = ["checkpoint:" + item for rules in limits.values() for item in rules.get("checkpoints", [])]
    if autonomy != "autonomous":
        required.append("strategy")
    assignment = required + (["assignment"] if autonomy == "supervised" else [])
    integration = required + (["integration"] if autonomy != "autonomous" else []) + (["human"] if critical else [])
    retry = assignment + (["retry"] if autonomy != "autonomous" else [])
    previous = facts.get("retry", {})
    eligible_retry = (previous.get("accepted") is True and previous.get("revision") == result["revision"]
                      and previous.get("failure") == "temporary" and previous.get("attempts") == 0)
    output = {}
    for action, approvals, grants in (("acceptance", required, ()), ("assignment", assignment, ("assign",)),
                                      ("integration", integration, ("integrate",)), ("retry", retry, ("assign", "retry"))):
        missing = [key for key in approvals if not approved(key)]
        missing.extend("grant:" + key for key in grants if key not in permissions)
        if autonomy == "autonomous" and "delegate" not in permissions:
            missing.append("delegate")
        if action == "integration":
            missing.extend(item["name"] for item in result["checks"] if not item["satisfied"])
        if action == "retry" and not eligible_retry:
            missing.append("first temporary failure of an accepted assignment at this revision")
        missing.extend(result["issues"])
        output[action] = dict(eligible=not missing, missing=list(dict.fromkeys(missing)),
                              approvals=list(dict.fromkeys(approvals)))
    return output


def proposal(request, facts, policy, strategy, commit):
    intent(request)
    model.validate(policy)
    if facts is not None:
        validate_facts(facts, request)
    choices, limits = settings(request, facts or {}, policy, strategy)
    issues = []
    source = dict(commit=commit, modelDigest=model.digest(policy), strategyDigest=model.digest(strategy))
    result = dict(version=1, advisory=True, delivery=request["delivery"], outcome=request["outcome"],
                  source=source, mode=policy["mode"], choices=choices, limits=limits, roles=[], issues=issues,
                  execution="unchanged" if policy["mode"] == "select" else "inherited")
    if facts is None:
        issues.append("facts: supply trusted context for this outcome to assess roles and authority")
        concurrency, permissions, authority = constrain(request, {}, choices, limits, issues)
        checks, _ = assessments({"scope": None}, limits, choices["assurance"]["value"])
        inherited = not request.get("preferences") and policy["mode"] == "off" and strategy == {"version": 1}
        result.update(status="inherited" if inherited else "held", permissions=permissions, authority=authority,
                      concurrency=concurrency, unknown=["cost", "effort", "model", "notification"],
                      decisions=stopped(issues), checks=checks)
        if request.get("ambiguous"):
            result["status"] = "draft"
        return result

    concurrency, permissions, authority = constrain(request, facts, choices, limits, issues)
    assurance = choices["assurance"]["value"]
    checks, evidence_digest = assessments(facts, limits, assurance)
    capacity = {item["role"] for item in checks if item["role"] != "command"}
    if assurance == "critical":
        capacity.add("human")
    for role in sorted(capacity.difference(facts.get("capacity", []))):
        issues.append("capacity:" + role)
    task = model.requirement(facts["task"], {})
    if "raiseTo" in facts["task"]:
        reason = facts["task"]["reason"]
        require(reason.isprintable() and len(reason) <= 240, "reason", "give a short, private one-line explanation")
        risk = model.requirement({"risks": task["risks"], "required": task["required"]}, {})
        task.update(floor=risk["floor"], raiseTo=facts["task"]["raiseTo"], reason=reason)
    unknown = {"cost", *(key for key in ("model", "effort", "notification")
                         if not facts.get("confirmation", {}).get(key))}
    for live in facts["live"]:
        result["roles"].append(assignment(live, task, limits, policy, choices["intelligence"]["value"],
                                          unknown, issues))
    if request.get("ambiguous"):
        issues.append("outcome: clarify the request before accepting this proposal")
    if choices["autonomy"]["value"] == "autonomous" and "delegate" not in permissions:
        issues.append("delegate: obtain explicit operator delegation for autonomous work")
    revision = model.digest([request, source, {k: v for k, v in facts.items() if k not in ("decisions", "evidence", "retry")}])
    result.update(status="draft" if request.get("ambiguous") else "held" if issues else "eligible",
                  scope=facts["scope"], revision=revision, permissions=permissions, authority=authority,
                  concurrency=concurrency,
                  checks=checks, evidenceDigest=evidence_digest, unknown=sorted(unknown))
    result["decisions"] = decisions(result, facts, limits)
    return result


def stopped(issues):
    return {action: dict(eligible=False, missing=issues, approvals=[]) for action in ACTIONS}


def refusal(reason):
    issues = [reason]
    return dict(version=1, advisory=True, status="held", issues=issues, roles=[], checks=[], permissions=[],
                decisions=stopped(issues))


def resolve(request, facts, policy, strategy, commit):
    """Pure decision for already authenticated inputs. Only the originating lead supplies facts."""
    try:
        return copy.deepcopy(proposal(request, facts, policy, strategy, commit))
    except ValueError as exc:
        return refusal(str(exc))


def private_facts(delivery):
    directory = model.store().parent / "delivery-strategy"
    path = directory / (delivery + ".json")
    try:
        for entry, regular in ((directory, stat.S_ISDIR), (path, stat.S_ISREG)):
            info = entry.lstat()
            private = os.name == "nt" or (not info.st_mode & 0o077 and info.st_uid == os.getuid())
            require(regular(info.st_mode) and private, "facts", "use an owner-private directory and regular file")
        facts = model.read_json(path, "facts")
        require(isinstance(facts, dict), "facts", "supply a trusted snapshot object")
        return facts
    except FileNotFoundError:
        return None


def propose(request):
    """The common read-only entry for the originating lead and command."""
    try:
        intent(request)
        commit = model.registered_commit()
        policy = model.registered_document(commit, ".agents/model-policy.json", "policy", model.OFF)
        strategy = model.registered_document(commit, ".agents/delivery-strategy.json", "strategy", {"version": 1})
        return resolve(request, private_facts(request["delivery"]), policy, strategy, commit)
    except ValueError as exc:
        return refusal(str(exc))
    except (OSError, RecursionError):
        return refusal("source: restore readable trusted registration and private facts")


if __name__ == "__main__":
    try:
        result = propose(model.decode(sys.stdin.read()))
    except (ValueError, RecursionError):
        result = refusal("request: supply valid JSON without duplicate keys")
    print(json.dumps(result, indent=2))
    sys.exit(int(result["status"] in ("held", "draft")))
