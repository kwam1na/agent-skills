// A lane's line is the latest entry about its story, by the journal's order, and its run while one goes, with the count
// its progress file holds. The story's section says the same count, the check in hand and what failed, with its tests.
process.env.TZ = "UTC";

import { test } from "node:test";

import { expect, openPage, pageWithRuns, renderPage, served, told } from "./support.mjs";
import { headOf, journal, minute } from "./plan-fixtures.mjs";
import { HEAD, RUN, ends, laneDelivery, runFile, starts, withLaneRuns } from "./lane-run-fixtures.mjs";

const CONFIG = { spec: "delivery-views-config/1" };
const later = (time, seconds) => new Date(Date.parse(time) + seconds * 1000).toISOString();
const at = (time) => ({ run: (window) => { window.Date.now = () => Date.parse(time); } });
const tick = { tick: true };
const pick = { click: '[data-subject="E1"]' };
const row = (shot) => [...shot.app.querySelectorAll(".person .doing, .person .said")].map((node) => node.textContent);
const one = (shot, selector) => shot.app.querySelector(selector)?.textContent ?? null;
const page = (entries, more) => pageWithRuns(laneDelivery(journal(entries), more), {}, { config: CONFIG });
/** The page `render.py line-map` draws with these files in the record's lane-runs folder. */
const drawn = (entries, laneRuns, more) => renderPage(laneDelivery(journal(entries), more), { config: CONFIG, laneRuns });

const LONG = "Checking before hand-off · 3 of 5 · 1 failed · on tests.test_run_delivery_supervisor";
const TOOK = [290, "lane.assigned", "E1", { lane: "lane-3" }];
const GOING = [TOOK, starts(300, "E1")];

test("a lane's line says each entry about its story as it is journaled, whatever its clock, and never a tracker post", async () => {
  const steps = [
    [TOOK, ["Lane 3 picked up E1", "Updated 1h 10m ago; may be out of date"]],
    [starts(300, "E1"), ["Checking before hand-off", "started 1h ago"]],
    [ends(310, "E1", 2, { results: [runFile().results[1]], failed: ["tests.test_pay"], result: "failed" }), ["The lane's checks failed on E1", "Updated 50m ago"]],
    [[312, "review.started", "E1", { lane: "lane-3", data: { round: 1, head: HEAD, lenses: ["lens.outcome-correctness"], restart: false } }], ["Review round 1", "Updated 48m ago"]],
    [[330, "approve", "E1", { lane: "lane-3" }], ["Review round 1 on E1", "Updated 30m ago"]],
    // Nothing of the story's progress: the line stays as it was.
    [[340, "followup.filed", "E1", { lane: "lane-3", data: { finding: "E1-1", followup: "APP-90", title: "A later fix" } }], ["Review round 1 on E1", "Updated 30m ago"]],
    [[341, "review.recorded", "E1", { lane: "lane-3", data: { digest: "d".repeat(64), candidateRef: HEAD } }], ["Review round 1 on E1", "Updated 30m ago"]],
    // Dated before the round it follows: the journal's order decides.
    [[325, "base.merge.authorized", "E1", { lane: "lane-3", data: { reviewed: HEAD, baseCommits: [headOf("base")], token: "t".repeat(32), by: "lane" } }], ["chose to merge the main line into E1", "Updated 35m ago"]],
  ];
  const entries = journal(steps.map(([step]) => step));
  const docs = steps.map((_, index) => {
    const doc = laneDelivery(entries.slice(0, index + 1), { updatedAt: minute(360) });
    doc.state.version = index + 1;
    return told(doc);
  });
  const shots = await openPage(pageWithRuns(docs[0], {}, { config: CONFIG }), { now: minute(360), store: { read: "pending" }, steps: docs.slice(1).map((push) => ({ push })) });
  steps.forEach(([, [words, age]], index) => {
    const lines = row(shots[index]);
    expect(lines).toHaveLength(2);
    expect(lines[0]).toContain(words);
    expect(lines[1]).toBe(age);
  });
});

test("the lane's own words show under the line only when they are newer than its entry", async () => {
  const shown = async (focusAt) => row((await openPage(page([TOOK, [330, "approve", "E1", { lane: "lane-3" }]],
    { updatedAt: minute(360), focus: "Writing the last test", focusAt }), { now: minute(360), steps: [pick] }))[1]);
  const older = await shown(minute(329)), same = await shown(minute(330)), newer = await shown(minute(331)), undated = await shown(null);
  for (const lines of [older, same, undated]) expect([lines.length, lines.join().includes("Writing the last test")]).toEqual([2, false]);
  expect(newer.slice(1)).toEqual(["30 minutes ago", "Writing the last test", "Updated 29m ago"]);
  // Under a run, they are newer than the run's start or they go.
  const under = async (focusAt) => row((await openPage(page(GOING, { updatedAt: minute(360), focus: "Waiting on the checks", focusAt }), { now: minute(360) }))[0]);
  expect(await under(minute(299))).toEqual(["Checking before hand-off", "started 1h ago"]);
  expect(await under(minute(301))).toEqual(["Checking before hand-off", "started 1h ago", "Waiting on the checks", "Updated 59m ago"]);
});

test("a story another lane took is no longer the first lane's line, and a lane back on a stopped story says its run", async () => {
  const taken = laneDelivery(journal([TOOK, [320, "lane.assigned", "E1", { lane: "lane-4" }]]), { updatedAt: minute(360), focus: "Standing by", focusAt: minute(100) });
  taken.state.lanes.push({ ...taken.state.lanes[0], id: "lane-4", title: "Lane four", focus: "" });
  const [shot] = await openPage(pageWithRuns(taken, {}, { config: CONFIG }), { now: minute(360) });
  expect(row(shot)).toEqual(["Standing by", "Updated 4h 20m ago; may be out of date", "Lane 4 picked up E1: Work E1", "Updated 40m ago"]);
  const back = laneDelivery(journal([TOOK, [310, "lane.assigned", "F1", { lane: "lane-3" }], starts(320, "E1")]), { updatedAt: minute(360) });
  expect(row((await openPage(pageWithRuns(back, {}, { config: CONFIG }), { now: minute(360) }))[0])[0]).toBe("Checking before hand-off");
});

test("the line and the story's section say the count the progress file holds, the check in hand and what failed, before any hand-off", async () => {
  const file = runFile();
  const html = drawn(GOING, { E1: file }, { updatedAt: minute(300) });
  const [, shot] = await openPage(html, { now: minute(351), steps: [pick] });
  expect([file.done, file.total]).toEqual([3, 5]);
  expect(row(shot)).toEqual([LONG, "started 51m ago"]);
  expect(one(shot, "#detail .d-lane-run .ck-run-name")).toBe(LONG);
  expect(one(shot, "#detail .d-lane-run .ck-run-time b")).toBe("51m 00s");
  expect(one(shot, "#detail .d-lane-run-hand")).toBe("This check: 1m 00s of about 5m 00s");
  expect(shot.app.querySelector("#detail .d-lane-run .now-run-fill").style.width).toBe("60%");
  expect([...shot.app.querySelectorAll("#detail .now-failure-id")].map((node) => node.textContent)).toEqual(file.results[1].failing);
  expect(one(shot, "#detail .d-lane-run-check")).toBe("tests.test_pay");
  expect(one(shot, "#detail .now-failures-more")).toBe("and 3 more");
  // Past its usual time, the check in hand takes the wait colour, and not at it.
  const over = await openPage(html, { now: minute(355), steps: [pick, at(later(minute(355), 1)), tick] });
  expect([over[1], over[3]].map((each) => each.app.querySelector("#detail .d-lane-run-hand").classList.contains("over"))).toEqual([false, true]);
  expect(one(over[3], "#detail .d-lane-run .ck-run-time b")).toBe("55m 01s");
  // The page holds nothing of the machine's own.
  for (const kept of ["41712", "pidStarted", "Fri Oct 30"]) expect(html).not.toContain(kept);
});

test("a run says what it waits for, that it is getting ready, and which command it is", async () => {
  const said = async (over, facts) => row((await openPage(drawn([TOOK, starts(300, "E1", facts)], { E1: runFile(over) }, { updatedAt: minute(300) }), { now: minute(301) }))[0])[0];
  const none = { done: 0, results: [], check: null };
  expect(await said({ ...none, preparing: true }, { kind: "gate" })).toBe("Running the gates · 0 of 5 · getting ready");
  expect(await said({ ...none, waiting: { check: "tests.test_pay", slots: 2, since: minute(300) } }))
    .toBe("Checking before hand-off · 0 of 5 · waiting for room on the machine for tests.test_pay");
});

test("an ended run stays in the story's section, with its failures, until the story is handed off or runs again", async () => {
  const failed = ends(320, "E1", 2, { result: "failed", results: runFile().results, failed: ["tests.test_pay"] });
  const section = async (entries) => (await openPage(page(entries, { updatedAt: minute(360) }), { now: minute(360), steps: [pick] }))[1];
  const shown = await section([...GOING, failed]);
  expect(one(shown, "#detail .d-lane-run-said")).toBe("Its checks failed at 9f3c2b1 · 3 checks done · 40 minutes ago");
  expect([...shown.app.querySelectorAll("#detail .now-failure-id")]).toHaveLength(2);
  expect(one(await section([...GOING, ends(320, "E1", 2)]), "#detail .d-lane-run-said")).toBe("Its checks passed at 9f3c2b1 · 2 checks done · 40 minutes ago");
  expect(one(await section([...GOING, ends(320, "E1", 2, { result: "stopped", stopped: true, results: [] })]), "#detail .d-lane-run-said"))
    .toBe("Its checks stopped part way at 9f3c2b1 · 0 checks done · 40 minutes ago");
  expect(one(await section([...GOING, failed, [330, "candidate.handed", "E1", { lane: "lane-3" }]]), "#detail .d-lane-run")).toBeNull();
  // A second run is told apart from the first by its own entry, and the first one's failures go.
  const again = await section([...GOING, failed, starts(330, "E1", { run: "b".repeat(32) })]);
  expect([one(again, "#detail .d-lane-run .ck-run-name"), one(again, "#detail .now-failure-id")]).toEqual(["Checking before hand-off", null]);
});

test("a run two hours in, whose file moved a minute ago, is live with its clock running, with or without a supervisor's list", async () => {
  const entries = [[0, "lane.assigned", "E1", { lane: "lane-3" }], starts(230, "E1")];
  const now = minute(351), clocks = [];
  const note = { run: (window) => { clocks.push(window.document.getElementById("app").getAttribute("data-clock")); } };
  const list = { spec: "delivery-needs-you/1", running: true, at: minute(350), staleAfter: minute(353), items: [] };
  for (const needs of [null, list]) {
    const html = renderPage(laneDelivery(journal(entries), { updatedAt: minute(230) }), { config: CONFIG, needs, laneRuns: { E1: runFile({ advancedAt: minute(350) }) } });
    const shots = await openPage(html, { now, steps: [pick, at(later(now, 5)), tick, note] });
    expect([1, 3].map((index) => one(shots[index], "#detail .d-lane-run .ck-run-time b"))).toEqual(["2h 01m 00s", "2h 01m 05s"]);
    expect(row(shots[0])).toEqual([LONG, "started 2h 1m ago"]);
  }
  // With no list and a file unmoved for over ninety minutes, the clock stops at the file's last move, not the record's.
  const html = renderPage(laneDelivery(journal(entries), { updatedAt: minute(230) }), { config: CONFIG, laneRuns: { E1: runFile({ advancedAt: minute(350) }) } });
  const shots = await openPage(html, { now: minute(440), steps: [pick, note, at(later(minute(440), 1)), tick, note] });
  expect(clocks).toEqual([null, null, null, "stopped"]);
  expect(one(shots.at(-1), "#detail .d-lane-run .ck-run-time b")).toBe("2h 00m 00s");
  expect(row(shots.at(-1))).toEqual([LONG + " · running when last updated", "running 2h when last updated"]);
  expect(one(shots.at(-1), ".now-fact")).toContain("may be out of date");
});

test("a run started on another seat is drawn from its entry, without a count, and a file of another run is never its count", async () => {
  const entries = [TOOK, starts(300, "E1", { seat: "seat-b", run: "c".repeat(32) })];
  for (const laneRuns of [null, { E1: runFile() }]) {
    const html = drawn(entries, laneRuns, { updatedAt: minute(300) });
    expect(html).not.toContain('id="delivery-lane-runs"');
    const [, shot] = await openPage(html, { now: minute(310), steps: [pick] });
    expect(row(shot)).toEqual(["Checking before hand-off", "started 10m ago"]);
    expect([one(shot, "#detail .d-lane-run .ck-run-name"), one(shot, "#detail .d-lane-run .ck-run-time b")]).toEqual(["Checking before hand-off", "10m 00s"]);
    expect(shot.app.querySelector("#detail .d-lane-run .now-run-bar")).toBeNull();
    // Nor is a block the page still holds from the run before, when the next run's entry arrives first.
    const [held] = await openPage(withLaneRuns(html, { E1: runFile() }), { now: minute(310) });
    expect(row(held)[0]).toBe("Checking before hand-off");
  }
});

test("a record with no run draws as before: no block, no run in its section, and its lane's own words with nothing journaled", async () => {
  const doc = laneDelivery([], { updatedAt: minute(360), focus: "Writing the tests", focusAt: minute(350) });
  const html = renderPage(doc, { config: CONFIG });
  expect(html).not.toContain('id="delivery-lane-runs"');
  expect(html).not.toContain('"laneLines"');
  const [, shot] = await openPage(html, { now: minute(360), steps: [pick] });
  expect(row(shot)).toEqual(["Writing the tests", "Updated 10m ago"]);
  expect(shot.app.querySelector(".d-lane-run")).toBeNull();
});

test("an open record that never had a run still takes its lane's line from the journal, and draws no run", async () => {
  const html = drawn([TOOK, [310, "review.started", "E1", { lane: "lane-3", data: { round: 1, head: HEAD, lenses: ["lens.outcome-correctness"], restart: false } }]],
    null, { updatedAt: minute(320), focus: "Writing the tests", focusAt: minute(300) });
  expect(html).not.toContain('id="delivery-lane-runs"');
  const [, shot] = await openPage(html, { now: minute(320), steps: [pick] });
  expect([row(shot)[0].includes("Review round 1"), row(shot).length, row(shot)[1]]).toEqual([true, 2, "Updated 10m ago"]);
  expect(shot.app.querySelector(".d-lane-run")).toBeNull();
});

test("a closed delivery draws as before: its lanes' rows and its stories' sections say nothing of a run, whatever file it left", async () => {
  const closed = [330, "delivery.closed", null, { lane: null, data: {} }], more = { updatedAt: minute(330), focus: "All landed", focusAt: minute(100) };
  const shown = async (entries, laneRuns) => {
    const html = drawn([...entries, closed], laneRuns, more);
    expect(html).not.toContain('id="delivery-lane-runs"');
    const [, shot] = await openPage(html, { now: minute(340), steps: [pick] });
    expect(shot.app.querySelector(".d-lane-run, .doing.run")).toBeNull();
    return [row(shot), one(shot, "#detail")];
  };
  const without = await shown([TOOK], null);
  expect(without[1]).toContain("Work E1");
  expect(await shown(GOING, { E1: runFile() })).toEqual(without);
  expect(await shown([...GOING, ends(320, "E1", 2, { result: "failed", results: runFile().results })], null)).toEqual(without);
});

test("a run whose file says it finished, with its closing entry still to come, reads as ended with its own result", async () => {
  const finished = (over) => openPage(drawn(GOING, { E1: runFile({ done: 5, check: null, finishedAt: minute(355), ...over }) }, { updatedAt: minute(300) }), { now: minute(360), steps: [pick] });
  const [, failed] = await finished({});
  expect(one(failed, "#detail .d-lane-run-said")).toBe("Its checks failed at 9f3c2b1 · 3 checks done · 5 minutes ago");
  expect([failed.app.querySelector(".doing.run"), failed.app.querySelector("#detail .ck-run-time")]).toEqual([null, null]);
  const [, passed] = await finished({ results: runFile().results.filter((each) => each.result === "passed") });
  expect(one(passed, "#detail .d-lane-run-said")).toBe("Its checks passed at 9f3c2b1 · 2 checks done · 5 minutes ago");
});

test("a failed check that names none of its tests says how many failed", async () => {
  const [, shot] = await openPage(drawn(GOING, { E1: runFile({ results: [{ check: "tests.test_pay", result: "failed", seconds: 3, more: 3 }] }) },
    { updatedAt: minute(300) }), { now: minute(351), steps: [pick] });
  expect(one(shot, "#detail .d-lane-run-failed")).toBe("tests.test_pay failed3 failing tests");
});

test("a run another lane started isn't the row of the lane that has the story now, and a handed-off story's row says its hand-off", async () => {
  const moved = laneDelivery(journal([...GOING, [320, "lane.assigned", "E1", { lane: "lane-4" }]]), { updatedAt: minute(330) });
  moved.state.lanes[0].id = "lane-4";
  const [taken] = await openPage(pageWithRuns(moved, {}, { config: CONFIG }), { now: minute(330) });
  expect(row(taken)).toEqual(["Lane 4 picked up E1: Work E1", "Updated 10m ago"]);
  const handed = laneDelivery(journal([TOOK, [310, "review.round", "E1", { lane: "lane-3" }], [320, "candidate.handed", "E1", { lane: "lane-3" }]]), { updatedAt: minute(330) });
  handed.state.queue = [{ subject: "E1", title: "Work E1", lane: "lane-3", stage: "queued", order: 1, head: headOf("E1") }];
  handed.state.planned = [];
  handed.state.lanes[0].state = "handed";
  const [shot] = await openPage(pageWithRuns(handed, {}, { config: CONFIG }), { now: minute(330) });
  expect(row(shot)[0]).toMatch(/^E1 · handed off at [0-9a-f]{7} after review round 1$/);
});

test("a new entry about a lane's story marks its row as changed, with nothing else of the lane's moved", async () => {
  const entries = journal([TOOK, starts(300, "E1")]);
  const docs = [1, 2, 2].map((count, index) => { const doc = laneDelivery(entries.slice(0, count), { updatedAt: minute(301) }); doc.state.version = index + 1; return told(doc); });
  const shots = await openPage(pageWithRuns(docs[0], {}, { config: CONFIG }), { now: minute(302), store: { read: "pending" }, motion: {}, steps: [{ push: docs[1] }, { push: docs[2] }] });
  expect(shots.slice(0, 3).map((shot) => shot.app.querySelector(".person").classList.contains("changed"))).toEqual([false, true, false]);
});

test("the hosted publisher's last confirmation is an update too: a lane's run goes on by it, and stops at it once it is old", async () => {
  const html = drawn(GOING, { E1: runFile() }, { updatedAt: minute(300) });
  const hosted = (confirmed) => ({ run: (window) => { window.deliveryStateStore = { confirmedAt: () => confirmed && Date.parse(confirmed) }; } });
  const clocks = async (confirmed) => (await openPage(html, { now: minute(600), steps: [pick, hosted(confirmed), tick] })).at(-1);
  for (const [confirmed, clock, words] of [[null, "50m 00s", " · running when last updated"], [minute(420), "2h 00m 00s", " · running when last updated"], [minute(599), "5h 00m 00s", ""]]) {
    const shot = await clocks(confirmed);
    expect([one(shot, "#detail .d-lane-run .ck-run-time b"), row(shot)[0]]).toEqual([clock, LONG + words]);
  }
});

test("a page told that something moved reads the run's count again, and the run's end takes its count away", async () => {
  const html = page(GOING, { updatedAt: minute(300) });
  const held = (over) => { const { run, total, done, results, preparing, check, advancedAt } = runFile(over); return { E1: { run, total, done, results, preparing, check, advancedAt } }; };
  const live = served(html), running = told(laneDelivery(journal(GOING), { updatedAt: minute(300) }));
  const read = async (next) => {
    const shots = await openPage(withLaneRuns(live, held()), { now: minute(351), store: undefined, server: { document: running }, rendered: next,
      quicker: 1, steps: [{ wait: 20 }, { event: running }, { runs: '{"generation": 1}' }, { asked: 1 }, { wait: 30 }] });
    return [shots[0], shots.at(-1)].map((shot) => row(shot)[0]);
  };
  expect(await read(withLaneRuns(live, held({ done: 4 })))).toEqual([LONG, LONG.replace("3 of 5", "4 of 5")]);
  expect(await read(live)).toEqual([LONG, "Checking before hand-off"]);
});
