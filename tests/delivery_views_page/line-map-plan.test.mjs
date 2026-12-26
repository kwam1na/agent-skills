// The plan chapter: is the work still what was agreed, and what proves it? Every test fixes the clock and the time
// zone and starts with empty storage.
process.env.TZ = "UTC";

import { readFileSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";

import { CORPUS, REPLAYED_RUNS, ROOT, block, embedded, expect, openPage, pageWithRuns, planEnd, readJson, renderPage, runSync } from "./support.mjs";
import { APP_KIND, LENSES, RECORD_KINDS, finishLine, fourOutcomes, headOf, inAppDelivery, item, journal, minute, planFor, record, recordOnlyDelivery, unit } from "./plan-fixtures.mjs";

const NOW = "2026-10-30T12:00:00Z";
const CONFIG = { spec: "delivery-views-config/1", runs: REPLAYED_RUNS,
  lenses: { "lens.outcome-correctness": { name: "Correctness" }, "lens.adversarial-testing": { name: "Testing" } } };
const CHAPTER_ORDER = ["Now", "The line", "Who", "What's left", "The plan", "What happened", "Parked"];

function render(document, plan, { runs = {}, planBlock } = {}) {
  return pageWithRuns(document, runs, { config: CONFIG, ...(plan !== undefined ? { plan } : {}), ...(planBlock !== undefined ? { planBlock } : {}) });
}
function open(page, scenario = {}) {
  return openPage(page, { now: NOW, store: false, ...scenario });
}
async function first(document, plan, options) {
  const [snapshot] = await open(render(document, plan, options));
  return snapshot.app;
}
const rail = (app) => [...app.querySelectorAll(".rail a")].map((link) => link.getAttribute("aria-label"));
const flags = (app) => [...app.querySelectorAll("#plan .plan-needs .a1")].map((node) => node.textContent);
const flagWhy = (app) => [...app.querySelectorAll("#plan .plan-needs .a2")].map((node) => node.textContent);
const title = (app) => app.querySelector("#plan .plan-title").firstChild.textContent;
const openRows = (app) => [...app.querySelectorAll("#plan .plan-open li")].map((row) => row.textContent);
const outcomes = (app, part) => [...app.querySelectorAll("#left .plan-meter " + part)].map((node) => node.textContent);
/**
 * The owed proofs of a unit in the all-units grid, in the order shown, each as its state classes and its words: every
 * open proof is a sentence of its own, first; a waived one keeps its kind's label beside its words; and what is
 * finished reads as one line after them.
 */
function proofs(app, subject) {
  const row = [...app.querySelectorAll("#plan .plan-all .plan-unit")]
    .find((entry) => entry.querySelector("[data-ticket]").getAttribute("data-ticket") === subject);
  return [...row.querySelectorAll(".plan-proof")].map((line) => `${line.className.replace("plan-proof ", "")}: ${line.querySelector(".pp-kind")
    ? `${line.querySelector(".pp-kind").textContent}, ${line.querySelector(".pp-state").textContent}` : line.textContent}`);
}

/** A delivery of units that are each approved, handed off and merged, with two finish lines the record also has. */
function proven(subjects = ["A", "B"], { kinds = RECORD_KINDS, extraSteps = [], queue = null, changes = [], evidence = {}, finish = null } = {}) {
  const steps = [];
  subjects.forEach((subject, index) => {
    steps.push([10 + index * 3, "approve", subject], [11 + index * 3, "candidate.handed", subject], [12 + index * 3, "candidate.merged", subject]);
  });
  const lines = finish ?? [finishLine("landed", { criteria: [], proofs: ["merged"] }), finishLine("all", { criteria: "all", proofs: ["review"] })];
  const document = record({ queue: queue ?? subjects.map((subject) => item(subject, "merged")), journal: journal([...steps, ...extraSteps]),
    finish: lines.map((line) => ({ id: line.id, text: line.text, met: false })) });
  return { document, plan: planFor(subjects.map((subject) => unit(subject)), { kinds, finish: lines, changes, evidence }) };
}

test("without a plan the page has no plan chapter, rail entry or Now line, and What's left keeps its finish-line list", async () => {
  const { document } = recordOnlyDelivery();
  const page = render(document);
  expect(block(page, "delivery-plan")).toBeNull();
  const [shown, detail] = await open(page, { steps: [{ click: ':is(.stop-btn, .mg-tick)[data-subject="PAY-4"]' }] });
  expect(rail(shown.app)).toEqual(["Now", "The line", "Who", "What's left", "What happened", "Parked"]);
  expect(shown.app.querySelector("#plan")).toBeNull();
  // With no plan and no outcome there is no line under Now at all: nothing of a plan.
  expect(shown.app.querySelector("#now .plan-now")).toBeNull();
  expect(shown.app.querySelector(".plan-now-link")).toBeNull();
  expect(shown.app.querySelector(".plan-meters")).toBeNull();
  expect(shown.app.querySelector("#left .after").textContent).toBe("NextEvery piece landsThenEvery criterion is proven");
  expect(detail.app.querySelector("#detail .d-plan")).toBeNull();
});

test("a record naming a plan with no plan.json flags the chapter as missing, and names the plan", async () => {
  const { document } = recordOnlyDelivery();
  const [shown] = await open(render(document, undefined, { planBlock: { absent: "docs/plans/pay.md" } }));
  expect(rail(shown.app)).toEqual(CHAPTER_ORDER);
  expect(flags(shown.app)).toEqual(["The plan chapter is missing"]);
  expect(flagWhy(shown.app)).toEqual(["docs/plans/pay.md is the plan on file, and nothing has written plan.json for this page."]);
  expect(shown.app.querySelector(".plan-now-link")).toBeNull();
});

test("an unreadable plan adds only the chapter and its rail entry, with one flag naming the key path", async () => {
  const { document } = recordOnlyDelivery();
  const [absent] = await open(render(document));
  for (const [planBlock, why] of [[{ unreadable: "units[0].title: is required" }, "units[0].title: is required"], ["not a plan", null]]) {
    const [shown] = await open(render(document, undefined, { planBlock }));
    expect(rail(shown.app)).toEqual(CHAPTER_ORDER);
    expect(flags(shown.app)).toEqual(["The plan couldn't be read"]);
    expect(flagWhy(shown.app)).toEqual(why === null ? [] : [why]);
    expect(shown.app.querySelector("#plan .inner").children).toHaveLength(2);
    // Everything else reads as if there were no plan: no Now line, and What's left keeps its list.
    for (const chapter of ["now", "line", "who", "left", "happened", "parked"]) {
      expect(shown.app.querySelector(`#${chapter}`).textContent).toBe(absent.app.querySelector(`#${chapter}`).textContent);
    }
  }
});

test("opens with only what the engineer acts on, and folds the rest behind counts", async () => {
  const { document, plan } = inAppDelivery();
  const app = await first(document, plan);
  expect(rail(app)).toEqual(CHAPTER_ORDER);
  const inner = app.querySelector("#plan .inner");
  expect([...inner.children].map((node) => node.className)).toEqual(
    ["kicker", "title plan-title", "say plan-outcome", "plan-needs", "plan-open", "plan-folds"]);
  expect(title(app)).toBe("28 of 29 criteria proven, 1 by waiver.");
  expect(app.querySelector("#plan .plan-outcome").textContent).toBe("Shoppers can pay again after a dropped connection.");
  expect(flags(app)).toEqual(["A finish line no longer covers the plan", "A change touches open work"]);
  expect(openRows(app)).toEqual(["CART-105Cart step 52 proofs left · It still has to merge."]);
  expect(app.querySelector("#plan .plan-meter")).toBeNull();
  expect(outcomes(app, ".pm-label")).toEqual(["Every cart criterion merged", "Checked in the app"]);
  expect(outcomes(app, ".pm-count:not(.pm-moved)")).toEqual(["13 of 14 criteria proven", "27 of 29 criteria proven, 1 by waiver"]);
  expect(outcomes(app, ".pm-moved")).toEqual(["Added since approval at 11:00 am."]);
  expect(outcomes(app, ".pm-next")[0].toLowerCase()).toContain("merge queue");
  expect(outcomes(app, ".pm-next")[1]).toContain("in-app check");
  // Nothing else shows until a fold opens: six folds, each closed, each with its count.
  const folds = [...inner.querySelectorAll(":scope > .plan-folds > .plan-fold")];
  expect(folds.map((fold) => fold.querySelector("summary").textContent)).toEqual(
    ["All units20", "Changes since approval7", "Waived proofs1", "Approvals ahead1", "Out of scope3", "The full outcome"]);
  expect(folds.every((fold) => fold.tagName === "DETAILS" && !fold.open)).toBe(true);
  expect(app.querySelectorAll("#plan details").length).toBe(6);
  // Now names what is being built under its headline, and under it how much is proven and how often the plan changed,
  // linked to the chapter; the facts row holds no plan fact.
  expect(app.querySelector("#now .plan-now").firstChild.textContent).toBe("Shoppers can pay again after a dropped connection.");
  const now = app.querySelector("#now .plan-now .plan-now-line");
  // How much is proven and how often the plan changed; the count is Now's sentence, above it.
  expect(now.textContent).toBe("28 of 29 criteria proven · plan changed 7 times");
  expect(app.querySelector("#now .now-sentence").textContent).toMatch(/^19 of 20 stories are in\./);
  expect(now.querySelector(".plan-now-plan").textContent).toBe("28 of 29 criteria proven · plan changed 7 times");
  expect(now.querySelector(".plan-now-link").textContent).toBe("28 of 29 criteria proven");
  expect(now.querySelector(".plan-now-link").getAttribute("href")).toBe("#plan");
  expect(app.querySelector("#now .facts .plan-now-link")).toBeNull();
  // With no headline of its own, the delivery is named by its outcome, said once, as the headline.
  delete document.state.meta.headline;
  const unnamed = await first(document, plan);
  expect(unnamed.querySelector("#now h1.title").textContent).toBe("Shoppers can pay again after a dropped connection.");
  expect(unnamed.querySelector("#now .plan-now").firstChild.className).toBe("plan-now-line");
  // A delivery named for its outcome says it once, as the headline, and the line under Now starts with the plan.
  document.state.meta.headline = "Shoppers can pay again after a dropped connection.";
  const named = await first(document, plan);
  expect(named.querySelector("#now h1.title").textContent).toBe("Shoppers can pay again after a dropped connection.");
  expect(named.querySelector("#now .plan-now").firstChild.className).toBe("plan-now-line");
  // What's left shows the meters in place of its list.
  expect(app.querySelector("#left .after")).toBeNull();
  expect(app.querySelectorAll("#left .plan-meter")).toHaveLength(2);
});

test("the title says every criterion is proven only when each is and the base is healthy, and counts waivers", async () => {
  const all = proven();
  let app = await first(all.document, all.plan);
  expect(title(app)).toBe("Every criterion is proven.");
  expect(app.querySelector("#plan .plan-open")).toBeNull();
  expect(app.querySelector("#plan .plan-calm").textContent).toBe("Nothing in the plan needs attention right now.");

  const waived = proven(["A", "B"], { kinds: [...RECORD_KINDS, APP_KIND],
    evidence: { A: { app: { state: "waived", head: headOf("A"), reason: "No device." } }, B: { app: { state: "done", head: headOf("B") } } } });
  app = await first(waived.document, waived.plan);
  expect(title(app)).toBe("Every criterion is proven, 1 by waiver.");

  const broken = proven(["A", "B"], { extraSteps: [[40, "base.broken", null, { data: { detail: "The base fails its checks" } }]] });
  app = await first(broken.document, broken.plan);
  expect(title(app)).toBe("2 of 2 criteria proven.");
  expect(flags(app)).toEqual(["The base is broken"]);
  expect(flagWhy(app)).toEqual(["The base fails its checks"]);

  const repaired = proven(["A", "B"], { extraSteps: [[40, "base.broken", null], [41, "base.repaired", null]] });
  app = await first(repaired.document, repaired.plan);
  expect(title(app)).toBe("Every criterion is proven.");
  expect(flags(app)).toEqual([]);
});

test("each of the eight flags shows on its own, in order when several hold, and nothing needs you otherwise", async () => {
  const cases = [];
  // 2. The last base event is a break.
  cases.push(["base", proven(["A"], { extraSteps: [[40, "base.broken", null, { data: { detail: "Base red" } }]] }), ["The base is broken"], ["Base red"]]);
  // 3. Work in the record that the plan has no unit for, queued or planned.
  const stray = proven(["A"]);
  stray.document.state.queue.push(item("STRAY-1", "queued"));
  stray.document.state.planned.push({ subject: "STRAY-2", title: "Planned only", lane: "lane-1", stage: "building" });
  cases.push(["stray", stray, ["Work in the record isn't in the plan"], ["STRAY-1, STRAY-2"]]);
  // 4. A finish line only the plan has, and one only the record has.
  const lines = proven(["A"]);
  lines.document.state.finish = [{ id: "landed", text: "Landed", met: false }, { id: "extra", text: "Record only", met: false }];
  cases.push(["finish", lines, ["The plan and the record disagree on finish lines"], ["Only in the plan: Line all. Only in the record: Record only"]]);
  // 5. An explicit list that predates a criterion added after its line was written.
  const covers = proven(["A", "B"], { finish: [finishLine("listed", { criteria: ["A.1"], proofs: ["merged"] }, { at: minute(0) })],
    changes: [{ id: "c1", at: minute(30), kind: "added", subjects: ["B"], by: "lead", why: "Asked for." }] });
  cases.push(["covers", covers, ["A finish line no longer covers the plan"], ["Line listed omits B.1"]]);
  // 6. A change on a unit that is neither proven nor removed.
  const touched = proven(["A", "B"], { queue: [item("A", "merged"), item("B", "queued")],
    changes: [{ id: "c1", at: minute(30), kind: "changed", subjects: ["B"], criteria: ["B.1"], by: "lead", why: "Moved.", before: "old", after: "new" }] });
  cases.push(["touched", touched, ["A change touches open work"], ["B"]]);
  // 7. A change with no reason, named by its title.
  cases.push(["reason", proven(["A"], { changes: [{ id: "c1", at: minute(30), kind: "relaxed", subjects: ["A"], by: "lead", title: "Fewer retries" }] }),
    ["A change has no reason"], ["Fewer retries"]]);
  // 5 again, for a criterion a later change rewrote or relaxed that the list omits; 6 again, for a relaxed change and
  // a removal naming a unit still in the plan.
  for (const kind of ["changed", "relaxed"]) {
    const rewritten = proven(["A", "B"], { finish: [finishLine("listed", { criteria: ["A.1"], proofs: ["merged"] }, { at: minute(0) })],
      changes: [{ id: "c1", at: minute(30), kind, subjects: ["B"], criteria: ["B.1"], by: "lead", why: "Reworded." }] });
    cases.push([`covers ${kind}`, rewritten, ["A finish line no longer covers the plan"], ["Line listed omits B.1"]]);
  }
  for (const kind of ["relaxed", "removed"]) {
    cases.push([`touched ${kind}`, proven(["A", "B"], { queue: [item("A", "merged"), item("B", "queued")],
      changes: [{ id: "c1", at: minute(30), kind, subjects: ["B"], by: "lead", why: "Eased." }] }), ["A change touches open work"], ["B"]]);
  }
  // 8. A waived proof on a unit not yet proven.
  const waived = proven(["A", "B"], { kinds: [...RECORD_KINDS, APP_KIND], queue: [item("A", "merged"), item("B", "queued")],
    evidence: { A: { app: { state: "done", head: headOf("A") } }, B: { app: { state: "waived", head: headOf("B"), reason: "No device." } } } });
  cases.push(["waived", waived, ["A waived proof on a unit not yet proven"], ["B"]]);
  for (const [name, { document, plan }, expected, why] of cases) {
    const app = await first(document, plan);
    expect([name, ...flags(app)]).toEqual([name, ...expected]);
    expect([name, ...flagWhy(app)]).toEqual([name, ...why]);
  }

  // All of them at once read in the contract's order.
  const every = proven(["A", "B"], { kinds: [...RECORD_KINDS, APP_KIND], queue: [item("A", "merged"), item("B", "queued"), item("STRAY-1", "queued")],
    extraSteps: [[40, "base.broken", null]], evidence: { A: { app: { state: "done", head: headOf("A") } }, B: { app: { state: "waived", head: headOf("B"), reason: "No device." } } },
    finish: [finishLine("listed", { criteria: ["A.1"], proofs: ["merged"] })],
    changes: [{ id: "c1", at: minute(30), kind: "added", subjects: ["B"], by: "lead" }, { id: "c2", at: minute(31), kind: "changed", subjects: ["B"], by: "lead", why: "Moved." }] });
  every.document.state.finish = [];
  expect(flags(await first(every.document, every.plan))).toEqual(["The base is broken", "Work in the record isn't in the plan",
    "The plan and the record disagree on finish lines", "A finish line no longer covers the plan", "A change touches open work",
    "A change has no reason", "A waived proof on a unit not yet proven"]);

  // None of them: a line covering no criteria and one covering every criterion never raise flag 5, nor does an explicit
  // list written after the change that added what it omits, a clipped change's emptied reason is no missing reason,
  // and a waiver on a proven unit needs nothing.
  const calm = proven(["A", "B"], { kinds: [...RECORD_KINDS, APP_KIND],
    finish: [finishLine("landed", { criteria: [], proofs: ["merged"] }, { at: minute(0) }), finishLine("all", { criteria: "all", proofs: ["review"] }, { at: minute(0) }),
      finishLine("listed", { criteria: ["A.1"], proofs: ["merged"] }, { at: minute(60) })],
    evidence: { A: { app: { state: "waived", head: headOf("A"), reason: "No device." } }, B: { app: { state: "done", head: headOf("B") } } },
    changes: [{ id: "c1", at: minute(30), kind: "added", subjects: ["B"], by: "lead", why: "Asked for." },
      { id: "c2", at: minute(31), kind: "changed", subjects: ["A"], by: "lead", why: "Clarified." }] });
  const page = render(calm.document, calm.plan);
  let app = (await open(page))[0].app;
  expect(flags(app)).toEqual([]);
  expect(app.querySelector("#plan .plan-calm").textContent).toBe("Nothing in the plan needs attention right now.");
  const clipped = structuredClone(block(page, "delivery-plan"));
  Object.assign(clipped.plan.changes[0], { why: "", title: "", clipped: true });
  clipped.clipped = { changes: 1, texts: 0 };
  const snaps = await open(render(calm.document, undefined, { planBlock: clipped }), { steps: [{ toggle: '.plan-fold[data-fold="changes"]' }] });
  app = snaps[1].app;
  expect(flags(app)).toEqual([]);
  // The page says what was clipped, and marks the change whose text went.
  expect(app.querySelector("#plan .plan-clipped").textContent).toBe("The plan was too large to show whole: the text of the 1 oldest change left out.");
  expect([...app.querySelectorAll("#plan .plan-change")].map((row) => row.querySelector(".pc-why").textContent)).toEqual(
    ["By lead · Clarified.", "By lead · text clipped"]);
  // A clipped change that never had a reason still has none.
  const reasonless = structuredClone(clipped);
  delete reasonless.plan.changes[0].why;
  const [missing] = await open(render(calm.document, undefined, { planBlock: reasonless }));
  expect(flags(missing.app)).toEqual(["A change has no reason"]);
  expect(flagWhy(missing.app)).toEqual(["c1"]);
  expect(missing.app.querySelectorAll("#plan .plan-change")[1].querySelector(".pc-why").textContent).toBe("By lead · No reason given · text clipped");
});

test("a finish line's meter shows whether the record met it, and every line only the record has", async () => {
  const kinds = [...RECORD_KINDS, APP_KIND];
  const { document, plan } = proven(["A", "B"], { kinds,
    finish: [finishLine("landed", { criteria: [], proofs: ["merged"] }), finishLine("checked", { criteria: "all", proofs: ["app"] })],
    evidence: { A: { app: { state: "done", head: headOf("A") } } } });
  // B owes no in-app check, so it is settled for B: the meter agrees with the title.
  plan.units[1].proofs = ["review", "handed", "merged"];
  plan.approved.snapshot.units[1].proofs = ["review", "handed", "merged"];
  document.state.finish = [{ id: "landed", text: "Landed", met: true }, { id: "checked", text: "Checked", met: false },
    { id: "extra", text: "A line the plan lacks", met: false }];
  const app = await first(document, plan);
  expect(title(app)).toBe("Every criterion is proven.");
  expect(outcomes(app, ".pm-label")).toEqual(["Line landed", "Line checked", "A line the plan lacks"]);
  expect(outcomes(app, ".pm-state")).toEqual(["Complete", "Awaiting verification", "Not in the plan"]);
  expect(outcomes(app, ".pm-count:not(.pm-moved)").slice(0, 2)).toEqual(["2 of 2 units proven", "2 of 2 criteria proven"]);
  expect(outcomes(app, ".pm-next")[1]).toContain("Supervisor");
  expect(app.querySelectorAll("#left .plan-meter")[2].querySelector(".pm-bar")).toBeNull();
  expect(app.querySelectorAll("#left .plan-meter")[1].textContent.includes("2 checks passed")).toBe(false);
});

test("a change stops touching open work once the unit's review approves after it", async () => {
  const before = proven(["A"], { queue: [item("A", "queued")],
    changes: [{ id: "c1", at: minute(30), kind: "changed", subjects: ["A"], by: "lead", why: "Moved." }] });
  expect(flags(await first(before.document, before.plan))).toEqual(["A change touches open work"]);
  const after = proven(["A"], { queue: [item("A", "queued")], extraSteps: [[50, "approve", "A", { round: 2 }]],
    changes: [{ id: "c1", at: minute(30), kind: "changed", subjects: ["A"], by: "lead", why: "Moved." }] });
  const app = await first(after.document, after.plan);
  expect(flags(app)).toEqual([]);
  expect(openRows(app)).toEqual(["AWork A1 proof left · It still has to merge."]);
  // A removed unit is never open work.
  const removed = proven(["A", "B"], { queue: [item("A", "merged"), item("B", "queued")],
    changes: [{ id: "c1", at: minute(30), kind: "removed", subjects: ["B"], by: "operator", why: "Not needed." }] });
  removed.plan.units[1].removed = true;
  expect(flags(await first(removed.document, removed.plan))).toEqual([]);
});

test("record proofs follow the record's own shapes: hand-offs, stops, acceptance, batches, merges and reviews", async () => {
  const rows = [];
  const shape = async (name, document, plan, subject, expected, options) => {
    rows.push([name, proofs(await first(document, plan, options), subject), expected]);
  };
  const plan = (subjects, more = {}) => planFor(subjects.map((subject) => unit(subject)), { finish: [], ...more });

  // A hand-off after a merge supersedes it: handed again, not merged, and the new round reviews the new head.
  await shape("re-handed", record({ queue: [item("A", "queued", { head: headOf("A", 1) })], journal: journal([[10, "approve", "A"],
    [11, "candidate.handed", "A"], [12, "candidate.merged", "A"], [20, "approve", "A", { round: 2 }], [21, "candidate.handed", "A"]]) }), plan(["A"]), "A",
  ["open: It still has to merge.", "done: Done: review, handed off"]);
  await shape("stopped", record({ queue: [item("A", "stopped")], journal: journal([[10, "approve", "A"], [11, "candidate.handed", "A"],
    [12, "candidate.stopped", "A"]]) }), plan(["A"]), "A", ["open stuck: Its checks stopped it.", "open: It still has to merge.", "done: Done: review"]);
  await shape("pending", record({ queue: [item("A", "queued", { pending: true })], journal: journal([[10, "approve", "A"], [11, "candidate.handed", "A"]]) }),
    plan(["A"]), "A", ["open: It's waiting for the lead to accept it.", "open: It still has to merge.", "done: Done: review"]);
  // A merge recorded outside the queue can leave the flag set; what merged is past waiting.
  await shape("merged, flag left set", record({ queue: [item("A", "merged", { pending: true })], journal: journal([[10, "approve", "A"], [11, "candidate.handed", "A"],
    [12, "candidate.merged", "A"]]) }), plan(["A"]), "A", ["done: Review · Handed off · Merged"]);
  const batch = record({ queue: [item("A", "merged"), item("B", "merged")], journal: journal([[10, "approve", "A"], [11, "approve", "B"],
    [12, "candidate.handed", "A"], [13, "candidate.handed", "B"], [14, "check.started", null, { data: { batch: ["A", "B"] } }],
    [15, "candidate.merged", "A"], [15, "candidate.merged", "B"]]) });
  for (const subject of ["A", "B"]) {
    await shape(`batch ${subject}`, batch, plan(["A", "B"]), subject, ["done: Review · Handed off · Merged"]);
  }
  // A merge the runner could not verify stops the item and breaks the base: merged stays open until the record shows it.
  await shape("merged_unverified", record({ queue: [item("A", "stopped")], journal: journal([[10, "approve", "A"], [11, "candidate.handed", "A"],
    [12, "base.broken", "A", { data: { reason: "merged_unverified", detail: "Main is not the synced tree" } }], [12, "candidate.stopped", "A"]]) }), plan(["A"]), "A",
  ["open stuck: Its checks stopped it.", "open: It still has to merge.", "done: Done: review"]);
  // A run-backed unit reads its run's latest round, with the journal's verdicts laid over a round the run gives none.
  const runRecord = (stage = "merged") => record({ queue: [item("A", stage, { runId: "run-a" })], journal: journal([[10, "changes", "A"],
    [11, "approve", "A", { round: 2 }], [12, "candidate.handed", "A"], [13, "candidate.merged", "A"]]) });
  const run = (rounds) => ({ "run-a": { runId: "run-a", roundDetail: rounds } });
  await shape("run approves", runRecord(), plan(["A"]), "A", ["done: Review · Handed off · Merged"],
    { runs: run([{ round: 1, at: minute(10), outcome: "changes", verdicts: {} }, { round: 2, at: minute(11), outcome: "approve", verdicts: {} }]) });
  await shape("run asks for changes", runRecord(), plan(["A"]), "A", ["open: Its review isn't approved yet.", "done: Done: handed off, merged"],
    { runs: run([{ round: 3, at: minute(11), outcome: "changes", verdicts: { "lens.outcome-correctness": "approve", "lens.adversarial-testing": "changes" } }]) });
  await shape("run approves another head", runRecord(), plan(["A"]), "A", ["stale stuck: Its approval is for an earlier commit.", "done: Done: handed off, merged"],
    { runs: run([{ round: 2, at: minute(11), candidateRef: headOf("A", 9), outcome: "approve",
      verdicts: { "lens.outcome-correctness": "approve", "lens.adversarial-testing": "approve" } }]) });
  // A run round that names no candidate counts only after the hand-off before the current one.
  const rehandedRun = record({ queue: [item("A", "queued", { runId: "run-a", head: headOf("A", 4) })], journal: journal([[10, "approve", "A"],
    [11, "candidate.handed", "A"], [12, "candidate.stopped", "A"], [20, "candidate.handed", "A"]]) });
  const approving = { "lens.outcome-correctness": "approve", "lens.adversarial-testing": "approve" };
  await shape("run round before the last hand-off", rehandedRun, plan(["A"]), "A",
    ["stale stuck: Its approval is for an earlier commit.", "open: It still has to merge.", "done: Done: handed off"],
    { runs: run([{ round: 1, at: minute(10), outcome: "approve", verdicts: approving }]) });
  await shape("run round after the last hand-off", rehandedRun, plan(["A"]), "A",
    ["open: It still has to merge.", "done: Done: review, handed off"],
    { runs: run([{ round: 2, at: minute(15), outcome: "approve", verdicts: approving }]) });
  // Verdicts the configuration names by the lens's name count as that lens's.
  await shape("run verdicts by lens name", runRecord(), plan(["A"]), "A", ["done: Review · Handed off · Merged"],
    { runs: run([{ round: 2, at: minute(11), outcome: "approve", verdicts: { Correctness: "approve", Testing: "approve" } }]) });
  // An approval recorded before the previous hand-off approved an older head: stale, from the journal alone.
  await shape("stale head", record({ queue: [item("A", "queued", { head: headOf("A", 2) })], journal: journal([[10, "approve", "A"],
    [11, "candidate.handed", "A"], [12, "candidate.stopped", "A"], [20, "candidate.handed", "A"]]) }), plan(["A"]), "A",
  ["stale stuck: Its approval is for an earlier commit.", "open: It still has to merge.", "done: Done: handed off"]);
  await shape("merged", record({ queue: [item("A", "merged")], journal: journal([[10, "approve", "A"], [11, "candidate.handed", "A"],
    [12, "candidate.merged", "A"]]) }), plan(["A"]), "A", ["done: Review · Handed off · Merged"]);
  await shape("no review", record({ queue: [item("A", "queued")], journal: journal([[11, "candidate.handed", "A"]]) }), plan(["A"]), "A",
    ["none: No review is recorded for it.", "open: It still has to merge.", "done: Done: handed off"]);
  // Rounds the lane only reported carry no verdicts.
  await shape("reported rounds only", record({ queue: [item("A", "queued", { reportedRounds: 3 })], journal: journal([[11, "candidate.handed", "A"]]) }),
    plan(["A"]), "A", ["none: No review is recorded for it.", "open: It still has to merge.", "done: Done: handed off"]);
  await shape("one lens of two", record({ queue: [item("A", "merged")], journal: journal([[10, "review.round", "A", { verdicts: { "lens.outcome-correctness": "approve" } }],
    [11, "candidate.handed", "A"], [12, "candidate.merged", "A"]]) }), plan(["A"]), "A", ["open: Its review isn't approved yet.", "done: Done: handed off, merged"]);
  for (const [name, actual, expected] of rows) expect([name, actual]).toEqual([name, expected]);

  // The stale head's open row says what is missing.
  const app = await first(record({ queue: [item("A", "queued", { head: headOf("A", 2) })], journal: journal([[10, "approve", "A"],
    [11, "candidate.handed", "A"], [20, "candidate.handed", "A"]]) }), plan(["A"]));
  expect(openRows(app)).toEqual(["AWork A2 proofs left · Its approval is for an earlier commit."]);
  // A proof that can't move until someone acts marks its open row as stuck.
  expect([...app.querySelectorAll("#plan .plan-open li")].map((row) => row.className)).toEqual(["stuck"]);
  // And so does its row in the all-units grid.
  const cell = [...app.querySelectorAll("#plan .plan-all .plan-unit")].find((entry) => entry.querySelector("[data-ticket]")?.getAttribute("data-ticket") === "A");
  expect(cell.classList.contains("stuck")).toBe(true);
  expect(title(app)).toBe("0 of 1 criteria proven.");
});

test("producer evidence counts at face value before hand-off and goes stale when the unit is handed off at a new head", async () => {
  const kinds = [...RECORD_KINDS, APP_KIND];
  const evidence = { A: { app: { state: "done", head: headOf("A"), items: ["checkout"] } } };
  const plan = planFor([unit("A")], { kinds, evidence });
  // Planned, not handed: the evidence counts as it stands, and the open row says it is before hand-off.
  let app = await first(record({ planned: [{ subject: "A", title: "Work A", lane: "lane-1", stage: "building" }], journal: journal([[10, "approve", "A"]]) }), plan);
  expect(proofs(app, "A")).toEqual(["open: It hasn't been handed off yet.", "open: It still has to merge.", "done: Done: review, in-app check"]);
  expect(openRows(app)).toEqual(["AWork A2 proofs left · It hasn't been handed off yet."]);
  // Handed off at the head the evidence names: done.
  app = await first(record({ queue: [item("A", "queued")], journal: journal([[10, "approve", "A"], [11, "candidate.handed", "A"]]) }), plan);
  expect(proofs(app, "A")).toEqual(["open: It still has to merge.", "done: Done: review, handed off, in-app check"]);
  // Handed off again at a new head: stale, and not done.
  app = await first(record({ queue: [item("A", "merged", { head: headOf("A", 3) })], journal: journal([[10, "approve", "A"], [11, "candidate.handed", "A"],
    [12, "candidate.stopped", "A"], [13, "approve", "A", { round: 2 }], [14, "candidate.handed", "A"], [15, "candidate.merged", "A"]]) }), plan);
  expect(proofs(app, "A")).toEqual(["stale stuck: In-app check was done for an earlier commit.", "done: Done: review, handed off, merged"]);
  expect(openRows(app)).toEqual(["AWork AMerged, 1 proof left · In-app check was done for an earlier commit."]);
  expect(title(app)).toBe("0 of 1 criteria proven.");
  // No entry at all is to do.
  app = await first(record({ queue: [item("A", "merged")], journal: journal([[10, "approve", "A"], [11, "candidate.handed", "A"], [12, "candidate.merged", "A"]]) }),
    planFor([unit("A")], { kinds }));
  expect(proofs(app, "A")).toEqual(["todo: In-app check is still to do.", "done: Done: review, handed off, merged"]);
});

test("real record shapes: a native review observation, then candidates the runner synced onto a moved base and merged", async () => {
  const folder = path.join(CORPUS, "plan-records");
  const kinds = [...RECORD_KINDS, APP_KIND];
  const shape = async (name) => {
    const document = readJson(path.join(folder, `${name}.json`));
    const heads = Object.fromEntries(document.state.queue.map((entry) => [entry.subject, entry.head]));
    const plan = planFor([unit("journal-sync"), unit("native-sync")], { kinds,
      evidence: Object.fromEntries(Object.entries(heads).map(([subject, head]) => [subject, { app: { state: "done", head } }])) });
    const app = await first(document, plan);
    return { app, document, rows: { "journal-sync": proofs(app, "journal-sync"), "native-sync": proofs(app, "native-sync") } };
  };
  // Handed off: the native unit's observation of its head is available; the other unit's review is its journal's.
  const handed = await shape("handed");
  expect(handed.document.reviewEvidence["native-sync"].unavailable).toBeUndefined();
  const waiting = ["open: It still has to merge.", "done: Done: review, handed off, in-app check"];
  // The same unit with its review open: it is the review's sentence that comes first, and the review leaves the done line.
  const reviewOpen = ["open: Its review isn't approved yet.", "open: It still has to merge.", "done: Done: handed off, in-app check"];
  expect(handed.rows).toEqual({ "journal-sync": waiting, "native-sync": waiting });
  // Synced onto the moved base: the runner moved syncedHead, the observation stays bound to the handed head it reviewed,
  // and both units keep their review and producer proofs, compared with the handed head.
  const synced = await shape("synced");
  const native = synced.document.state.queue.find((entry) => entry.subject === "native-sync");
  expect(native.stage).toBe("checked");
  expect(native.syncedHead === native.head || native.syncedHead === null).toBe(false);
  expect(synced.document.reviewEvidence["native-sync"].unavailable).toBeUndefined();
  expect(synced.document.reviewEvidence["native-sync"].candidateRef).toBe(native.head);
  expect(synced.rows["native-sync"]).toEqual(waiting);
  const landed = ["done: Review · Handed off · Merged · In-app check"];
  expect(synced.rows["journal-sync"]).toEqual(landed);
  // A live push that hands the native unit off again at a new head: the observation the page holds is of the old head,
  // so the review falls to the journal, whose approval came before the previous hand-off.
  const handedDocument = readJson(path.join(folder, "handed.json"));
  const rehanded = structuredClone(handedDocument);
  const moved = rehanded.state.queue.find((entry) => entry.subject === "native-sync");
  moved.head = headOf("native-sync", 5);
  const last = rehanded.journal[rehanded.journal.length - 1];
  rehanded.journal.push({ id: last.id + 1, at: last.at, kind: "candidate.handed", lane: moved.lane, subject: "native-sync", data: { head: moved.head, checks: [] } });
  delete rehanded.reviewEvidence;
  const heads = Object.fromEntries(handedDocument.state.queue.map((entry) => [entry.subject, entry.head]));
  const livePlan = planFor([unit("journal-sync"), unit("native-sync")], { kinds,
    evidence: Object.fromEntries(Object.entries(heads).map(([subject, head]) => [subject, { app: { state: "done", head } }])) });
  const pushed = await open(render(handedDocument, livePlan), { store: { read: "pending" }, steps: [{ push: rehanded }] });
  expect(proofs(pushed[0].app, "native-sync")).toEqual(waiting);
  expect(proofs(pushed[1].app, "native-sync")).toEqual(["stale stuck: Its approval is for an earlier commit.", "open: It still has to merge.",
    "stale stuck: In-app check was done for an earlier commit.", "done: Done: handed off"]);
  // An available observation of the head that does not approve, or lacks a required lens, leaves the review open.
  const handedPage = render(handedDocument, livePlan);
  const observation = block(handedPage, "delivery-reviews");
  const rewritten = (change) => {
    const copy = structuredClone(observation);
    change(copy["native-sync"].roundDetail.at(-1));
    return handedPage.replace(`<script type="application/json" id="delivery-reviews">${embedded(observation)}</script>`,
      `<script type="application/json" id="delivery-reviews">${embedded(copy)}</script>`);
  };
  for (const [name, change] of [["asks for changes", (round) => { round.outcome = "changes"; round.verdicts["lens.adversarial-testing"] = "changes"; }],
    ["one lens missing", (round) => { delete round.verdicts["lens.adversarial-testing"]; }]]) {
    const changed = rewritten(change);
    expect(changed === handedPage).toBe(false);
    const [shown] = await open(changed);
    expect([name, proofs(shown.app, "native-sync")]).toEqual([name, reviewOpen]);
  }
  // A pushed record whose observation is unavailable, or whose digest is not the one the page holds, is no
  // observation: the journal's latest round answers, here asking for changes.
  const disagreeing = (evidence) => {
    const pushedRecord = structuredClone(handedDocument);
    const previous = pushedRecord.journal[pushedRecord.journal.length - 1];
    pushedRecord.journal.push({ id: previous.id + 1, at: previous.at, kind: "review.round", lane: "lane-2", subject: "native-sync", data: { round: 3, startedAt: previous.at, finishedAt: previous.at, verdicts: Object.fromEntries(LENSES.map((lens) => [lens, "changes"])), findings: { P0: 0, P1: 1, P2: 0, P3: 0 } } });
    pushedRecord.reviewEvidence["native-sync"] = evidence(pushedRecord.reviewEvidence["native-sync"]);
    return pushedRecord;
  };
  for (const [name, evidence, expected] of [["consistent", (entry) => entry, waiting],
    ["another digest", (entry) => ({ ...entry, digest: "0".repeat(64) }), reviewOpen],
    ["unavailable", (entry) => ({ ...entry, unavailable: true }), reviewOpen]]) {
    const live = await open(handedPage, { store: { read: "pending" }, steps: [{ push: disagreeing(evidence) }] });
    expect([name, proofs(live[1].app, "native-sync")]).toEqual([name, expected]);
  }
  // Merged: both stay proven.
  const merged = await shape("merged");
  expect(merged.rows).toEqual({ "journal-sync": landed, "native-sync": landed });
  expect(title(merged.app)).toBe("Every criterion is proven.");
});

test("a live page redraws the chapter from each pushed record, and says when the plan itself changed", async () => {
  const { document, plan } = recordOnlyDelivery();
  const page = render(document, plan);
  const landed = structuredClone(document);
  landed.state.queue[3].stage = "merged";
  landed.journal.push({ id: 12, at: minute(30), kind: "review.round", lane: "lane-1", subject: "PAY-4", data: { round: 2, startedAt: minute(30), finishedAt: minute(30), verdicts: Object.fromEntries(LENSES.map((lens) => [lens, "approve"])), findings: { P0: 0, P1: 0, P2: 0, P3: 0 } } },
  { id: 13, at: minute(31), kind: "candidate.merged", lane: "lane-1", subject: "PAY-4", data: { head: headOf("PAY-4") } });
  const replanned = structuredClone(landed);
  replanned.journal.push({ id: replanned.journal.length + 1, at: minute(40), kind: "plan.updated", lane: null, subject: null, data: { updated: "2026-10-30T13:00:00Z", changed: ["units"] } });
  const snaps = await open(page, { store: { read: "pending" }, steps: [{ push: landed }, { push: replanned }] });
  const [before, merged, notice] = snaps.map((snapshot) => snapshot.app);
  expect(title(before)).toBe("4 of 6 criteria proven.");
  expect(before.querySelector(".plan-reload")).toBeNull();
  expect(title(merged)).toBe("Every criterion is proven.");
  expect(merged.querySelector("#plan .plan-open")).toBeNull();
  expect(merged.querySelector("#now .plan-now .plan-now-link").textContent).toBe("6 of 6 criteria proven");
  expect(merged.querySelector(".plan-reload")).toBeNull();
  expect(notice.querySelector("#plan .plan-title + .plan-reload").textContent).toBe("The plan has changed since this page was made.Reload the page");
  // A page rendered after that entry, from the plan it names, shows no notice.
  const [again] = await open(render(replanned, { ...plan, updated: "2026-10-30T13:00:00Z" }));
  expect(again.app.querySelector(".plan-reload")).toBeNull();
  // Only the latest plan update counts: here it names the plan this page holds. Another kind of entry saying the
  // same words is no plan write.
  const settled = structuredClone(replanned);
  settled.journal.push({ id: 15, at: minute(41), kind: "plan.updated", lane: null, subject: null, data: { updated: plan.updated, changed: ["units"] } },
    { id: 16, at: minute(42), kind: "blocker.recorded", lane: null, subject: null, data: { text: "Plan updated: 2026-10-30T14:00:00Z; not a plan write" } });
  const later = await open(page, { store: { read: "pending" }, steps: [{ push: replanned }, { push: settled }] });
  expect(later[1].app.querySelector(".plan-reload")).toBeTruthy();
  expect(later[2].app.querySelector(".plan-reload")).toBeNull();
});

/**
 * A live delivery whose plan changes: `page` holds `plan`, `after` is the page the server renders next from `changed`,
 * and `replanned` is the pushed record whose decision names it.
 */
function replanning() {
  const { document, plan } = recordOnlyDelivery();
  const changed = { ...plan, updated: "2026-10-30T13:00:00Z", outcome: { ...plan.outcome, summary: "The outcome the changed plan states." } };
  const replanned = structuredClone(document);
  replanned.journal.push({ id: replanned.journal.length + 1, at: minute(40), kind: "plan.updated", lane: null, subject: null, data: { updated: changed.updated, changed: ["units"] } });
  return { document, plan, page: render(document, plan), changed, replanned, after: render(replanned, changed) };
}
const outcome = (app) => app.querySelector("#plan .plan-outcome").textContent;
// Said under the headline, with the one thing the reader can do about it.
const planNote = (app) => app.querySelector("#plan .plan-title + .plan-reload")?.textContent ?? null;
const OUT_OF_DATE = "The plan has changed, and this page couldn't load the new one.Reload the page";
const RELOAD = "The plan has changed since this page was made.Reload the page";
/** A live page, its timers a hundred times quicker. */
function live(page, rendered, steps, extra = {}) {
  return open(page, { store: { read: "pending" }, quicker: 100, rendered, steps, ...extra });
}
const SETTLE = { asked: 1 };
/**
 * A stall longer than the page's slow pace at `quicker: 500` (PLAN_BEHIND / 500, 60ms), as a loaded machine gives
 * between two steps: a snapshot of the whole app copies it into a new JSDOM, and under load that alone can take this long.
 * It holds the event loop, so the page's retry comes due during it and runs before the step's own snapshot.
 */
const STALL = { run: () => { const until = Date.now() + 80; while (Date.now() < until) { /* held */ } } };
/**
 * A server that is down for the first ask and answers `answer` to the next, but only once `release` has run. However
 * late the step after the failure takes its snapshot, the retry can't have landed by then: that snapshot shows the page
 * after the failed ask alone, and the release step's shows it after the answer.
 */
function downThenHeld(answer) {
  let asked = 0;
  let free;
  const held = new Promise((resolve) => { free = resolve; });
  return { rendered: () => (asked++ === 0 ? new Error("down") : held), release: { run: () => free(answer) } };
}
/** Time for an ask that should not come. */
const QUIET = { wait: 60 };
/**
 * A stall past the three seconds after a push that the page's runs refresh waits, as a loaded machine gives a test with
 * this many asks. That refresh fetches the same address, so if it ran, it would take one of the answers a test counts.
 */
const RUNS_DUE = { run: () => { const until = Date.now() + 3100; while (Date.now() < until) { /* held */ } } };
/**
 * A server answering `answer(n)` to the nth ask, that holds each ask numbered in `holds` open until a step runs
 * `release`, in turn. However late the snapshot before that step is taken, the held ask can't have landed by then.
 */
function holding(answer, ...holds) {
  let asked = 0;
  const gates = new Map(holds.map((n) => { let open; const shut = new Promise((resolve) => { open = resolve; }); return [n, { shut, open }]; }));
  const waiting = [...holds];
  return {
    rendered: () => { const n = ++asked; return gates.has(n) ? gates.get(n).shut.then(() => answer(n)) : answer(n); },
    release: { run: () => gates.get(waiting.shift()).open() },
  };
}

test("four unnamed outcomes separate confirmation from unstarted work and criteria from checks", async () => {
  const { document, plan } = fourOutcomes();
  const app = await first(document, plan);
  expect(outcomes(app, ".pm-label")).toEqual(plan.finish.map((line) => line.text));
  expect(outcomes(app, ".pm-state")).toEqual(["Complete", "Not started", "In progress", "Needs confirmation"]);
  expect(outcomes(app, ".pm-count").slice(0, 3)).toEqual(["2 of 2 criteria proven", "0 of 2 criteria proven", "2 of 4 criteria proven"]);
  expect(app.querySelector("#left .pm-total").textContent).toBe("1 of 4 outcomes complete");
  expect(app.querySelectorAll("#left .pm-bar")).toHaveLength(3);
  const tracker = { name: "Tracker", issueUrl: "https://tracker.example/issue/{key}", keyPattern: "^SHOP-[0-9]+$" };
  const linked = pageWithRuns(document, {}, { config: { ...CONFIG, tracker }, plan });
  const [, opened] = await open(linked, { steps: [{ click: "#left .pm-more" }] });
  const details = opened.app.querySelector("#left .pm-details");
  expect(details.textContent).toContain("Private account page");
  expect(details.textContent).toContain("Signing out hides the balance.");
  expect(details.querySelector("a.issue-link").getAttribute("href")).toBe("https://tracker.example/issue/SHOP-2");
  const actions = outcomes(app, ".pm-next");
  expect(actions[0]).toBe("In-app check · Protect account records");
  expect(actions[1]).toBe("Lane 1 · Show the in-app check for “Publish statements”");
  expect(actions[2]).toBe("Reviewer · Check “Reconcile refunds”");
  expect(actions[3]).toBe("Lead · Record the decision and its supporting evidence");
  document.state.finish[3].met = true;
  document.journal.push({ id: 4, at: minute(10), kind: "finish.met", subject: "finish-4",
    data: { finish: "finish-4", by: "lead", evidence: "Balance signed off in docs/check.md" } });
  document.journal.push({ id: 5, at: minute(15), kind: "delivery.closed", data: {} });
  const [, { app: closed }] = await open(render(document, plan), { steps: [{ click: "#left .pm-more", index: 3 }] });
  expect(outcomes(closed, ".pm-state")[3]).toBe("Confirmed");
  expect(closed.querySelector("#left .pm-total").textContent).toBe("2 of 4 outcomes complete");
  expect(outcomes(closed, ".pm-details")[3]).toContain("Balance signed off in docs/check.md");
  expect(outcomes(closed, ".pm-state")[1]).toBe("Incomplete at close");
});

test("a finish mark stays with its outcome after the plan is reordered", async () => {
  const { document, plan } = fourOutcomes();
  document.journal[2].data.evidence = "Signed out on a shared device";
  document.state.finish[3].met = true;
  document.journal.push({ id: 4, at: minute(10), kind: "finish.met", subject: "finish-4",
    data: { finish: "finish-4", by: "lead", evidence: "Finance accepted the ledger" } });
  plan.finish.reverse();
  const [, , opened] = await open(render(document, plan), { steps: [{ click: "#left .pm-more" }, { click: "#left .pm-more", index: 3 }] });
  expect(outcomes(opened.app, ".pm-confirmed")).toEqual(["Finance accepted the ledger", "Signed out on a shared device"]);
  const details = outcomes(opened.app, ".pm-details");
  expect(details[0]).toContain("Finance accepted the ledger");
  expect(details[0]).not.toContain("Signed out on a shared device");
  expect(details[3]).toContain("Signed out on a shared device");
  expect(details[3]).not.toContain("Finance accepted the ledger");
});

test("a finish line waits on lead acceptance, excludes removed work and reconciles a missing record", async () => {
  const { document, plan } = proven(["A", "B"], { queue: [item("A", "queued", { pending: true })],
    finish: [finishLine("handoff", { criteria: [], proofs: ["handed"] }), finishLine("land", { criteria: [], proofs: ["merged"] }),
      finishLine("removed", { criteria: ["B.1"], proofs: ["merged"] }), finishLine("extra", { criteria: [], proofs: [] })] });
  plan.units[1].removed = true;
  document.state.finish.pop();
  const app = await first(document, plan);
  expect(outcomes(app, ".pm-state")).toEqual(["In progress", "In progress", "No coverage", "Not in the record"]);
  expect(outcomes(app, ".pm-next")).toEqual(["Lead · Accept the handoff for “Work A”", "Lead · Accept “Work A” for the merge queue",
    "Lead · Check which work this outcome covers", "Lead · Reconcile the plan and the record"]);
  expect(outcomes(app, ".pm-count")).toEqual(["0 of 1 unit proven", "0 of 1 unit proven", "No matching criteria", "Coverage unavailable"]);
  expect(app.querySelector("#left .pm-total").textContent).toBe("0 of 3 outcomes complete");
  expect(app.querySelectorAll("#left .pm-bar")).toHaveLength(2);
});

test("a finish line waiting for no-change acceptance names the lead until settlement or close", async () => {
  const finish = RECORD_KINDS.map(({ id }) => finishLine(id, { criteria: [], proofs: [id] }));
  const piece = { subject: "A", title: "Work A", stage: "review", lane: "lane-1",
    noChange: { evidence: "A.1 passed on the base", baseHead: headOf("main"), handedAt: minute(5) } };
  const document = record({ planned: [piece], finish: finish.map(({ id, text }) => ({ id, text, met: false })) });
  const plan = planFor([unit("A")], { finish });
  const [, { app }] = await open(render(document, plan), { steps: [{ click: "#left .pm-more" }] });
  expect(outcomes(app, ".pm-next")).toEqual(Array(3).fill("Lead · Accept the no-change evidence for “Work A”"));
  expect(outcomes(app, ".pm-count")).toEqual(Array(3).fill("0 of 1 unit proven"));
  expect(outcomes(app, ".pm-details")[0]).toContain("Waiting for the lead to accept the no-change evidence.");
  expect(outcomes(app, ".pm-details")[0]).toContain(piece.noChange.evidence);
  document.journal = journal([[15, "delivery.closed", null]]);
  const [, closed] = await open(render(document, plan), { steps: [{ click: "#left .pm-more" }] });
  expect(outcomes(closed.app, ".pm-next")).toEqual(Array(3).fill("The lead did not accept the no-change evidence for “Work A” before close."));
  expect(outcomes(closed.app, ".pm-result")).toEqual(["The lead did not accept the no-change evidence before close."]);
  document.journal = [];
  piece.stage = "settled";
  piece.noChange.settledAt = minute(10);
  const [, { app: settled }] = await open(render(document, plan), { steps: [{ click: "#left .pm-more" }] });
  expect(outcomes(settled, ".pm-count")).toEqual(Array(3).fill("1 of 1 unit proven"));
  expect(outcomes(settled, ".pm-state")).toEqual(Array(3).fill("Awaiting verification"));
  expect(outcomes(settled, ".pm-next")).toEqual(Array(3).fill("Supervisor · Verify the evidence before recording completion"));
  expect(outcomes(settled, ".pm-result")).toEqual(["Review · closed, no change needed"]);
});

test("a finish line keeps producer results while the lead considers a no-change handoff", async () => {
  const finish = [finishLine("screen", { criteria: [], proofs: ["app"] }),
    finishLine("mixed", { criteria: "all", proofs: ["review", "handed", "app", "clip"] }),
    finishLine("waiver", { criteria: [], proofs: ["clip"] })];
  const noChange = { evidence: "A.1 passed on the base", baseHead: headOf("main"), handedAt: minute(5) };
  const document = record({ planned: [{ subject: "A", title: "Work A", stage: "review", lane: "lane-1", noChange }],
    finish: finish.map(({ id, text }) => ({ id, text, met: id === "screen" })) });
  const kinds = [...RECORD_KINDS, APP_KIND, { id: "clip", label: "Clip", source: "producer" }];
  const plan = planFor([unit("A")], { kinds, finish, evidence: { A: {
    app: { state: "done", head: noChange.baseHead, items: ["Checked invoices on mobile"] },
    clip: { state: "waived", head: noChange.baseHead, reason: "No capture device", items: ["Manual checklist"] },
  } } });
  const [, , , { app }] = await open(render(document, plan), { steps: finish.map((_, index) => ({ click: "#left .pm-more", index })) });
  expect(outcomes(app, ".pm-state")).toEqual(["Complete", "In progress", "Proof waived"]);
  expect(outcomes(app, ".pm-count")).toEqual(["1 of 1 unit proven", "0 of 1 criterion proven", "0 of 1 unit proven, 1 by waiver"]);
  const action = "Lead · Accept the no-change evidence for “Work A”";
  expect(outcomes(app, ".pm-next")).toEqual(["In-app check · Work A", action, action]);
  const [producer, mixed, waiver] = app.querySelectorAll("#left .pm-details");
  const results = (row) => [...row.querySelectorAll(".pm-result")].map((node) => node.textContent);
  const passed = "In-app check · done · Checked invoices on mobile";
  const waiting = "Waiting for the lead to accept the no-change evidence.";
  const waived = "Clip · waived · No capture device · Manual checklist";
  expect(results(producer)).toEqual([passed]);
  expect(producer.textContent).not.toContain(noChange.evidence);
  expect(results(mixed)).toEqual([waiting, passed, waived]);
  expect(results(waiver)).toEqual([waiting, waived]);
  for (const row of [mixed, waiver]) expect(row.textContent.split(noChange.evidence)).toHaveLength(2);
});

test("a finish line uses the reassigned lane for stopped checks and flags an absent assignment", async () => {
  const finish = [finishLine("repair", { criteria: ["A.1"], proofs: ["handed"] }),
    finishLine("missing", { criteria: ["B.1"], proofs: ["merged"] })];
  const { document, plan } = proven(["A", "B"], { finish, queue: [item("A", "stopped", { assignedLane: "lane-2" })] });
  document.journal = [];
  const app = await first(document, plan);
  expect(outcomes(app, ".pm-state")).toEqual(["In progress", "Not started"]);
  expect(outcomes(app, ".pm-next")).toEqual(["Lane 2 · Resolve the stopped checks for “Work A”",
    "Lead · Confirm who owns “Work B”"]);
});

test("a shared check is one result, a unit owing none still counts, and a waiver never passes the check", async () => {
  const finish = [finishLine("criteria", { criteria: "all", proofs: ["app"] }),
    finishLine("units", { criteria: [], proofs: ["app"] })];
  const { document, plan } = proven(["A", "B"], { kinds: [...RECORD_KINDS, APP_KIND], finish,
    evidence: { A: { app: { state: "done", head: headOf("A"), items: ["Open the invoice"] } } } });
  plan.units = [unit("A", { criteria: 2, proofs: ["app"] }), unit("B", { criteria: 0, proofs: [] })];
  const portions = (app) => [...app.querySelectorAll("#left .pm-bar")].map((bar) =>
    [bar.querySelector(".pm-done").style.width, bar.querySelector(".pm-waived").style.width]);
  const [, opened] = await open(render(document, plan), { steps: [{ click: "#left .pm-more", index: 1 }] });
  expect(outcomes(opened.app, ".pm-state")).toEqual(["Awaiting verification", "Awaiting verification"]);
  expect(outcomes(opened.app, ".pm-count")).toEqual(["2 of 2 criteria proven", "2 of 2 units proven"]);
  expect(portions(opened.app)).toEqual([["100%", "0%"], ["100%", "0%"]]);
  expect(outcomes(opened.app, ".pm-result")).toEqual(["In-app check · done · Open the invoice"]);
  expect(outcomes(opened.app, ".pm-details")[1]).toContain("No check required");
  plan.evidence.A.app = { state: "waived", head: headOf("A"), reason: "No test device" };
  const waived = await first(document, plan);
  expect(outcomes(waived, ".pm-state")).toEqual(["Proof waived", "Proof waived"]);
  expect(outcomes(waived, ".pm-count")).toEqual(["0 of 2 criteria proven, 2 by waiver", "1 of 2 units proven, 1 by waiver"]);
  expect(portions(waived)).toEqual([["0%", "100%"], ["50%", "50%"]]);
  expect(outcomes(waived, ".pm-next")[0]).toContain("Show the in-app check");
  expect(waived.querySelector("#left .plan-meters").textContent.includes("Lead · Record")).toBe(false);
  plan.evidence.A.app.head = headOf("B");
  const stale = await first(document, plan);
  expect(outcomes(stale, ".pm-next")[0]).toContain("current commit");
  expect(outcomes(stale, ".pm-count")).toEqual(["0 of 2 criteria proven", "1 of 2 units proven"]);
  expect(portions(stale)).toEqual([["0%", "0%"], ["50%", "0%"]]);
  document.journal.push({ id: 7, at: minute(30), kind: "delivery.closed", data: {} });
  const [, { app }] = await open(render(document, plan), { steps: [{ click: "#left .pm-more" }] });
  expect(outcomes(app, ".pm-next")).toEqual(Array(2).fill("“Work A” · In-app check was waived for an earlier commit. No test device"));
  expect(outcomes(app, ".pm-result")).toEqual(["In-app check · waived for an earlier commit · No test device"]);
  expect(portions(app)).toEqual(portions(stale));
});

test("a shared title never exposes either end of a sibling link in new or previously shortened outcomes", async () => {
  const { document, plan } = fourOutcomes();
  const shared = runSync(process.env.PYTHON || "python3", ["-B", "tests/delivery_views_page/sibling_outcomes.py"],
    { input: JSON.stringify([document, plan]), cwd: ROOT, encoding: "utf8" });
  if (shared.status !== 0) throw new Error(shared.stderr);
  const names = [];
  for (const cut of shared.stdout.trim().split("\n").map((line) => JSON.parse(line))) {
    const cases = cut.plan.plan.finish.map((_, index) => index).slice(6);
    const openedRows = [1, 4, 5, ...cases];
    const opened = (await open(render(cut.document, undefined, { planBlock: cut.plan }),
      { steps: [0, ...openedRows].map((index) => ({ click: "#left .pm-more", index })) })).at(-1);
    expect(opened.app.textContent).not.toMatch(/fabc1234|cbad9876|e{16}|delivery\.example\.invalid|\/d\/ee/);
    const labels = outcomes(opened.app, ".pm-label");
    for (const [index, word] of ["refunds", "invoices", "receipts"].entries()) expect(labels[index]).toContain(word);
    expect(labels.every((label) => label.length <= 80)).toBe(true);
    expect(labels.slice(4, 6)).toEqual(["Confirm the refund before … delivery", "Confirm the refund before … collection"]);
    const details = opened.app.querySelectorAll("#left .pm-details");
    for (const index of openedRows) {
      expect(details[index].querySelector(".pm-confirmed").textContent).toBe("Passed “" + labels[index] + "” on a phone.");
      expect(opened.app.querySelector("#happened").textContent).toContain(labels[index]);
    }
    expect(details[6].querySelector(".pm-full").textContent).toMatch(/ from web$/);
    for (const index of cases.slice(1)) expect(details[index].querySelector(".pm-full").textContent).toMatch(/ from web…$/);
    names.push(labels);
  }
  expect(names).toHaveLength(4);
  expect(names.slice(0, 2)).toEqual(names.slice(2));
});

test("a literal id falls back to the paired record in the heading, disclosure, graph and coverage warning", async () => {
  const { document, plan } = fourOutcomes();
  const line = plan.finish[1];
  line.id = line.label = document.state.finish[1].id = "release";
  document.state.finish[1].text = "Publish the current statement";
  plan.changes.push({ id: "c1", at: minute(30), kind: "added", subjects: ["SHOP-4"], by: "lead", why: "Asked for." });
  for (const expected of [line.text, document.state.finish[1].text, "Send statements"]) {
    const [{ app }] = await open(renderPage(document, { config: CONFIG, plan }));
    expect(outcomes(app, ".pm-label")[1]).toBe(expected);
    expect(app.querySelectorAll("#left .pm-more")[1].getAttribute("aria-label")).toBe("Details for " + expected);
    expect(app.querySelectorAll(".mg-square")[1].getAttribute("aria-label")).toBe(expected + ", not met");
    expect(flagWhy(app)).toContain(expected + " omits SHOP-4.1, SHOP-4.2");
    if (line.text) delete line.text;
    else line.label = "Send statements";
  }
});

test("fallback titles never substitute an id or a frozen label for a current outcome", async () => {
  const { document, plan } = fourOutcomes();
  const text = "Check the balance for " + "a".repeat(400);
  delete plan.finish[0].label;
  plan.finish[1].label = "  ";
  plan.finish[2].text = text;
  plan.finish[2].label = " Finish 3 ";
  delete plan.finish[3].text;
  document.state.finish[3].text = "";
  const page = renderPage(document, { config: CONFIG, plan });
  const [snapshot] = await open(page);
  const app = snapshot.app;
  expect(outcomes(app, ".pm-label")).toEqual([plan.finish[0].text, plan.finish[1].text, text, "Outcome unavailable"]);
  expect(app.querySelector("#left").textContent.includes("finish-")).toBe(false);
  expect(app.querySelector("#plan").textContent.includes("Finish 3")).toBe(false);
  const original = plan.approved.snapshot.finish.map((line) => line.label);
  plan.finish.forEach((line, index) => { line.label = ["Privacy", "Statements", "Refunds", "Balances"][index]; });
  const corrected = renderPage(document, { config: CONFIG, plan });
  expect(block(corrected, "delivery-plan").plan.approved.snapshot.finish.map((line) => line.label)).toEqual(original);
  expect(outcomes((await open(corrected))[0].app, ".pm-label")).toEqual(["Privacy", "Statements", "Refunds", "Balances"]);
});

test("outcome titles stay literal and an open explanation keeps focus by identity across a slow reordered refresh", async () => {
  const { document, plan } = fourOutcomes();
  const literal = "<em>Finance</em>";
  plan.finish[0].label = literal;
  plan.finish[1].text = literal + " can read a statement.";
  const now = render(document, plan);
  plan.finish[0].label = literal + " checks deposits";
  plan.finish[1].text = literal + " opens all statements.";
  plan.finish.reverse();
  plan.updated = minute(300);
  document.journal.push({ id: 4, at: minute(300), kind: "plan.updated", data: { updated: plan.updated, changed: ["finish"] } });
  const changed = render(document, plan);
  const server = holding(() => changed, 1);
  const snapshots = await live(now, server.rendered,
    [{ click: "#left .pm-more" }, { push: document, asked: 1 }, server.release, { wait: 40 },
      { run(w) {
        expect(w.document.activeElement.closest(".plan-meter").querySelector(".pm-label").textContent).toBe(literal + " checks deposits");
      } }]);
  const after = snapshots.at(-1).app;
  expect(outcomes(snapshots[0].app, ".pm-label").slice(0, 2)).toEqual([literal, literal + " can read a statement."]);
  expect(outcomes(after, ".pm-label").slice(-2)).toEqual([literal + " opens all statements.", literal + " checks deposits"]);
  for (const { app } of snapshots) expect(app.querySelector("#left .plan-meter em")).toBeNull();
  expect(after.querySelectorAll("#left .pm-more")[3].getAttribute("aria-expanded")).toBe("true");
  expect(outcomes(after, ".pm-details")[3]).toContain("Account records stay private.");
});

test("a live page shows a changed plan with no reload, and no note on the way", async () => {
  const { page, plan, replanned, after } = replanning();
  const snaps = await live(page, after, [{ push: replanned }, SETTLE]);
  expect(outcome(snaps[0].app)).toBe(plan.outcome.summary);
  // Asked, perhaps not answered: nobody is told to do anything.
  expect(planNote(snaps[1].app)).toBeNull();
  expect(outcome(snaps[2].app)).toBe("The outcome the changed plan states.");
  expect(planNote(snaps[2].app)).toBeNull();
  expect(snaps[2].text).not.toContain("Reload to see it");
  expect(snaps.fetchOptions[0].cache).toBe("no-store");
  // Holding the plan the record names, it asks no more, however often the record moves.
  const settled = await live(page, after, [{ push: replanned }, SETTLE, { push: replanned }, QUIET]);
  expect(settled.fetched).toHaveLength(1);
});

test("a live page keeps asking until the server has rendered the plan the record names", async () => {
  const { page, plan, replanned, after } = replanning();
  // The server pushes a record before it renders, so the first answers still hold the old plan.
  let asked = 0;
  const snaps = await live(page, () => (asked++ < 2 ? page : after), [{ push: replanned }, { asked: 3 }]);
  expect(outcome(snaps[1].app)).toBe(plan.outcome.summary);
  expect(planNote(snaps[1].app)).toBeNull();
  expect(outcome(snaps[2].app)).toBe("The outcome the changed plan states.");
  expect(planNote(snaps[2].app)).toBeNull();
  expect(snaps.fetched).toHaveLength(3);
});

test("a render that never holds the named plan ends in the out-of-date note, until one does", async () => {
  const { page, plan, replanned, after } = replanning();
  const server = holding((n) => (n <= 16 ? page : after), 15, 17);
  const snaps = await live(page, server.rendered,
    [{ push: replanned, asked: 14 }, { ...server.release, asked: 15 }, { ...RUNS_DUE, asked: 16 }, { ...server.release, asked: 17 }]);
  // Quiet while it may yet be rendered, then saying so, and still asking.
  expect(planNote(snaps[1].app)).toBeNull();
  expect(outcome(snaps[3].app)).toBe(plan.outcome.summary);
  expect(planNote(snaps[3].app)).toBe(OUT_OF_DATE);
  expect(outcome(snaps[4].app)).toBe("The outcome the changed plan states.");
  expect(planNote(snaps[4].app)).toBeNull();
});

for (const [name, answered] of [["can't be fetched", () => new Error("connection refused")],
  // Refused, even with a plan in the body: only a page the server stands behind counts.
  ["is refused", (after) => ({ refuse: 503, body: after })]]) {
  test(`a plan that ${name} leaves the current plan on screen, saying it is out of date`, async () => {
    const { page, plan, replanned, after } = replanning();
    const snaps = await live(page, () => answered(after), [{ push: replanned }, SETTLE]);
    expect(outcome(snaps[2].app)).toBe(plan.outcome.summary);
    expect(planNote(snaps[2].app)).toBe(OUT_OF_DATE);
    expect(snaps[2].text).not.toContain("Reload to see it");
    expect(snaps[2].app.querySelectorAll('#plan .plan-fold[data-fold="units"] .plan-unit').length).toBeGreaterThan(0);
  });
}

test("a plan that fails the server's validation leaves the current plan on screen, saying it is out of date", async () => {
  const { page, plan, replanned } = replanning();
  // The answer comes from the renderer's own validator, reading an invalid plan.json.
  const invalid = renderPage(replanned, { config: CONFIG, plan: { ...plan, units: "not units" } });
  expect(typeof block(invalid, "delivery-plan").unreadable).toBe("string");
  const snaps = await live(page, invalid, [{ push: replanned }, SETTLE]);
  expect(outcome(snaps[2].app)).toBe(plan.outcome.summary);
  expect(planNote(snaps[2].app)).toBe(OUT_OF_DATE);
  expect(snaps[2].text).not.toContain("couldn't be read");
});

const PLAN_BLOCK = /(<script type="application\/json" id="delivery-plan">)[^<]*(<\/script>)/;
for (const [name, answered] of [
  ["no plan at all", (after) => after.replace(PLAN_BLOCK, "")],
  ["a plan block that isn't JSON", (after) => after.replace(PLAN_BLOCK, "$1{nope$2")],
  ["a plan with no updated value", (after) => after.replace(PLAN_BLOCK, '$1{"plan":{}}$2')],
  ["a plan that can't be drawn", (after, changed) => after.replace(PLAN_BLOCK, (_, opening, closing) => `${opening}${JSON.stringify({ plan: { ...changed, units: [{ ...changed.units[0], proofs: [null] }] } })}${closing}`)],
]) {
  test(`a page answering with ${name} keeps the current plan, saying it is out of date`, async () => {
    const { page, plan, changed, replanned, after } = replanning();
    const snaps = await live(page, answered(after, changed), [{ push: replanned }, SETTLE]);
    expect(outcome(snaps[2].app)).toBe(plan.outcome.summary);
    expect(planNote(snaps[2].app)).toBe(OUT_OF_DATE);
    expect(snaps[2].app.querySelector("#now h1")?.textContent ?? "").not.toContain("could not be read");
  });
}

test("a failed refresh lands on a later try, and the note goes", async () => {
  const { page, plan, replanned, after } = replanning();
  const server = downThenHeld(after);
  const snaps = await live(page, server.rendered, [{ push: replanned }, { ...STALL, asked: 1 }, { ...server.release, asked: 2 }], { quicker: 500 });
  expect(planNote(snaps[2].app)).toBe(OUT_OF_DATE);
  expect(outcome(snaps[2].app)).toBe(plan.outcome.summary);
  expect(planNote(snaps[3].app)).toBeNull();
  expect(outcome(snaps[3].app)).toBe("The outcome the changed plan states.");
});

test("a live page holding a later plan than the record names keeps asking, then rests when the server goes on holding it", async () => {
  const { document, plan } = recordOnlyDelivery();
  // The plan file is written before its journal entry, so a render can hold a plan the record doesn't name yet.
  const lagging = structuredClone(document);
  lagging.journal.push({ id: lagging.journal.length + 1, at: minute(40), kind: "plan.updated", lane: null, subject: null, data: { updated: "2026-10-30T13:00:00Z", changed: ["units"] } });
  const held = render(document, { ...plan, updated: "2026-10-30T14:00:00Z" });
  const snaps = await live(held, held, [{ push: lagging }, { asked: 15 }, { push: lagging }, QUIET]);
  expect(snaps.fetched).toHaveLength(15);
  expect(planNote(snaps[2].app)).toBeNull();
  expect(planNote(snaps[4].app)).toBeNull();
});

test("a plan a server still rendering hasn't reached yet is taken when it arrives, however early the page asked", async () => {
  const { document, plan } = recordOnlyDelivery();
  const restored = structuredClone(document);
  restored.journal.push({ id: restored.journal.length + 1, at: minute(40), kind: "plan.updated", lane: null, subject: null, data: { updated: plan.updated, changed: ["units"] } });
  const later = { ...plan, updated: "2026-10-30T14:00:00Z", outcome: { ...plan.outcome, summary: "The later plan's outcome." } };
  const held = render(document, later);
  const server = holding((n) => (n <= 3 ? held : render(restored, plan)), 4);
  const snaps = await live(held, server.rendered, [{ push: restored }, { asked: 3 }, { ...server.release, asked: 4 }]);
  expect(outcome(snaps[2].app)).toBe("The later plan's outcome.");
  expect(planNote(snaps[2].app)).toBeNull();
  expect(outcome(snaps[3].app)).toBe(plan.outcome.summary);
  expect(snaps.fetched).toHaveLength(4);
});

test("a name the page rested on is followed again when the record comes back to it", async () => {
  const { document, plan } = recordOnlyDelivery();
  const name = (record, stamp) => { const next = structuredClone(record); const id = next.journal.length + 1;
    next.journal.push({ id, at: minute(40 + id), kind: "plan.updated", lane: null, subject: null, data: { updated: stamp, changed: ["units"] } }); return next; };
  const first = name(document, "2026-10-30T13:00:00Z");
  const third = name(first, "2026-10-30T15:00:00Z");
  const fourth = name(third, "2026-10-30T13:00:00Z");
  const held = render(document, { ...plan, updated: "2026-10-30T14:00:00Z" });
  const latest = render(third, { ...plan, updated: "2026-10-30T15:00:00Z" });
  const restored = render(fourth, { ...plan, updated: "2026-10-30T13:00:00Z", outcome: { ...plan.outcome, summary: "The restored outcome." } });
  let asked = 0;
  const snaps = await live(held, () => (asked++ < 15 ? held : asked === 16 ? latest : restored),
    [{ push: first }, { asked: 15 }, { push: third }, { asked: 16 }, { push: fourth }, { asked: 17 }]);
  expect(outcome(snaps[6].app)).toBe("The restored outcome.");
});

test("once out of date, an answer holding the plan in use says it is current after all", async () => {
  const { document, plan } = recordOnlyDelivery();
  const lagging = structuredClone(document);
  lagging.journal.push({ id: lagging.journal.length + 1, at: minute(40), kind: "plan.updated", lane: null, subject: null, data: { updated: "2026-10-30T13:00:00Z", changed: ["units"] } });
  const held = render(document, { ...plan, updated: "2026-10-30T14:00:00Z" });
  const server = downThenHeld(held);
  const snaps = await live(held, server.rendered, [{ push: lagging }, { ...STALL, asked: 1 }, { ...server.release, asked: 2 }], { quicker: 500 });
  expect(planNote(snaps[2].app)).toBe(OUT_OF_DATE);
  expect(planNote(snaps[3].app)).toBeNull();
});

test("a later plan taken after a failed ask shows no note", async () => {
  const { page, changed, replanned } = replanning();
  const newer = render(replanned, { ...changed, updated: "2026-10-30T14:00:00Z", outcome: { ...changed.outcome, summary: "A later outcome still." } });
  const server = downThenHeld(newer);
  const snaps = await live(page, server.rendered, [{ push: replanned }, { ...STALL, asked: 1 }, { ...server.release, asked: 2 }], { quicker: 500 });
  expect(planNote(snaps[2].app)).toBe(OUT_OF_DATE);
  expect(outcome(snaps[3].app)).toBe("A later outcome still.");
  expect(planNote(snaps[3].app)).toBeNull();
});

test("a later plan that can't be drawn goes back too, with the note", async () => {
  const { page, plan, changed, replanned } = replanning();
  const broken = render(replanned, undefined, { planBlock: { plan: { ...changed, updated: "2026-10-30T14:00:00Z", units: [{ ...changed.units[0], removed: true, proofs: [null] }, ...changed.units.slice(1)] } } });
  const snaps = await live(page, broken, [{ push: replanned }, SETTLE, QUIET]);
  expect(outcome(snaps[2].app)).toBe(plan.outcome.summary);
  expect(planNote(snaps[2].app)).toBe(OUT_OF_DATE);
  // It goes back to asking at the slow pace, which is longer than this test waited.
  expect(snaps.fetched).toHaveLength(1);
});

test("each newly named plan gets its own patience", async () => {
  const { page, replanned } = replanning();
  const again = structuredClone(replanned);
  again.journal.push({ id: again.journal.length + 1, at: minute(41), kind: "plan.updated", lane: null, subject: null, data: { updated: "2026-10-30T13:30:00Z", changed: ["units"] } });
  // The fifteenth ask is still waiting when the record names the next plan, so its answer is that plan's first try.
  const server = holding(() => page, 15, 29, 30);
  const snaps = await live(page, server.rendered,
    [{ push: replanned }, { asked: 14 }, { asked: 15 }, { push: again, ...server.release }, { asked: 28 }, { ...server.release, asked: 29 }]);
  expect(planNote(snaps[5].app)).toBeNull();
  expect(planNote(snaps[6].app)).toBe(OUT_OF_DATE);
});

test("a live page takes an earlier plan when the server holds the one the record names", async () => {
  const { document, plan } = recordOnlyDelivery();
  // A restored file keeps its old stamp, or a producer's clock is behind: the record still names what is current.
  const restored = structuredClone(document);
  restored.journal.push({ id: restored.journal.length + 1, at: minute(40), kind: "plan.updated", lane: null, subject: null, data: { updated: plan.updated, changed: ["units"] } });
  const later = { ...plan, updated: "2026-10-30T14:00:00Z", outcome: { ...plan.outcome, summary: "The later plan's outcome." } };
  const snaps = await live(render(document, later), render(restored, plan), [{ push: restored }, SETTLE]);
  expect(outcome(snaps[0].app)).toBe("The later plan's outcome.");
  expect(outcome(snaps[2].app)).toBe(plan.outcome.summary);
  expect(planNote(snaps[2].app)).toBeNull();
});

test("a newly named plan clears the note and asks again at once, not after the long wait", async () => {
  const { page, plan, changed, replanned } = replanning();
  const again = structuredClone(replanned);
  again.journal.push({ id: again.journal.length + 1, at: minute(41), kind: "plan.updated", lane: null, subject: null, data: { updated: "2026-10-30T13:30:00Z", changed: ["units"] } });
  const second = render(again, { ...changed, updated: "2026-10-30T13:30:00Z", outcome: { ...plan.outcome, summary: "The second change's outcome." } });
  let asked = 0;
  // At this speed a new ask comes in 50ms and the long wait takes 1500ms, so the last step ends inside the long wait.
  const snaps = await live(page, () => (asked++ === 0 ? new Error("down") : second), [{ push: replanned }, SETTLE, { push: again, wait: 1 }, { wait: 500 }], { quicker: 20 });
  expect(planNote(snaps[2].app)).toBe(OUT_OF_DATE);
  expect(planNote(snaps[3].app)).toBeNull();
  expect(outcome(snaps[4].app)).toBe("The second change's outcome.");
  expect(snaps.fetched).toHaveLength(2);
});

test("a push during an ask starts no second ask, and the answer still lands", async () => {
  const { page, replanned, after } = replanning();
  let release;
  const held = new Promise((resolve) => { release = resolve; });
  const snaps = await live(page, () => held, [{ push: replanned }, SETTLE, { push: replanned }, QUIET, { run: () => release(after) }]);
  expect(snaps.fetched).toHaveLength(1);
  expect(planNote(snaps[4].app)).toBeNull();
  expect(outcome(snaps[5].app)).toBe("The outcome the changed plan states.");
});

test("an answer arriving after the record stopped naming another plan is dropped", async () => {
  const { page, plan, replanned, after } = replanning();
  const settled = structuredClone(replanned);
  settled.journal.push({ id: settled.journal.length + 1, at: minute(41), kind: "plan.updated", lane: null, subject: null, data: { updated: plan.updated, changed: ["units"] } });
  let release;
  const held = new Promise((resolve) => { release = resolve; });
  const snaps = await live(page, () => held, [{ push: replanned }, SETTLE, { push: settled }, { run: () => release(after) }, QUIET]);
  expect(outcome(snaps[4].app)).toBe(plan.outcome.summary);
  expect(planNote(snaps[5].app)).toBeNull();
  expect(snaps.fetched).toHaveLength(1);
});

test("once out of date, an answer that is merely older keeps the note", async () => {
  const { page, plan, replanned } = replanning();
  const server = downThenHeld(page);
  const snaps = await live(page, server.rendered, [{ push: replanned }, { ...STALL, asked: 1 }, { ...server.release, asked: 2 }], { quicker: 500 });
  expect(planNote(snaps[2].app)).toBe(OUT_OF_DATE);
  expect(planNote(snaps[3].app)).toBe(OUT_OF_DATE);
  expect(outcome(snaps[3].app)).toBe(plan.outcome.summary);
});

const CLIPPED_CHANGE = { id: "c1", at: minute(30), kind: "changed", subjects: ["PAY-1"], by: "lead", why: "", title: "", clipped: true };
const CLIPPED_WORDS = "The plan was too large to show whole: the text of the 1 oldest change left out.";
const changes = '.plan-fold[data-fold="changes"]';

test("what the renderer says about the plan it clipped comes and goes with that plan", async () => {
  const { document, plan, changed, replanned } = replanning();
  const clipped = render(replanned, undefined, { planBlock: { plan: { ...changed, changes: [CLIPPED_CHANGE] }, clipped: { changes: 1, texts: 0 } } });
  const taken = await live(render(document, plan), clipped, [{ push: replanned }, SETTLE]);
  expect(taken[0].app.querySelector("#plan .plan-clipped")).toBeNull();
  expect(taken[2].app.querySelector("#plan .plan-clipped").textContent).toBe(CLIPPED_WORDS);
  // A plan the page can't draw goes back with what was said about the plan it replaced.
  const held = render(document, undefined, { planBlock: { plan: { ...plan, changes: [CLIPPED_CHANGE] }, clipped: { changes: 1, texts: 0 } } });
  const broken = render(replanned, undefined, { planBlock: { plan: { ...changed, units: [{ ...changed.units[0], proofs: [null] }] } } });
  const kept = await live(held, broken, [{ push: replanned }, SETTLE]);
  expect(kept[2].app.querySelector("#plan .plan-clipped").textContent).toBe(CLIPPED_WORDS);
  expect(planNote(kept[2].app)).toBe(OUT_OF_DATE);
});

test("a plan that fails partway through its own chapter goes back too, with the note, and asks at the slow pace", async () => {
  const { page, plan, changed, replanned } = replanning();
  // It gets past the chapters above and through the page's asking; only the plan chapter's rows fail.
  const broken = render(replanned, undefined, { planBlock: { plan: { ...changed, units: [{ ...changed.units[0], removed: true, proofs: [null] }, ...changed.units.slice(1)] } } });
  const snaps = await live(page, broken, [{ push: replanned }, SETTLE, QUIET]);
  expect(outcome(snaps[2].app)).toBe(plan.outcome.summary);
  expect(planNote(snaps[2].app)).toBe(OUT_OF_DATE);
  expect(planNote(snaps[3].app)).toBe(OUT_OF_DATE);
  expect(snaps.fetched).toHaveLength(1);
});

test("a live page takes a later plan than the record names, and comes to rest on it", async () => {
  const { page, changed, replanned } = replanning();
  const newer = render(replanned, { ...changed, updated: "2026-10-30T14:00:00Z", outcome: { ...changed.outcome, summary: "A later outcome still." } });
  const snaps = await live(page, newer, [{ push: replanned }, SETTLE, { asked: 16 }, { push: replanned }, QUIET]);
  expect(outcome(snaps[2].app)).toBe("A later outcome still.");
  expect(planNote(snaps[3].app)).toBeNull();
  expect(snaps.fetched).toHaveLength(16);
});

test("a live page whose plan couldn't be read when it opened takes the repaired one", async () => {
  const { document, replanned, after } = replanning();
  const snaps = await live(render(document, undefined, { planBlock: { unreadable: "units: must be a list" } }), after, [{ push: replanned }, SETTLE]);
  expect(flags(snaps[0].app)).toEqual(["The plan couldn't be read"]);
  expect(outcome(snaps[2].app)).toBe("The outcome the changed plan states.");
});

test("a static page has no server to ask, and keeps the note", async () => {
  const { plan, page, replanned } = replanning();
  // A store and a fetch but no http address: nothing to fetch from.
  const pushed = await open(page, { store: { read: "pending" }, quicker: 100, strayFetch: true, steps: [{ push: replanned }, QUIET] });
  expect(pushed.fetched).toHaveLength(0);
  expect(planNote(pushed[2].app)).toBe(RELOAD);
  expect(outcome(pushed[2].app)).toBe(plan.outcome.summary);
  // No store at all: a render from a record that already names another plan.
  const [saved] = await open(render(replanned, plan), { store: false });
  expect(planNote(saved.app)).toBe(RELOAD);
  // An address but no stream: a file on a plain web server, whose next answer is the same file.
  const served = await open(render(replanned, plan), { store: false, quicker: 100, rendered: () => new Error("no ask expected"), steps: [QUIET] });
  expect(served.fetched).toHaveLength(0);
  expect(planNote(served[1].app)).toBe(RELOAD);
});

test("open folds survive the refresh", async () => {
  const { page, replanned, after } = replanning();
  const units = '#plan .plan-fold[data-fold="units"]';
  // Opened as a reader opens it, by its summary.
  const snaps = await live(page, after, [{ click: `${units} > summary` }, { push: replanned }, SETTLE]);
  expect(snaps[1].app.querySelector(units).hasAttribute("open")).toBe(true);
  expect(outcome(snaps[3].app)).toBe("The outcome the changed plan states.");
  expect(snaps[3].app.querySelector(units).hasAttribute("open")).toBe(true);
  expect(snaps[3].app.querySelector('#plan .plan-fold[data-fold="changes"]')?.hasAttribute("open") ?? false).toBe(false);
});

test("a reader within the plan stays where they are, and one past it moves with its end, counting what changed above it", async () => {
  const { document, plan, replanned } = replanning();
  const line = finishLine("grown", { criteria: [], proofs: ["merged"] }, { label: "A finish line added above the chapter" });
  const after = render(replanned, { ...plan, updated: "2026-10-30T13:00:00Z", units: [...plan.units, { ...unit("GROWN"), proofs: plan.units[0].proofs }], finish: [...plan.finish, line] });
  // Read as one scrolling page, the layout the chapters tab offers beside the paged one: there a reader can be within or past the plan.
  const scenario = (y) => ({ scroll: { y }, quicker: 10, stored: { "delivery-views:test:layout": "scroll" } });
  const within = await live(render(document, plan), after, [{ push: replanned }, SETTLE], scenario(10));
  expect(within[2].text).toContain("GROWN");
  expect(within.scrollY).toBe(10);
  const past = await live(render(document, plan), after, [{ push: replanned }, SETTLE], scenario(100000));
  expect(past[2].text).toContain("GROWN");
  const moved = planEnd(past[2].app) - planEnd(past[1].app);
  expect(moved).toBeGreaterThan(0);
  expect(past.scrollY).toBe(100000 + moved);
});

// A record the page cannot draw clears the chapter with every other, rather than leave a stale plan beside it.
test("a record the page cannot draw leaves the plan chapter empty beside the message", async () => {
  const { document, plan } = recordOnlyDelivery();
  const page = render(document, plan).replace(/<script type="application\/json" id="delivery-state">[^<]*<\/script>/,
    '<script type="application/json" id="delivery-state">"not a record"</script>');
  const [shown] = await open(page);
  expect(shown.app.querySelector("#now h1").textContent).toBe("The delivery record could not be read.");
  expect(shown.app.querySelector("#plan .inner").children).toHaveLength(0);
});

test("the units switch shows the plan as approved and as amended, with a removed unit marked", async () => {
  const { document, plan } = inAppDelivery();
  plan.units[3].removed = true;
  plan.changes.push({ id: "c8", at: minute(320), kind: "removed", subjects: ["CART-104"], by: "operator", why: "Folded into CART-103." });
  const page = render(document, plan);
  const snaps = await open(page, { steps: [{ toggle: '.plan-fold[data-fold="units"]' }, { click: ".plan-switch button", index: 1 },
    { click: ".plan-switch button", index: 0 }] });
  const rows = (app) => [...app.querySelectorAll(".plan-all .plan-unit")].map((row) => [row.querySelector("[data-ticket]").getAttribute("data-ticket"),
    row.classList.contains("removed")]);
  const amended = snaps[1].app;
  expect(title(amended)).toBe("27 of 28 criteria proven, 1 by waiver.");
  expect(rows(amended)).toHaveLength(20);
  expect(rows(amended)[3]).toEqual(["CART-104", true]);
  expect(amended.querySelectorAll(".plan-all .pu-removed")).toHaveLength(1);
  expect(amended.querySelector('.plan-fold[data-fold="units"] summary').textContent).toBe("All units20");
  const approved = snaps[2].app;
  expect([...approved.querySelectorAll(".plan-switch button")].map((button) => button.getAttribute("aria-pressed"))).toEqual(["false", "true"]);
  expect(rows(approved).map((row) => row[0])).toEqual(plan.approved.snapshot.units.map((entry) => entry.subject));
  expect(rows(approved).filter((row) => row[1])).toEqual([["CART-104", true]]);
  expect(approved.querySelector(".plan-switch .ps-when").textContent).toBe("Approved 6 hours ago · Both lenses aligned");
  expect(rows(snaps[3].app)).toEqual(rows(amended));
});

test("each fold stays open across redraws and is remembered, with or without storage", async () => {
  const { document, plan } = inAppDelivery();
  const page = render(document, plan);
  const names = ["units", "changes", "waived", "approvals", "out", "outcome"];
  for (const storage of [true, false]) {
    // Each opened as a reader opens it, by its summary.
    const steps = [...names.map((name) => ({ click: `.plan-fold[data-fold="${name}"] > summary` })), { push: document }];
    // Storage needs an address; the page is served at its /view/ address, as the live server serves it.
    const snaps = await open(page, { store: { read: "pending" }, ...(storage ? { rendered: page } : { storage: false }), steps });
    const last = snaps[snaps.length - 1].app;
    expect([storage, names.map((name) => last.querySelector(`.plan-fold[data-fold="${name}"]`).open)]).toEqual([storage, names.map(() => true)]);
    if (storage) expect(JSON.parse(snaps.storage["delivery-views:test:plan-folds"]).sort()).toEqual([...names].sort());
    else expect(snaps.storage).toBeNull();
  }
});

test("folds stored for this page start open on the next load", async () => {
  const { document, plan } = inAppDelivery();
  const page = render(document, plan);
  const [shown] = await open(page, { rendered: page, stored: { "delivery-views:test:plan-folds": JSON.stringify(["changes", "out"]) } });
  expect([...shown.app.querySelectorAll(".plan-fold")].filter((fold) => fold.open).map((fold) => fold.getAttribute("data-fold"))).toEqual(["changes", "out"]);
});

test("each stop on the line opens its unit in the chapter, in the open list or in the folded units", async () => {
  const { document, plan } = inAppDelivery();
  const page = render(document, plan);
  // The plan is its own page: the button moves to it through the address's hash, so the page needs an address to rewrite.
  let snaps = await open(page, { rendered: page, steps: [{ click: ':is(.stop-btn, .mg-tick)[data-subject="CART-105"]' }, { click: "#detail .d-plan" }] });
  expect(snaps[1].app.querySelector("#detail .d-plan").textContent).toBe("See in the plan");
  expect(snaps[1].app.querySelector("#detail .d-plan-row").className).toBe("d-plan-row");
  // The card says where the story is in its state line, so the proofs left and the next proof stay in the plan.
  expect(snaps[1].app.querySelector("#detail .d-state")).not.toBeNull();
  expect(snaps[1].app.querySelector("#detail .d-plan-row .pu-standing")).toBeNull();
  expect(snaps[1].app.querySelector("#detail .d-plan-next")).toBeNull();
  // Focus is on the unit's row, by its key.
  expect(snaps[2].focused).toBe("plan-row:CART-105");
  expect(snaps[2].app.querySelector('.plan-fold[data-fold="units"]').open).toBe(false);
  snaps = await open(page, { rendered: page, steps: [{ click: ':is(.stop-btn, .mg-tick)[data-subject="CART-101"]' }, { click: "#detail .d-plan" }] });
  expect(snaps[1].app.querySelector("#detail .d-plan-row").className).toBe("d-plan-row proven");
  expect(snaps[1].app.querySelector("#detail .d-plan-row").textContent).toBe("ProvenSee in the plan");
  // Where the unit stands sits with the stop's title and links, above its run and steps.
  expect([...snaps[1].app.querySelector("#detail").children].findIndex((node) => node.classList.contains("d-plan-row"))).toBe(3);
  expect(snaps[2].focused).toBe("plan-unit-row:CART-101");
  expect(snaps[2].app.querySelector('.plan-fold[data-fold="units"]').open).toBe(true);
  // From the plan as approved, a unit added since is found once the switch is back on the plan as amended.
  snaps = await open(page, { rendered: page, steps: [{ toggle: '.plan-fold[data-fold="units"]' }, { click: ".plan-switch button", index: 1 },
    { click: ':is(.stop-btn, .mg-tick)[data-subject="CART-113"]' }, { click: "#detail .d-plan" }] });
  expect([...snaps[4].app.querySelectorAll(".plan-switch button")].map((button) => button.getAttribute("aria-pressed"))).toEqual(["true", "false"]);
  expect(snaps[4].focused).toBe("plan-unit-row:CART-113");
  expect(snaps[4].app.querySelectorAll(".plan-all .plan-unit")).toHaveLength(20);
  // A stop the plan has no unit for has no link.
  const stray = structuredClone(document);
  stray.state.queue.push(item("STRAY-1", "queued"));
  snaps = await open(render(stray, plan), { steps: [{ click: ':is(.stop-btn, .mg-tick)[data-subject="STRAY-1"]' }] });
  expect(snaps[1].app.querySelector("#detail .d-plan")).toBeNull();
  expect(snaps[1].app.querySelector("#detail .d-plan-row")).toBeNull();
});

test("on a phone each unit is a card with labelled proofs, and both themes colour the chapter from their tokens", async () => {
  const css = readFileSync(path.join(ROOT, "skills", "delivery-views", "assets", "line-map.css"), "utf8");
  // The plan's rules run up to the pages' own, and its blocking approvals' rows sit later, between their two comments.
  const between = (start, end) => css.slice(css.indexOf(start), css.indexOf(end));
  const section = between("/* The plan:", "/* Pages: one chapter at a time. */") +
    between("/* Blocking approvals:", "/* The corner's way into the launcher:");
  const phone = section.slice(section.indexOf("@media (max-width: 640px)"));
  expect(phone).toContain(".plan-unit { grid-template-columns: 1fr;");
  expect(phone).toContain(".plan-grid-head { display: none; }");
  expect(section).not.toContain(".pp-kind { display: none");
  // No colour of its own: every one is a theme token that the light and both dark rules define.
  expect(section).not.toMatch(/#[0-9a-fA-F]{3,8}\b|rgb\(|hsl\(/);
  const tokens = [...new Set([...section.matchAll(/var\(--([a-z0-9-]+)/g)].map((match) => match[1]))];
  const rule = (selector) => css.slice(css.indexOf(selector), css.indexOf("}", css.indexOf(selector)));
  for (const scope of [":root {", ':root:not([data-theme="light"]) {', ':root[data-theme="dark"] {']) {
    const defined = rule(scope);
    for (const token of tokens.filter((name) => !["display", "text", "ease", "mono"].includes(name))) expect([scope, token, defined.includes(`--${token}:`)]).toEqual([scope, token, true]);
  }
  // Every owed proof names its kind, since one status column carries them all: here each is done, and the one done line
  // names each.
  const { document, plan } = recordOnlyDelivery();
  const app = await first(document, plan);
  const row = app.querySelector(".plan-all .plan-unit");
  expect([...row.querySelectorAll(".plan-proof")].map((node) => node.textContent)).toEqual(["Review · Handed off · Merged"]);
  const inApp = inAppDelivery();
  expect([...(await first(inApp.document, inApp.plan)).querySelector(".plan-all .plan-unit").querySelectorAll(".plan-proof")].map((node) => node.textContent))
    .toEqual(["Review · Handed off · Merged · In-app check"]);
});

test("each unit's status says where it stands, puts what is open first, and its name carries its ticket", async () => {
  const cell = (app, subject) => [...app.querySelectorAll("#plan .plan-all .plan-unit")]
    .find((entry) => entry.querySelector("[data-ticket]").getAttribute("data-ticket") === subject);
  const standing = (app, subject) => cell(app, subject).querySelector(".pu-standing").textContent;
  // Each open proof is a sentence of its own, first; what is finished reads as one line after them.
  const order = (app, subject) => [...cell(app, subject).querySelectorAll(".plan-proof")].map((node) => node.textContent);
  const plan = planFor([unit("A"), unit("B"), unit("C", { label: "Card retry" })], { finish: [] });
  const app = await first(record({
    queue: [item("A", "merged"), item("B", "merged", { head: headOf("B", 1) }), item("C", "queued", { pending: true })],
    journal: journal([[10, "approve", "A"], [11, "candidate.handed", "A"], [12, "candidate.merged", "A"], [13, "approve", "B"], [14, "candidate.handed", "B"],
      [15, "candidate.merged", "B"], [16, "candidate.handed", "B", { data: { head: headOf("B", 1) } }], [17, "approve", "C"], [18, "candidate.handed", "C"]]) }), plan);
  expect(standing(app, "A")).toBe("Proven");
  expect(cell(app, "A").classList.contains("proven")).toBe(true);
  expect(order(app, "A")).toEqual(["Review · Handed off · Merged"]);
  expect(standing(app, "B")).toBe("Merged, 1 proof left");
  expect(order(app, "B")).toEqual(["Its approval is for an earlier commit.", "Done: handed off, merged"]);
  expect(standing(app, "C")).toBe("2 proofs left");
  expect(order(app, "C")).toEqual(["It's waiting for the lead to accept it.", "It still has to merge.", "Done: review"]);
  // Only the unit a stale or stopped proof holds up is marked stuck: not a proven one, nor one whose open proofs can move.
  expect(["A", "B", "C"].map((subject) => cell(app, subject).classList.contains("stuck"))).toEqual([false, true, false]);
  expect(cell(app, "C").querySelector(".pu-key").textContent).toBe("C");
  expect(cell(app, "A").querySelector(".pu-key")).toBeNull();
  expect(app.querySelector("#plan .plan-grid-head").textContent).toBe("UnitCriteriaStatus");
});

test("a meter names what it counts, a lead confirmation has no bar, and a marked line with open proofs says both", async () => {
  const { document, plan } = proven(["A", "B"], { finish: [finishLine("landed", { criteria: "all", proofs: ["merged"] }, { label: "Landed" }),
    finishLine("everything", { criteria: "all", proofs: [] }, { label: "Everything" }), finishLine("closed", { criteria: [], proofs: [] }, { label: "Closed out" }),
    finishLine("closed-early", { criteria: [], proofs: [] }, { label: "Not closed" })], queue: [item("A", "merged"), item("B", "queued")] });
  document.state.finish = [{ id: "landed", text: "Landed", met: true }, { id: "everything", text: "Everything", met: false },
    { id: "closed", text: "Closed out", met: true }, { id: "closed-early", text: "Not closed", met: false }];
  const app = await first(document, plan);
  const meters = [...app.querySelectorAll("#left .plan-meter")];
  expect(outcomes(app, ".pm-state")).toEqual(["Marked complete, proof missing", "In progress", "Confirmed", "Needs confirmation"]);
  expect(outcomes(app, ".pm-count").slice(0, 2)).toEqual(["1 of 2 criteria proven", "1 of 2 criteria proven"]);
  expect(meters.map((meter) => meter.querySelector(".pm-bar .pm-done")?.style.width)).toEqual(["50%", "50%", undefined, undefined]);
});

test("a closed delivery reads as closed, and work resuming after the close reopens it", async () => {
  const close = [40, "delivery.closed", "A"];
  const closing = (steps, queue = [item("A", "merged")]) => {
    const document = record({ queue, journal: journal(steps) });
    document.state.lanes = [{ id: "lane-1", title: "Lane one", state: "blocked", waitingOn: "lead", focus: "A merged", since: minute(0) }];
    document.state.meta = { ...document.state.meta, updatedAt: minute(-600) };
    return document;
  };
  const plan = planFor([unit("A")], { finish: [], approvals: [{ text: "Sign off", who: "owner", state: "waiting" }] });
  const landed = [[10, "approve", "A"], [11, "candidate.handed", "A"], [12, "candidate.merged", "A"]];

  const app = await first(closing([...landed, close]), plan);
  expect(app.querySelector("#now .now-sentence").textContent).toBe("Delivered Oct 30: 1 story landed.");
  expect(app.querySelector("#now .since").className).toBe("fact since closed");
  // Its state is a fact of its own: the label says closed, and the value when and after how long.
  expect(app.querySelector("#now .since .fact-label").textContent).toBe("Closed");
  expect(app.querySelector("#now .since .fact-value").textContent).toBe("5 hours ago, after 30 minutes");
  expect(app.querySelector("#now .attention")).toBeNull();
  expect(app.querySelector("#left .left-number")).toBeNull();
  expect(app.querySelector("#left .title").textContent).toBe("Nothing left to land.");
  expect(app.querySelector("#left .say").textContent).toBe("1 of 1 pieces have landed.");
  expect(app.querySelector("#who .title").textContent).toBe("This delivery is closed.");
  expect(app.querySelector("#now a[href='#who']")).toBeNull();
  expect(app.querySelector("#who .st").textContent).toBe("Finished");
  expect(app.querySelector("#who .said")).toBeNull();
  expect(app.querySelector("#plan .plan-calm")).toBeNull();
  expect(app.querySelector('#plan .plan-fold[data-fold="approvals"] summary').textContent).toBe("Approvals1");
  expect(app.querySelector(".plan-approvals li").className).toBe("lapsed");
  expect(app.querySelector(".plan-approvals li span").textContent).toBe("Not recorded");

  const short = await first(closing([[10, "approve", "A"], [11, "candidate.handed", "A"], close], [item("A", "queued")]), plan);
  expect(short.querySelector("#now .now-sentence").textContent).toBe("Closed Oct 30: 0 of 1 story landed.");
  expect(short.querySelector("#left .left-number small").textContent).toBe("piece not landed");
  expect(short.querySelector("#now .checking")).toBeNull();

  const resumed = await first(closing([...landed, close, [50, "candidate.handed", "A"]], [item("A", "queued")]), plan);
  // Reopened with nothing landed now, Now looks ahead to the piece again, and nothing on it says delivered or closed.
  expect(resumed.querySelector("#now").classList.contains("is-fresh")).toBe(true);
  expect(resumed.querySelector("#now").textContent).not.toMatch(/Delivered|Closed/);
  expect(resumed.querySelector("#left .left-number").textContent).toBe("1piece to go");
  expect(resumed.querySelector("#who .title").textContent).toBe("1 stopped.");
  expect(resumed.querySelector("#now a[href='#who']").textContent).toBe("Who · 1 stopped");
  expect(resumed.querySelector("#who .st").textContent).toContain("waiting on lead");
  expect(resumed.querySelector("#plan .plan-calm, #plan .plan-needs .ah")).not.toBeNull();
  expect(resumed.querySelector('#plan .plan-fold[data-fold="approvals"] summary').textContent).toBe("Approvals ahead1");
});

test("what a closed delivery claims holds in every state the record can leave it", async () => {
  const titleOf = (app) => app.querySelector("#now .now-sentence").textContent;
  const closedAt = 40;
  const closing = (steps, queue, more = {}) => {
    const document = record({ queue, journal: journal(steps) });
    Object.assign(document.state, more);
    return document;
  };
  const landed = [[10, "approve", "A"], [11, "candidate.handed", "A"], [12, "candidate.merged", "A"]];
  const close = [closedAt, "delivery.closed", "A"];

  // Plan units that never reached the line haven't landed, and nothing on the line claims nothing.
  const missing = await first(closing([...landed, close], [item("A", "merged")]), planFor([unit("A"), unit("B")], { finish: [] }));
  expect(titleOf(missing)).toBe("Closed Oct 30: 1 of 2 stories landed.");
  expect(missing.querySelector("#left .left-number").textContent).toBe("1piece not landed");
  expect(missing.querySelector("#left .say").textContent).toBe("1 of 2 pieces have landed.");
  const empty = await first(closing([close], []));
  expect(titleOf(empty)).toBe("Closed Oct 30 with nothing on the line.");
  expect(empty.querySelector("#left .title").textContent).toBe("Nothing was on the line.");
  expect(empty.querySelector("#left .left-number")).toBeNull();
  expect(empty.querySelector("#left .say")).toBeNull();

  // Nothing reads as still happening: a stop, its lane's count, a hold, a lease or the next finish line.
  const short = closing([[10, "candidate.handed", "B"], [11, "check.started", "B"], close], [item("B", "checking")], {
    leases: [{ id: "app", holder: "lane-1", since: minute(0) }], finish: [{ id: "next", text: "First line", met: false }, { id: "then", text: "Second line", met: false }] });
  short.state.meta = { ...short.state.meta, hold: { reason: "paused" } };
  const [shown, stop] = await open(render(short), { steps: [{ click: ':is(.stop-btn, .mg-tick)[data-subject="B"]' }] });
  expect(shown.app.querySelector("#now .attention")).toBeNull();
  expect(shown.app.querySelector("#who .leases")).toBeNull();
  expect(shown.app.querySelector("#left .left-groups")).toBeNull();
  expect(shown.app.querySelector("#left .after").textContent).toBe("Not metFirst lineNot metSecond line");
  expect(shown.app.querySelector("#left .after .on")).toBeNull();
  expect(stop.app.querySelector("#detail .d-stage").textContent).toBe("Not landed");

  // Only new work reopens it, and each kind of new work does.
  for (const kind of ["lane.assigned", "candidate.handed", "check.started"]) {
    expect([kind, titleOf(await first(closing([...landed, close, [50, kind, "A"]], [item("A", "merged")])))]).toEqual([kind, "The one story is in. The delivery is closing."]);
  }
  for (const kind of ["review.round", "check.finished", "decision.recorded", "candidate.merged"]) {
    expect([kind, titleOf(await first(closing([...landed, close, [50, kind, "A", kind === "review.round" ? { round: 2 } : {}]], [item("A", "merged")])))]).toEqual([kind, "Delivered Oct 30: 1 story landed."]);
  }

  // Losing the page's connection still shows, and a close time the clock can't call past stands alone.
  const closedRecord = closing([...landed, close], [item("A", "merged")]);
  const [connected, lost] = await open(render(closedRecord), { store: { read: "pending" }, steps: [{ push: closedRecord }, { status: false }] }).then((snaps) => [snaps[1], snaps[2]]);
  expect(connected.app.querySelector("#now .since").className).toBe("fact since closed");
  expect(lost.app.querySelector("#now .since").textContent).toContain("Reconnecting. Showing the last update.");
  const future = closing([...landed], [item("A", "merged")]);
  future.journal.push({ id: future.journal.length + 1, at: "2999-01-01T00:00:00Z", kind: "delivery.closed", lane: null, subject: "A", data: {} });
  // Ahead of the clock it has no "ago"; its total is still the record's own, between two times it holds.
  expect((await first(future)).querySelector("#now .since .fact-value").textContent).toMatch(/^took \d+ days$/);
  // A journal that no longer holds its first entry has no honest total, only when it closed.
  const trimmed = closing([...landed, close], [item("A", "merged")]);
  trimmed.journal = trimmed.journal.slice(1);
  expect((await first(trimmed)).querySelector("#now .since .fact-value").textContent).toMatch(/^\d+ hours ago$/);
  const timeless = closing([...landed], [item("A", "merged")]);
  timeless.journal.push({ id: timeless.journal.length + 1, at: null, kind: "delivery.closed", lane: null, subject: "A", data: {} });
  expect((await first(timeless)).querySelector("#now .since").textContent).toBe("ClosedNothing more will land");
});

test("a closed delivery's bar, dots, stops, legend and attention all agree with its count", async () => {
  const close = [40, "delivery.closed", "A"];
  const landed = [[10, "approve", "A"], [11, "candidate.handed", "A"], [12, "candidate.merged", "A"]];
  const document = record({ queue: [item("A", "merged"), item("B", "checking"), item("C", "queued", { pending: true, leadInputs: ["key"] }), item("D", "stopped")],
    journal: journal([...landed, close]) });
  document.state.planned = [{ subject: "E", stage: "building" }];
  document.state.finish = [];
  document.estimates = { C: { position: 1, expectedStart: minute(99) } };
  document.state.meta = { ...document.state.meta, sources: { tracker: { status: "stale", reason: "gone" } }, hold: { reason: "paused" } };
  document.journal.push({ id: document.journal.length + 1, at: minute(30), kind: "base.broken", lane: null, subject: null, data: { source: "queue", detail: "Main is red" } }, { ...document.journal.find((entry) => entry.kind === "delivery.closed"), id: document.journal.length + 2, at: minute(41) });
  const plan = planFor(["A", "B", "C", "D", "E", "F"].map((subject) => unit(subject)), { finish: [] });
  const [shown, stop] = await open(render(document, plan), { steps: [{ click: ':is(.stop-btn, .mg-tick)[data-subject="C"]' }] });
  const app = shown.app;
  expect(app.querySelector("#now .now-sentence").textContent).toBe("Closed Oct 30: 1 of 6 stories landed.");
  expect(Math.round(parseFloat(app.querySelector("#now .journey .done").style.width))).toBe(17);
  expect([...app.querySelectorAll("#left .dots i")].map((dot) => dot.className).filter((name) => name === "open")).toHaveLength(5);
  expect(app.querySelector("#left .left-number").textContent).toBe("5pieces not landed");
  // Each open story keeps its stop; A landed, so its row folds it, and it is a tick on the line like every story.
  for (const subject of ["B", "C", "D", "E"]) {
    const button = app.querySelector(`#line .stop-btn[data-subject="${subject}"]`);
    expect([subject, button.className.trim(), button.getAttribute("aria-label").endsWith(", Not landed")]).toEqual([subject, "stop-btn unlanded", true]);
    const tick = app.querySelector(`.mg-tick[data-subject="${subject}"]`);
    expect([subject, tick.getAttribute("data-state"), tick.getAttribute("aria-label").endsWith(`, ${subject}, Not landed`)]).toEqual([subject, "unlanded", true]);
  }
  expect(app.querySelector('#line .stop-btn[data-subject="A"]')).toBeNull();
  expect(app.querySelector('.mg-tick[data-subject="A"]').getAttribute("data-state")).toBe("landed");
  expect(app.querySelector(".stop-btn.now")).toBeNull();
  expect([...app.querySelectorAll(".line-legend span")].map((entry) => entry.textContent)).toEqual(["Landed", "Not landed"]);
  expect(stop.app.querySelector("#detail").textContent).not.toMatch(/Needs the lead first|Position 1 in line/);
  // What was true at the close stays, under words that don't ask for anything; a silent source and a hold don't.
  const attention = app.querySelector("#now .left-open");
  expect(attention.querySelector(".ah").textContent).toBe("Left open at close");
  expect([...attention.querySelectorAll(".a1")].map((row) => row.textContent).sort()).toEqual(["D was stopped", "The main line is broken"]);
  // The count keeps its number when the same closed record is pushed again.
  const again = await open(render(document, plan), { store: { read: "pending" }, steps: [{ push: document }, { push: document }] });
  expect(again[2].app.querySelector("#left .left-number").textContent).toBe("5pieces not landed");

  // A plan the page can't read is about the page today, not what the close left.
  const [missing] = await open(render(record({ queue: [item("A", "merged")], journal: journal([...landed, close]) }), undefined, { planBlock: { absent: "docs/plans/pay.md" } }));
  expect(missing.app.querySelector("#plan .plan-needs .ah").textContent).toBe("The plan needs attention");

  // Plan units with nothing on the line still show as dots, and The line doesn't promise any.
  const nothing = await first(record({ queue: [], journal: journal([close]) }), planFor([unit("A"), unit("B")], { finish: [] }));
  expect(nothing.querySelectorAll("#left .dots i.open")).toHaveLength(2);
  expect(nothing.querySelector("#line .waiting").textContent).toBe("No work reached the line.");

  // A piece the plan removed was no longer meant to land.
  const trimmed = await first(record({ queue: [item("A", "merged"), item("B", "queued")], journal: journal([...landed, close]) }),
    planFor([unit("A"), unit("B", { removed: true })], { finish: [] }));
  expect(trimmed.querySelector("#now .now-sentence").textContent).toBe("Delivered Oct 30: 1 story landed.");
  expect(trimmed.querySelectorAll("#left .dots i")).toHaveLength(1);
  expect(trimmed.querySelector("#left .title").textContent).toBe("Nothing left to land.");

  // Its merge doesn't push the bar past the end, and a delivery of only removed pieces doesn't deny the stops it draws.
  const overrun = await first(record({ queue: [item("A", "merged"), item("B", "merged")], journal: journal([...landed, close]) }),
    planFor([unit("A"), unit("B", { removed: true })], { finish: [] }));
  expect(overrun.querySelector("#now .journey .done").style.width).toBe("100%");
  const onlyRemoved = await first(record({ queue: [item("B", "queued")], journal: journal([close]) }), planFor([unit("B", { removed: true })], { finish: [] }));
  expect(onlyRemoved.querySelector("#now .now-sentence").textContent).toBe("Closed Oct 30 with nothing left to land.");
  expect(onlyRemoved.querySelector("#left .title").textContent).toBe("Nothing left to land.");

  // A planned stop promises no review rounds to come.
  const planned = record({ queue: [], journal: journal([close]) });
  planned.state.planned = [{ subject: "E", stage: "building" }];
  const [, plannedStop] = await open(render(planned), { steps: [{ click: ':is(.stop-btn, .mg-tick)[data-subject="E"]' }] });
  expect(plannedStop.app.querySelector("#detail").textContent).not.toContain("No review rounds yet");
});

test("standing and stop wording hold without a merged proof, with a waiver beside an open proof, and for a removed unit", async () => {
  const landed = [[10, "approve", "A"], [11, "candidate.handed", "A"]];
  const noMerged = planFor([unit("A", { proofs: ["review", "handed"] }), unit("B", { proofs: ["review"] })], { kinds: RECORD_KINDS.filter((kind) => kind.id !== "merged"), finish: [] });
  const without = await first(record({ queue: [item("A", "queued")], journal: journal(landed) }), noMerged);
  const standing = (app, subject) => [...app.querySelectorAll("#plan .plan-all .plan-unit")]
    .find((entry) => entry.querySelector("[data-ticket]").getAttribute("data-ticket") === subject).querySelector(".pu-standing").textContent;
  expect(standing(without, "B")).toBe("1 proof left");

  const waived = proven(["A"], { kinds: [...RECORD_KINDS, APP_KIND], queue: [item("A", "queued")], extraSteps: [],
    evidence: { A: { app: { state: "waived", head: headOf("A"), reason: "No device." } } } });
  expect(standing(await first(waived.document, waived.plan), "A")).toBe("1 proof left");

  const removedPlan = planFor([unit("A", { removed: true })], { finish: [] });
  const [, removedStop] = await open(render(record({ queue: [item("A", "merged")], journal: journal([...landed, [12, "candidate.merged", "A"]]) }), removedPlan), { steps: [{ click: ':is(.stop-btn, .mg-tick)[data-subject="A"]' }] });
  expect(removedStop.app.querySelector("#detail .d-plan-row .pu-standing").textContent).toBe("Removed from the plan");
  expect(removedStop.app.querySelector("#detail .d-plan-row").className).toBe("d-plan-row removed");

  const settled = proven(["A", "B"], { kinds: [...RECORD_KINDS, APP_KIND], finish: [finishLine("checked", { criteria: "all", proofs: ["app"] }, { label: "Checked" })],
    evidence: { A: { app: { state: "waived", head: headOf("A"), reason: "No device." } }, B: { app: { state: "waived", head: headOf("B"), reason: "No device." } } } });
  settled.document.state.finish = [{ id: "checked", text: "Checked", met: false }];
  const allWaived = await first(settled.document, settled.plan);
  expect(outcomes(allWaived, ".pm-state")).toEqual(["Proof waived"]);
  expect(outcomes(allWaived, ".pm-count")).toEqual(["0 of 2 criteria proven, 2 by waiver"]);
  expect(outcomes(allWaived, ".pm-next")[0]).toContain("in-app check");
  expect(allWaived.querySelector("#left .plan-meter").textContent.includes("Ready to mark")).toBe(false);
});

test("a waived proof is settled on a meter, a removed unit owes nothing, and a full count not marked met says so", async () => {
  const { document, plan } = proven(["A", "B"], { kinds: [...RECORD_KINDS, APP_KIND], finish: [finishLine("checked", { criteria: "all", proofs: ["app"] }, { label: "Checked" })],
    evidence: { A: { app: { state: "waived", head: headOf("A"), reason: "no screen" } }, B: { app: { state: "done", head: headOf("B") } } } });
  document.state.finish = [{ id: "checked", text: "Checked", met: true }];
  const app = await first(document, plan);
  expect(outcomes(app, ".pm-state")).toEqual(["Marked complete with a waiver"]);
  expect(outcomes(app, ".pm-count")).toEqual(["1 of 2 criteria proven, 1 by waiver"]);
  const [, opened] = await open(render(document, plan), { steps: [{ click: "#left .pm-more" }] });
  expect(opened.app.querySelector("#left .pm-details").textContent).toContain("no screen");

  const removedPlan = planFor([unit("A"), unit("B", { removed: true })], { finish: [] });
  const removed = await first(record({ queue: [item("A", "merged")], journal: journal([[10, "approve", "A"], [11, "candidate.handed", "A"], [12, "candidate.merged", "A"]]) }), removedPlan);
  const row = [...removed.querySelectorAll("#plan .plan-all .plan-unit")].find((entry) => entry.querySelector("[data-ticket]").getAttribute("data-ticket") === "B");
  expect(row.querySelector(".plan-proof")).toBeNull();
  expect(row.querySelector(".pu-standing")).toBeNull();
});

test("plan text never becomes markup, and a ref becomes a link only through the configured link rule", async () => {
  const hostile = '</script><img src=x onerror=alert(1)> "quoted"';
  const subject = 'X"]</script><img src=x onerror=alert(2)>';
  const document = record({ queue: [item(subject, "queued")], journal: journal([[10, "approve", subject], [11, "candidate.handed", subject]]) });
  const plan = planFor([unit(subject, { criteria: [{ id: "x.1", text: hostile }], title: hostile })], {
    changes: [{ id: "c1", at: minute(30), kind: "changed", subjects: [subject], criteria: ["x.1"], by: "lead", why: hostile, title: hostile,
      before: hostile, after: `${hostile} now`, source: hostile, ref: "javascript:alert(3)" }] });
  const page = render(document, plan);
  expect(page).not.toContain("<img src=x");
  const snaps = await open(page, { rendered: page, steps: [{ toggle: '.plan-fold[data-fold="changes"]' }, { click: ".stop-btn" }, { click: "#detail .d-plan" }] });
  const app = snaps[1].app;
  expect(app.querySelectorAll("img, script")).toHaveLength(0);
  expect(app.querySelector(".plan-change .pc-title").textContent).toBe(hostile);
  expect(app.querySelector(".plan-change .pc-why").textContent).toContain(hostile);
  expect(app.querySelector(".plan-change .redline").textContent).toBe(`${hostile} now`);
  expect([...app.querySelectorAll(".plan-change .redline ins")].map((node) => node.textContent).join("")).toBe(" now");
  expect(app.querySelectorAll(".plan-change .redline del")).toHaveLength(0);
  expect(app.querySelector(".plan-change .pc-ref").textContent).toBe("javascript:alert(3)");
  expect(app.querySelectorAll("#plan a[href^='javascript'], #plan [onerror]")).toHaveLength(0);
  expect(app.querySelector(".plan-all .pu-criteria li").textContent).toBe(`${hostile} x.1`);
  // The unit is found by its subject through the page's own map, so the stop's link reaches it.
  expect(snaps[3].focused).toBe('plan-row:X"]</script><img src=x onerror=alert(2)>');
  // A ref the renderer linked, a change request on the record, opens as that link does on the line.
  const linked = record({ queue: [item("PAY-9", "queued", { changeRequest: "#77" })], journal: journal([[11, "candidate.handed", "PAY-9"]]) });
  const linkedPage = pageWithRuns(linked, {}, { config: { ...CONFIG, forges: [{ name: "Forge", repository: "acme/shop", pullUrl: "https://forge.example/{repository}/pull/{number}", commitUrl: "https://forge.example/{repository}/commit/{sha}" }] },
    plan: planFor([unit("PAY-9")], { changes: [{ id: "c1", at: minute(30), kind: "changed", subjects: ["PAY-9"], by: "lead", why: "Moved.", ref: "#77" }] }) });
  const [shown] = await open(linkedPage);
  expect(shown.app.querySelector(".plan-change .pc-why a").getAttribute("href")).toBe("https://forge.example/acme/shop/pull/77");
});

test("a close-out skipped under the posture says so, with its source and reason, and reads nothing like a pass", async () => {
  const { document, plan } = proven();
  const closeOut = { fullHealth: "skipped", posture: "focused", source: "origin/main", reason: "The <gate> is still being optimized." };
  const app = await first(document, { ...plan, closeOut });
  const line = app.querySelector("#plan .plan-close-out");
  expect(line.textContent).toContain("skipped");
  expect(line.textContent).toContain("focused");
  expect(line.textContent).toContain("origin/main");
  expect(line.textContent).toContain("The <gate> is still being optimized.");
  expect(/\bpass(ed|es)?\b/i.test(line.textContent)).toBe(false);
  expect(/\bdone\b/i.test(line.textContent)).toBe(false);
  const plain = await first(document, plan);
  expect(plain.querySelector("#plan .plan-close-out")).toBeNull();
});

test("a plan unit's review proof holds at the head the lead carried its evidence to, and only there", async () => {
  const folder = path.join(CORPUS, "plan-records");
  const handed = readJson(path.join(folder, "handed.json"));
  const kinds = [...RECORD_KINDS, APP_KIND];
  const reviewed = handed.state.queue.find((entry) => entry.subject === "native-sync").head;
  const next = headOf("native-sync", 7);
  // The lane handed the unit off again at a fixture commit after its last round.
  const moved = (carried) => {
    const document = structuredClone(handed);
    const entry = document.state.queue.find((item) => item.subject === "native-sync");
    entry.head = next;
    const last = document.journal[document.journal.length - 1];
    document.journal.push({ id: last.id + 1, at: last.at, kind: "candidate.handed", lane: entry.lane, subject: "native-sync", data: { head: entry.head, checks: [] } });
    if (carried) { document.reviewEvidence["native-sync"].carried = carried; }
    return document;
  };
  const plan = planFor([unit("journal-sync"), unit("native-sync")], { kinds });
  const carry = { from: reviewed, to: next, note: "The lead carried native-sync's review: only a fixture changed" };
  const review = async (document) => proofs(await first(document, plan), "native-sync");
  const approved = ["open: It still has to merge.", "todo: In-app check is still to do.", "done: Done: review, handed off"];
  const stale = ["stale stuck: Its approval is for an earlier commit.", "open: It still has to merge.", "todo: In-app check is still to do.", "done: Done: handed off"];
  expect(await review(moved(carry))).toEqual(approved);
  expect(await review(moved(null))).toEqual(stale);
  expect(await review(moved({ ...carry, to: headOf("native-sync", 8) }))).toEqual(stale);
});

// The paged line map turns pages with the Left and Right arrow keys; [ and ] no longer do. The arrows do nothing while
// the reader types, holds a modifier, has the launcher open, or is in a control that uses them itself.
test("the Left and Right arrows turn the chapter pages, and nothing else does or is told to", async () => {
  const { document, plan } = recordOnlyDelivery();
  const seen = [];
  const press = (key, options = {}) => ({ run: (window) => {
    const target = options.on ? options.on(window) : window.document.body;
    const event = new window.KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...options.init });
    target.dispatchEvent(event);
    prevented.push([options.label ?? key, event.defaultPrevented]);
  } });
  const prevented = [];
  const page = (label) => ({ run: (window) => { seen.push([label, window.location.hash, window.document.querySelector(".chapter:not([hidden])")?.id]); } });
  const scroller = (window) => {
    const box = window.document.querySelector(".lines");
    Object.defineProperty(box, "scrollWidth", { configurable: true, get: () => 900 });
    Object.defineProperty(box, "clientWidth", { configurable: true, get: () => 300 });
    box.tabIndex = 0;
    return box;
  };
  // A line that fits its width scrolls nowhere, so it leaves the arrows to the page.
  const fitting = (window) => window.document.querySelector(".lines");
  const editable = (window) => {
    const node = window.document.createElement("div");
    Object.defineProperty(node, "isContentEditable", { configurable: true, get: () => true });
    window.document.body.appendChild(node);
    return node;
  };
  const input = (window) => { const field = window.document.createElement("input"); window.document.body.appendChild(field); return field; };
  await open(render(document, plan), { steps: [
    page("start"),
    press("ArrowRight", { label: "right" }), { wait: 20 }, page("right"),
    press("ArrowRight", { label: "right again" }), { wait: 20 }, page("right again"),
    press("ArrowLeft"), { wait: 20 }, page("left"),
    press("]"), { wait: 20 }, page("bracket"),
    press("ArrowRight", { init: { shiftKey: true }, label: "shift" }), { wait: 20 }, page("shift"),
    press("ArrowRight", { init: { metaKey: true } }), { wait: 20 }, page("meta"),
    press("ArrowRight", { on: input }), { wait: 20 }, page("typing"),
    press("ArrowRight", { on: (window) => window.document.querySelector(".chapter-tab-list") }), { wait: 20 }, page("tab list"),
    press("ArrowRight", { on: editable, label: "editable" }), { wait: 20 }, page("editable"),
    press("ArrowRight", { on: scroller, label: "scroller" }), { wait: 20 }, page("sideways scroller"),
    press("ArrowLeft", { on: (window) => { const box = window.document.querySelector(".lines"); delete box.scrollWidth; delete box.clientWidth; return box; }, label: "fitting line" }),
    { wait: 20 }, page("fitting line"),
    press("ArrowRight", { label: "before malformed" }), { wait: 20 }, page("before malformed"),
    // An address whose hash holds a malformed escape opens the first page instead of stopping the router.
    { run: (window) => { window.location.hash = "%"; } },
    { wait: 20 }, page("malformed hash"),
    { run: (window) => { seen.push(["hint", window.document.querySelector(".chapter-tab-hint").textContent]); } },
    press("k", { init: { metaKey: true, ctrlKey: true } }), { wait: 20 },
    { run: (window) => { seen.push(["launcher", window.document.documentElement.classList.contains("launcher-open")]); } },
    press("ArrowRight"), { wait: 20 }, page("launcher open"),
  ] });
  const [start, right, again, left] = seen;
  expect([start[2], right[2], again[2], left[2]]).toEqual(["now", "line", "who", "line"]);
  expect(right[1]).toBe("#line");
  // Nothing else turns a page.
  for (const label of ["bracket", "shift", "meta", "typing", "tab list", "editable", "sideways scroller"]) {
    expect([label, seen.find((entry) => entry[0] === label)[2]]).toEqual([label, "line"]);
  }
  // A line that fits its width owns no arrows: Left turns back from line to now.
  expect(seen.find((entry) => entry[0] === "fitting line")[2]).toBe("now");
  expect(seen.find((entry) => entry[0] === "before malformed")[2]).toBe("line");
  expect(seen.find((entry) => entry[0] === "malformed hash")[2]).toBe("now");
  // A turning arrow is the page's alone, so the browser doesn't scroll as well; a guarded one is left to the browser.
  expect(prevented.filter(([label]) => ["right", "right again", "shift", "scroller", "fitting line"].includes(label))).toEqual(
    [["right", true], ["right again", true], ["shift", false], ["scroller", false], ["fitting line", true]]);
  expect(seen.find((entry) => entry[0] === "launcher")[1]).toBe(true);
  expect(seen.find((entry) => entry[0] === "launcher open")[2]).toBe("now");
  // The chapter tab names the arrows, and no page text names the brackets.
  expect(seen.find((entry) => entry[0] === "hint")[1]).toBe("← → step between pages");
  const source = readFileSync(path.join(ROOT, "skills", "delivery-views", "assets", "line-map.js"), "utf8");
  expect(source.includes("<kbd>[</kbd>")).toBe(false);
});

test("a decision that supersedes plan text marks the story's row and the finish line, and lists every heading with what changed", async () => {
  const { document, plan } = recordOnlyDelivery();
  const decided = (id, supersedes) => ({ id, at: minute(30 + id), kind: "decision.recorded", lane: null, subject: null,
    data: { text: "Replace the audit", why: "The release check covers it.", supersedes } });
  // A story's heading as "KEY. Title", as "S2 (KEY). Title", or as its bare key.
  document.journal.push(decided(40, ["PAY-4. Payment audit", "Finish line", "Design"]), decided(41, ["Design", "Risks"]),
    decided(42, ["S2 (PAY-2). Receipt email", "PAY-3"]));
  const app = await first(document, plan);
  const MARK = "Superseded · Oct 30 · what changed";
  const marks = [...app.querySelectorAll("#plan .plan-all .plan-unit")].map((row) =>
    [row.querySelector("[data-ticket]").getAttribute("data-ticket"), row.querySelector(".pu-superseded")?.textContent ?? null]);
  expect(marks).toEqual([["PAY-1", null], ["PAY-2", MARK], ["PAY-3", MARK], ["PAY-4", MARK]]);
  expect([...app.querySelectorAll("#left .pm-superseded")].map((node) => node.textContent)).toEqual([MARK]);
  expect([...app.querySelectorAll("#plan .plan-changed summary .dc-name")].map((node) => node.textContent))
    .toEqual(["PAY-4. Payment audit", "Finish line", "Design", "Risks", "S2 (PAY-2). Receipt email", "PAY-3"]);
  expect(app.textContent).not.toContain("Superseded by decision");
  // Without a decision that supersedes anything, nothing is marked.
  const plain = await first(recordOnlyDelivery().document, plan);
  expect(plain.querySelectorAll(".pu-superseded, .pm-superseded, .plan-changed").length).toBe(0);
});
