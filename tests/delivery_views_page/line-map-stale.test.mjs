// A page that may be out of date stops its clocks at its last update: every running time, on the line map and on the
// hub, is measured to that update and never to the reader's clock, a run says it was running when last updated, and its
// mark is still. The clocks run while the page is current, stop when it turns stale while open, and start again when an
// update arrives. The page's own age always keeps the reader's clock.
process.env.TZ = "UTC";

import { readFileSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";

import { ROOT, expect, openPage, pageWithRuns } from "./support.mjs";
import { minute } from "./plan-fixtures.mjs";
import { NOW as HUB_CUT, crossLine, line, program, recordFor, renderProgram } from "./program-fixtures.mjs";
import { runFile } from "./lane-run-fixtures.mjs";
import { CLOCKS, CUT, PAGES, READERS, lengthIn, readerOf, suiteDelivery, landingDelivery } from "./stale-fixtures.mjs";

const realNow = Date.now;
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
  for (const readers of READERS) {
    test(`the stale fixture's ${name} page reads the same ${readers.join(" and ")} hours after its cut, each running time ending at the cut`, async () => {
      const clocks = CLOCKS.filter((each) => each.page === name);
      const drawn = page();
      const ages = [], words = clocks.map(() => []);
      for (const hours of readers) {
        const reader = readerOf(name, hours);
        // Each clock is read as the page opens, and again after its timers have run a minute on.
        const taken = [...steps];
        const reads = [];
        const read = () => {
          clocks.forEach((clock, at) => { if (!clock.show) reads.push([at, taken.length]); });
          clocks.forEach((clock, at) => { if (clock.show) { taken.push(clock.show); reads.push([at, taken.length]); } });
          taken.push(...steps);
        };
        read();
        taken.push(at(later(reader, 65)), tick, tick);
        read();
        const seen = await open(drawn, reader, taken);
        for (const [index, shot] of reads) words[index].push(clocks[index].reads(seen[shot].app));
        ages.push(seen[0].app.querySelector(name === "hub" ? ".program-membership span" : ".fact.since .fact-value").textContent);
      }
      clocks.forEach((clock, index) => {
        const spent = (Date.parse(cut) - Date.parse(clock.since)) / 1000;
        const read = lengthIn(words[index][0]);
        if (!read || Math.abs(read.seconds - spent) >= read.unit) throw new Error(`${clock.name} says ${JSON.stringify(words[index][0])}, not ${spent} seconds`);
        if (new Set(words[index]).size !== 1) throw new Error(`${clock.name} differs between readers or after a tick: ${JSON.stringify(words[index])}`);
      });
      // The page's own age is the reader's.
      expect(ages.map((age) => lengthIn(age).seconds / 3600)).toEqual(readers);
    });
  }
}

test("a cut far older than its run's usual time shows the run to that cut, still, as running when last updated, and Now agrees", async () => {
  const [shown] = await open(PAGES.suite.page(), readerOf("suite", 72));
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
  const [, shown] = await open(PAGES.landing.page(), readerOf("landing", 72), PAGES.landing.open);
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
  await open(PAGES.landing.page(), CUT, [note, at(readerOf("landing", 72)), tick, note]);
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

for (const [name, doc, reads, before, after] of [["suite", suiteDelivery, suiteClock, "51m 00s", "50m 00s"],
  ["landing", landingDelivery, (shot) => shot.app.querySelector(".checking .ck-run-time b").textContent, "16m 00s", "15m 00s"]]) {
  test(`a run's own one-second tick stops the ${name} page as it turns stale, without waiting for the page's slower redraw`, async () => {
    // Only the timers a redraw sets every second are kept, so the page's own thirty-second one plays no part.
    const rows = [];
    const seen = await open(PAGES[name].page(), later(CUT, 60), [{ run: (window) => {
      window.setInterval = (callback, every) => { if (every === 1000) rows.push(callback); return 0; };
    } }, { push: doc() }, { run: (window) => {
      window.Date.now = () => Date.parse(later(CUT, 5401));
      rows.forEach((callback) => callback());
    } }], { store: { read: "pending" } });
    expect(rows.length).toBeGreaterThan(0);
    expect([reads(seen[2]), reads(seen[3])]).toEqual([before, after]);
    expect(sentence(seen[3])).toMatch(/was (running|being checked) when last updated/);
  });
}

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

const drawnPage = (doc) => pageWithRuns(doc, {}, { config: { spec: "delivery-views-config/1" } });

test("a rerun on the main line and an estimated start promise nothing on a stale page", async () => {
  const doc = landingDelivery();
  doc.state.meta.checking.now.steps = [{ label: "app", state: "failed", startedAt: minute(341), finishedAt: minute(345) }];
  doc.state.meta.checking.now.baseRerun = { startedAt: minute(350), checks: ["app"] };
  // The check's own history gives the rerun an end after the cut, which a current page says.
  doc.state.meta.checkHistory = { checks: { app: { seconds: [1500] } } };
  doc.state.queue.push({ ...doc.state.queue[0], subject: "D1", title: "Work D1", stage: "queued", order: 2, head: "d".repeat(40) });
  doc.estimates = { D1: { position: 2, expectedStart: minute(361) } };
  const page = drawnPage(doc);
  const [current] = await open(page, CUT);
  expect(current.app.querySelector(".ck-rerun").textContent).toContain("The main line is rerunning it to tell whose failure it is · about 15 minutes left.");
  const [, picked, checked] = await open(page, readerOf("landing", 72), [{ click: '[data-subject="D1"]' }, { click: '[data-subject="B1"]' }]);
  expect(picked.app.querySelector(".ck-rerun").textContent)
    .toBe("app failed. The main line was rerunning it to tell whose failure it is · running 10m when last updated.");
  expect(picked.app.querySelector(".ck-h-words").textContent).toBe("Failed · was rerunning on the main line · B1");
  expect(sentence(picked)).toContain("B1 failed a check, which was being rerun on the main line when last updated.");
  expect(picked.app.textContent).toContain("Position 2 in line · was expected to start around Oct 30, 12:01 pm (estimate)");
  expect(checked.app.querySelector("#detail .d-stage").textContent).toContain("Failed · was rerunning on the main line · 10m when last updated");
});

test("a stale batch was being checked together when last updated", async () => {
  const doc = landingDelivery();
  doc.state.queue.push({ ...doc.state.queue[0], subject: "B2", title: "Work B2", order: 2, head: "b".repeat(40) });
  doc.journal.at(-1).data = { batch: ["B1", "B2"] };
  const page = drawnPage(doc);
  const [current] = await open(page, CUT);
  expect([current.app.querySelector(".ck-h-words").textContent, sentence(current)])
    .toEqual(["Being checked together · 2 pieces", "0 of 5 stories are in. B1 and B2 are being checked together."]);
  const [stale] = await open(page, readerOf("landing", 72));
  expect([stale.app.querySelector(".ck-h-words").textContent, sentence(stale)])
    .toEqual(["Was being checked together · 2 pieces", "0 of 5 stories are in. B1 and B2 were being checked together when last updated."]);
});

test("nothing on a stopped page says now or streams along the line: the marks, the suite's step, the run line and the lanes", async () => {
  const live = (app) => app.querySelector('.now-mark[data-state="live"] .sr').textContent;
  const tip = async (now) => (await open(PAGES.suite.page(), now, [{ hover: '[data-step="suite"]' }]))[1].app;
  const current = await tip(CUT), stale = await tip(readerOf("suite", 72));
  expect([live(current), live(stale)]).toEqual([", now", ", in progress when last updated"]);
  expect(current.querySelector(".mg-tip").textContent).toContain("Suite · now");
  expect(stale.querySelector(".mg-tip").textContent).toContain("Suite · when last updated");
  expect(readFileSync(path.join(ROOT, "skills", "delivery-views", "assets", "line-map.css"), "utf8"))
    .toContain('#app[data-clock="stopped"] .now-mark.is-live .now-dot { box-shadow: none; }');
  // The line laid out as a browser would, so the stream from the story being checked has somewhere to run.
  const lay = { run: (window) => {
    const sized = (width, height) => {
      Object.defineProperty(window.HTMLElement.prototype, "clientWidth", { configurable: true, get() { return this.classList.contains("lines-track") ? width : 0; } });
      Object.defineProperty(window.HTMLElement.prototype, "clientHeight", { configurable: true, get() { return this.classList.contains("lines-track") ? height : 0; } });
    };
    sized(1200, 300);
    window.Element.prototype.getBoundingClientRect = function () {
      const stop = this.classList.contains("stop-btn"), left = stop ? 500 : 0;
      return { left, right: left + 18, top: 0, bottom: 18, width: stop ? 18 : 1200, height: 18 };
    };
  } };
  const [, , running, , stopped] = await open(PAGES.landing.page(), CUT, [lay, { push: landingDelivery() }, at(readerOf("landing", 72)), tick],
    { store: { read: "pending" }, motion: {} });
  expect(running.app.querySelectorAll(".flow-shot, .flow-trunk").length).toBeGreaterThan(0);
  expect(stopped.app.querySelectorAll(".flow-shot, .flow-trunk").length).toBe(0);
  expect([running, stopped].map((shot) => / to (now|the last update): /.exec(shot.app.querySelector("svg.run-line").getAttribute("aria-label"))[1]))
    .toEqual(["now", "the last update"]);
});

test("the staleness rule's other rows: a list with no end to its currency, one that can't be read, and the facts' own words", async () => {
  const reader = later(CUT, 3600);
  const facts = (shot) => { const fact = shot.app.querySelector(".fact.since"); return [fact.classList.contains("stale"), fact.querySelector(".fact-value").textContent]; };
  // A running supervisor's list that never says when it goes out of date can't call the page current.
  const [endless] = await open(PAGES.suite.page({ running: true, at: CUT, items: [] }), reader);
  expect([suiteClock(endless), facts(endless)]).toEqual(["50m 00s", [true, "Updated an hour ago"]]);
  // A list that can't be read is no update, whatever time it names, and the record alone decides.
  const unreadable = { unreadable: true, at: later(CUT, 5000) };
  const [fresh] = await open(PAGES.suite.page(unreadable), reader);
  expect([suiteClock(fresh), facts(fresh)[0]]).toEqual(["1h 50m 00s", false]);
  const [old] = await open(PAGES.suite.page(unreadable), later(CUT, 7200));
  expect([suiteClock(old), facts(old)]).toEqual(["50m 00s", [true, "No update for 2h"]]);
  // "No update for" counts from the last thing heard, not from the record's own write.
  const confirmed = await open(PAGES.suite.page(), later(CUT, 4 * 3600), [{ run: (window) => {
    window.deliveryStateStore = { confirmedAt: () => Date.parse(CUT) + 3600000 };
  } }, tick]);
  expect([facts(confirmed[2]), confirmed[2].app.querySelector(".now-fact").textContent])
    .toEqual([[true, "No update for 3h"], "No update for 3 hours · may be out of date"]);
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

test("a hub built hours ago is current while a member is heard from, on opening and as it re-reads itself, and stops once none is", async () => {
  // `program-view` last rebuilt program.json two hours before the page is drawn; the members' lists are two minutes old.
  const lines = [line(1, "Building", { stops: [1, 3], marks: [{ kind: "quiet" }] }), line(2, "Waiting", { stops: [0, 2], waitingOn: ["Legal"] })];
  const built = { ...program(lines, { state: "Underway", headline: "Line 1 is running: 1 of 3 stops." }), updated: later(HUB_CUT, -7200) };
  const drawn = renderProgram(built);
  const said = (shot) => [shot.app.querySelector('.program-line[data-row="1"] .line-health').textContent, shot.app.querySelector(".attention-age").textContent,
    shot.app.querySelector(".program-membership span").textContent.includes("may be out of date")];
  const heardAt = (page) => JSON.parse(/id="program-heard">([^<]*)</.exec(page)[1]);
  expect(heardAt(drawn)).toBe(later(HUB_CUT, -120).replace(".000Z", "Z"));
  const [opened] = await open(drawn, HUB_CUT);
  expect(said(opened)).toEqual(["quiet 7 h", "46 h", false]);
  // Two hours on with no word, it stops at the last one; a re-read in which only that time moved starts it again.
  const newer = drawn.replace(/(id="program-heard">)[^<]*/, `$1${JSON.stringify(later(HUB_CUT, 7190))}`);
  const address = "http://localhost/program/program";
  const answers = [drawn, newer];
  const seen = await open(drawn, HUB_CUT, [at(later(HUB_CUT, 7200)), tick, { asked: 1 }, tick, { asked: 2 }],
    { rendered: () => answers.shift() ?? newer, address, fetchAt: address, scroll: { y: 0 } });
  expect(said(seen[3])).toEqual(["quiet 6 h", "45 h", true]);
  expect(said(seen[5])).toEqual(["quiet 9 h", "2 d", false]);
});

test("a hub stays current through a re-read, and through one whose lines changed though its document's own time stayed old", async () => {
  // Rebuilt two hours before; the second line's list is the latest word of any member.
  const lines = (stops) => [line(1, "Building", { stops: [1, 3], marks: [{ kind: "stale" }] }), line(2, "Building", { stops })];
  const built = (stops) => ({ ...program(lines(stops), { state: "Underway", headline: "Line 1 is running: 1 of 3 stops." }), updated: later(HUB_CUT, -7200) });
  const drawn = renderProgram(built([0, 2]));
  const heardAt = (page, value) => page.replace(/(id="program-heard">)[^<]*/, `$1${JSON.stringify(value)}`);
  const stale = (shot) => shot.app.querySelector(".program-membership span").textContent.includes("may be out of date");
  const address = "http://localhost/program/program";
  // A minute past the first word's ninety minutes, each re-read brings a later one: alone first, then with new lines.
  const answers = [heardAt(drawn, later(HUB_CUT, 5000)), heardAt(renderProgram(built([1, 2])), later(HUB_CUT, 12000))];
  const seen = await open(drawn, HUB_CUT, [at(later(HUB_CUT, 5400)), tick, { asked: 1 }, at(later(HUB_CUT, 12100)), tick, { asked: 2 }],
    { rendered: () => answers.shift() ?? null, address, fetchAt: address, scroll: { y: 0 } });
  expect([stale(seen[0]), stale(seen[3]), stale(seen[6])]).toEqual([false, false, false]);
  expect([seen[3], seen[6]].map((shot) => shot.app.querySelector('.program-line[data-row="2"] .line-count').textContent)).toEqual(["0 of 2", "1 of 2"]);
});

test("the hub's last word is the latest of its members': a list, a journal entry, a hosted copy's read, or a run's advance", async () => {
  const heard = (rows, records = {}) => JSON.parse(/id="program-heard">([^<]*)</.exec(renderProgram(program(rows, { state: "Underway", headline: "Line 1 is running." }), { records }))[1]);
  const [first, second] = [line(1, "Building", { stops: [0, 1], marks: [{ kind: "stale" }] }), line(2, "Building", { stops: [0, 1] })];
  const before = (seconds) => later(HUB_CUT, -seconds).replace(".000Z", "Z");
  // The first line's list is two hours old and its journal ten minutes; the second's list is two minutes old.
  expect(heard([first, second])).toBe(before(120));
  expect(heard([second, { ...first, row: 3 }])).toBe(before(120));
  expect(heard([first])).toBe(before(600));
  const run = recordFor(first);
  run.journal.push({ id: 9, at: before(3600), kind: "lane.run.started", lane: "lane-1", subject: "PH-1-1", data: { run: runFile().run, kind: "check", head: runFile().head, total: 5 } });
  run.files = { "lane-runs/PH-1-1.json": runFile({ advancedAt: before(60) }) };
  expect(heard([first], { 1: run })).toBe(before(60));
  // A hosted copy was last heard from when the hub last read it, whatever its list says.
  const read = Date.parse(heard([crossLine(1, "Building", "billing", { stops: [0, 1], hosted: `https://views.example/d/${"a".repeat(64)}` })]));
  expect(Math.abs(read - realNow()) < 120000).toBe(true);
});

test("on a stale page a queued story and a no-change hand-off still say when they were handed over, by the reader's clock", async () => {
  const doc = landingDelivery();
  doc.state.queue.push({ ...doc.state.queue[0], subject: "D1", title: "Work D1", stage: "queued", order: 2, head: "d".repeat(40) });
  doc.journal.push({ ...doc.journal.find((entry) => entry.kind === "candidate.handed"), id: 90, at: minute(300), subject: "D1" });
  doc.state.planned.push({ subject: "H1", title: "Work H1", lane: "lane-2", stage: "review", noChange: { handedAt: minute(300) } });
  const [, queued, unchanged] = await open(drawnPage(doc), readerOf("landing", 3), [{ click: '[data-subject="D1"]' }, { click: '[data-subject="H1"]' }]);
  expect([queued, unchanged].map((shot) => shot.app.querySelector("#detail .d-stage-time").textContent)).toEqual([" · Handed over 4 hours ago", " · Handed over 4 hours ago"]);
});
