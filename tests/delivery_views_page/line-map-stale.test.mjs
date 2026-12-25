// A page that may be out of date stops its clocks at its last update: every running time, on the line map and on the
// hub, is measured to that update and never to the reader's clock, a run says it was running when last updated, and its
// mark is still. The clocks run while the page is current, stop when it turns stale while open, and start again when an
// update arrives. The page's own age always keeps the reader's clock.
process.env.TZ = "UTC";

import { readFileSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";

import { ROOT, expect, openPage } from "./support.mjs";
import { minute } from "./plan-fixtures.mjs";
import { CLOCKS, CUT, PAGES, READERS, lengthIn, readerOf, suiteDelivery, landingDelivery } from "./stale-fixtures.mjs";

const open = (page, now, steps = [], more = {}) => openPage(page, { now, store: false, steps, ...more });
/** A step that moves the reader's clock to a time, then runs the page's timers. */
const at = (time) => ({ run: (window) => { window.Date.now = () => Date.parse(time); } });
const tick = { tick: true };
const later = (time, seconds) => new Date(Date.parse(time) + seconds * 1000).toISOString();
const suiteClock = (shot) => shot.app.querySelector(".now-run .ck-run-time b").textContent;
const sentence = (shot) => shot.app.querySelector(".now-sentence").textContent;
const list = (over) => ({ running: true, at: CUT, staleAfter: later(CUT, 180), items: [], ...over });

test("a length of time is read from each way the pages say one", () => {
  expect(["50m 00s", "50 min, about 31 usual", "2 h 5 min", "for 2h 5m", "quiet 7 h", "3 d", "none"].map((words) => lengthIn(words)?.seconds ?? null))
    .toEqual([3000, 3000, 7500, 7500, 25200, 259200, null]);
});

for (const [name, { cut, page, open: steps }] of Object.entries(PAGES)) {
  test(`the stale fixture's ${name} page reads the same to readers a day apart, each running time ending at the cut`, async () => {
    const drawn = page();
    const shots = [];
    for (const days of READERS) {
      const reader = readerOf(name, days);
      const seen = await open(drawn, reader, [...steps, at(later(reader, 65)), tick, tick]);
      shots.push(seen[steps.length].app, seen.at(-1).app);
    }
    for (const clock of CLOCKS.filter((each) => each.page === name)) {
      const words = shots.map((app) => clock.reads(app));
      const spent = (Date.parse(cut) - Date.parse(clock.since)) / 1000;
      const read = lengthIn(words[0]);
      if (!read || Math.abs(read.seconds - spent) >= read.unit) throw new Error(`${clock.name} says ${JSON.stringify(words[0])}, not ${spent} seconds`);
      if (new Set(words).size !== 1) throw new Error(`${clock.name} differs between readers or after a tick: ${JSON.stringify(words)}`);
    }
    // The page's own age is the reader's.
    const age = (app) => app.querySelector(name === "hub" ? ".program-membership span" : ".fact.since .fact-value").textContent;
    expect(age(shots[0])).toContain("3 d".replace(" ", name === "hub" ? " " : ""));
    expect(age(shots[2])).toContain("4 d".replace(" ", name === "hub" ? " " : ""));
  });
}

test("a cut far older than its run's usual time shows the run to that cut, still, as running when last updated, and Now agrees", async () => {
  const [shown] = await open(PAGES.suite.page(), readerOf("suite", 3));
  const app = shown.app;
  expect(suiteClock(shown)).toBe("50m 00s");
  expect(app.querySelector(".now-run .ck-run-name").textContent).toContain("running when last updated");
  expect(app.querySelector(".now-run .sr").textContent).toContain("was running when last updated");
  expect(sentence(shown)).toContain("was running when last updated: 50 min, about 31 usual, so 19 over.");
  expect(sentence(shown)).not.toContain("is running");
  expect(app.querySelector(".now-fact").textContent).toBe("No update for 3 days · may be out of date");
  expect(app.querySelector(".fact.since").classList.contains("live")).toBe(false);
  // The delivery's own open span, and the ends its card shows on pointing at it.
  expect(app.querySelector(".kicker-time").textContent).toBe("Running 6 h when last updated");
  // Nothing still counts up in words anywhere on the page.
  expect(app.textContent).not.toMatch(/\d\w* so far|is running/);
});

test("a stale queue check says it was running when last updated, in its row, its run and Now's sentence", async () => {
  const [, shown] = await open(PAGES.landing.page(), readerOf("landing", 3), PAGES.landing.open);
  const app = shown.app;
  expect(app.querySelector(".checking .ck-run-name").textContent).toBe("app · running when last updated");
  expect(app.querySelector(".checking .ck-run .sr").textContent).toBe("app was running when last updated · 15m of about 5m, longer than usual");
  expect(app.querySelector(".ck-h-words").textContent).toBe("Was checking · B1");
  expect(sentence(shown)).toContain("B1 was being checked when last updated.");
  expect(app.querySelector(".run-reading-at").textContent).toContain("running 2 h 5 min when last updated");
  expect([...app.querySelectorAll(".rl-tick")].map((node) => node.textContent)).toContain("last update");
  expect([...app.querySelectorAll(".rl-tick")].map((node) => node.textContent)).not.toContain("now");
  expect(app.textContent).not.toMatch(/\d\w* so far|is running|is being checked/);
});

test("the page marks its clocks stopped, and every looping mark is still under that mark", async () => {
  const marked = [];
  const note = { run: (window) => { marked.push(window.document.getElementById("app").getAttribute("data-clock")); } };
  await open(PAGES.landing.page(), CUT, [note, at(readerOf("landing", 3)), tick, note]);
  expect(marked).toEqual([null, "stopped"]);
  const css = ["line-map.css", "run-summary.css"].map((name) => readFileSync(path.join(ROOT, "skills", "delivery-views", "assets", name), "utf8")).join("\n");
  const rules = css.split("\n").filter((line) => line.includes("{")).map((line) => [line.split("{")[0].split(",").map((each) => each.trim()), line]);
  const stopped = '#app[data-clock="stopped"] ';
  const stills = rules.filter(([, line]) => line.includes("animation: none")).flatMap(([selectors]) => selectors)
    .filter((selector) => selector.startsWith(stopped)).map((selector) => selector.slice(stopped.length));
  // Each rule that loops names, last, a mark the stopped page holds still: every class and pseudo-element of the still
  // selector is on it, so the still rule, which the page's id makes the stronger, covers it.
  const loops = rules.filter(([, line]) => /animation:[^;]*infinite/.test(line)).flatMap(([selectors]) => selectors);
  expect(loops.length).toBeGreaterThan(10);
  const names = (selector) => selector.replace(/:not\([^)]*\)/g, "").match(/::?[a-z]+|\.[a-z-]+|\b[a-z]+$/g);
  for (const loop of loops) {
    const mark = names(loop.split(" ").at(-1));
    if (!stills.some((still) => names(still.split(" ").at(-1)).every((name) => mark.includes(name)))) throw new Error(`${loop} still turns on a page whose clocks have stopped`);
  }
});

test("a page that turns stale while open stops its clocks at the last update, and an update starts them again", async () => {
  const doc = suiteDelivery();
  const newer = structuredClone(doc);
  newer.state.version += 1;
  newer.state.meta.updatedAt = later(CUT, 6000);
  const seen = await open(PAGES.suite.page(), later(CUT, 60), [at(later(CUT, 5400)), tick, at(later(CUT, 5401)), tick, at(later(CUT, 6000)), tick,
    { push: newer }, at(later(CUT, 6005)), tick], { store: { read: "pending" } });
  expect(suiteClock(seen[0])).toBe("51m 00s");
  // At ninety minutes to the second it is still current; a second later it isn't.
  expect(suiteClock(seen[2])).toBe("2h 20m 00s");
  expect(sentence(seen[2])).toContain("is running");
  expect(suiteClock(seen[4])).toBe("50m 00s");
  expect(sentence(seen[4])).toContain("was running when last updated: 50 min");
  expect(suiteClock(seen[6])).toBe("50m 00s");
  expect(suiteClock(seen[7])).toBe("2h 30m 00s");
  expect(sentence(seen[7])).toContain("is running");
  expect(suiteClock(seen[9])).toBe("2h 30m 05s");
});

test("a run's own one-second tick stops the page as it turns stale, without waiting for the page's slower redraw", async () => {
  // Only the timers a redraw sets every second are kept, so the page's own thirty-second one plays no part.
  const rows = [];
  const doc = suiteDelivery();
  const seen = await open(PAGES.suite.page(), later(CUT, 60), [{ run: (window) => {
    window.setInterval = (callback, every) => { if (every === 1000) rows.push(callback); return 0; };
  } }, { push: doc }, { run: (window) => {
    window.Date.now = () => Date.parse(later(CUT, 5401));
    rows.forEach((callback) => callback());
  } }], { store: { read: "pending" } });
  expect(rows.length).toBeGreaterThan(0);
  expect(suiteClock(seen[2])).toBe("51m 00s");
  expect(suiteClock(seen[3])).toBe("50m 00s");
  expect(sentence(seen[3])).toContain("was running when last updated");
});

test("a record not written for two hours keeps its clocks running while a supervisor's list is current", async () => {
  const reader = later(CUT, 7200);
  const needs = list({ at: later(reader, -60), staleAfter: later(reader, 120) });
  const seen = await open(PAGES.suite.page(needs), reader, [at(later(reader, 5)), tick]);
  expect(suiteClock(seen[0])).toBe("2h 50m 00s");
  expect(suiteClock(seen[2])).toBe("2h 50m 05s");
  expect(sentence(seen[2])).toContain("is running");
  expect(seen[0].app.querySelector(".now-fact")).toBeNull();
  expect(seen[0].app.querySelector(".fact.since").classList.contains("stale")).toBe(false);
  // Without the list, the same record is out of date.
  const [alone] = await open(PAGES.suite.page(), reader);
  expect(suiteClock(alone)).toBe("50m 00s");
});

test("a silent or stopped supervisor stops the clocks at the latest of the record's write and its list", async () => {
  const reader = later(CUT, 3600);
  const quiet = list({ at: later(CUT, 600), staleAfter: later(CUT, 780) });
  const [silent] = await open(PAGES.suite.page(quiet), reader);
  expect(suiteClock(silent)).toBe("1h 00m 00s");
  expect(silent.app.querySelector(".now-fact").textContent).toBe("Last update 50 minutes ago · may be out of date");
  const early = { running: false, at: minute(300), items: [] };
  const [stopped] = await open(PAGES.suite.page(early), reader);
  expect(suiteClock(stopped)).toBe("50m 00s");
  expect(stopped.app.querySelector(".now-fact").textContent).toBe("Updates stopped 2 hours ago · may be out of date");
});

test("the hosted page's last confirmation counts as an update, and a clock ahead of the reader's never runs a time past it", async () => {
  const reader = later(CUT, 4 * 3600);
  const hosted = (confirmed) => ({ run: (window) => { window.deliveryStateStore = { confirmedAt: () => confirmed }; } });
  const seen = await open(PAGES.suite.page(), reader, [hosted(Date.parse(reader) - 5000), tick, hosted(Date.parse(CUT) + 600000), tick,
    hosted(Date.parse(reader) + 60000), tick, hosted(null), tick]);
  expect(suiteClock(seen[0])).toBe("50m 00s");
  expect(suiteClock(seen[2])).toBe("4h 50m 00s");
  expect(suiteClock(seen[4])).toBe("1h 00m 00s");
  expect(suiteClock(seen[6])).toBe("4h 50m 00s");
  expect(suiteClock(seen[8])).toBe("50m 00s");
});

test("a rerun on the main line and an estimated start don't promise anything on a stale page", async () => {
  const doc = landingDelivery();
  doc.state.meta.checking.now.steps = [{ label: "app", state: "failed", startedAt: minute(341), finishedAt: minute(345) }];
  doc.state.meta.checking.now.baseRerun = { startedAt: minute(350), checks: ["app"] };
  doc.state.queue.push({ ...doc.state.queue[0], subject: "D1", title: "Work D1", stage: "queued", order: 2, head: "d".repeat(40) });
  doc.estimates = { D1: { position: 2, expectedStart: minute(361) } };
  const [, shown] = await open(PAGES.landing.page(), readerOf("landing", 3), [{ click: '[data-subject="C1"]' }]);
  expect(shown.app.textContent).not.toContain("any moment now");
  const { pageWithRuns } = await import("./support.mjs");
  const [, picked] = await open(pageWithRuns(doc, {}, { config: { spec: "delivery-views-config/1" } }), readerOf("landing", 3), [{ click: '[data-subject="D1"]' }]);
  expect(picked.app.querySelector(".ck-rerun").textContent).toContain("running 10m when last updated");
  expect(picked.app.textContent).toContain("Position 2 in line · was expected to start around Oct 30, 12:01 pm (estimate)");
});

test("a hub that turns stale while open stops its ages and says so, a current one doesn't, and a finished program never does", async () => {
  const { cut, page } = PAGES.hub;
  const quiet = (shot) => shot.app.querySelector('.program-line[data-row="1"] .line-health').textContent;
  const ages = (shot) => shot.app.querySelector(".program-membership span").textContent;
  const drawn = page();
  const marked = [];
  const note = { run: (window) => { marked.push(window.document.getElementById("app").getAttribute("data-clock")); } };
  const seen = await open(drawn, later(cut, 5400), [at(later(cut, 5401)), tick, note, at(later(cut, 5400)), tick, note]);
  // No line keeps its live halo while the clocks are stopped.
  expect(marked).toEqual(["stopped", null]);
  expect(readFileSync(path.join(ROOT, "skills", "delivery-views", "assets", "program.css"), "utf8"))
    .toContain('#app[data-clock="stopped"] .map-mark .halo { fill: none; }');
  expect([quiet(seen[0]), ages(seen[0]).includes("may be out of date")]).toEqual(["quiet 8 h", false]);
  expect([quiet(seen[2]), ages(seen[2]).includes("may be out of date")]).toEqual(["quiet 7 h", true]);
  // The hosted hub's last confirmation counts as an update.
  const confirmed = await open(drawn, later(cut, 86400), [{ run: (window) => {
    window.deliveryProgramHosted = { confirmedAt: () => Date.parse(cut) + 86400000 - 5000 };
  } }, tick]);
  expect([quiet(confirmed[0]), quiet(confirmed[2])]).toEqual(["quiet 7 h", "quiet 31 h"]);
  const done = await open(drawn.replace('"state":"Underway"', '"state":"Complete"').replace('"state": "Underway"', '"state": "Complete"'), later(cut, 86400));
  expect(ages(done[0])).not.toContain("may be out of date");
});
