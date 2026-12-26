// The stale fixture: pages whose cut is days old, holding every kind of running time the line map and the hub draw.
// A story that draws a clock of its own adds the state it reads to one of the pages, and the clock to CLOCKS: the tests
// in line-map-stale.test.mjs then hold it to the cut, under two readers a day apart and after their ticks.
import { headOf, item, journal, minute, record } from "./plan-fixtures.mjs";
import { line, program, renderProgram, NOW as HUB_CUT } from "./program-fixtures.mjs";
import { READ_AT, delivery as machineDelivery, machine, withMachine } from "./machine-fixtures.mjs";
import { pageWithRuns } from "./support.mjs";
import { runFile, starts, withLaneRuns } from "./lane-run-fixtures.mjs";

/**
 * The deliveries' last write, and the pairs of readers that open each page, in hours after it: a day apart, and the same
 * morning, since a past moment is said as a length of time only on its own day and as a date after that.
 */
export const CUT = minute(360);
const after = (from, hours) => new Date(Date.parse(from) + hours * 3600000).toISOString();
export const READERS = [[72, 96], [3, 5]];

const KEY = "APP-10", HEAD = headOf("integration");
const CONFIG = { spec: "delivery-views-config/1" };
export const SUITE_START = minute(310), CHECK_START = minute(340), REVIEW_START = minute(235), REREVIEW_START = minute(265), RUN_START = minute(300), SPAN_START = minute(0);

/** Every story landed, and the integration's suite running past its usual time: the record's own suite. */
export function suiteDelivery() {
  const entries = journal([[0, "lane.assigned", "A1"], [10, "candidate.merged", "A1"],
    [305, "integration.merged", KEY, { data: { target: "main", targetHead: headOf("main"), head: HEAD, conflicts: [] } }],
    [310, "integration.suite.started", KEY, { data: { head: HEAD, startedAt: SUITE_START, expectedSeconds: 31 * 60, budgetSeconds: 40 * 60 } }]]);
  return record({ queue: [item("A1", "merged")], journal: entries,
    meta: { trackerParent: KEY, baseHead: headOf("base"), updatedAt: CUT, integration: { base: "integrate/app", target: "main", remote: "origin" } } });
}

/** One story in the merge queue's checks, one in an open review round, one whose round ended, one being built whose lane's checks run, and the delivery still open. */
export function landingDelivery() {
  const entries = journal([[0, "lane.assigned", "B1"], [1, "lane.assigned", "C1", { lane: "lane-2" }], [2, "lane.assigned", "E1", { lane: "lane-3" }], [200, "candidate.handed", "B1"],
    [235, "review.started", "C1", { lane: "lane-2", data: { round: 1, head: headOf("C1"), lenses: ["lens.outcome-correctness"], restart: false } }],
    [268, "changes", "G1", { lane: "lane-4", data: { startedAt: REREVIEW_START } }], starts(300, "E1"),
    [340, "check.started", "B1"]]);
  const doc = record({ queue: [item("B1", "checking")], planned: [{ subject: "C1", title: "Work C1", lane: "lane-2", stage: "review" },
    { subject: "E1", title: "Work E1", lane: "lane-3", stage: "building" },
    { subject: "G1", title: "Work G1", lane: "lane-4", stage: "review" }], journal: entries,
    meta: { trackerParent: KEY, baseHead: headOf("base"), updatedAt: CUT, checking: { next: [], now: { subject: "B1", title: "Work B1", startedAt: CHECK_START,
      // Past twelve checks the sheet draws them on the run line too, whose running capsule keeps a clock of its own.
      steps: [...Array.from({ length: 12 }, (_, index) => ({ label: `lib-${index + 1}`, state: "passed", startedAt: CHECK_START, finishedAt: minute(345) })),
        { label: "app", state: "running", startedAt: minute(345), expectedSeconds: 300 }, { label: "docs", state: "pending" }] } } } });
  doc.state.lanes = [{ id: "lane-1", title: "Lane one", focus: "", state: "handed", waitingOn: null, since: minute(200) },
    { id: "lane-2", title: "Lane two", focus: "", state: "reviewing", waitingOn: null, since: REVIEW_START },
    { id: "lane-3", title: "Lane three", focus: "", state: "working", waitingOn: null, since: null }];
  return doc;
}

const deliveryPage = (doc, needs) => {
  const block = needs ? `<script type="application/json" id="delivery-needs">${JSON.stringify(needs)}</script>\n` : "";
  return pageWithRuns(doc, {}, { config: CONFIG }).replace("<script>\n", block + "<script>\n");
};
/** The fixture's pages: how each is drawn, the cut it holds, and what the reader opens to see every clock. */
export const PAGES = {
  suite: { cut: CUT, page: (needs) => deliveryPage(suiteDelivery(), needs), open: [] },
  // The run's file last moved at the check in hand's start, before the record's last write.
  landing: { cut: CUT, page: (needs) => withLaneRuns(deliveryPage(landingDelivery(), needs), { E1: runFile({ startedAt: RUN_START }) }), open: [{ click: '[data-subject="C1"]' }] },
  machine: { cut: READ_AT, page: () => withMachine(deliveryPage(machineDelivery()), machine((block) => {
    Object.assign(block.running[1], { ours: true, story: "APP-21" }); Object.assign(block.waiting[1], { ours: true, story: "APP-21" }); })), open: [{ click: ".person .mc-chip.is-waiting" }] },
  hub: { cut: HUB_CUT, page: () => renderProgram(program([line(1, "Building", { stops: [1, 3], marks: [{ kind: "quiet" }] }),
    line(2, "Waiting", { stops: [0, 2], waitingOn: ["Finance"] })], { state: "Underway", headline: "Line 1 is running: 1 of 3 stops." })), open: [] },
};
export const readerOf = (name, hours) => after(PAGES[name].cut, hours);

const said = (selector) => (app) => app.querySelector(selector)?.textContent ?? null;
/**
 * Every running time: the page it is on, when it began and how the page says it. `reads` returns the words that hold the
 * time, whose first length of time is the one held to the cut. `show`, when given, is the step that brings the words up:
 * a card on pointing at its mark, or another story's panel.
 */
export const CLOCKS = [
  { name: "the suite's clock", page: "suite", since: SUITE_START, reads: said(".now-run .ck-run-time b") },
  { name: "the suite in Now's sentence", page: "suite", since: SUITE_START, reads: (app) => /last updated: (.*)$/.exec(said(".now-sentence")(app))?.[1] ?? null },
  { name: "the suite's mark", page: "suite", since: SUITE_START, reads: (app) => said('.now-mark[data-state="live"] .now-mark-label')(app)?.replace(/ of ~\d+/, "") ?? null },
  { name: "the suite on the line", page: "suite", since: SUITE_START, reads: (app) => /last updated\. (.*)$/.exec(
    app.querySelector('[data-step="suite"]').getAttribute("aria-label") + " " + [...app.querySelectorAll(".mg-step-said")].map((node) => node.textContent).join(" "))?.[1] ?? null },
  { name: "the running check's clock", page: "landing", since: minute(345), reads: said(".checking .ck-run-time b") },
  { name: "the running check on the run line", page: "landing", since: minute(345), reads: said(".rl-time.running") },
  { name: "the running check's card", page: "landing", since: minute(345), show: { hover: ".rl-seg.running" }, reads: said(".issue-card .ic-s") },
  { name: "the checking story's stage", page: "landing", since: CHECK_START, show: { click: '[data-subject="B1"]' }, reads: said("#detail .d-stage-time") },
  { name: "the built story's stage", page: "landing", since: minute(2), show: { click: '[data-subject="E1"]' }, reads: said("#detail .d-stage-time") },
  { name: "the reviewed story's stage", page: "landing", since: REREVIEW_START, show: { click: '[data-subject="G1"]' }, reads: said("#detail .d-stage-time") },
  { name: "the lane's run on its row", page: "landing", since: RUN_START, reads: (app) => [...app.querySelectorAll(".person .doing.run + .said")].map((node) => node.textContent)[0] ?? null },
  { name: "the lane's run in its story's section", page: "landing", since: RUN_START, show: { click: '[data-subject="E1"]' }, reads: said("#detail .d-lane-run .ck-run-time b") },
  { name: "the run's check in hand", page: "landing", since: minute(350), show: { click: '[data-subject="E1"]' }, reads: said("#detail .d-lane-run-hand") },
  { name: "the queue's run", page: "landing", since: CHECK_START, reads: (app) => /running (.*) when last updated/.exec(said(".checking .ck-rest, .checking .ck-chosen summary, .checking .ck-s")(app))?.[1] ?? null },
  { name: "the open review round", page: "landing", since: REVIEW_START, reads: said(".run-since") },
  { name: "a lens still reading", page: "landing", since: REVIEW_START, reads: said(".run-reading") },
  { name: "the lane's review", page: "landing", since: REVIEW_START, reads: (app) => [...app.querySelectorAll(".person .st .on")].map((node) => node.textContent).find((words) => words.startsWith("for ")) ?? null },
  { name: "the story's time in the queue", page: "landing", since: minute(200), reads: said(".person .st .chip.queue + .on") },
  { name: "the delivery's open span", page: "landing", since: SPAN_START, reads: said(".kicker-time") },
  { name: "the open span's card", page: "landing", since: SPAN_START, show: { hover: ".kicker-time" }, reads: said(".issue-card .when-took") },
  { name: "a running claim", page: "machine", since: machine().running[0].startedAt, reads: said(".mc-claim .mc-time") },
  { name: "a narrow claim's row", page: "machine", since: machine().running[2].startedAt, reads: said(".mc-narrow .mc-time") },
  { name: "a waiting claim", page: "machine", since: machine().waiting[0].enqueuedAt, reads: said(".mc-row .mc-waited") },
  { name: "the slots a story holds", page: "machine", since: machine().running[1].startedAt, reads: said(".person .mc-chip.is-holding") },
  { name: "what holds a waiting story's room", page: "machine", since: machine().running[0].startedAt, reads: said(".person .mc-why-holds .mc-time") },
  { name: "what is ahead of a waiting story", page: "machine", since: machine().waiting[0].enqueuedAt, reads: said(".person .mc-why-ahead .mc-waited") },
  { name: "the hub's quiet age", page: "hub", since: new Date(Date.parse(HUB_CUT) - 7 * 3600000).toISOString(), reads: said('.program-line[data-row="1"] .line-health') },
  { name: "the hub's wait age", page: "hub", since: new Date(Date.parse(HUB_CUT) - 72 * 3600000).toISOString(), reads: said(".attention-age") },
];

const UNITS = { s: 1, m: 60, min: 60, minute: 60, minutes: 60, h: 3600, hour: 3600, hours: 3600, d: 86400, day: 86400, days: 86400 };
/** The first length of time in some words, in seconds, with the unit it is rounded to; null when they hold none. */
export function lengthIn(words) {
  const found = /\d+ ?(?:minutes|minute|min|hours|hour|days|day|[smhd])(?![a-z])(?: \d+ ?(?:minutes|minute|min|[ms])(?![a-z]))*/.exec(words ?? "");
  if (!found) return null;
  const parts = [...found[0].matchAll(/(\d+) ?([a-z]+)/g)];
  return { seconds: parts.reduce((sum, [, count, unit]) => sum + Number(count) * UNITS[unit], 0), unit: UNITS[parts.at(-1)[2]] };
}
