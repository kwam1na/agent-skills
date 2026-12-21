// What a failed check found, as the line map draws it: from the record's fields alone, never worded from an id.
import { test } from "node:test";

import { REPLAYED_RUNS, expect, openPage, pageWithRuns } from "./support.mjs";
import { item, journal, minute, record } from "./plan-fixtures.mjs";

const NOW = "2026-10-30T12:00:00Z";
const CONFIG = { spec: "delivery-views-config/1", runs: REPLAYED_RUNS };

// A check whose JUnit report was read, and one with no report, which keeps its failure pattern's ids.
const FOUND = {
  failures: [
    { id: "src/sum.test.ts.sum > handles negative numbers", title: "sum > handles negative numbers",
      where: { file: "src/sum.test.ts", line: 8 }, message: "expected -2 to be -3", cases: ["minus", "both"], moreCases: 2,
      rerun: "npx vitest run src/sum.test.ts -t 'sum > handles negative numbers'" },
    { id: "tests.test_sum.test_rounds" },
  ],
  more: 3,
  totals: { ran: 340, failed: 5, skipped: 2 },
};
const REPORTED = { id: "suite", state: "failed", failures: FOUND.failures.map((failure) => failure.id), found: FOUND, log: "logs/suite.log" };
const PLAIN = { id: "plain", state: "failed", failures: ["tests.a.B.test_snake_case"], log: "logs/plain.log" };
const UNREAD = { id: "lint", state: "timed_out", failures: ["pattern-one"], found: { failures: [], unread: "the check wrote no reports/lint.xml" },
  log: "logs/lint.log" };

function open(document, steps = []) {
  return openPage(pageWithRuns(document, {}, { config: CONFIG }), { now: NOW, store: false, steps });
}

function rows(scope) {
  return [...scope.querySelectorAll(".cf-row")].map((row) => ({
    title: row.querySelector(".cf-title")?.textContent, where: row.querySelector(".cf-where")?.textContent ?? null,
    message: row.querySelector(".cf-msg")?.textContent ?? null, cases: row.querySelector(".cf-cases")?.textContent ?? null,
    id: row.querySelector(".cf-id")?.textContent, rerun: row.querySelector(".cf-rerun")?.textContent ?? null,
  }));
}

test("a stopped piece shows each failure its check's report found, with its totals and its id and rerun to copy", async () => {
  const document = record({ queue: [item("A", "stopped", { checks: [REPORTED, PLAIN, UNREAD] })],
    journal: journal([[10, "candidate.handed", "A"], [11, "candidate.stopped", "A"]]) });
  const copied = [];
  const [, shown] = await open(document, [
    { click: ':is(.stop-btn, .mg-tick)[data-subject="A"]' },
    { run: (window) => Object.defineProperty(window.navigator, "clipboard", { configurable: true,
      value: { writeText: (value) => { copied.push(value); return Promise.resolve(); } } }) },
    { click: "#detail .cf-row .cf-copy", index: 1 },
  ]);
  const detail = shown.app.querySelector("#detail");
  // The totals sit on the check's own line; a check without a report reads exactly as it always has.
  expect([...detail.querySelectorAll(".d3")].map((line) => line.textContent)).toEqual([
    "suite failed: 5 of 340 failed, 2 skipped", "plain failed: tests.a.B.test_snake_case", "lint timed out: pattern-one"]);
  expect(rows(detail)).toEqual([
    { title: "sum > handles negative numbers", where: "src/sum.test.ts:8", message: "expected -2 to be -3",
      cases: "Failed cases: minus, both and 2 more", id: "src/sum.test.ts.sum > handles negative numbers",
      rerun: "npx vitest run src/sum.test.ts -t 'sum > handles negative numbers'" },
    // A failure the reader gave no title is shown by its id, verbatim: nothing on the page splits it into words.
    { title: "tests.test_sum.test_rounds", where: null, message: null, cases: null, id: "tests.test_sum.test_rounds", rerun: null },
  ]);
  expect(detail.querySelector(".cf-more")?.textContent).toBe("and 3 more");
  expect(detail.querySelector(".cf-unread")?.textContent).toBe("Its report could not be read: the check wrote no reports/lint.xml");
  // The plain check's id is printed as recorded and nowhere split.
  expect(detail.textContent).toContain("tests.a.B.test_snake_case");
  expect(detail.textContent.includes("Snake case")).toBe(false);
  expect([...detail.querySelectorAll(".cf-copy")].map((button) => [button.textContent, button.getAttribute("title")])).toEqual([
    ["Copy id", "src/sum.test.ts.sum > handles negative numbers"],
    ["Copy rerun", "npx vitest run src/sum.test.ts -t 'sum > handles negative numbers'"],
    ["Copy id", "tests.test_sum.test_rounds"]]);
  // The control copies its own value.
  expect(copied).toEqual(["npx vitest run src/sum.test.ts -t 'sum > handles negative numbers'"]);
});

test("the checking panel lists a failed check's found rows in place of its ids, and keeps the ids of a check without", async () => {
  const steps = [{ label: "suite", state: "failed", startedAt: minute(1), finishedAt: minute(3) },
    { label: "plain", state: "failed", startedAt: minute(1), finishedAt: minute(2) }];
  const document = record({ queue: [item("A", "checking", { checks: [REPORTED, PLAIN] })],
    journal: journal([[0, "candidate.handed", "A"]]),
    meta: { checking: { now: { subject: "A", title: "Work A", startedAt: minute(1), steps } } } });
  const [first] = await open(document);
  const failed = [...first.app.querySelectorAll(".checking .ck-fails > li")];
  expect(failed.map((entry) => entry.getAttribute("data-check"))).toEqual(["suite", "plain"]);
  expect(failed[0].querySelector(".ck-totals")?.textContent).toBe("5 of 340 failed, 2 skipped");
  expect(failed[0].querySelector(".ck-tests")).toBeNull();
  expect(rows(failed[0]).map((row) => row.title)).toEqual(["sum > handles negative numbers", "tests.test_sum.test_rounds"]);
  expect(failed[1].querySelector(".ck-tests")?.textContent).toBe("Failing: tests.a.B.test_snake_case");
  expect(failed[1].querySelector(".cf")).toBeNull();
  expect(failed[1].querySelector(".ck-log")?.textContent).toBe("Log: logs/plain.log");
});

// A check that failed only on tests the lead declared the main line known to fail: failed on the record, with its repair.
const KNOWN = { id: "known", state: "failed", failures: ["tests.test_known"], known: "FIX-1", log: "logs/known.log" };

test("a stopped piece words an excused check as a known failure on the main line with its repair, in light and dark", async () => {
  const document = record({ queue: [item("A", "stopped", { checks: [KNOWN, PLAIN] })],
    journal: journal([[10, "candidate.handed", "A"], [11, "candidate.stopped", "A"]]) });
  for (const theme of [[], [{ click: '[data-theme-pick="dark"]' }]]) {
    const [, shown] = await open(document, [...theme, { click: ':is(.stop-btn, .mg-tick)[data-subject="A"]' }]);
    const detail = shown.app.querySelector("#detail");
    expect([...detail.querySelectorAll(".d3")].map((line) => [line.className, line.textContent])).toEqual([
      ["d3 d-known", "known failed only where the main line is known to fail, tracked at FIX-1: tests.test_known"],
      ["d3", "plain failed: tests.a.B.test_snake_case"]]);
    expect(/flak/i.test(detail.textContent)).toBe(false);
  }
});

test("the checking panel draws an excused check as a known failure, never as one that holds the piece", async () => {
  const steps = [{ label: "known", state: "failed", known: "FIX-1", startedAt: minute(1), finishedAt: minute(3) },
    { label: "plain", state: "passed", startedAt: minute(1), finishedAt: minute(2) }];
  const document = record({ queue: [item("A", "checking", { checks: [KNOWN, { id: "plain", state: "passed" }] })],
    journal: journal([[0, "candidate.handed", "A"]]),
    meta: { checking: { now: { subject: "A", title: "Work A", startedAt: minute(1), steps } } } });
  for (const theme of [[], [{ click: '[data-theme-pick="dark"]' }]]) {
    const shown = (await open(document, theme)).at(-1);
    const panel = shown.app.querySelector(".checking");
    expect(panel.classList.contains("failed")).toBe(false);
    expect(panel.querySelectorAll(".ck-fails > li")).toHaveLength(0);
    expect(panel.querySelector(".ck-h-words")?.textContent).toContain("Passed, apart from failures known on the main line");
    expect([...panel.querySelectorAll(".ck-step")].map((row) => [row.className, row.textContent])).toEqual([
      ["ck-step passed", "passed: plain"],
      ["ck-step known", "failed only where the main line is known to fail: known · failed only where the main line is known to fail, tracked at FIX-1"]]);
    expect(/flak/i.test(panel.textContent)).toBe(false);
  }
});

test("a piece's merge check lists its check.excused, worded as a known failure on the main line", async () => {
  const document = record({ queue: [item("A", "queued")], journal: journal([[10, "candidate.handed", "A"], [11, "check.started", "A"],
    [12, "check.excused", "A", { data: { check: "suite", tests: ["tests.test_known"], repair: "FIX-1", onBase: false } }]]) });
  const [, card] = await open(document, [{ click: ':is(.stop-btn, .mg-tick)[data-subject="A"]' }]);
  const steps = [...card.app.querySelectorAll("#detail .mh li span")].map((row) => row.textContent);
  expect(steps.at(-1)).toBe("suite failed only where it is known to fail: Known on the main line: tests.test_known; tracked at FIX-1");
  expect(/flak/i.test(steps.join(" "))).toBe(false);
});

// A check that failed only on known flakes the candidate doesn't touch: failed on the record, with the flakes' references.
const FLAKY = { id: "flaky", state: "failed", failures: ["tests.test_flaky.Case.test_a"], flake: ["FLAKE-1"], log: "logs/flaky.log" };

test("an excused known flake is worded as one, with its references, on the stopped piece, the panel and the merge check", async () => {
  const stopped = record({ queue: [item("A", "stopped", { checks: [FLAKY, PLAIN] })],
    journal: journal([[10, "candidate.handed", "A"], [11, "candidate.stopped", "A"]]) });
  const [, shown] = await open(stopped, [{ click: ':is(.stop-btn, .mg-tick)[data-subject="A"]' }]);
  expect([...shown.app.querySelectorAll("#detail .d3")].map((line) => [line.className, line.textContent])).toEqual([
    ["d3 d-known", "flaky failed only on known flakes, tracked at FLAKE-1: tests.test_flaky.Case.test_a"],
    ["d3", "plain failed: tests.a.B.test_snake_case"]]);
  const steps = [{ label: "flaky", state: "failed", flake: ["FLAKE-1"], startedAt: minute(1), finishedAt: minute(3) },
    { label: "plain", state: "passed", startedAt: minute(1), finishedAt: minute(2) }];
  const checking = record({ queue: [item("A", "checking", { checks: [FLAKY, { id: "plain", state: "passed" }] })],
    journal: journal([[0, "candidate.handed", "A"]]),
    meta: { checking: { now: { subject: "A", title: "Work A", startedAt: minute(1), steps } } } });
  const panel = (await open(checking)).at(-1).app.querySelector(".checking");
  expect(panel.classList.contains("failed")).toBe(false);
  expect(panel.querySelector(".ck-h-words")?.textContent).toContain("Passed, apart from known flakes");
  const mixed = record({ queue: [item("A", "checking", { checks: [FLAKY, KNOWN] })], journal: journal([[0, "candidate.handed", "A"]]),
    meta: { checking: { now: { subject: "A", title: "Work A", startedAt: minute(1), steps: [steps[0],
      { label: "known", state: "failed", known: "FIX-1", startedAt: minute(1), finishedAt: minute(2) }, steps[1]] } } } });
  expect((await open(mixed)).at(-1).app.querySelector(".checking .ck-h-words")?.textContent)
    .toContain("Passed, apart from known failures and known flakes");
  expect([...panel.querySelectorAll(".ck-step")].map((row) => [row.className, row.textContent])).toEqual([
    ["ck-step passed", "passed: plain"],
    ["ck-step known", "failed only on known flakes: flaky · failed only on known flakes, tracked at FLAKE-1"]]);
  const merging = record({ queue: [item("A", "queued")], journal: journal([[10, "candidate.handed", "A"], [11, "check.started", "A"],
    [12, "check.excused", "A", { data: { check: "suite", tests: ["tests.test_flaky.Case.test_a"], flake: ["FLAKE-1"], onBase: false } }]]) });
  const [, card] = await open(merging, [{ click: ':is(.stop-btn, .mg-tick)[data-subject="A"]' }]);
  expect([...card.app.querySelectorAll("#detail .mh li span")].map((row) => row.textContent).at(-1))
    .toBe("suite failed only where it is known to fail: Known flakes: tests.test_flaky.Case.test_a; tracked at FLAKE-1");
});

// A diff-scoped check whose base re-run, over the candidate's paths, failed 62 of its 63 failures too.
const SCOPED = { id: "lint-changed", state: "failed", log: "logs/lint-changed.log",
  failures: ["src/new.ts:no-unused", ...Array.from({ length: 62 }, (_, n) => `src/old.ts:rule-${n}`)],
  preExisting: { count: 62, ids: Array.from({ length: 10 }, (_, n) => `src/old.ts:rule-${n}`) } };

test("a stopped piece says how many of a diff-scoped check's failures are new and how many the main line already has", async () => {
  // A check whose report was read counts its listed failures and those beyond the list.
  const reported = { id: "lint-report", state: "failed", log: "logs/lint-report.log", failures: ["a", "b", "c"],
    found: { failures: [{ id: "a" }, { id: "b" }, { id: "c" }], more: 2, totals: { ran: 9, failed: 5, skipped: 0 } },
    preExisting: { count: 4, ids: ["a", "b", "c"] } };
  const document = record({ queue: [item("A", "stopped", { checks: [SCOPED, reported, PLAIN] })],
    journal: journal([[10, "candidate.handed", "A"], [11, "candidate.stopped", "A"]]) });
  const [, shown] = await open(document, [{ click: ':is(.stop-btn, .mg-tick)[data-subject="A"]' }]);
  const lines = [...shown.app.querySelectorAll("#detail .d3")].map((line) => line.textContent);
  expect(lines[0].startsWith("lint-changed failed (1 new, 62 already failing on the main line): src/new.ts:no-unused, ")).toBe(true);
  expect(lines[1]).toBe("lint-report failed (1 new, 4 already failing on the main line): 5 of 9 failed");
  // A check with no pre-existing failures reads as it always has.
  expect(lines[2]).toBe("plain failed: tests.a.B.test_snake_case");
});

test("a check its limit stopped names the limit, and a running check whose slowest run neared its limit says so", async () => {
  const slow = { id: "slow", state: "timed_out", limitSeconds: 3, log: "logs/slow.log" };
  const stopped = record({ queue: [item("A", "stopped", { checks: [slow, UNREAD, PLAIN] })],
    journal: journal([[10, "candidate.handed", "A"], [11, "candidate.stopped", "A"]]) });
  const [, shown] = await open(stopped, [{ click: ':is(.stop-btn, .mg-tick)[data-subject="A"]' }]);
  // A row from before the runner recorded the limit reads as it always has.
  expect([...shown.app.querySelectorAll("#detail .d3")].map((line) => line.textContent)).toEqual([
    "slow timed out at its 3s limit", "lint timed out: pattern-one", "plain failed: tests.a.B.test_snake_case"]);
  const near = { id: "suite", state: "running", limitSeconds: 1200, slowestSeconds: 1100 };
  const steps = [{ label: "suite", state: "running", startedAt: minute(1) }];
  // A check that already finished says nothing of its slowest run, near its limit or not.
  const finished = { id: "unit", state: "passed", limitSeconds: 60, slowestSeconds: 58 };
  const checking = record({ queue: [item("A", "checking", { checks: [near, { id: "lint", state: "pending", limitSeconds: 60 },
    finished] })],
    journal: journal([[0, "candidate.handed", "A"]]),
    meta: { checking: { now: { subject: "A", title: "Work A", startedAt: minute(1), steps } } } });
  const [, card] = await open(checking, [{ click: ':is(.stop-btn, .mg-tick)[data-subject="A"]' }]);
  // Only the row whose slowest run neared its limit is said, and only while it is still to finish.
  expect([...card.app.querySelectorAll("#detail .d-near")].map((line) => line.textContent)).toEqual([
    "suite: its slowest run took 18m of its 20m limit"]);
});
