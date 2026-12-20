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


def primary(attempt, role):
    if role == "exploration":
        return attempt["role"] == "explorer"
    if attempt["role"] != "reviewer":
        return False
    if role == "plan-review":
        return attempt["stage"] == "plan-review"
    return role == "implementation-review" and attempt["stage"] in ("review", "story-review", "integration-review")


def confirmation(attempt, row, choice, as_of, related):
    selected = attempt["selected"]
    end = attempt["receipt"] or {}
    observed = end.get("observed") or {}
    requested = attempt.get("requested") or {}
    # A linked consultation can have a different role. Its owner must be part of this same outcome.
    owner = next((r for r in related if r["assignmentId"] == attempt.get("parent") and not r.get("parent")
                  and r.get("story") == attempt.get("story") and primary(r, row["role"])), None)
    if not primary(attempt, row["role"]) and owner is None:
        return False
    if attempt.get("previous") and not any(
            r is not attempt and r["attemptId"] == attempt["previous"] and r["assignmentId"] == attempt["assignmentId"]
            and r["startedAt"] <= attempt["startedAt"] for r in related):
        return False
    if (selected["host"] != row["host"] or end.get("status") != "completed"
            or not row["startedAt"] <= attempt["startedAt"] <= end["endedAt"] <= row.get("endedAt", as_of)
            or any(f["at"] > as_of for f in attempt.get("supplements", {}).values())
            or not all(protocol.known(observed.get(field)) and selected.get(field) in (None, observed[field])
                       for field in ("model", "effort"))):
        return False
    if row["arm"] == "inherited":
        return selected["disposition"] == "inherited"
    return (selected["disposition"] == "explicit" and selected["model"] and selected["effort"]
            and requested.get("policyDigest") == row["policy"]
            and (not choice or requested.get("posture") == choice))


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
    live = observer.evidence(roster)
    attempts = {attempt["attemptId"]: attempt for attempt in live["attempts"]}
    disputed = {attempt["attemptId"] for attempt in live["disputes"]}
    reasons = set()
    if not audited:
        reasons.add("unaudited")
    if study["asOf"] > now:
        reasons.add("future-evidence")
    declared = {key for row in study["outcomes"] for key in row.get("attempts") or []}
    included = {a["assignmentId"] for a in roster if a["attemptId"] in declared}
    if any(a["attemptId"] not in declared and (
            a["assignmentId"] in included or a.get("parent") in included) for a in roster):
        reasons.add("attempt-gap")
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
            if not attempt:
                confirmed = False
                continue
            if not confirmation(attempt, row, audited, study["asOf"], related):
                confirmed = False
                continue
            if attempt.get("receipt"):
                receipts.append(dict(attemptId=key, cost=attempt["receipt"].get("cost")))
        outcomes.append(dict(row, receipts=receipts, confirmed=confirmed))
    report = protocol.compare(cases, dict(study, outcomes=outcomes))
    if reasons:
        report.update(reasons=sorted(set(report["reasons"]) | reasons), savings=None, verdict="inconclusive")
    for arm in protocol.ARMS:
        selected = [row for row in outcomes if row["arm"] == arm]
        ids = [key for row in selected for key in row.get("attempts") or []]
        report[arm].update(declared=len(ids), confirmed=sum(row["confirmed"] for row in selected),
                           disputed=len(set(ids) & disputed))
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
    ends = {"check.started": "candidate.handed", "story.unheld": "story.held"}
    labels = {"candidate.handed": "Waiting for checks", "story.held": "On hold"}
    for event in entries:
        kind = event["kind"]
        if kind in labels and not event["data"].get("noChange"):
            if kind in pending:
                found.append((labels[kind], None, None))
            pending[kind] = event
        elif kind in ends and ends[kind] in pending:
            first = pending.pop(ends[kind])
            found.append((first["data"].get("text") or labels[first["kind"]], interval(first, event), seat(first)))
    for kind, first in pending.items():
        found.append((first["data"].get("text") or labels[kind], None, seat(first)))
    return found


def checks(state, entries):
    seen = set()
    results = []
    selected = {}

    def add(subject, check, outcome, waived=False, base=False):
        key = (subject, check, outcome, waived, base)
        if key not in seen:
            seen.add(key)
            results.append(dict(task=subject, name=check, result=outcome, waived=waived, onBase=base))

    for event in entries:
        kind, data = event["kind"], event["data"]
        if kind == "candidate.handed":
            selected[event["subject"]] = data.get("checks") or []
            for item in data.get("evidence", []):
                if item.get("head") == data.get("head") and item.get("check"):
                    add(event["subject"], item["check"], "lane evidence · " + item.get("result", "unverified"))
        elif kind in ("check.failed", "check.excused"):
            add(event["subject"], data["check"], "timed out" if data.get("timedOut") else "failed",
                kind == "check.excused", data.get("onBase", False))
        elif kind in ("base.unverified", "base.broken", "base.verified"):
            add(event["subject"], "Base checks", {"base.unverified": "unverified", "base.broken": "failed",
                                                   "base.verified": "passed"}[kind], base=True)
        elif kind == "base.rerun.finished":
            verdict = {"base_broken": "failed", "candidate_failed": "candidate failed",
                       "not_on_base": "unavailable on base", "pre_existing": "pre-existing failure"}
            add(event["subject"], "Base rerun", verdict.get(data.get("verdict"), "unverified"), base=True)
            for item in data.get("results", []):
                known = item["result"] == "known"
                add(event["subject"], item["check"], "failed" if known else item["result"].replace("_", " "),
                    waived=known, base=True)
    for task in state["queue"]:
        for check in task.get("checks", []):
            label = check.get("id") or check.get("check")
            if label:
                add(task["subject"], label, check.get("state", "unverified").replace("_", " "),
                    bool(check.get("known") or check.get("flake")))
    reported = {(row["task"], row["name"]) for row in results if not row["onBase"]}
    for subject, names in selected.items():
        for name in names:
            if isinstance(name, str) and (subject, name) not in reported:
                add(subject, name, "selected · execution unverified")
    return results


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
        for reason, wait, clock in waits(own):
            if wait and timing and clock == seat(first) and not timing[0] <= wait[0] <= wait[1] <= timing[1]:
                wait = None
            waiting.append(wait)
            wait_clocks.add(clock)
            pauses.append(dict(reason=reason, interval=wait))
        tasks.append(dict(task=key, title=task.get("title") or key, lane=task["lane"], interval=timing,
                          durationMs=span([timing]), waits=pauses))

    rounds = {(e["subject"], e["data"]["round"]): e for e in journal["review.round"]}
    review = [interval(dict(at=e["data"]["startedAt"]), dict(at=e["data"]["finishedAt"])) for e in rounds.values()]
    repairs = {(e["subject"], e["data"].get("head") or e["id"]) for e in journal["base.repaired"]}
    release = journal["release.finished"]
    target = state["meta"].get("integration", {}).get("target")
    merged = any(e["data"].get("target") == target and e["data"].get("head") for e in journal["integration.landed"])
    if not target and state["queue"]:
        merged = all(t["stage"] == "merged" for t in state["queue"]) and not state.get("planned")
    return dict(startedAt=occurred(start), accepted=[f.get("label") or f["text"] for f in accepted],
                required=len(state["finish"]), elapsedMs=elapsed, publishedAt=published,
                tasks=tasks, taskMs=sum(b - a for a, b in work) if work and all(work) else None,
                parallelMs=span(work, 2) if len(task_clocks) == 1 else None,
                waitMs=span(waiting) if len(wait_clocks) == 1 else None,
                overlapWaitMs=span(waiting, 2) if len(wait_clocks) == 1 else None,
                commonClock=len(task_clocks | wait_clocks | {seat(start)}) == 1,
                reviews=len(rounds), reviewMs=span(review) if len({seat(e) for e in rounds.values()}) == 1 else None,
                repairs=len(repairs), escalations=len({e["id"] for e in journal["question.asked"]}),
                checks=checks(state, entries),
                status=dict(merged=merged, released=bool(release and release[-1]["data"].get("head")
                                                         and "failedAt" not in release[-1]["data"]),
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
    "meter-gap": "An attempt lacks a complete cost receipt. Recover the missing meter to compare spend.",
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
        reason += f" Proposed costs recorded for {selected['metered']}/{selected['declared']} attempts."
        group = report["cohort"]
        details.append(f"{report['matched']}/{report['expectedPairs']} matched pairs · minimum {report['minimumPairs']} · "
                       f"{report['unmatched']} unmatched.")
        details.append(f"{group['role']} · {group['risk']} risk · {group['host']} · policy {group['policy'][:10]}.")
        details.append(f"14-day window from {timestamp(group['windowStart'])} · observed through {timestamp(report['asOf'])}.")
        for label, arm in (("Inherited", inherited), ("Proposed", selected)):
            details.append(f"{label} · {arm['accepted']}/{report['expectedPairs']} accepted · "
                           f"{arm['confirmed']}/{report['expectedPairs']} confirmed · "
                           f"{arm['metered']}/{arm['declared']} cost receipts · {amounts(arm['totals'])} measured · "
                           f"{arm['gaps'].get('conflictingAttempts', 0) + arm['disputed']} conflicting attempts.")
            details.append(f"{label} · median {duration(arm['medianElapsedMs'])} · "
                           f"{arm['medianRounds'] if arm['medianRounds'] is not None else 'unknown'} rounds · "
                           f"{arm['followed'] - arm['immature']}/{arm['accepted']} complete follow-ups · "
                           f"{arm['defects'] if arm['defects'] is not None else 'unknown'} defects · "
                           f"{arm['late'] if arm['late'] is not None else 'unknown'} late findings · "
                           f"{arm['repairs'] if arm['repairs'] is not None else 'unknown'} repairs.")
    if report:
        for name, item in (report.get("quality") or report.get("roles", {})).items():
            left, right = item["inherited"], item["selected"]
            details.append(f"{name.capitalize()} · {item['complete']}/{item['expected']} scored pairs · inherited → proposed · " +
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
    activity = [f"{count(timing['reviews'], 'review round')} · {duration(timing['reviewMs'])} in review",
                f"{count(timing['escalations'], 'question')} for the operator · {count(timing['repairs'], 'base repair')}"]
    advice = view["rework"]
    if advice:
        activity.append(f"{count(advice['repairs'], 'repair attempt')} · {count(len(advice['consultations']), 'consultation')}")
        activity.extend(f"{c['task']} · consultation · {c['outcome']}" for c in advice["consultations"])
    use, measured = view["consumption"], []
    if use:
        measured.append(f"{count(use['known'], 'known attempt')} · {count(use['retries'], 'retry', 'retries')} · {use['pending']} pending · "
                        f"{use['subscriptions']} on subscription · {use['conflicts']} disputed")
        for unit, item in sorted(use["meters"].items()):
            measured.append(f"{item['total']} {unit} · {item['measured']}/{use['known']} measured · {item['partial']} partial")
    measured.append("Only this clone contributes. Total coverage is unknown.")
    return dict(title=title, reason=reason, details=details, clock=clock, status=status, activity=activity, measured=measured)
