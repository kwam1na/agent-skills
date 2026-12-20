"""Exercise one receipt sequence through both the CLI and the private live reader."""

import json
import os
from pathlib import Path
import runpy
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch


def financial_decision():
    """Use the policy's own launch output, including the effective and earlier floors."""
    scripts = Path(__file__).resolve().parents[2] / "skills/compound-delivery-kernel/scripts"
    policy = runpy.run_path(str(scripts / "model_policy.py"))
    pair = dict(model="private-ledger", effort="deep")
    binding = dict(pair, portable="medium", capabilities=["read"], surfaces=["subagent"], **{"class": "advanced"})
    spec = dict(version=1, mode="select", roles={}, hosts={"codex": [binding]})
    live = dict(role="executor", host="codex", surface="subagent", fresh=True, modelControl=True,
                effortControl=True, capabilities=["read"], available=[pair])
    task = dict(subject="SHOP-2", risks=["financial"], required=[])
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "shop.json"
        path.write_text(json.dumps(spec))
        policy["init_requirements"](path.with_suffix(".sqlite"), spec)
        args = SimpleNamespace(work="shop", digest=policy["digest"](spec), owner_replan=None, lane_launch=True)
        with patch.dict(policy["assignment"].__globals__, snapshot_path=lambda _: path):
            return policy["assignment"](args, dict(tasks=[task], live=live))


def exercise_receipts(test, send, read, common: Path):
    decision = financial_decision()
    assignment = dict(delivery="SHOP-1", subject="SHOP-2", story="SHOP-2", role="executor", stage="execute",
                      requested=decision["requested"], selected=decision["selected"])
    first = send("start", assignment)
    retry = send("start", dict(assignment, previous=first["attemptId"]))
    third = send("start", assignment)
    test.assertEqual(retry["assignmentId"], first["assignmentId"])
    test.assertNotEqual(third["assignmentId"], first["assignmentId"])
    test.assertEqual(read()["knownAttempts"], 3)
    host = dict(source="host-response", model="private-ledger")
    tokens = dict(value=100, unit="tokens", coverage="full")
    spend = dict(value=4, unit="USD", coverage="full")
    full = dict(first, status="completed", observed=dict(host, effort="deep"), usage=tokens, cost=spend)
    partial = dict(retry, status="completed", observed=host, usage=dict(tokens, value=200, coverage="partial"))
    last = dict(third, status="completed", observed=host)
    for payload in (full, partial, last, full):
        send("receipt", payload)
    initial = read()
    test.assertEqual(initial["meters"]["tokens"], dict(total=300, measured=2, partial=1))
    test.assertEqual(initial["meters"]["USD"], dict(total=4, measured=1, partial=0))
    retried = initial["attempts"][1]
    test.assertEqual(retried["selected"], decision["selected"])
    test.assertEqual(retried["requested"], decision["requested"])
    test.assertEqual(retried["selected"]["class"], "advanced")
    test.assertEqual(retried["requested"]["roleFloor"], "standard")
    test.assertEqual(retried["requested"]["floor"], "advanced")
    test.assertEqual(retried["requested"]["risks"], ["financial"])
    test.assertIsNone(retried["receipt"]["observed"]["effort"])
    send("receipt", dict(last, usage=dict(tokens, value=300)))
    before = read()
    test.assertEqual(before["meters"]["tokens"], dict(total=600, measured=3, partial=1))
    test.assertNotIn("billing", before["attempts"][2]["receipt"])
    path = common / "model-observations/v1.json"
    stored = json.loads(path.read_bytes())["attempts"]

    def stored_attempt(ids):
        return next(row for row in json.loads(path.read_bytes())["attempts"] if row["attemptId"] == ids["attemptId"])

    effort = dict(retry, subject="SHOP-2", delivery="SHOP-1", story="SHOP-2", role="executor", stage="execute",
                  previous=first["attemptId"], status="completed", observed=dict(host, effort="deep", source="host-metadata"))
    coverage = dict(third, status="completed", billing=dict(kind="subscription", source="account"))
    for bad in (dict(effort, assignmentId=third["assignmentId"]), dict(effort, story="SHOP-3"), dict(effort, delivery="OTHER"),
                {k: v for k, v in effort.items() if k != "assignmentId"}, dict(effort, role="reviewer"),
                dict(effort, previous=third["attemptId"]), dict(effort, candidate="another-version"),
                dict(effort, observed=dict(effort["observed"], source="self-report")),
                dict(effort, observed=dict(effort["observed"], source="account")),
                dict(coverage, billing=dict(coverage["billing"], source="self-report"))):
        send("receipt", bad, fails=True)
        test.assertEqual(read(), before)
    send("receipt", dict(retry, status="completed", reported={"effort": "deep"}))
    test.assertEqual(read(), before)
    start = time.time_ns() // 1000000
    send("receipt", effort)
    stop = time.time_ns() // 1000000
    after = read()
    test.assertEqual(after["meters"], before["meters"])
    test.assertEqual(after["knownAttempts"], 3)
    observed = after["attempts"][1]["receipt"]["observed"]
    test.assertEqual(observed, dict(host, effort="deep"))
    addition = after["attempts"][1]["supplements"]["effort"]
    test.assertEqual(addition, dict(value="deep", source="host-metadata", at=addition["at"]))
    test.assertGreater(addition["at"], retried["receipt"]["endedAt"])
    test.assertLessEqual(start, addition["at"])
    test.assertLessEqual(addition["at"], stop)
    test.assertNotIn("billing", after["attempts"][2]["receipt"])
    for repeated in (partial, effort):
        send("receipt", repeated)
        test.assertEqual(read(), after)
        test.assertEqual(stored_attempt(retry)["supplements"]["effort"], addition)
    for source in ("account", "account", "host-metadata"):
        send("receipt", dict(coverage, billing=dict(coverage["billing"], source=source)))
        covered = read()
        test.assertEqual(covered["attempts"][2]["receipt"]["billing"], coverage["billing"])
        test.assertEqual(covered["meters"], before["meters"])
    send("receipt", dict(partial, cost=dict(spend, value=0)))
    measured = read()
    test.assertEqual(measured["meters"], dict(before["meters"], USD=dict(total=4, measured=2, partial=0)))
    for old, row in zip(stored, json.loads(path.read_bytes())["attempts"], strict=True):
        test.assertEqual(old["receipt"], row["receipt"])
        test.assertEqual(old["startedAt"], row["startedAt"])
    send("receipt", dict(effort, observed=dict(host, effort="light")))
    disputed = read()
    test.assertEqual(disputed["knownAttempts"], 3)
    test.assertEqual([row["attemptId"] for row in disputed["attempts"]], [first["attemptId"], third["attemptId"]])
    test.assertEqual([row["attemptId"] for row in disputed["disputes"]], [retry["attemptId"]])
    test.assertEqual(disputed["disputes"][0]["previous"], first["attemptId"])
    test.assertNotIn("selected", disputed["disputes"][0])
    test.assertNotIn("receipt", disputed["disputes"][0])
    test.assertEqual(disputed["meters"], dict(tokens=dict(total=400, measured=2, partial=0),
                                             USD=dict(total=4, measured=1, partial=0)))
    test.assertNotIn("light", json.dumps(disputed))
    unchanged = path.read_bytes()
    test.assertEqual(read(), disputed)
    test.assertEqual(path.read_bytes(), unchanged)

    # Legacy first receipts and exact replays need only the attempt id. Any later
    # change, including a contradiction, must identify the assignment as well.
    fourth = send("start", assignment)
    legacy = dict(attemptId=fourth["attemptId"], status="completed", observed=host, usage=tokens)
    send("receipt", legacy)
    send("receipt", legacy)
    host_bill = dict(kind="subscription", source="host-session")
    send("receipt", dict(fourth, status="completed", billing=host_bill))
    scoped = read()
    test.assertEqual(scoped["attempts"][-1]["receipt"]["billing"], host_bill)
    test.assertEqual(scoped["meters"]["USD"], disputed["meters"]["USD"])
    test.assertEqual(scoped["meters"]["tokens"], dict(total=500, measured=3, partial=0))
    unchanged = path.read_bytes()
    wrong = dict(host, model="another-host-model")
    for bad in (dict(legacy, observed=wrong), dict(legacy, status="interrupted"),
                dict(legacy, usage=dict(tokens, value=0)), dict(legacy, observed=wrong, assignmentId=first["assignmentId"])):
        send("receipt", bad, fails=True)
        test.assertEqual(path.read_bytes(), unchanged)
        test.assertEqual(read(), scoped)
    send("receipt", dict(fourth, status="completed", observed=dict(wrong, effort="new-effort")))
    final = read()
    test.assertEqual(final["disputes"][:-1], disputed["disputes"])
    test.assertEqual(final["disputes"][-1]["attemptId"], fourth["attemptId"])
    test.assertEqual(final["meters"], disputed["meters"])
    test.assertEqual(final["attempts"], disputed["attempts"])
    last = stored_attempt(fourth)
    test.assertNotIn("effort", last["supplements"])
    test.assertEqual(last["receipt"]["observed"], dict(host, effort=None))


def exercise_public_views(test, snapshot, publish=None):
    """Change a real private receipt, then only the public reason for a wait."""
    from tests.delivery_views_fixtures import block, config, render

    skills = Path(render.__file__).resolve().parents[2]
    with patch.object(sys, "path", sys.path.copy()), patch.object(sys, "dont_write_bytecode", True):
        live = runpy.run_path(str(skills / "orchestrate-work/scripts/render_state.py"))
        observer = runpy.run_path(str(skills / "compound-delivery-kernel/scripts/model_observation.py"))

    def capture(reason):
        tracker = snapshot(common.parent)
        item = tracker["items"][0]
        work = dict(subject=item["subject"], title=item["title"], stage="building", lane="one", runId="run-1")
        state = dict(meta=dict(headline="Checkout", trackerParent="ENG-100", updatedAt=tracker["takenAt"]),
                     planned=[work], queue=[], lanes=[dict(id="one", state="waiting", waitingOn=reason)])
        doc = dict(state=state, journal=[], waits=[dict(subject=item["subject"], on="lead", words=reason)])
        runs = {"run-1": {"runId": "run-1"}}
        needs = dict(at=tracker["takenAt"], running=True, staleAfter="2099-01-01T00:00:00Z", items=[
            dict(who="lead", subject=item["subject"], holding=True, text=reason,
                 clears="Approve the totals", source="Review")])
        options = dict(theme_key="local", needs=needs)
        shared = render.render_line_map(doc, runs, config(), **options, history=None)
        local = block(live["_with_local_models"](common, shared), "delivery-models")
        archive = render.render_line_map(doc, runs, config(), **options, history="history.html")
        raw = json.dumps([tracker, doc, needs, runs])
        if publish:
            cut = publish(doc, runs, needs, local)
            raw = json.dumps(cut)
            shared = render.render_line_map(cut["document"], cut["runs"], config(), theme_key="hosted",
                                            needs=cut["needs"], history=None)
        for value in (raw, shared, archive):
            for words in (item["title"], reason, "Approve the totals", "lead", "building"):
                test.assertIn(words, value)
            for marker in ("private-ledger", "private-effort", ids["attemptId"]):
                test.assertNotIn(marker, value)
        for page in (shared, archive):
            test.assertIsNone(block(page, "delivery-models"))
            test.assertEqual(block(page, "delivery-needs"), needs)
            test.assertEqual(block(page, "delivery-state")["state"]["planned"], [work])
        return local, (raw, shared, archive)

    with tempfile.TemporaryDirectory() as folder:
        common = Path(folder) / ".git"
        store = common / "model-observations"
        store.mkdir(mode=0o700, parents=True)
        rows, now = {}, time.time_ns() // 1000000
        ids = observer["apply"](rows, "start", dict(subject="ENG-101", delivery="ENG-100", run="run-1",
            role="executor", stage="execute", selected=dict(host="codex", surface="subagent")), now - 1000)

        def report(**values):
            observed = dict(source="host-metadata", **values)
            observer["apply"](rows, "receipt", dict(ids, status="completed", observed=observed), now)
            fd = os.open(store, os.O_DIRECTORY | os.O_RDONLY)
            try:
                observer["replace_store"](fd, rows)
            finally:
                os.close(fd)

        report(model="private-ledger")
        before, first = capture("Waiting for the till report")
        report(effort="private-effort")
        after, second = capture("Waiting for the till report")
        test.assertIsNone(before["attempts"][0]["receipt"]["observed"]["effort"])
        test.assertEqual(after["attempts"][0]["receipt"]["observed"]["effort"], "private-effort")
        test.assertEqual(first, second)
        latest, changed = capture("Waiting for the deposit report")
        test.assertEqual(latest, after)
        for old, new in zip(second, changed, strict=True):
            test.assertNotIn("Waiting for the till report", new)
            test.assertEqual(old.replace("Waiting for the till report", "Waiting for the deposit report"), new)
