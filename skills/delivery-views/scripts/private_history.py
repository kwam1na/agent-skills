"""Read a delivery and a frozen study in memory. The public renderer and the history cache never import this."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import importlib.util
from pathlib import Path


def kernel(name):
    path = Path(__file__).resolve().parents[2] / "compound-delivery-kernel/scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


protocol = kernel("model_comparison")
observer = kernel("model_observation")


def current(rows, delivery, now):
    """A run or subject alone never entitles a viewer to another delivery's observations."""
    for row in rows:
        if row.get("delivery") != delivery:
            continue
        if row.get("receipt") and row["receipt"]["endedAt"] <= now - observer.MONTH:
            continue
        yield row


def observed_by(row, as_of):
    """Only additions known at the study cutoff contribute to its evidence and attestation."""
    if not row.get("supplements"):
        return row
    original = row.copy()
    facts = {key: fact for key, fact in original.pop("supplements").items() if fact["at"] <= as_of}
    if facts:
        original["supplements"] = facts
    return original


def primary(attempt, role):
    if role == "exploration":
        return attempt["role"] == "explorer"
    if attempt["role"] != "reviewer":
        return False
    if role == "plan-review":
        return attempt["stage"] == "plan-review"
    return role == "implementation-review" and attempt["stage"] in ("review", "story-review", "integration-review")


def attributable(attempt, row, choice, as_of, related):
    """Can this completed attempt and its cost be assigned to this particular outcome?"""
    selected = attempt["selected"]
    end = attempt["receipt"] or {}
    requested = attempt.get("requested") or {}
    # A consultation needs its own owner, even when the consultant also works as a reviewer.
    if attempt.get("parent"):
        if not protocol.known(attempt.get("story")) or not any(
                r["assignmentId"] == attempt["parent"] and not r.get("parent")
                and r.get("story") == attempt["story"] and primary(r, row["role"]) for r in related):
            return False
    elif not primary(attempt, row["role"]):
        return False
    if attempt.get("previous") and not any(
            r is not attempt and r["attemptId"] == attempt["previous"] and r["assignmentId"] == attempt["assignmentId"]
            and r["startedAt"] <= attempt["startedAt"] for r in related):
        return False
    if (selected["host"] != row["host"] or end.get("status") != "completed"
            or not row["startedAt"] <= attempt["startedAt"] <= end["endedAt"] <= row.get("endedAt", as_of)
            or end["endedAt"] > as_of):
        return False
    if row["arm"] == "inherited":
        return selected["disposition"] == "inherited"
    return (selected["disposition"] == "explicit"
            and requested.get("policyDigest") == row["policy"]
            and (not choice or requested.get("posture") == choice))


def confirmation(attempt):
    """A full cost can be known even when the host left model or effort unconfirmed."""
    selected = attempt["selected"]
    observed = attempt["receipt"].get("observed") or {}
    return all(protocol.known(observed.get(field)) and
               (selected.get(field) == observed[field] or
                (selected["disposition"] == "inherited" and selected.get(field) is None))
               for field in ("model", "effort"))


def comparison(cases, study, rows, delivery, now, audited):
    """Only an independently declared roster supplies denominators. Rejoin costs on every read."""
    if isinstance(study, list):
        pilot = protocol.pilot(cases, study)
        return dict(pilot, completedPairs=sum(v["complete"] for v in pilot["roles"].values()),
                    recommendation=None, expectedPairs=len(cases))
    protocol.require(set(study) == {"scores", "cohort", "asOf", "minimumPairs", "expected", "outcomes"})
    protocol.require(set(study["cohort"]) == set(protocol.DIMENSIONS))
    for name in protocol.DIMENSIONS[:-1]:
        protocol.require(isinstance(study["cohort"][name], str))
    roster = list(current(rows, delivery, now))
    live = observer.evidence(observed_by(row, study["asOf"]) for row in roster)
    attempts = {attempt["attemptId"]: attempt for attempt in live["attempts"]}
    disputed = {attempt["attemptId"] for attempt in live["disputes"]}
    reasons = set()
    if not audited:
        reasons.add("unaudited")
    if study["asOf"] > now:
        reasons.add("future-evidence")
    outcomes = []
    for row in study["outcomes"]:
        protocol.require("receipts" not in row)
        receipts = []
        confirmed = row.get("confirmed") is True
        related = [attempts[key] for key in row.get("attempts") or [] if key in attempts]
        for key in row.get("attempts") or []:
            if key in disputed:
                reasons.add("conflict")
            attempt = attempts.get(key)
            if not attempt or not attributable(attempt, row, audited, study["asOf"], related):
                confirmed = False
                continue
            confirmed = confirmed and confirmation(attempt)
            receipts.append(dict(attemptId=key, cost=attempt["receipt"].get("cost")))
        outcomes.append(dict(row, receipts=receipts, confirmed=confirmed))
    report = protocol.compare(cases, dict(study, outcomes=outcomes))
    for arm in protocol.ARMS:
        selected = [row for row in outcomes if row["arm"] == arm]
        ids = [key for row in selected for key in row.get("attempts") or []]
        arm_ids = set(ids)
        included = {a["assignmentId"] for a in roster if a["attemptId"] in arm_ids}
        excluded = {a["attemptId"] for a in roster if a["attemptId"] not in arm_ids and
                    (a["assignmentId"] in included or a.get("parent") in included)}
        if excluded:
            reasons.add("attempt-gap")
            report[arm]["perAccepted"] = None
        report[arm].update(declared=len(ids), confirmed=sum(row["confirmed"] for row in selected),
                           disputed=len(arm_ids & disputed), excluded=len(excluded))
    if reasons:
        report.update(reasons=sorted(set(report["reasons"]) | reasons), savings=None, verdict="inconclusive")
    return dict(report, cohort=study["cohort"], expectedPairs=len(study["expected"]),
                minimumPairs=study["minimumPairs"], asOf=study["asOf"],
                recommendation=audited if report["verdict"] == "recommend" else None)


def instant(value):
    if not value:
        return None
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return round(stamp.timestamp() * 1000) if stamp.tzinfo else None


def occurred(event):
    return instant(event.get("occurredAt", event.get("at"))) if event else None


def seat(event):
    return event.get("origin", {}).get("seat") if event else None


def interval(first, last):
    a, b = occurred(first), occurred(last)
    if a is None or b is None or a > b or seat(first) != seat(last):
        return None
    return a, b


def span(intervals, threshold=1):
    """Measure time with at least N concurrent intervals. A triple overlap still counts only once."""
    if not intervals or any(pair is None for pair in intervals):
        return None
    markers = Counter()
    for begin, end in intervals:
        markers[begin] += 1
        markers[end] -= 1
    total = active = previous = 0
    for point, change in sorted(markers.items()):
        if active >= threshold:
            total += point - previous
        previous = point
        active += change
    return total


def waits(entries):
    # A hand-off starts a queue wait. A superseding hand-off or missing end leaves an unknown interval.
    pending = {}
    found = []
    ends = {"check.started": "candidate.handed", "story.unheld": "story.held", "lane.assigned": "story.held"}
    labels = {"candidate.handed": "Waiting for checks", "story.held": "On hold"}
    for event in entries:
        kind = event["kind"]
        if kind in labels and not event["data"].get("noChange"):
            if kind in pending:
                found.append((pending[kind], labels[kind], None))
            pending[kind] = event
        elif kind in ends and ends[kind] in pending:
            first = pending.pop(ends[kind])
            found.append((first, first["data"].get("text") or labels[first["kind"]], interval(first, event)))
    for kind, first in pending.items():
        found.append((first, first["data"].get("text") or labels[kind], None))
    return found


def checks(state, entries):
    """Coverage belongs to a specific handoff. Keep earlier results visible without carrying their authority."""
    seen, reported, journal_runs = set(), set(), set()
    results = []
    heads = {task["subject"]: task.get("head") for task in state["queue"]}
    heads.update((event["subject"], event["data"]["head"]) for event in entries if event["kind"] == "candidate.handed")
    active, selected, lead = {}, {}, {}

    def run_key(subject, head, name, outcome, data, waived):
        # A queue snapshot and its journal entry share the failure log or waiver. Keep both private.
        repair = data.get("repair") or data.get("known")
        reference = ("repair", repair) if repair else ("flake", tuple(data.get("flake") or []))
        if not waived:
            reference = ("log", data.get("log"))
        if head and reference[1]:
            return subject, head, name, outcome, reference

    def add(subject, check, outcome, waived=False, base=False, *, candidate=None, **facts):
        previous = candidate if candidate and candidate != heads.get(subject) else None
        key = (subject, check, outcome, waived, base, previous, facts.get("entry"))
        if key not in seen:
            seen.add(key)
            if previous:
                facts["earlierHead"] = previous
            elif candidate and not base:
                reported.add((subject, check))
                if "entry" in facts or outcome in ("failed", "timed out"):
                    facts["head"] = candidate
            results.append(dict(task=subject, name=check, result=outcome, waived=waived, onBase=base, **facts))

    for event in entries:
        kind, data, subject = event["kind"], event["data"], event["subject"]
        if kind == "candidate.handed":
            if active.get(subject) != data["head"]:
                lead.pop(subject, None)
            active[subject] = data["head"]
            selected[subject] = data.get("checks") or []
            for item in data.get("evidence", []):
                if item.get("head") == data.get("head") and item.get("check"):
                    result = item.get("result", "unverified").replace("_", " ")
                    add(subject, item["check"], "lane evidence · " + result, candidate=data["head"],
                        **({"entry": event["id"]} if result in ("failed", "timed out", "unreadable") else {}))
        elif kind == "check.selected" and data["head"] == heads.get(subject):
            lead[subject] = data["checks"]
        elif kind == "check.selection.cleared":
            lead.pop(subject, None)
        elif kind in ("check.failed", "check.excused"):
            base, waived = data.get("onBase", False), kind == "check.excused"
            candidate = None if base else active.get(subject)
            outcome = "timed out" if data.get("timedOut") else "failed"
            key = run_key(subject, candidate, data["check"], outcome, data, waived)
            if key:
                journal_runs.add(key)
            add(subject, data["check"], outcome, waived, base, candidate=candidate, entry=event["id"])
        elif kind == "integration.suite":
            facts = dict(entry=event["id"], head=data["head"], affected=data.get("checks", []))
            waived = data["result"] == "flaky" and bool(data.get("flakes"))
            add(subject, "Integration suite", "failed" if waived else data["result"], waived, **facts)
            for flake in data.get("flakes", []):
                add(subject, flake["id"], "failed", True, entry=event["id"], waiver=flake["ref"])
        elif kind == "base.flaky":
            waived = bool(data.get("flakes"))
            for test in data["failing"]:
                add(subject, test, "failed" if waived else "failed · passed on retry", waived, True,
                    entry=event["id"], head=data.get("head"), waiver=", ".join(data.get("flakes", [])))
        elif kind in ("base.unverified", "base.broken", "base.verified", "base.repaired"):
            outcome = {"base.unverified": "unverified", "base.broken": "failed",
                       "base.verified": "passed", "base.repaired": "repaired"}[kind]
            add(subject, "Base checks", outcome, base=True, entry=event["id"], head=data.get("head"))
        elif kind == "base.rerun.finished":
            verdict = {"base_broken": "failed", "candidate_failed": "candidate failed",
                       "not_on_base": "unavailable on base", "pre_existing": "pre-existing failure"}
            facts = dict(entry=event["id"], head=(data.get("base") or {}).get("head"))
            add(subject, "Base rerun", verdict.get(data.get("verdict"), "unverified"), base=True, **facts)
            for item in data.get("results", []):
                known = item["result"] == "known"
                add(subject, item["check"], "failed" if known else item["result"].replace("_", " "),
                    waived=known, base=True, **facts)
    for task in state["queue"]:
        for check in task.get("checks", []):
            label = check.get("id") or check.get("check")
            if label:
                outcome = check.get("state", "unverified").replace("_", " ")
                waived = bool(check.get("known") or check.get("flake"))
                if run_key(task["subject"], task.get("head"), label, outcome, check, waived) not in journal_runs:
                    add(task["subject"], label, outcome, waived, candidate=task.get("head"))
    for subject, names in (selected | lead).items():
        for name in names:
            if isinstance(name, str) and (subject, name) not in reported:
                add(subject, name, "selected · execution unverified")
    return results


def check_line(check):
    base = check["onBase"] and check["name"] not in ("Base rerun", "Base checks")
    parts = [check["task"] or "Delivery", check["name"] + (" on base" if base else "")]
    if check.get("earlierHead"):
        parts.append("earlier " + check["earlierHead"][:10])
    if check.get("head"):
        parts.append(check["head"][:10])
    if check.get("entry"):
        parts.append("journal #" + str(check["entry"]))
    if check.get("affected"):
        parts.append(", ".join(check["affected"]))
    parts.append(check["result"])
    if check["waived"]:
        parts.append(("waived " + check.get("waiver", "")).strip())
    return " · ".join(parts)


def timeline(document, published=None, external=None):
    state, entries = document["state"], document["journal"]
    external = external or {}
    journal = defaultdict(list)
    by_task = defaultdict(list)
    for event in entries:
        journal[event["kind"]].append(event)
        by_task[event["subject"]].append(event)
    start = next(iter(journal["record.started"]), None)
    met = {e["data"]["finish"]: e for e in journal["finish.met"]}
    accepted = [f for f in state["finish"] if f.get("met") is True]
    confirmed = [interval(start, met.get(f["id"])) for f in accepted]
    elapsed = None
    if confirmed and all(confirmed) and len(accepted) == len(state["finish"]):
        elapsed = max(b - a for a, b in confirmed)

    tasks, work, waiting = [], [], []
    task_clocks, wait_clocks = set(), set()
    for task in [*state.get("planned", []), *state["queue"]]:
        key = task["subject"]
        own = by_task[key]
        first = next((e for e in own if e["kind"] == "lane.assigned"), None)
        last = next((e for e in reversed(own) if e["kind"] == "candidate.merged"), None)
        timing = interval(first, last) if task["stage"] == "merged" else None
        if first:
            task_clocks.add(seat(first))
        work.append(timing)
        pauses = []
        for opening, reason, wait in waits(own):
            clock = seat(opening)
            if wait and opening["kind"] == "story.held":
                # A hold can start before assignment. Its clock belongs to the delivery.
                if start and clock == seat(start) and occurred(start) is not None:
                    if wait[0] < occurred(start) or (elapsed is not None and wait[1] > occurred(start) + elapsed):
                        wait = None
            elif wait and timing and clock == seat(first) and not timing[0] <= wait[0] <= wait[1] <= timing[1]:
                wait = None
            waiting.append(wait)
            wait_clocks.add(clock)
            pauses.append(dict(reason=reason, interval=wait))
        tasks.append(dict(task=key, title=task.get("title") or key, lane=task["lane"], interval=timing,
                          durationMs=span([timing]), waits=pauses))

    rounds = {(e["subject"], e["data"]["round"]): e for e in journal["review.round"]}
    review = [interval(dict(at=e["data"]["startedAt"]), dict(at=e["data"]["finishedAt"])) for e in rounds.values()]
    reviewed = {subject for subject, _ in rounds}
    reported = [t.get("reportedRounds") for t in [*state.get("planned", []), *state["queue"]]
                if t["subject"] not in reviewed]
    missing = reported.count(None)
    fallback = sum(n for n in reported if n is not None)
    counted = len(rounds) + fallback if rounds or len(reported) > missing else None
    timed = not missing and not fallback and len({seat(e) for e in rounds.values()}) == 1
    repairs = {(e["subject"], e["data"].get("head") or e["id"]) for e in journal["base.repaired"]}
    target = state["meta"].get("integration", {}).get("target")
    landed = next((e["data"]["head"] for e in reversed(journal["integration.landed"])
                   if e["data"].get("target") == target), None)
    merged = bool(landed)
    if not target and state["queue"]:
        merged = all(t["stage"] == "merged" for t in state["queue"]) and not state.get("planned")
    relevant = landed or state["meta"].get("baseHead")
    released = any(relevant and e["data"].get("head") == relevant and "failedAt" not in e["data"]
                   for e in journal["release.finished"])
    return dict(startedAt=occurred(start), accepted=[f.get("label") or f["text"] for f in accepted],
                required=len(state["finish"]), elapsedMs=elapsed, publishedAt=published,
                tasks=tasks, taskMs=sum(b - a for a, b in work) if work and all(work) else None,
                parallelMs=span(work, 2) if len(task_clocks) == 1 else None,
                waitMs=span(waiting) if len(wait_clocks) == 1 else None,
                overlapWaitMs=span(waiting, 2) if len(wait_clocks) == 1 else None,
                commonClock=len(task_clocks | wait_clocks | {seat(start)}) == 1,
                reviews=counted, reviewMs=span(review) if timed else None,
                reportedReviews=fallback, missingReviews=missing,
                repairs=len(repairs), escalations=len({e["id"] for e in journal["question.asked"]}),
                decisions=[e["id"] for e in journal["decision.recorded"]],
                checks=checks(state, entries),
                status=dict(merged=merged, released=released,
                            applied=external.get("applied") is True, verified=external.get("verified") is True))


def duration(ms):
    if ms is None:
        return "unknown"
    if ms < 1000:
        return f"{ms:g} ms"
    if ms < 60_000:
        return f"{ms/1000:g} s"
    minutes, seconds = divmod(round(ms/1000), 60)
    return f"{minutes} min" + (f" {seconds} s" if seconds else "")


def amounts(values):
    return " · ".join(f"{unit} {int(v) if int(v) == v else v}" for unit, v in sorted((values or {}).items())) or "Unknown"


def count(number, noun, plural=None):
    return f"{number} {noun if number == 1 else plural or noun+'s'}"


def timestamp(ms):
    try:
        return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except (OverflowError, ValueError, OSError):
        return "unknown"


REASONS = {
    "meter-gap": "An attempt has no attributable full cost. Check its assignment and cost receipt.",
    "unaudited": "The operator must verify the roster and scores against the registered policy.",
    "sparse": "More matched pairs are needed before changing strategy.",
    "immature": "Wait for the full 14-day follow-up on accepted work.",
    "future-evidence": "Evidence extends past the reporting date. Check the observation times.",
    "critical": "A seeded critical issue was missed. Resolve it before considering a change.",
    "correct": "The proposed strategy answered fewer obligations correctly.",
    "missed": "The proposed strategy missed an additional obligation.",
    "unsupported": "The proposed strategy added an unsupported finding.",
    "invalid": "The proposed strategy added an invalid closure.",
    "conflict": "Conflicting or repeated attempts are excluded. Reconcile their identities.",
    "unconfirmed": "Confirm the model and effort with the host for every assignment.",
    "unmatched": "Check the role, risk, host, policy and time window on both sides.",
    "currency": "Use one currency throughout. Different currencies are shown separately.",
    "no-gain": "Cost and median time were unchanged.",
    "slower": "The proposed strategy took longer to reach acceptance.",
    "cost-regression": "The proposed strategy cost more.",
    "defects": "More defects appeared during follow-up.",
    "late": "More late findings were recorded.",
    "repairs": "More repairs were needed.",
    "missing": "Complete all the planned pairs.",
    "quality-gap": "Quality scores are incomplete.",
    "timing-gap": "Timing for the scored cases is incomplete.",
    "attempt-gap": "The attempt roster is incomplete.",
    "evidence-gap": "Some expected observations are missing.",
    "window": "One or more outcomes fall outside the observation window.",
    "unfinished": "Some of the planned work remains unresolved or abandoned.",
    "status-gap": "An outcome is unknown.",
}


def presentation(view):
    """Use the same decision, arithmetic and limits in the terminal and the paired browser."""
    report = view["comparison"]
    title, reason, details = "We can’t tell yet", "No matched study is available.", []
    if report and "roles" in report:
        reason = (f"{report['completedPairs']}/{report['expectedPairs']} pilot pairs completed. "
                  "No matched live cohort, 14-day follow-up or live cost meters. Keep the current settings.")
    elif report:
        selected, inherited = report["selected"], report["inherited"]
        differences = report["savings"]
        limits = report["reasons"]
        if report["recommendation"]:
            title = "Consider " + report["recommendation"].capitalize()
            reason = ((amounts(differences) + " less per accepted item.") if differences else
                      "Median time fell at the same measured cost.")
            reason += " The comparison found no quality regression."
        else:
            why = [REASONS[key] for key in REASONS if key in limits]
            reason = why.pop(0) if why else "The comparison is incomplete."
            details.extend(why)
            if differences:
                reason += " Observed difference only · " + amounts(differences) + " per accepted item."
        reason += f" Proposed costs recorded for {selected['metered']}/{selected['declared']} declared attempts."
        group = report["cohort"]
        details.append(f"{report['matched']}/{report['expectedPairs']} matched pairs · minimum {report['minimumPairs']} · "
                       f"{report['unmatched']} unmatched.")
        details.append(f"{group['role']} · {group['risk']} risk · {group['host']} · policy {group['policy'][:10]}.")
        details.append(f"14-day window from {timestamp(group['windowStart'])} · observed through {timestamp(report['asOf'])}.")
        for label, arm in (("Inherited", inherited), ("Proposed", selected)):
            details.append(f"{label} · {arm['accepted']}/{report['expectedPairs']} accepted · "
                           f"{arm['confirmed']}/{report['expectedPairs']} confirmed · "
                           f"{arm['metered']}/{arm['declared']} declared costs · {amounts(arm['totals'])} measured · "
                           f"{arm['gaps'].get('conflictingAttempts', 0) + arm['disputed']} conflicting attempts.")
            if arm["excluded"]:
                details.append(f"{label} · {count(arm['excluded'], 'additional attempt')} excluded. "
                               "Add missing retries or consultations to the roster before comparing prices.")
            details.append(f"{label} · median {duration(arm['medianElapsedMs'])} · "
                           f"{arm['medianRounds'] if arm['medianRounds'] is not None else 'unknown'} rounds · "
                           f"{arm['followed'] - arm['immature']}/{arm['accepted']} complete follow-ups · "
                           f"{arm['defects'] if arm['defects'] is not None else 'unknown'} defects · "
                           f"{arm['late'] if arm['late'] is not None else 'unknown'} late findings · "
                           f"{arm['repairs'] if arm['repairs'] is not None else 'unknown'} repairs.")
    if report:
        for name, item in (report.get("quality") or report.get("roles", {})).items():
            left, right = item["inherited"], item["selected"]
            expected = item["expected"]
            details.append(f"{name.capitalize()} · {item['complete']}/{expected} scored pairs. "
                           f"Inherited {left['confirmed']}/{expected} confirmed · {left['timed']}/{expected} timed. "
                           f"Proposed {right['confirmed']}/{expected} confirmed · {right['timed']}/{expected} timed. "
                           "Inherited → proposed · " +
                           " · ".join(f"{k} {left[k]} → {right[k]}" if None not in (left[k], right[k]) else f"{k} unknown"
                                      for k in protocol.QUALITY))
    timing = view["timeline"]
    milestones = dict(merged="Merge", released="Release", applied="Application", verified="Independent verification")
    status = [f"{milestones[key]} · {'confirmed' if value else 'unconfirmed' if key == 'verified' else 'unverified'}"
              for key, value in timing["status"].items()]
    clock = (f"{len(timing['accepted'])}/{count(timing['required'], 'outcome')} accepted · "
             f"Time to acceptance {duration(timing['elapsedMs'])}.")
    if not timing["required"]:
        clock = "No recorded outcomes. Time to acceptance unknown."
    reviews = "Review count unknown" if timing["reviews"] is None else count(timing["reviews"], "review round")
    if timing["reportedReviews"] or timing["reviews"] == 0:
        reviews += f" · {timing['reportedReviews']} reported by lanes"
    if timing["missingReviews"]:
        reviews += f" · {count(timing['missingReviews'], 'task')} unknown"
    activity = [f"{reviews} · {duration(timing['reviewMs'])} in review",
                f"{count(timing['escalations'], 'question')} for the operator · {count(timing['repairs'], 'base repair')}"]
    if timing["decisions"]:
        activity.append("Decisions in the delivery journal · " + ", ".join(f"#{n}" for n in timing["decisions"]))
    advice = view["rework"]
    if advice and (advice["repairs"] or advice["consultations"]):
        activity.append(f"{count(advice['repairs'], 'repair attempt')} · {count(len(advice['consultations']), 'consultation')}")
        activity.extend(f"{c['task']} · consultation · {c['outcome']}" for c in advice["consultations"])
    use, measured = view["consumption"], []
    if use and not use["known"]:
        measured.append("No local attempts recorded for this delivery.")
    elif use:
        measured.append(f"{count(use['known'], 'known attempt')} · {count(use['retries'], 'retry', 'retries')} · {use['pending']} pending · "
                        f"{use['subscriptions']} on subscription · {use['conflicts']} disputed")
        for unit, item in sorted(use["meters"].items()):
            measured.append(f"{item['total']} {unit} · {item['measured']}/{use['known']} measured · {item['partial']} partial")
    measured.append("Only this clone contributes. Total coverage is unknown.")
    return dict(title=title, reason=reason, details=details, clock=clock, status=status, activity=activity,
                checks=[check_line(row) for row in timing["checks"]], measured=measured)
