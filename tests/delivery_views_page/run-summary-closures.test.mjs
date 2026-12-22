// A round's confirmed notes: each leads with what its lens found and how serious it was, from the round that raised
// it, and folds its fix beneath; a lens whose notes were all fixed is one line; any other ending stays in sight; and the
// round's sentence counts every ending. Storage starts as the page leaves it.
import { test } from "node:test";

import { readFileSync } from "node:fs";
import path from "node:path";

import { ROOT, block, embedded, expect, openPage, pageWithRuns } from "./support.mjs";

const A = "a".repeat(40), B = "b".repeat(40);
const TESTING = "lens.adversarial-testing", CORRECTNESS = "lens.outcome-correctness";

/** One lens's result for a round: what it raised, and what it settled of the round before. */
function entry(lens, round, candidate, findings, resolved) {
  return { lens, state: "obtained", binding: { subjectRef: "WORK-1", candidateRef: candidate, round }, result: {
    schemaVersion: "review-lens-result/1", lensId: lens, subjectRef: "WORK-1", candidateRef: candidate, round, evidence: { observed: true },
    outcome: findings.length ? "changes-requested" : "aligned", findings, resolvedFindings: resolved } };
}
const finding = (id, severity, summary) => ({ id, severity, summary, state: "open" });
const closure = (id, state, resolution, extra = {}) => ({ id, state, resolution, ...(state === "closed" ? { fixCommit: B } : {}), ...extra });
// A summary at the renderer's cap was cut there, so it takes no full stop; one a character shorter is whole, and does.
const CUT = "x".repeat(280), NEAR = "y".repeat(279);

/** Round 1 raises three Testing notes and four Correctness ones; round 2 fixes every Testing note, and of Correctness's
 * fixes one, withdraws two and defers one with its follow-up. */
function document() {
  const one = { round: 1, outcome: "unresolved", entries: [
    entry(TESTING, 1, A, [finding("T1", "P1", "A retry after a timeout charges twice"), finding("T2", "P2", NEAR),
      finding("T3", "P3", "The log line repeats the order id.")], []),
    entry(CORRECTNESS, 1, A, [finding("C1", "P1", "The receipt keeps the first total."), finding("C2", "P2", "The banner hides the error."),
      finding("C3", "P3", "The empty state says nothing"), finding("C4", "P2", CUT)], [])] };
  const two = { round: 2, outcome: "aligned", entries: [
    entry(TESTING, 2, B, [], [closure("T1", "closed", "Adopted as written. A case now times out the first attempt and asserts one charge."),
      closure("T2", "closed", "test_dropped_attempt covers it."), closure("T3", "closed", "The id is logged once.")]),
    entry(CORRECTNESS, 2, B, [], [closure("C1", "closed", "The receipt reads the last attempt."),
      closure("C2", "withdrawn", "The banner was never shown on error."), closure("C3", "withdrawn", "The empty state was dropped."),
      closure("C4", "deferred", "The copy waits for the writer.", { deferredIssue: "SHOP-12" })])] };
  return { state: { lanes: [], queue: [{ subject: "WORK-1", title: "Work", stage: "merged", head: B, runId: null }] }, journal: [],
    reviewEvidence: { "WORK-1": { candidateRef: B, digest: "d".repeat(64), outcomes: [one, two] } } };
}
const config = { spec: "delivery-views-config/1", forges: [{ name: "GitHub", repository: "acme/shop",
  pullUrl: "https://github.com/{repository}/pull/{number}", commitUrl: "https://github.com/{repository}/commit/{sha}" }],
  lenses: { [TESTING]: { name: "Testing" }, [CORRECTNESS]: { name: "Correctness" } } };
const page = pageWithRuns(document(), {}, { config });
/** The same page with a finding gone from the round that raised it, as when that round's list was clipped. */
function without(id) {
  const reviews = block(page, "delivery-reviews");
  for (const summary of Object.values(reviews)) {
    for (const round of summary.roundDetail ?? []) round.raised = (round.raised ?? []).filter((entry) => entry.id !== id);
  }
  return page.replace(/(<script type="application\/json" id="delivery-reviews">)[^<]*(<\/script>)/, (_, open, close) => open + embedded(reviews) + close);
}
const groups = (app) => [...app.querySelectorAll(".run-card .run-closure-reviewer")];
const row = (fold) => ({ summary: fold.querySelector("summary .run-finding-text").textContent,
  priority: fold.querySelector("summary .run-closure-sev")?.textContent ?? null, ending: fold.querySelector("summary .run-fate").textContent });
const rows = (scope) => [...scope.querySelectorAll(".run-closures")].map(row);

test("the sentence counts every ending, naming the fixes' commit, and each confirmed note leads with what was found", async () => {
  const [shown] = await openPage(page);
  const app = shown.app;
  expect(app.querySelector(".run-card .run-settled").textContent).toBe("This round confirmed 7 earlier notes: 4 fixed in bbbbbbb, 2 withdrawn, 1 deferred.");
  expect(app.querySelector(".run-card .run-settled a.run-commit").getAttribute("href")).toBe("https://github.com/acme/shop/commit/" + B);
  const [testing, correctness] = groups(app);
  // Correctness has endings other than fixed: those notes are in sight under the lens, each ending named, and the
  // fixed one folds beneath a count of its own. A summary cut at the renderer's cap gets no full stop.
  expect(correctness.querySelector(".run-lens-name").textContent).toBe("Correctness");
  expect([...correctness.querySelectorAll(":scope > .run-findings .run-closures")].map(row)).toEqual([
    { summary: "The banner hides the error.", priority: "moderate", ending: "withdrawn" },
    { summary: "The empty state says nothing.", priority: "minor", ending: "withdrawn" },
    { summary: CUT, priority: "moderate", ending: "deferred" }]);
  const folded = correctness.querySelector(":scope > .run-closure-lens");
  expect(folded.hasAttribute("open")).toBe(false);
  expect(folded.querySelector("summary").textContent).toBe("1 fixed");
  expect(rows(folded)).toEqual([{ summary: "The receipt keeps the first total.", priority: "serious", ending: "fixed" }]);
  // Testing's notes were all fixed: one closed line, the lens and its count, and the findings beneath it worded as
  // raised, a full stop added where the summary had none.
  const whole = testing.querySelector(".run-closure-lens");
  expect(whole.hasAttribute("open")).toBe(false);
  expect(whole.querySelector(":scope > summary").textContent).toBe("Testing · 3 fixed");
  expect(testing.querySelector(":scope > .run-findings")).toBeNull();
  expect(rows(whole)).toEqual([{ summary: "A retry after a timeout charges twice.", priority: "serious", ending: "fixed" },
    { summary: NEAR + ".", priority: "moderate", ending: "fixed" },
    { summary: "The log line repeats the order id.", priority: "minor", ending: "fixed" }]);
  // Nothing beneath a row shows until it is opened: every row starts closed.
  expect([...app.querySelectorAll(".run-card .run-closures")].map((fold) => fold.hasAttribute("open"))).toEqual(Array(7).fill(false));
});

test("round 1's raised rows keep the same rule for a summary at the cap and one just below it", async () => {
  const [, first] = await openPage(page, { steps: [{ click: ".run-pick", index: 0 }] });
  const raised = [...first.app.querySelectorAll(".run-card li.run-finding .run-finding-text")].map((text) => text.textContent);
  expect(raised.filter((text) => text.startsWith("x") || text.startsWith("y"))).toEqual([NEAR + ".", CUT]);
});

test("opened, a confirmed note shows its fix on a sheet of its own: how it ended and its commit, then its resolution", async () => {
  const [, , opened] = await openPage(page, { steps: [{ click: ".run-closure-lens > summary", index: 0 }, { click: ".run-closures > summary", index: 0 }] });
  const testing = groups(opened.app)[0];
  expect(testing.querySelector(".run-closure-lens").hasAttribute("open")).toBe(true);
  const first = testing.querySelector(".run-closures");
  expect(first.hasAttribute("open")).toBe(true);
  // Beneath the finding, one sheet: the note's id is not repeated, since the finding it was raised as is known.
  expect([...first.children].slice(1).map((part) => part.className)).toEqual(["run-closure-fix"]);
  const fix = first.querySelector(".run-closure-fix");
  // A short opening verdict joins the head beside the commit, and the resolution goes on from what changed.
  expect([...fix.children].map((part) => [part.className, part.textContent])).toEqual([
    ["run-closure-evidence", "Fixed in bbbbbbbAdopted as written"],
    ["run-closure-resolution", "A case now times out the first attempt and asserts one charge."]]);
  expect(fix.querySelector(".run-closure-evidence .run-closure-verdict").textContent).toBe("Adopted as written");
  expect(fix.querySelector(".run-closure-evidence a").getAttribute("href")).toBe("https://github.com/acme/shop/commit/" + B);
  // A note whose ending wasn't a fix names no fix commit, and a one-sentence resolution has no verdict to lift; a
  // deferred one names its follow-up.
  const [withdrawn, , deferred] = groups(opened.app)[1].querySelectorAll(":scope > .run-findings .run-closures");
  expect([...withdrawn.children].slice(1).map((part) => part.className)).toEqual(["run-closure-fix"]);
  expect([...withdrawn.querySelector(".run-closure-fix").children].map((part) => [part.className, part.textContent])).toEqual([
    ["run-closure-evidence", "Withdrawn"], ["run-closure-resolution", "The banner was never shown on error."]]);
  expect(withdrawn.querySelector(".run-closure-evidence a")).toBeNull();
  expect([...deferred.querySelector(".run-closure-fix").children].map((part) => [part.className, part.textContent])).toEqual([
    ["run-closure-evidence", "Deferred"], ["run-closure-resolution", "The copy waits for the writer."], ["run-followup", "\u21b3 SHOP-12"]]);
});

test("a note whose finding isn't on the page leads with its resolution and opens on its id, as before", async () => {
  const [shown] = await openPage(without("C1"));
  const folded = groups(shown.app)[1].querySelector(":scope > .run-closure-lens");
  expect(rows(folded)).toEqual([{ summary: "The receipt reads the last attempt.", priority: null, ending: "fixed" }]);
  expect([...folded.querySelector(".run-closures").children].slice(1).map((part) => [part.className, part.textContent])).toEqual([["run-closure", "C1"]]);
  // The others still lead with their findings.
  expect(rows(groups(shown.app)[0])[0].summary).toBe("A retry after a timeout charges twice.");
});

test("each lens's fold and each note's keep their open state through a redraw", async () => {
  const [, , , pushed] = await openPage(page, { steps: [{ click: ".run-closure-lens > summary", index: 0 }, { click: ".run-closures > summary", index: 1 },
    { push: document() }] });
  const [testing, correctness] = groups(pushed.app);
  expect(testing.querySelector(".run-closure-lens").hasAttribute("open")).toBe(true);
  expect([...testing.querySelectorAll(".run-closures")].map((fold) => fold.hasAttribute("open"))).toEqual([false, true, false]);
  expect(correctness.querySelector(".run-closure-lens").hasAttribute("open")).toBe(false);
});

/** A run of four rounds: R1 raised in round 1, raised again reworded in round 2 and fixed in round 3; S1 raised in
 * round 1 and fixed in round 4, which raises R1 again in other words; W1 raised in round 3 and still open. */
function rounds() {
  const C = "c".repeat(40), D = "d".repeat(40);
  const outcomes = [
    { round: 1, outcome: "unresolved", entries: [entry(TESTING, 1, A, [finding("R1", "P2", "First wording."), finding("S1", "P3", "The second note.")], [])] },
    { round: 2, outcome: "unresolved", entries: [entry(TESTING, 2, B, [finding("R1", "P1", "Second wording.")], [])] },
    { round: 3, outcome: "unresolved", entries: [entry(TESTING, 3, C, [finding("W1", "P2", "A note later withdrawn.")],
      [closure("R1", "closed", "Fixed for good.", { fixCommit: C })])] },
    { round: 4, outcome: "unresolved", entries: [entry(TESTING, 4, D, [finding("R1", "P0", "A later round's wording.")],
      [closure("S1", "closed", "Fixed too.", { fixCommit: D })])] },
  ];
  return { state: { lanes: [], queue: [{ subject: "WORK-1", title: "Work", stage: "merged", head: D, runId: null }] }, journal: [],
    reviewEvidence: { "WORK-1": { candidateRef: D, digest: "e".repeat(64), outcomes } } };
}

test("a confirmed note leads with the latest earlier round's wording, and each card keeps its own lens fold", async () => {
  const run = pageWithRuns(rounds(), {}, { config });
  const [latest, opened, third] = await openPage(run, { steps: [{ click: ".run-closure-lens > summary" }, { click: ".run-pick", index: 2 }] });
  // Round 4 confirms S1, raised in round 1.
  expect(rows(latest.app.querySelector(".run-card"))).toEqual([{ summary: "The second note.", priority: "minor", ending: "fixed" }]);
  expect(opened.app.querySelector(".run-card .run-closure-lens").hasAttribute("open")).toBe(true);
  // Round 3 confirms R1 as round 2 last worded it, not round 1 nor round 4; its Testing fold is its own, closed though
  // round 4's is open.
  const card = third.app.querySelector(".run-card");
  expect(card.querySelector(".run-card-head b").textContent).toBe("Round 3");
  expect(rows(card)).toEqual([{ summary: "Second wording.", priority: "serious", ending: "fixed" }]);
  expect(card.querySelector(".run-closure-lens").hasAttribute("open")).toBe(false);
});

test("a round and a lens that fixed nothing say no fixed count and draw no fixed fold", async () => {
  const doc = rounds();
  const outcomes = doc.reviewEvidence["WORK-1"].outcomes;
  outcomes[3].entries[0].result.resolvedFindings = [closure("W1", "withdrawn", "Not a problem after all.")];
  outcomes[2].entries[0].result.resolvedFindings = [closure("R1", "closed", "Fixed for good.", { fixCommit: "c".repeat(40) }),
    closure("S1", "closed", "Fixed early.", { fixCommit: "c".repeat(40) })];
  const [shown] = await openPage(pageWithRuns(doc, {}, { config }));
  const card = shown.app.querySelector(".run-card");
  expect(card.querySelector(".run-settled").textContent).toBe("This round confirmed 1 earlier note: 1 withdrawn.");
  const [testing] = groups(shown.app);
  expect(testing.querySelector(".run-closure-lens")).toBeNull();
  expect([...testing.querySelectorAll(":scope > .run-findings .run-closures")].map(row)).toEqual([
    { summary: "A note later withdrawn.", priority: "moderate", ending: "withdrawn" }]);
});

test("a round's findings may shrink inside its card, and a finding's code and file references wrap anywhere", () => {
  // hosted/delivery-viewer/test/browser/run-summary-layout.spec.ts measures the card in a browser; these are its rules.
  const css = readFileSync(path.join(ROOT, "skills", "delivery-views", "assets", "run-summary.css"), "utf8").replace(/\s+/g, " ");
  expect(css).toContain(".run-findings > li, .run-closures, .run-closures > summary .run-finding-text { min-width: 0; }");
  expect(css).toContain(".run-findings .prose-code, .run-findings .prose-ref { overflow-wrap: anywhere; white-space: normal; }");
});

/** WORK-1 with round 1 raising one Testing finding per closure at A, and round 2 settling each at B. */
function settledAtB(closures) {
  const raised = closures.map((note) => finding(note.id, "P2", "Found " + note.id + "."));
  const one = { round: 1, outcome: "unresolved", entries: [entry(TESTING, 1, A, raised, [])] };
  const two = { round: 2, outcome: "aligned", entries: [entry(TESTING, 2, B, [], closures)] };
  return { state: { lanes: [], queue: [{ subject: "WORK-1", title: "Work", stage: "merged", head: B, runId: null }] }, journal: [],
    reviewEvidence: { "WORK-1": { candidateRef: B, digest: "d".repeat(64), outcomes: [one, two] } } };
}
/** Each settled note of the only lens, opened: its fix's sheet. */
async function opened(page, count) {
  const steps = [{ click: ".run-closure-lens > summary", index: 0 }];
  for (let index = 0; index < count; index += 1) steps.push({ click: ".run-closures > summary", index });
  const snapshots = await openPage(page, { steps });
  return [...snapshots[snapshots.length - 1].app.querySelectorAll(".run-closures .run-closure-fix")];
}

test("a fix's file reference opens the address the record's links.files gives at the fix's own commit", async () => {
  const filed = { ...config, forges: [{ ...config.forges[0], fileUrl: "https://github.com/{repository}/blob/{sha}/{path}#L{line}" }] };
  // The fix's commit is neither round's candidate: A raised the note and B settled it.
  const C = "c".repeat(40);
  const page = pageWithRuns(settledAtB([closure("F1", "closed", "The total reads the last attempt (src/app/main.py:3, gone.py:1).",
    { fixCommit: C })]), {}, { config: filed });
  // The renderer resolves a reference against a repository's commits, which this page has none of: its links.files is
  // what it would give, a reference keyed by the commit its words were written about, so each round's candidate gives a decoy.
  const links = block(page, "delivery-links");
  const at = (sha) => "https://github.com/acme/shop/blob/" + sha + "/src/app/main.py#L3";
  const atFix = at(C);
  links.files = Object.fromEntries([C, A, B].map((sha) => [sha + " src/app/main.py:3", at(sha)]));
  const linked = page.replace(/(<script type="application\/json" id="delivery-links">)[^<]*(<\/script>)/, (_, open, close) => open + embedded(links) + close);
  const [fix] = await opened(linked, 1);
  const refs = [...fix.querySelectorAll(".run-closure-resolution .prose-ref")];
  expect(refs.map((ref) => [ref.tagName, ref.textContent, ref.getAttribute("href")])).toEqual([
    ["A", "src/app/main.py:3", atFix], ["SPAN", "gone.py:1", null]]);
  // Without the record's files the reference stays words.
  const [plain] = await opened(page, 1);
  expect([...plain.querySelectorAll(".run-closure-resolution .prose-ref")].map((ref) => ref.tagName)).toEqual(["SPAN", "SPAN"]);
});

test("an opening sentence of 40 characters lifts as the fix's verdict, and one of 41 stays in the resolution", async () => {
  const forty = "Adopted " + "x".repeat(32), fortyOne = "Adopted " + "x".repeat(33);
  expect([forty.length, fortyOne.length]).toEqual([40, 41]);
  const sheets = await opened(pageWithRuns(settledAtB([closure("V1", "closed", forty + ". The case now passes."),
    closure("V2", "closed", fortyOne + ". The case now passes.")]), {}, { config }), 2);
  expect(sheets.map((fix) => [fix.querySelector(".run-closure-verdict")?.textContent ?? null,
    fix.querySelector(".run-closure-resolution").textContent])).toEqual([
    [forty, "The case now passes."], [null, fortyOne + ". The case now passes."]]);
});
