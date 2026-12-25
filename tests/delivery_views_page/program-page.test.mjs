// The program hub on the local live view: how many lines closed over the program's name, the attention list (every
// decision only the operator makes, then whom lines wait on), the network map (each member a line in its lane colour with
// its stories as stops, stacked lines branching off the line they were cut from, lines converging on each QA station and
// then main, plan-side lines dashed) and the Lines list, one phrase per line with closed lines folded, on the shared page
// controller.
import { test } from "node:test";

import { expect, openPage } from "./support.mjs";
import { runFile } from "./lane-run-fixtures.mjs";
import { BOARDS, HOSTED, HOSTED_TWO, NOW, line, program, record, recordFor, renderProgram, renderProgramRaw } from "./program-fixtures.mjs";

const ADDRESS = "http://localhost/program/program";
async function open(page, scenario = {}) {
  return openPage(page, { store: false, scroll: { y: 0 }, now: NOW, ...scenario });
}
function marks(app) {
  return [...app.querySelectorAll(".map-line")].map((group) => {
    const mark = group.querySelector(".map-mark");
    return [Number(group.getAttribute("data-row")), mark.getAttribute("data-shape"),
      ["held", "wait"].filter((name) => mark.classList.contains(name)).join(",")];
  });
}
function dashed(app) {
  return [...app.querySelectorAll(".map-line")].filter((group) => group.querySelector(".map-track").classList.contains("dashed"))
    .map((group) => Number(group.getAttribute("data-row")));
}
/** Each row of the Lines list: its number, title and one phrase. */
function rows(app) {
  return [...app.querySelectorAll(".program-line")].map((row) => [row.querySelector(".line-number").textContent,
    row.querySelector(".line-title").textContent, row.querySelector(".line-state").textContent]);
}
/** Each attention row: its kind as said (hidden after the first of its kind), what it says, its chips, "+N" and age. */
function attention(app) {
  return [...app.querySelectorAll(".attention-row")].map((row) => [row.querySelector(".attention-kind").textContent,
    row.querySelector(".attention-what").textContent, [...row.querySelectorAll(".chip")].map((chip) => Number(chip.textContent)),
    row.querySelector(".attention-more")?.textContent ?? null, row.querySelector(".attention-age").textContent]);
}
function eyebrow(app) { return app.querySelector(".program-eyebrow").textContent; }
/** The lines faded, and the lines brought forward, on the map and in the list, as `tag:row`. */
function lit(app) {
  const said = (selector) => [...app.querySelectorAll(selector)].map((node) => `${node.tagName.toLowerCase()}:${node.getAttribute("data-row")}`);
  return { faded: said(".map-line.faded, .program-line.faded"), hit: said(".map-line.hit, .program-line.hit") };
}
/** Where a line's thin run into a station ends, as numbers: the station's centre less its ring's radius along the row. */
function runEnd(app, row) {
  const d = app.querySelector(`.map-line[data-row="${row}"] .map-run`).getAttribute("d");
  return d.match(/-?\d+(?:\.\d+)?/g).map(Number).slice(-2);
}
function centre(node) { return node.getAttribute("transform").match(/-?\d+(?:\.\d+)?/g).map(Number); }
/** A track's path, as numbers: each command's points. */
function points(app, row) {
  const d = app.querySelector(`.map-line[data-row="${row}"] .map-track`).getAttribute("d");
  return d.match(/-?\d+(?:\.\d+)?/g).map(Number);
}

test("the Drafting board: nothing closed, nothing needs you, every line dashed and plan-side, nothing coloured", async () => {
  const [shown] = await open(renderProgram(BOARDS.drafting()));
  expect(shown.app.querySelector("h1.title").textContent).toBe("Admin data layer");
  expect(eyebrow(shown.app)).toBe("0 of 4 closed");
  expect(attention(shown.app)).toEqual([]);
  expect(shown.app.querySelector(".attention-none").textContent).toBe("No decisions or outside waits reported.");
  expect(marks(shown.app)).toEqual([[1, "planning", ""], [2, "proposed", ""], [3, "proposed", ""], [4, "proposed", ""]]);
  expect(dashed(shown.app)).toEqual([1, 2, 3, 4]);
  // A title-only row is drawn and listed, named by its row, with no key.
  expect(rows(shown.app)[2]).toEqual(["3", "Reports", "Not planned"]);
  expect(shown.app.querySelector('.program-line[data-row="3"] .line-note').textContent).toBe("No key yet");
  // Each line is named above its track by its row and title, and under it in the mono face by what it is.
  expect(shown.app.querySelector('.map-line[data-row="3"] .map-label').textContent).toBe("3 · Reports");
  expect(shown.app.querySelector('.map-line[data-row="3"] .map-note').textContent).toBe("not planned");
});

test("the Underway-needs-you board: colour only on Needs you (held), and the attention list holds every decision in line order", async () => {
  const [shown] = await open(renderProgram(BOARDS.needsYou()));
  expect(marks(shown.app)).toEqual([[1, "closed", ""], [2, "live", "held"], [3, "proposed", ""], [4, "proposed", ""]]);
  expect(rows(shown.app).slice(0, 2)).toEqual([["1", "Epic 1", "Closed"], ["2", "Epic 2", "Needs you"]]);
  // Line 1 closed with its ship pull request open: merging it is the operator's call, first as line 1 is first.
  expect(attention(shown.app)).toEqual([["Needs you", "Merge its ship pull request", [1], null, ""],
    ["·", "Approve the base merge", [2], null, "30 min"]]);
  expect([...shown.app.querySelectorAll(".attention-row")].map((row) => row.getAttribute("data-kind"))).toEqual(["held", "held"]);
  expect(shown.app.querySelector(".attention-kind.cont")).toBeTruthy();
  // 5 of 7: its record holds five landed stories and two to come.
  expect([...shown.app.querySelectorAll('.map-line[data-row="2"] .map-stop')].map((stop) => stop.getAttribute("class")))
    .toEqual(["map-stop done", "map-stop done", "map-stop done", "map-stop done", "map-stop done", "map-stop todo", "map-stop todo"]);
  expect(shown.app.querySelector('.program-line[data-row="2"] .line-count').textContent).toBe("5 of 7");
  expect(shown.app.querySelector('.program-line[data-row="1"] .line-count').textContent).toBe("3 merged");
  // The chips are numbered in their lines' colours, set through the style object.
  expect([...shown.app.querySelectorAll(".chip")].map((chip) => chip.style.getPropertyValue("--c"))).toEqual(["var(--l1)", "var(--l2)"]);
});

test("the Releasing board: each line branches off the one it was cut from, and the QA lines converge on dev-alt-8, then main", async () => {
  const [shown] = await open(renderProgram(BOARDS.releasing()));
  expect(eyebrow(shown.app)).toBe("3 of 4 closed");
  expect(marks(shown.app)).toEqual([[1, "station", ""], [2, "station", ""], [3, "station", ""], [4, "ready", ""]]);
  expect(dashed(shown.app)).toEqual([4]);
  // Line 1 runs from the map's left along its own row (rows are 90 apart, from 70), at least as far as its words run;
  // line 2 leaves line 1's row where line 1 ends, on a 90-long S-curve onto its own; line 3 leaves line 2's; line 4,
  // Ready, line 3's.
  const tracks = [1, 2, 3, 4].map((row) => shown.app.querySelector(`.map-line[data-row="${row}"] .map-track`).getAttribute("d"));
  expect(tracks).toEqual([
    "M40 70L258 70",
    "M258 70C303 70 303 160 348 160L576 160",
    "M576 160C621 160 621 250 666 250L894 250",
    "M894 250C939 250 939 340 984 340L1134 340",
  ]);
  // One QA station, named by its branch, and main beyond it; each In QA line runs on, thin, into the station's ring.
  const stations = [...shown.app.querySelectorAll(".map-station")].map((node) => [node.getAttribute("class"), node.getAttribute("data-branch")]);
  expect(stations).toEqual([["map-station qa", "dev-alt-8"], ["map-station main", "main"]]);
  const station = centre(shown.app.querySelector(".map-station.qa"));
  for (const row of [1, 2, 3]) expect(runEnd(shown.app, row)).toEqual([station[0] - 11, station[1]]);
  expect(shown.app.querySelectorAll('.map-line[data-row="4"] .map-run')).toHaveLength(0);
  expect(shown.app.querySelectorAll(".map-trunk")).toHaveLength(1);
  // In the list the three closed lines fold into one row under the line still to come.
  expect(rows(shown.app)).toEqual([["4", "Epic 4", "Plan reviewed"]]);
  expect(shown.app.querySelector(".program-fold .fold-said").textContent).toBe("3 closed · 1, 2, 3");
});

test("the Complete board: every line runs into main, with no QA station", async () => {
  const [shown] = await open(renderProgram(BOARDS.complete()));
  expect(eyebrow(shown.app)).toBe("4 of 4 closed");
  expect(marks(shown.app)).toEqual([[1, "main", ""], [2, "main", ""], [3, "main", ""], [4, "main", ""]]);
  expect(shown.app.querySelectorAll(".map-station.qa")).toHaveLength(0);
  const main = centre(shown.app.querySelector(".map-station.main"));
  for (const row of [1, 2, 3, 4]) expect(runEnd(shown.app, row)).toEqual([main[0] - 10, main[1]]);
  expect(shown.app.querySelector(".program-fold .fold-said").textContent).toBe("4 closed · 1, 2, 3, 4");
});

test("a line cut from a later row is drawn off that row all the same", async () => {
  const doc = program([line(1, "Closed", { stops: [2, 2], dashed: false }), line(2, "Building", { stops: [1, 3], from: 3, dashed: false, cutFrom: "integration-PH-3" }),
    line(3, "Closed", { stops: [4, 4], dashed: false })], { state: "Underway", headline: "Line 2 is running: 1 of 3 stops." });
  const [shown] = await open(renderProgram(doc));
  const two = points(shown.app, 2), three = points(shown.app, 3);
  // Line 2 leaves line 3's row (row 3 is the third, at 250) where line 3 ends.
  expect(two[1]).toBe(250);
  expect(two[0]).toBe(three[2]);
});

test("a member's stories are its stops: hover names the story, lane and when it landed, and a click opens it in that delivery's live view", async () => {
  const records = { 2: record([["PH-21", "merged", "lane-1", "Read the table"], ["PH-22", "merged", "lane-2"], ["PH-23", "review", "lane-2"]]) };
  const page = renderProgram(BOARDS.needsYou(), { records, servers: { 2: "127.0.0.1:8123" } });
  const [shown, pointed, left] = await open(page, { steps: [{ hover: '.map-line[data-row="2"] [data-subject="PH-21"]' },
    { leave: '.map-line[data-row="2"] [data-subject="PH-21"]' }] });
  const stops = [...shown.app.querySelectorAll('.map-line[data-row="2"] .map-stop-at')];
  expect(stops.map((stop) => [stop.getAttribute("data-subject"), stop.querySelector(".map-stop").getAttribute("class")]))
    .toEqual([["PH-21", "map-stop done"], ["PH-22", "map-stop done"], ["PH-23", "map-stop todo"]]);
  expect(stops.map((stop) => stop.getAttribute("href"))).toEqual(["http://127.0.0.1:8123/?story=PH-21#line",
    "http://127.0.0.1:8123/?story=PH-22#line", "http://127.0.0.1:8123/?story=PH-23#line"]);
  expect(pointed.app.querySelector(".map-tip").hidden).toBe(false);
  expect(pointed.app.querySelector(".map-tip").textContent).toBe("Read the table · lane-1 · landed 1 Dec 00:30 UTC");
  expect(left.app.querySelector(".map-tip").hidden).toBe(true);
  expect(stops[2].getAttribute("aria-label")).toBe("Story PH-23 · lane-2 · not landed (PH-2)");
  // Each record line's stops are its own record's stories: line 1's three, all landed.
  expect([...shown.app.querySelectorAll('.map-line[data-row="1"] .map-stop-at')].map((stop) => stop.getAttribute("data-subject")))
    .toEqual(["PH-1-1", "PH-1-2", "PH-1-3"]);
  // And its state is read from it afresh: this record asks nothing and holds a story at review, so line 2 is in review.
  expect(rows(shown.app).find((row) => row[0] === "2")[2]).toBe("In review");
  expect(attention(shown.app).map((row) => row[1])).toEqual(["Merge its ship pull request"]);
});

test("a stop of a delivery no live server shows names itself but opens nothing", async () => {
  const records = { 2: record([["PH-21", "merged", "lane-1"]]) };
  const [shown] = await open(renderProgram(BOARDS.needsYou(), { records }));
  const stop = shown.app.querySelector('.map-line[data-row="2"] [data-subject="PH-21"]');
  expect(stop.tagName.toLowerCase()).toBe("g");
  expect(stop.getAttribute("tabindex")).toBe("0");
  expect(stop.hasAttribute("href")).toBe(false);
  expect(shown.app.querySelector('.program-line[data-row="2"] a.line-open')).toBeNull();
});

test("each row opens its delivery's live view, or its plan preview, where a live server shows it", async () => {
  const doc = program([line(1, "Building", { stops: [0, 1], dashed: false }), line(2, "Ready", { found: { source: "preview", path: "/nowhere/2" } }),
    line(3, "Planning")], { state: "Underway", headline: "Line 1 is running: 0 of 1 stops." });
  const [shown] = await open(renderProgram(doc, { servers: { 1: "127.0.0.1:8001", 2: "127.0.0.1:8002", 3: "127.0.0.1:8003" } }));
  const opens = [...shown.app.querySelectorAll(".program-line")].map((row) => {
    const link = row.querySelector("a.line-open");
    return link ? [link.getAttribute("href"), link.getAttribute("title")] : null;
  });
  // A plan-only line has no server of its own: the server list can't name a folder it never had.
  expect(opens).toEqual([["http://127.0.0.1:8001/", "Open its live view"], ["http://127.0.0.1:8002/", "Open its plan preview"], null]);
});

test("picking a line in the list fades the others on the map and in the list, and picking it again brings them back", async () => {
  const doc = program([line(1, "Building", { stops: [1, 2], dashed: false }), line(2, "Building", { stops: [0, 2], dashed: false }),
    line(3, "Idle", { stops: [0, 1], dashed: false }), line(4, "Ready")], { state: "Underway", headline: "Line 1 is running: 1 of 2 stops." });
  const [, picked, unpicked] = await open(renderProgram(doc), { steps: [{ click: '.program-line[data-row="2"] .line-pick' },
    { click: '.program-line[data-row="2"] .line-pick' }] });
  expect(lit(picked.app)).toEqual({ faded: ["g:1", "g:3", "g:4", "li:1", "li:3", "li:4"], hit: ["g:2", "li:2"] });
  expect(picked.app.querySelector('.program-line[data-row="2"] .line-pick').getAttribute("aria-pressed")).toBe("true");
  expect(picked.focused).toBe("pick:PH-2");
  expect(lit(unpicked.app)).toEqual({ faded: [], hit: [] });
  expect(unpicked.app.querySelector('.program-line[data-row="2"] .line-pick').getAttribute("aria-pressed")).toBe("false");
});

test("on a phone the map runs top to bottom", async () => {
  const phone = (window) => { window.matchMedia = (query) => ({ matches: /max-width: 560px/.test(query), addEventListener() {} }); };
  const page = renderProgram(BOARDS.releasing());
  const [wide] = await open(page);
  const [narrow] = await open(page.replace("<script>\n", `<script>\n(${phone.toString()})(window);\n`));
  expect(wide.app.querySelector(".program-map").getAttribute("data-orientation")).toBe("across");
  expect(narrow.app.querySelector(".program-map").getAttribute("data-orientation")).toBe("down");
  const box = (shown) => shown.app.querySelector(".program-map").getAttribute("viewBox").split(" ").map(Number);
  expect(box(wide)[2]).toBeGreaterThan(box(wide)[3]);
  expect(box(narrow)[3]).toBeGreaterThan(box(narrow)[2]);
  // Along is down: line 1 starts at the top of its column.
  expect(points(narrow.app, 1).slice(0, 2)).toEqual([70, 40]);
});

test("the corner carries Go to and the theme switch; Go to lists the program's deliveries and the page's parts", async () => {
  const page = renderProgram(BOARDS.releasing(), { servers: { 1: "127.0.0.1:8001", 3: "127.0.0.1:8003" } });
  const [, opened] = await open(page, { steps: [{ click: ".launch-button" }] });
  // The launcher sits outside #app; read it from the page itself.
  const { JSDOM } = await import("jsdom");
  expect(opened.focused).toBe("input");
  const dom = new JSDOM(page, { runScripts: "dangerously", beforeParse(window) { window.scrollTo = () => {}; } });
  const { document } = dom.window;
  document.querySelector(".launch-button").click();
  const listed = [...document.querySelectorAll(".launcher-item")].map((row) => [row.querySelector(".launcher-lead").textContent, row.querySelector(".launcher-title").textContent]);
  expect(listed).toEqual([["01", "The map"], ["02", "Lines"], ["01", "PH-1: Epic 1"], ["03", "PH-3: Epic 3"]]);
  expect([...document.querySelectorAll(".launcher-group")].map((node) => node.textContent)).toEqual(["This page", "Deliveries"]);
  expect(document.querySelector(".corner .theme-switch")).toBeTruthy();
  expect(document.querySelector(".corner .launch-button")).toBeTruthy();
  dom.window.close();
});

test("an unreadable program document shows the skeleton, and render.py refuses a file that is no program document", async () => {
  const page = renderProgram(BOARDS.drafting()).replace(/(<script type="application\/json" id="delivery-program">)[^<]*/, "$1null");
  const [shown] = await open(page);
  expect(shown.app.querySelector(".program-skeleton")).toBeTruthy();
  expect(shown.app.querySelector(".program-skeleton-said").textContent).toBe("The hub isn't built yet: program-view builds it from the program plan.");
  const refused = renderProgramRaw(BOARDS.drafting(), { text: JSON.stringify({ schemaVersion: "delivery-program/1" }) });
  expect(refused.status).toBe(1);
  expect(refused.stderr).toContain("is no delivery-program/1 document: $: is missing lines, program, updated, warnings");
});

test("a push makes the page read its own address again and redraw the hub it now holds, keeping the reader's pick", async () => {
  const before = renderProgram(BOARDS.drafting());
  const after = renderProgram(BOARDS.needsYou());
  const shots = await open(before, { store: { read: "pending" }, rendered: after, address: ADDRESS, fetchAt: ADDRESS,
    steps: [{ click: '.program-line[data-row="1"] .line-pick' }, { push: { any: true } }, { asked: 1 }] });
  const [, picked, , redrawn] = shots;
  expect(eyebrow(picked.app)).toBe("0 of 4 closed");
  expect(eyebrow(redrawn.app)).toBe("1 of 4 closed");
  expect(attention(redrawn.app).map((row) => row[1])).toEqual(["Merge its ship pull request", "Approve the base merge"]);
  expect(redrawn.source).toBe("live");
  expect(redrawn.app.querySelector('.program-line[data-row="1"] .line-pick').getAttribute("aria-pressed")).toBe("true");
  expect(shots.fetched).toEqual([ADDRESS]);
});

test("a member's line map opens with the story the hub's stop names in its address picked, which the page wouldn't pick by itself", async () => {
  const { pageWithRuns } = await import("./support.mjs");
  const fixtures = await import("./plan-fixtures.mjs");
  const doc = fixtures.record({ queue: [fixtures.item("APP-21", "merged"), fixtures.item("APP-22", "building", { order: 1 })],
    journal: fixtures.journal([[10, "candidate.handed", "APP-21"], [11, "candidate.merged", "APP-21"], [12, "lane.assigned", "APP-22"]]) });
  const page = pageWithRuns(doc, {});
  const at = (address) => open(page, { rendered: page, address, fetchAt: address.split("?")[0].split("#")[0] });
  const [asked] = await at("http://127.0.0.1:8123/?story=APP-21#line");
  const [plain] = await at("http://127.0.0.1:8123/#line");
  const pressed = (shown) => [...new Set([...shown.app.querySelectorAll('[data-subject][aria-pressed="true"]')].map((node) => node.getAttribute("data-subject")))];
  // The landed story, which the page wouldn't pick by itself: without the address's story it picks none of its own.
  expect(pressed(asked)).toEqual(["APP-21"]);
  expect(asked.app.querySelector("#detail").textContent).toContain("Work APP-21");
  expect(pressed(plain)).toEqual(["APP-22"]);
  expect(plain.app.querySelector("#detail").textContent).toContain("Work APP-22");
});

test("served at /program/<folder>, the page asks its own address on its timer and redraws only when the hub changed", async () => {
  const before = renderProgram(BOARDS.drafting());
  const after = renderProgram(BOARDS.complete());
  const answers = [before, after, after];
  const mark = (value) => ({ run: (window) => window.document.querySelector("h1.program-name").setAttribute("data-seen", value) });
  const shots = await open(before, { store: false, rendered: () => answers.shift(), address: ADDRESS, fetchAt: ADDRESS,
    steps: [mark("loaded"), { tick: true }, { asked: 1 }, { tick: true }, { asked: 2 }, mark("yes"), { tick: true }, { asked: 3 }] });
  expect(shots.fetched).toEqual([ADDRESS, ADDRESS, ADDRESS]);
  // It revalidates, so the server's 304 answers while the hub's file stands still.
  expect(shots.fetchOptions.map((options) => options.cache)).toEqual(["no-cache", "no-cache", "no-cache"]);
  // The first answer is the hub the page opened with: nothing is drawn, so the headline the reader marked stands.
  expect(shots[3].app.querySelector("h1.program-name").getAttribute("data-seen")).toBe("loaded");
  expect(eyebrow(shots[5].app)).toBe("4 of 4 closed");
  // The same hub again draws nothing either.
  expect(shots[8].app.querySelector("h1.program-name").getAttribute("data-seen")).toBe("yes");
});

test("opened anywhere but /program/<folder>, as a file or another address, the page sets no timer of its own", async () => {
  const page = renderProgram(BOARDS.drafting());
  const shots = await open(page, { store: false, strayFetch: true, steps: [{ tick: true }] });
  expect(shots.fetched).toEqual([]);
});

test("picking a delivery in Go to leaves for its live view, through the page controller", async () => {
  const page = renderProgram(BOARDS.releasing(), { servers: { 3: "127.0.0.1:8003" } });
  const shots = await open(page, { steps: [{ click: ".launch-button" }, { click: ".launcher-item", index: 2 }] });
  expect(shots.navigations).toHaveLength(1);
  // The map and Lines parts stay on the page: picking one leaves for nowhere.
  const stays = await open(page, { steps: [{ click: ".launch-button" }, { click: ".launcher-item", index: 1 }] });
  expect(stays.navigations).toHaveLength(0);
});

test("In QA lines on two release branches each converge on their own branch's station, then main", async () => {
  const doc = program([
    line(1, "In QA", { stops: [2, 2], dashed: false }),
    line(2, "In QA", { stops: [2, 2], dashed: false }),
    line(3, "In QA", { stops: [2, 2], dashed: false, release: { state: "In QA", branch: "dev-alt-9", waiting: false } })],
    { state: "Releasing", headline: "3 lines closed; 3 in QA." });
  const [shown] = await open(renderProgram(doc));
  const stations = Object.fromEntries([...shown.app.querySelectorAll(".map-station.qa")].map((node) =>
    [node.getAttribute("data-branch"), centre(node)]));
  expect(Object.keys(stations)).toEqual(["dev-alt-8", "dev-alt-9"]);
  // The stations stand apart, so a line sent to the wrong one would end somewhere else.
  expect(stations["dev-alt-8"]).not.toEqual(stations["dev-alt-9"]);
  const ring = ([x, y]) => [x - 11, y];
  expect(runEnd(shown.app, 1)).toEqual(ring(stations["dev-alt-8"]));
  expect(runEnd(shown.app, 2)).toEqual(ring(stations["dev-alt-8"]));
  expect(runEnd(shown.app, 3)).toEqual(ring(stations["dev-alt-9"]));
  expect(shown.app.querySelectorAll(".map-trunk")).toHaveLength(2);
});

test("a line both needing you and waiting on a party is marked held, and an Ended line counts as closed over the name", async () => {
  const doc = program([
    line(1, "Needs you", { waitingOn: ["Finance"], stops: [1, 3], dashed: false }),
    line(2, "Ended", { stops: [1, 2], dashed: false }), line(3, "Closed", { stops: [2, 2], dashed: false })],
    { state: "Needs you", headline: "Line 1 needs you: Approve the base merge." });
  const [shown] = await open(renderProgram(doc));
  expect(marks(shown.app)).toEqual([[1, "live", "held"], [2, "ended", ""], [3, "closed", ""]]);
  expect(shown.app.querySelector('.program-line[data-row="1"]').classList.contains("held")).toBe(true);
  expect(rows(shown.app)[0]).toEqual(["1", "Epic 1", "Needs you"]);
  // It needs you, and it is listed under Finance too.
  expect(attention(shown.app).map((row) => row.slice(0, 3))).toEqual([["Needs you", "Approve the base merge", [1]],
    ["Waiting on", "Finance", [1]]]);
  expect(eyebrow(shown.app)).toBe("2 of 3 closed");
});

test("a re-read whose only change is a member's live server appearing redraws the hub with its link", async () => {
  // One drawing, so the program document is the same text in both: only the program-lines block, row 2's live
  // server, differs.
  const after = renderProgram(BOARDS.needsYou(), { servers: { 2: "127.0.0.1:8002" } });
  const before = after.replace(/(<script type="application\/json" id="program-lines">)([^<]*)/, (all, open, json) => {
    const lines = JSON.parse(json);
    lines["2"] = { ...lines["2"], live: null, opens: null };
    return open + JSON.stringify(lines);
  });
  expect(before).not.toBe(after);
  const block = (page) => /<script type="application\/json" id="delivery-program">([^<]*)</.exec(page)[1];
  expect(block(before)).toBe(block(after));
  const shots = await open(before, { store: false, rendered: () => after, address: ADDRESS, fetchAt: ADDRESS,
    steps: [{ run: (window) => window.document.querySelector("h1.program-name").setAttribute("data-seen", "yes") },
      { tick: true }, { asked: 1 }] });
  const last = shots[shots.length - 1];
  expect(shots[1].app.querySelector('.program-line[data-row="2"] a.line-open')).toBeNull();
  expect(last.app.querySelector('.program-line[data-row="2"] a.line-open').getAttribute("href")).toBe("http://127.0.0.1:8002/");
  expect(last.app.querySelector("h1.program-name").hasAttribute("data-seen")).toBe(false);
});

test("on the hosted viewer, a held member's line opens its hosted page, nothing else does, and each new cut redraws", async () => {
  const hostedPage = `https://views.example/d/${"a".repeat(64)}`;
  // The blocks the hosted viewer seeds program.js with: each line found as its kind, its hosted page as its link.
  const lines = { "1": { stories: [], live: hostedPage, opens: "hosted" }, "2": { stories: [], live: null, opens: null },
    "3": { stories: [], live: "http://127.0.0.1:8123/", opens: "hosted" }, "4": { stories: [], live: `https://views.example/p/${"b".repeat(64)}`, opens: "hosted" } };
  const page = renderProgram(BOARDS.needsYou()).replace(/(<script type="application\/json" id="program-lines">)[^<]*/, `$1${JSON.stringify(lines)}`)
    .replace("<body>", "<body>\n<script>window.deliveryProgramHosted = { subscribe: function (fn) { window.__push = fn; } };</script>");
  const next = JSON.parse(/<script type="application\/json" id="delivery-program">([^<]*)</.exec(renderProgram(BOARDS.complete()))[1]);
  const [shown, pushed] = await open(page, { steps: [{ run: (window) => window.__push(next, lines) }] });
  const link = shown.app.querySelector('.program-line[data-row="1"] a.line-open');
  expect([link.getAttribute("href"), link.getAttribute("title")]).toEqual([hostedPage, "Open its hosted page"]);
  // A line with no hosted page, a local address or a hub's page under the hosted kind opens nothing.
  for (const row of ["2", "3", "4"]) expect(shown.app.querySelector(`.program-line[data-row="${row}"] a.line-open`)).toBeNull();
  // No story opens on a hosted page: its stops name themselves and link nowhere.
  expect(shown.app.querySelectorAll('.map-line[data-row="1"] a.map-stop-at')).toHaveLength(0);
  expect(eyebrow(pushed.app)).toBe("4 of 4 closed");
  expect(pushed.source).toBe("hosted");
});

test("direction A's heading: how many lines closed over the program's name, alone in the display type, and the rest of its title as a tagline", async () => {
  const split = await open(renderProgram(program([line(1, "Closed", { stops: [2, 2], dashed: false }), line(2, "Proposed")],
    { state: "Releasing", headline: "1 line closed; 0 in QA.", name: "Admin data layer: one way to load, cache and show server data" })));
  const app = split[0].app;
  expect(app.querySelector("h1.program-name").textContent).toBe("Admin data layer");
  expect(app.querySelector("p.program-tagline").textContent).toBe("One way to load, cache and show server data");
  // The eyebrow over the name counts the lines closed, as the document's `closed` says.
  expect(eyebrow(app)).toBe("1 of 2 closed");
  expect(app.querySelector(".program-eyebrow").nextElementSibling.matches("h1.program-name")).toBe(true);
  // A title with no ": " stays whole, with no tagline.
  const [whole] = await open(renderProgram(BOARDS.releasing()));
  expect(whole.app.querySelector("h1.program-name").textContent).toBe("Admin data layer");
  expect(whole.app.querySelector("p.program-tagline")).toBeNull();
});

test("direction A's map: each started line in its row's lane colour, set through the style object, plan-side lines in the edge colour, stops as ticks", async () => {
  const [shown] = await open(renderProgram(BOARDS.releasing()));
  const groups = [1, 2, 3, 4].map((row) => shown.app.querySelector(`.map-line[data-row="${row}"]`));
  // Lines 1 to 3 have started: their lane colours, one each; line 4 is Ready, dashed in the edge colour, never a lane colour.
  expect(groups.map((group) => group.style.getPropertyValue("--line"))).toEqual(["var(--l1)", "var(--l2)", "var(--l3)", "var(--edge)"]);
  // Stops are ticks across the line, not dots.
  const ticks = [...groups[0].querySelectorAll(".map-stop")];
  expect(ticks).toHaveLength(4);
  for (const tick of ticks) expect(tick.tagName.toLowerCase()).toBe("line");
});

test("direction A's lanes: a running line's mark sits between what has landed and what is to come, a waiting line runs on dotted, a merged one solid", async () => {
  const doc = program([
    line(1, "In QA", { stops: [3, 3], dashed: false }),
    line(2, "Closed", { stops: [2, 2], from: 1, dashed: false, release: { state: null, branch: null, waiting: true } }),
    line(3, "Needs you", { stops: [2, 4], from: 2, dashed: false }),
    line(4, "Proposed", { from: 1 })],
    { state: "Needs you", headline: "Line 3 needs you: Approve the base merge." });
  const [shown] = await open(renderProgram(doc));
  const app = shown.app;
  const along = (node) => Number(node.getAttribute("x1"));
  // Line 3: two landed ticks, then its held mark, then two ticks to come on a faint track that starts after the mark.
  const three = app.querySelector('.map-line[data-row="3"]');
  const ticks = [...three.querySelectorAll(".map-stop")];
  expect(ticks.map((tick) => tick.getAttribute("class"))).toEqual(["map-stop done", "map-stop done", "map-stop todo", "map-stop todo"]);
  const mark = centre(three.querySelector(".map-mark"))[0];
  expect(along(ticks[1]) < mark && mark < along(ticks[2])).toBe(true);
  const rest = three.querySelector(".map-rest").getAttribute("d").match(/-?\d+(?:\.\d+)?/g).map(Number);
  expect(rest[0]).toBeGreaterThan(mark);
  expect([...three.querySelector(".map-mark").querySelectorAll("circle")].map((c) => c.getAttribute("class"))).toEqual(["halo", "ring", "core"]);
  expect(three.querySelector(".map-note").textContent).toBe("PH-3 · 2 of 4 · needs you");
  expect(three.querySelector(".map-note").classList.contains("held")).toBe(true);
  // Line 1, merged into QA, runs on solid; line 2, its ship pull request open, runs on dotted into the same station.
  expect(app.querySelector('.map-line[data-row="1"] .map-run').getAttribute("class")).toBe("map-run");
  expect(app.querySelector('.map-line[data-row="2"] .map-run').getAttribute("class")).toBe("map-run waiting");
  expect(app.querySelector('.map-line[data-row="2"] .map-note').textContent).toBe("PH-2 · 2 stories · 25 h 0 min · ship pull request open");
  // Line 4, Proposed, is a dashed track in the edge colour ending in a faint dashed ring, its label in the plan style.
  const four = app.querySelector('.map-line[data-row="4"]');
  expect(four.querySelector(".map-track").getAttribute("class")).toBe("map-track dashed");
  expect(four.querySelector(".map-mark circle").getAttribute("class")).toBe("ring plan faint");
  expect(four.querySelector(".map-label").getAttribute("class")).toBe("map-label plan");
  // The QA station has merged work in it, so its ring carries a core; main, not yet reached, is a plain ring after QA.
  expect(app.querySelectorAll(".map-station.qa .core")).toHaveLength(1);
  expect(app.querySelector(".map-station.main .map-station-note").textContent).toBe("after QA");
  expect(app.querySelectorAll(".map-station.main .core")).toHaveLength(0);
});

test("a started line with no integration branch yet keeps its lane colour, dashed; only plan-side lines take the edge colour", async () => {
  const doc = program([line(1, "Building", { stops: [1, 3], dashed: true }), line(2, "Proposed")],
    { state: "Underway", headline: "Line 1 is running: 1 of 3 stops." });
  const [shown] = await open(renderProgram(doc));
  const groups = [1, 2].map((row) => shown.app.querySelector(`.map-line[data-row="${row}"]`));
  expect(groups.map((group) => group.style.getPropertyValue("--line"))).toEqual(["var(--l1)", "var(--edge)"]);
  expect(groups[0].querySelector(".map-track").getAttribute("class")).toBe("map-track dashed");
  expect(groups[0].querySelector(".map-label").getAttribute("class")).toBe("map-label");
  expect(shown.app.querySelector('.program-line[data-row="1"] .line-mark').getAttribute("data-shape")).toBe("live");
});

test("a line's stops spread evenly over it, and a running line's mark sits halfway between landed and to come", async () => {
  const [shown] = await open(renderProgram(BOARDS.needsYou()));
  for (const row of [1, 2]) {
    const xs = [...shown.app.querySelectorAll(`.map-line[data-row="${row}"] .map-stop`)].map((tick) => Number(tick.getAttribute("x1")));
    const gaps = xs.slice(1).map((x, i) => x - xs[i]);
    for (const gap of gaps) expect(Math.abs(gap - gaps[0]) <= 0.2).toBe(true);
    // The last tick sits 18 short of the line's end.
    const track = points(shown.app, row);
    const end = row === 2 ? Number(shown.app.querySelector('.map-line[data-row="2"] .map-rest').getAttribute("d").match(/-?\d+(?:\.\d+)?/g).slice(-2)[0]) : track[track.length - 2];
    expect(Math.round(end - xs[xs.length - 1])).toBe(18);
  }
  const two = [...shown.app.querySelectorAll('.map-line[data-row="2"] .map-stop')].map((tick) => Number(tick.getAttribute("x1")));
  const mark = centre(shown.app.querySelector('.map-line[data-row="2"] .map-mark'))[0];
  expect(Math.abs(mark - (two[4] + two[5]) / 2) <= 0.1).toBe(true);
});

test("before anything is in QA, a closed line whose ship pull request is open runs dotted into a QA station not yet started, and main sits on its row", async () => {
  const [shown] = await open(renderProgram(BOARDS.needsYou()));
  const station = shown.app.querySelector(".map-station.qa");
  expect(station.getAttribute("class")).toBe("map-station qa idle");
  expect(station.querySelectorAll(".core")).toHaveLength(0);
  expect(station.querySelector(".map-station-note").textContent).toBe("QA not started");
  expect(shown.app.querySelector('.map-line[data-row="1"] .map-run').getAttribute("class")).toBe("map-run waiting");
  expect(runEnd(shown.app, 1)).toEqual([centre(station)[0] - 11, centre(station)[1]]);
  expect(centre(shown.app.querySelector(".map-station.main"))[1]).toBe(centre(station)[1]);
  // A plan-side line's note follows its ring along its row.
  const three = shown.app.querySelector('.map-line[data-row="3"]');
  const ring = centre(three.querySelector(".map-mark"));
  const note = three.querySelector(".map-note");
  expect([Number(note.getAttribute("x")), Number(note.getAttribute("y"))]).toEqual([ring[0] + 20, ring[1] + 4]);
  expect(three.querySelector(".map-mark circle").getAttribute("r")).toBe("7");
});

test("the page holds no headline, an In QA line ends in a filled circle, and a short map keeps the boards' width", async () => {
  const [held] = await open(renderProgram(BOARDS.needsYou()));
  expect(held.app.querySelector(".program-headline, .program-note, .program-strip")).toBeNull();
  expect(held.app.textContent).not.toContain("Line 2 needs you");
  const [calm] = await open(renderProgram(BOARDS.releasing()));
  expect(calm.app.textContent).not.toContain("3 lines closed; 3 in QA");
  const qa = calm.app.querySelector('.map-line[data-row="1"] .map-mark');
  expect([...qa.children].map((node) => [node.tagName.toLowerCase(), node.getAttribute("class"), node.getAttribute("r")])).toEqual([["circle", "fill", "6"]]);
  // The map's viewBox is never narrower than the boards' 1080, so a short program isn't drawn larger than they are.
  const [short] = await open(renderProgram(program([line(1, "Closed", { stops: [1, 1], dashed: false })], { state: "Releasing", headline: "1 line closed; 0 in QA." })));
  expect(Number(short.app.querySelector(".program-map").getAttribute("viewBox").split(" ")[2])).toBe(1080);
  expect(short.app.querySelector(".program-map").hasAttribute("width")).toBe(false);
  expect(short.app.querySelector(".program-map").hasAttribute("data-fit")).toBe(false);
  expect(short.app.querySelector(".program-map").style.minWidth).toBe("");
});

test("a map longer than the boards is never drawn smaller than its own units, so it scrolls sideways rather than shrinking its words", async () => {
  const [long] = await open(renderProgram(BOARDS.long()));
  const map = long.app.querySelector(".program-map");
  const wide = Number(map.getAttribute("viewBox").split(" ")[2]);
  expect(wide).toBeGreaterThan(1080);
  expect(map.getAttribute("data-fit")).toBe("own");
  expect(map.style.minWidth).toBe(`${wide}px`);
});

test("QA stands past the furthest started line, a station not yet started stands on the running line's row, and main's reached note stands beside it", async () => {
  const [calm] = await open(renderProgram(BOARDS.releasing()));
  const ends = [1, 2, 3].map((row) => { const track = points(calm.app, row); return track[track.length - 2]; });
  // Line 4, Ready, runs on under the station row; QA stands 70 past line 3, the furthest started line.
  expect(centre(calm.app.querySelector(".map-station.qa"))[0]).toBe(Math.max(...ends) + 70);
  const [held] = await open(renderProgram(BOARDS.needsYou()));
  const runningRow = centre(held.app.querySelector('.map-line[data-row="2"] .map-mark'))[1];
  expect(centre(held.app.querySelector(".map-station.qa"))[1]).toBe(runningRow);
  expect(centre(held.app.querySelector(".map-station.main"))[1]).toBe(runningRow);
  const [done] = await open(renderProgram(BOARDS.complete()));
  const note = done.app.querySelector(".map-station.main .map-station-note");
  expect([note.getAttribute("class"), note.getAttribute("x"), note.getAttribute("y"), note.textContent]).toEqual(["map-station-note beside", "20", "4", "4 lines merged"]);
});

test("with nothing in QA or on main, main sits on the last closed line's row, and a closed line's open ship pull request is the one thing it asks", async () => {
  // A fourth, plan-side line moves the rows' middle to 205, so the last closed line's row, 160, is told apart from it.
  const doc = program([line(1, "Closed", { stops: [2, 2], dashed: false }), line(2, "Closed", { stops: [1, 1], dashed: false }),
    line(3, "Building", { stops: [1, 2], dashed: false }), line(4, "Proposed")], { state: "Underway", headline: "Line 3 is running: 1 of 2 stops." });
  const [shown] = await open(renderProgram(doc));
  expect(centre(shown.app.querySelector(".map-station.main"))[1]).toBe(160);
  expect(shown.app.querySelectorAll(".map-station.qa")).toHaveLength(0);
  expect(attention(shown.app)).toEqual([]);
  const waits = program([line(1, "Closed", { stops: [2, 2], dashed: false, release: { state: null, branch: null, waiting: true } })],
    { state: "Releasing", headline: "1 line closed; 0 in QA." });
  const [waiting] = await open(renderProgram(waits));
  expect(attention(waiting.app)).toEqual([["Needs you", "Merge its ship pull request", [1], null, ""]]);
  expect(waiting.app.querySelector('.program-line[data-row="1"] .line-health')).toBeNull();
});

test("a running line's mark sits at its start before anything has landed and at its end once everything has", async () => {
  const none = program([line(1, "Building", { stops: [0, 2], dashed: false })], { state: "Underway", headline: "Line 1 is running: 0 of 2 stops." });
  const all = program([line(1, "Idle", { stops: [2, 2], dashed: false })], { state: "Underway", headline: "Line 1 is running: 2 of 2 stops." });
  for (const [doc, before] of [[none, true], [all, false]]) {
    const [shown] = await open(renderProgram(doc));
    const ticks = [...shown.app.querySelectorAll(".map-stop")].map((tick) => Number(tick.getAttribute("x1")));
    const mark = centre(shown.app.querySelector(".map-mark"))[0];
    expect(before ? mark < ticks[0] : mark > ticks[ticks.length - 1]).toBe(true);
  }
});

test("the Lines list's words: one phrase per line, a closed line's count of merged stories, and a plan-side line's dependencies", async () => {
  const doc = program([line(1, "Closed", { stops: [1, 1], dashed: false }), line(2, "Ended", { stops: [1, 2], dashed: false }),
    line(3, "Proposed", { dependsOn: [1] }), line(4, "Planning", { dependsOn: [1, 2, 3] }), line(5, "Ready")],
    { state: "Releasing", headline: "2 lines closed; 0 in QA." });
  const [folded, shown] = await open(renderProgram(doc), { steps: [{ click: ".program-fold .fold-show" }] });
  // Two closed lines fold into one row after the lines still to come; show brings them back, after those lines.
  expect(rows(folded.app).map((row) => row[0])).toEqual(["3", "4", "5"]);
  expect(folded.app.querySelector(".fold-said").textContent).toBe("2 closed · 1, 2");
  expect(rows(shown.app).map((row) => row[0])).toEqual(["3", "4", "5", "1", "2"]);
  expect(shown.app.querySelector(".program-fold")).toBeNull();
  const count = (row) => shown.app.querySelector(`.program-line[data-row="${row}"] .line-count`).textContent;
  expect([1, 2, 3, 4, 5].map(count)).toEqual(["1 merged", "1 merged", "after 1", "after 1, 2, 3", ""]);
  expect(Object.fromEntries(rows(shown.app).map((row) => [row[0], row[2]]))).toEqual({ 1: "Closed", 2: "Ended", 3: "Not planned",
    4: "Planning", 5: "Plan reviewed" });
  // One phrase and no second row under it.
  expect(shown.app.querySelectorAll(".line-reason")).toHaveLength(0);
  expect(shown.app.querySelector('.program-line[data-row="1"] .line-facts').children).toHaveLength(1);
  // A plan-side line draws no ticks: what it comes after stands in their place.
  expect(shown.app.querySelectorAll('.program-line[data-row="3"] .tick')).toHaveLength(0);
  // Four cells per row: the mark, the name, the stories and the phrase.
  expect(shown.app.querySelector('.program-line[data-row="1"]').children).toHaveLength(4);
  expect([1, 2, 3].map((row) => shown.app.querySelector(`.program-line[data-row="${row}"] .line-mark`).getAttribute("data-shape")))
    .toEqual(["closed", "ended", "plan"]);
});

test("the fallbacks: a station not yet started with nothing running stands on the last waiting line's row; with every line plan-side, main stands on the first row; a plan-side note that would run off the map stays under its line", async () => {
  const waiting = (row) => line(row, "Closed", { stops: [1, 1], dashed: false, release: { state: null, branch: null, waiting: true } });
  const [idle] = await open(renderProgram(program([waiting(1), waiting(2), line(3, "Proposed")], { state: "Releasing", headline: "2 lines closed; 0 in QA." })));
  expect(centre(idle.app.querySelector(".map-station.qa.idle"))[1]).toBe(160);
  const [drafting] = await open(renderProgram(BOARDS.drafting()));
  expect(centre(drafting.app.querySelector(".map-station.main"))[1]).toBe(70);
  // The Releasing board's line 4, Ready and cut from line 3, runs on past main: its note stays under it, inside the map.
  const [calm] = await open(renderProgram(BOARDS.releasing()));
  const width = Number(calm.app.querySelector(".program-map").getAttribute("viewBox").split(" ")[2]);
  const note = calm.app.querySelector('.map-line[data-row="4"] .map-note');
  expect(Number(note.getAttribute("x")) + note.textContent.length * 6.7).toBeLessThan(width);
});

/** Line 3's hosted copy: two stories merged, two planned, a lane blocked waiting on Payroll. */
function heldOnLead() {
  const made = record([["PH-3-1", "merged", "lane-1"], ["PH-3-2", "merged", "lane-1"], ["PH-3-3", "planned", "lane-2"], ["PH-3-4", "planned", "lane-2"]]);
  made.state.lanes = [{ id: "lane-2", state: "blocked", waitingOn: "Payroll" }];
  return made;
}

test("a cross-repository program with groups: each group's quiet label over its rows in plan order, every line drawn, and a row from another repository opening its hosted page", async () => {
  const [shown] = await open(renderProgram(BOARDS.crossGrouped(), { records: { 3: heldOnLead() } }));
  const app = shown.app;
  // Every member is a line, on the map and in the list, and nothing is warned about.
  expect([...app.querySelectorAll(".map-line")].map((group) => Number(group.getAttribute("data-row")))).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
  expect(app.querySelector(".program-warnings")).toBeNull();
  // The plan's groups in the order it first names them, each with its rows in plan order; a row in no group stands
  // unlabelled where the plan first puts one.
  const groups = [...app.querySelectorAll(".program-group")].map((block) => [block.querySelector(".program-group-name").textContent,
    block.querySelector(".program-group-closed").textContent,
    [...block.querySelectorAll(".program-line")].map((row) => Number(row.getAttribute("data-row"))),
    block.querySelector(".program-fold .fold-said")?.textContent ?? null]);
  // Each group says how many of its lines closed. Reports' two closed lines fold; Foundations' one stays a line.
  expect(groups).toEqual([["Foundations", "1 of 3 closed", [1, 2, 6], null], ["Money", "0 of 3 closed", [3, 4, 5], null],
    ["Reports", "2 of 3 closed", [9], "2 closed · 7, 8"], ["", "0 of 1 closed", [10], null]]);
  // Under each title, its key and the repository it delivers from: the program's own, or the row's.
  const who = (row) => app.querySelector(`.program-line[data-row="${row}"] .line-key`).textContent;
  expect([1, 2, 3, 6].map(who)).toEqual(["PH-1 · admin", "PH-2 · billing", "PH-3 · payroll", "PH-6 · admin"]);
  // A member from another repository opens the hosted page its row links, whether or not that page has been read.
  const open3 = app.querySelector('.program-line[data-row="3"] a.line-open');
  expect([open3.getAttribute("href"), open3.getAttribute("title")]).toEqual([HOSTED, "Open its hosted page"]);
  expect(app.querySelector('.program-line[data-row="4"] a.line-open').getAttribute("href")).toBe(HOSTED_TWO);
  expect(app.querySelector('.program-line[data-row="2"] a.line-open')).toBeNull();
  // Its state is read from its hosted copy: two of four merged, waiting on the party its blocked lane names.
  expect(rows(app).find((row) => row[0] === "3")[2]).toBe("Waiting on Payroll");
  expect(app.querySelector('.program-line[data-row="3"] .line-mark').getAttribute("data-shape")).toBe("wait");
  expect(app.querySelector('.program-line[data-row="3"] .line-count').textContent).toBe("2 of 4");
  expect(attention(app)).toEqual([["Waiting on", "Payroll", [3], null, ""]]);
  // Over the list, how many epics and from how many repositories.
  expect(app.querySelector(".program-lines-count").textContent).toBe("10 epics · 4 repositories");
  // Dependencies across repositories still draw: line 2 leaves line 1, and line 5 says what it comes after.
  expect(points(app, 2)[1]).toBe(70);
  expect(app.querySelector('.program-line[data-row="5"] .line-count').textContent).toBe("after 2, 4");
  // Six lane colours repeating: row 7 takes row 1's, so the number, not the colour, tells lines apart.
  const started = [1, 3, 6, 7, 8, 9, 10];
  expect(started.map((row) => app.querySelector(`.map-line[data-row="${row}"]`).style.getPropertyValue("--line")))
    .toEqual(["var(--l1)", "var(--l3)", "var(--l6)", "var(--l1)", "var(--l2)", "var(--l3)", "var(--l4)"]);
});

test("the same program with no groups is one flat list in plan order", async () => {
  const [shown] = await open(renderProgram(BOARDS.crossFlat(), { records: { 3: heldOnLead() } }));
  expect(shown.app.querySelectorAll(".program-group, .program-group-label")).toHaveLength(0);
  expect(shown.app.querySelectorAll("ol.program-lines")).toHaveLength(1);
  // The closed lines fold into one row at the list's end.
  expect(rows(shown.app).map((row) => Number(row[0]))).toEqual([1, 2, 3, 4, 5, 9, 10]);
  expect(shown.app.querySelector(".program-fold .fold-said").textContent).toBe("3 closed · 6, 7, 8");
});

test("a line's stories are ticks in its colour, as the map draws them: merged solid, handed off faint, to come short, under one count", async () => {
  const records = { 1: record([["PH-1-1", "merged", "lane-1"], ["PH-1-2", "queued", "lane-1"], ["PH-1-3", "planned", "lane-2"]]) };
  const doc = program([line(1, "Building", { stops: [1, 3], dashed: false })], { state: "Underway", headline: "Line 1 is running: 1 of 3 stops." });
  const [shown] = await open(renderProgram(doc, { records }));
  const row = shown.app.querySelector('.program-line[data-row="1"]');
  expect([...row.querySelectorAll(".tick")].map((tick) => tick.className)).toEqual(["tick merged", "tick handed", "tick todo"]);
  expect(row.querySelector(".line-count").textContent).toBe("1 of 3");
  // Its record holds a candidate in the queue: it is merging.
  expect(row.querySelector(".line-state").textContent).toBe("Merging");
  expect([...shown.app.querySelectorAll('.map-line[data-row="1"] .map-stop')].map((stop) => stop.getAttribute("class")))
    .toEqual(["map-stop done", "map-stop handed", "map-stop todo"]);
  expect(shown.app.querySelector('.map-line[data-row="1"] [data-subject="PH-1-2"]').getAttribute("aria-label"))
    .toBe("Story PH-1-2 · lane-1 · handed off (PH-1)");
  // The whole row opens nothing without a page to open; its mark still picks the line.
  expect(row.classList.contains("opens")).toBe(false);
  expect(row.querySelector("button.line-pick .line-mark")).not.toBeNull();
});

test("a line waiting on more than one says how many people, and each is a row of the attention list", async () => {
  const held = record([["PH-1-1", "merged", "lane-1"], ["PH-1-2", "planned", "lane-2"]]);
  held.state.lanes = [{ id: "lane-1", state: "blocked", waitingOn: "Reviewer A" }, { id: "lane-2", state: "waiting", waitingOn: "finance" },
    { id: "lane-3", state: "blocked", waitingOn: "Reviewer A" }];
  const closed = record([["PH-2-1", "merged", "lane-1"], ["PH-2-2", "merged", "lane-1"]]);
  closed.journal.push({ id: 9, at: "2026-12-02T00:00:00Z", kind: "delivery.closed", subject: null });
  const doc = program([line(1, "Waiting", { stops: [1, 2], dashed: false }), line(2, "Closed", { stops: [2, 2], dashed: false })],
    { state: "Underway", headline: "Line 1 is running: 1 of 2 stops." });
  const [shown] = await open(renderProgram(doc, { records: { 1: held, 2: closed } }));
  expect(rows(shown.app).map((row) => row[2])).toEqual(["Waiting on 2 people", "Closed"]);
  expect(attention(shown.app).map((row) => row.slice(0, 3))).toEqual([["Waiting on", "Reviewer A", [1]], ["·", "finance", [1]]]);
  expect(shown.app.querySelector('.program-line[data-row="1"] .line-facts').classList.contains("wait")).toBe(true);
  expect(shown.app.querySelector('.program-line[data-row="2"] .line-facts').classList.contains("off")).toBe(true);
  // Running, waiting and held marks are a ring in their colour; a closed one an ink dot.
  expect([...shown.app.querySelectorAll('.program-line[data-row="1"] .line-mark circle')].map((c) => c.getAttribute("class"))).toEqual(["ring"]);
  expect(shown.app.querySelector('.program-line[data-row="1"] .line-mark').getAttribute("data-shape")).toBe("wait");
  // With no repository named anywhere, the count over the list names the epics alone.
  expect(shown.app.querySelector(".program-lines-count").textContent).toBe("2 epics");
});

/** The document a page embeds, as the hub read it. */
function embedded(page) {
  return JSON.parse(/<script type="application\/json" id="delivery-program">([^<]*)</.exec(page)[1]);
}

test("thirty lines and ten parties, grouped: every decision, the five longest waits and \"5 more people\", and closed lines folded per group", async () => {
  const page = renderProgram(BOARDS.stressGrouped());
  const [shown] = await open(page);
  const app = shown.app;
  // The eyebrow's numbers are the document's own.
  expect(embedded(page).program.closed).toEqual([8, 30]);
  expect(eyebrow(app)).toBe("8 of 30 closed");
  expect(attention(app)).toEqual([
    ["Needs you", "Pick an export format for line 13", [13], null, "30 min"],
    ["·", "Start line 18's plan", [18], null, "30 min"],
    // Reviewer A holds five lines: three chips, then "+2".
    ["Waiting on", "Reviewer A", [2, 12, 17], "+2", "4 d"],
    ["·", "Finance", [16, 17, 23], null, "3 d"],
    ["·", "Product owner", [9, 12], null, "2 d"],
    ["·", "Security", [6, 28], null, "2 d"],
    ["·", "Legal", [21, 28], null, "46 h"]]);
  expect(app.querySelector(".attention-toggle").textContent).toBe("5 more people");
  // Per group: its closed count, and two or more closed lines folded; Spend's and Billing's one closed line stays a line.
  const groups = [...app.querySelectorAll(".program-group")].map((block) => [block.getAttribute("data-group"),
    block.querySelector(".program-group-closed").textContent, block.querySelector(".fold-said")?.textContent ?? null,
    [...block.querySelectorAll(".program-line")].length]);
  expect(groups).toEqual([["Foundation", "4 of 8 closed", "4 closed · 1, 4, 5, 7", 4], ["Spend", "1 of 7 closed", null, 7],
    ["Billing", "1 of 8 closed", null, 8], ["Reporting", "2 of 7 closed", "2 closed · 25, 30", 5]]);
  // One phrase per line, health marks as faint words after its key, and one stories count.
  const said = Object.fromEntries(rows(app).map((row) => [row[0], row[2]]));
  expect([2, 3, 8, 10, 11, 12, 13, 14, 15, 18, 19, 27, 28].map((row) => said[row])).toEqual(["Waiting on Reviewer A", "Merging",
    "Building", "In review", "Closed", "Waiting on 2 people", "Needs you", "Building", "Plan reviewed", "Needs you", "Not planned",
    "Planning", "Waiting on 4 people"]);
  const health = (row) => [...app.querySelectorAll(`.program-line[data-row="${row}"] .line-health`)].map((node) => node.textContent);
  expect([10, 14, 17, 2].map(health)).toEqual([["lead not listening"], ["quiet 7 h"], ["stale since 10:00"], []]);
  const count = (row) => app.querySelector(`.program-line[data-row="${row}"] .line-count`).textContent;
  // Line 18 has a record but no story yet: it says what it comes after, as the plan-side line 15 does.
  expect([3, 11, 15, 18, 27].map(count)).toEqual(["3 of 5", "3 merged", "after 10, 12", "after 1, 17", ""]);
  // The page holds none of the headline's words.
  expect(app.textContent).not.toContain("Line 13 needs you");
});

test("the same thirty lines with no groups fold every closed line into one row", async () => {
  const [shown] = await open(renderProgram(BOARDS.stressFlat()));
  expect(shown.app.querySelectorAll(".program-group")).toHaveLength(0);
  expect([...shown.app.querySelectorAll(".fold-said")].map((node) => node.textContent)).toEqual(["8 closed · 1, 4, 5, 7, 11, 20, 25, 30"]);
  expect(rows(shown.app)).toHaveLength(22);
});

test("\"5 more people\" shows the rest of the parties, and \"Show fewer\" the five again", async () => {
  const toggle = { run(window) {
    const button = () => window.document.querySelector(".attention-toggle");
    const key = button().getAttribute("data-key");
    button().focus();
    button().click();
    expect(button().getAttribute("data-key")).toBe(key);
    expect(window.document.activeElement).toBe(button());
  } };
  const [, more, fewer] = await open(renderProgram(BOARDS.stressGrouped()), { steps: [toggle, toggle] });
  expect(attention(more.app).slice(2).map((row) => row[1])).toEqual(["Reviewer A", "Finance", "Product owner", "Security", "Legal",
    "Data team", "Vendor", "Reviewer B", "Reviewer C", "Support lead"]);
  expect(more.app.querySelector(".attention-toggle").textContent).toBe("Show fewer");
  expect(more.app.querySelector(".attention-toggle").getAttribute("aria-expanded")).toBe("true");
  expect(attention(fewer.app)).toHaveLength(7);
  expect(fewer.app.querySelector(".attention-toggle").textContent).toBe("5 more people");
});

test("only a line not closed with no story yet says what it comes after; one with stories, or closed, counts them", async () => {
  const doc = program([line(1, "Building", { stops: [3, 5], dependsOn: [4], dashed: false }),
    line(2, "Building", { stops: [0, 0], dashed: false }), line(3, "Idle", { stops: [0, 0], dependsOn: [1, 4], dashed: false }),
    line(4, "Closed", { stops: [2, 2], dependsOn: [2], dashed: false }), line(5, "Ended", { stops: [0, 0], dependsOn: [1], dashed: false })],
  { state: "Underway", headline: "Line 1 is running: 3 of 5 stops." });
  const [, shown] = await open(renderProgram(doc), { steps: [{ click: ".fold-show" }] });
  const count = (row) => shown.app.querySelector(`.program-line[data-row="${row}"] .line-count`).textContent;
  expect([1, 2, 3, 4, 5].map(count)).toEqual(["3 of 5", "0 of 0", "after 1, 4", "2 merged", "0 merged"]);
});

test("five parties draw no \"N more people\", and six draw \"1 more person\"", async () => {
  const parties = (n) => program(Array.from({ length: n }, (unused, index) => line(index + 1, "Waiting",
    { waitingOn: [["Finance", "Legal", "Security", "Vendor", "Data team", "Support lead"][index]], stops: [0, 1], dashed: false })),
  { state: "Underway", headline: "Line 1 is running: 0 of 1 stops." });
  const [five] = await open(renderProgram(parties(5)));
  expect(attention(five.app)).toHaveLength(5);
  expect(five.app.querySelector(".attention-toggle")).toBeNull();
  const [six] = await open(renderProgram(parties(6)));
  expect(attention(six.app)).toHaveLength(5);
  expect(six.app.querySelector(".attention-toggle").textContent).toBe("1 more person");
});

test("a fold's show opens only its own group's closed lines", async () => {
  const [, shown] = await open(renderProgram(BOARDS.stressGrouped()),
    { steps: [{ click: '.program-group[data-group="Foundation"] .fold-show' }] });
  const foundation = shown.app.querySelector('.program-group[data-group="Foundation"]');
  expect(foundation.querySelector(".program-fold")).toBeNull();
  expect([...foundation.querySelectorAll(".program-line")].map((row) => Number(row.getAttribute("data-row")))).toEqual([2, 3, 6, 8, 1, 4, 5, 7]);
  expect(shown.app.querySelector('.program-group[data-group="Reporting"] .fold-said').textContent).toBe("2 closed · 25, 30");
});

test("picking a line in the list clears a focused attention row, and the picked line alone comes forward", async () => {
  const doc = program([line(1, "Waiting", { waitingOn: ["Finance"], stops: [0, 2], dashed: false }),
    line(2, "Building", { stops: [1, 2], dashed: false })], { state: "Underway", headline: "Line 2 is running: 1 of 2 stops." });
  const [, focused, picked] = await open(renderProgram(doc), { steps: [{ click: ".attention-row" },
    { click: '.program-line[data-row="2"] .line-pick' }] });
  expect(lit(focused.app).hit).toEqual(["g:1", "li:1"]);
  expect(lit(picked.app)).toEqual({ faded: ["g:1", "li:1"], hit: ["g:2", "li:2"] });
  expect(picked.app.querySelector(".attention-row").getAttribute("aria-pressed")).toBe("false");
});

test("clicking a party brings its lines forward and fades the rest; clicking it again clears both", async () => {
  const doc = program([line(1, "Waiting", { waitingOn: ["Finance"], stops: [0, 2], dashed: false }),
    line(2, "Building", { stops: [1, 2], dashed: false }), line(3, "Waiting", { waitingOn: ["Finance", "Legal"], stops: [0, 1], dashed: false })],
    { state: "Underway", headline: "Line 2 is running: 1 of 2 stops." });
  const row = '.attention-row[data-rows="1,3"]';
  const [shown, focused, cleared] = await open(renderProgram(doc), { steps: [{ click: row }, { click: row }] });
  expect(lit(shown.app)).toEqual({ faded: [], hit: [] });
  expect(lit(focused.app)).toEqual({ faded: ["g:2", "li:2"], hit: ["g:1", "g:3", "li:1", "li:3"] });
  expect(focused.app.querySelector(row).classList.contains("on")).toBe(true);
  expect(focused.app.querySelector(row).getAttribute("aria-pressed")).toBe("true");
  expect(lit(cleared.app)).toEqual({ faded: [], hit: [] });
  expect(cleared.app.querySelector(row).classList.contains("on")).toBe(false);
});

test("clicking a closed line's ship pull request row opens the fold that holds the line", async () => {
  const doc = program([line(1, "Closed", { stops: [1, 1], dashed: false }),
    line(2, "Closed", { stops: [2, 2], dashed: false, release: { state: null, branch: null, waiting: true } }),
    line(3, "Building", { stops: [0, 2], dashed: false })], { state: "Underway", headline: "Line 3 is running: 0 of 2 stops." });
  const [shown, focused, cleared] = await open(renderProgram(doc), { steps: [{ click: ".attention-row" }, { click: ".attention-row" }] });
  expect(attention(shown.app)).toEqual([["Needs you", "Merge its ship pull request", [2], null, ""]]);
  expect(shown.app.querySelector(".fold-said").textContent).toBe("2 closed · 1, 2");
  expect(focused.app.querySelector(".program-fold")).toBeNull();
  expect(lit(focused.app).hit).toEqual(["g:2", "li:2"]);
  // Cleared, the fold shuts again.
  expect(cleared.app.querySelector(".fold-said").textContent).toBe("2 closed · 1, 2");
});

test("a focused row stays focused after a push that keeps it, and clears once the row is gone", async () => {
  const waits = (party) => program([line(1, "Waiting", { waitingOn: [party], stops: [0, 1], dashed: false }),
    line(2, "Building", { stops: [0, 1], dashed: false })], { state: "Underway", headline: "Line 2 is running: 0 of 1 stops." });
  const page = renderProgram(waits("Finance")).replace("<body>",
    "<body>\n<script>window.deliveryProgramHosted = { subscribe: function (fn) { window.__push = fn; } };</script>");
  const lines = JSON.parse(/<script type="application\/json" id="program-lines">([^<]*)</.exec(page)[1]);
  const same = embedded(renderProgram(waits("Finance")));
  const moved = embedded(renderProgram(waits("Legal")));
  const [, focused, kept, gone] = await open(page, { steps: [{ click: ".attention-row" },
    { run: (window) => window.__push(same, lines) }, { run: (window) => window.__push(moved, lines) }] });
  expect(lit(focused.app).hit).toEqual(["g:1", "li:1"]);
  expect(lit(kept.app).hit).toEqual(["g:1", "li:1"]);
  expect(kept.app.querySelector(".attention-row").classList.contains("on")).toBe(true);
  expect(lit(gone.app)).toEqual({ faded: [], hit: [] });
  expect(attention(gone.app).map((row) => row[1])).toEqual(["Legal"]);
});

test("a cut an older watcher sent, with no attention list or closed count, draws its lines and no attention list", async () => {
  const older = embedded(renderProgram(BOARDS.needsYou()));
  delete older.program.attention;
  delete older.program.closed;
  // Its Running lines carry the flags an earlier build set: line 2 needs you, and line 3, Running too, was flagged Waiting.
  older.lines = older.lines.map(({ marks, ...line }) => ({ ...line, state: line.state === "Needs you" ? "Running" : line.state,
    flags: line.state === "Needs you" ? ["Needs you"] : [] }));
  older.lines[2] = { ...older.lines[2], state: "Running", flags: ["Waiting"], waitingOn: ["Finance"], found: { source: "record", path: "/r" },
    stops: [0, 1], dashed: false };
  const page = renderProgram(BOARDS.drafting())
    .replace("<body>", "<body>\n<script>window.deliveryProgramHosted = { subscribe: function (fn) { window.__push = fn; } };</script>");
  const [, pushed] = await open(page, { steps: [{ run: (window) => window.__push(older, {}) }] });
  expect(pushed.app.querySelector(".program-attention")).toBeNull();
  expect(pushed.app.querySelector(".program-coverage").textContent).toContain("Coverage unverified");
  expect(rows(pushed.app).map((row) => row[2])).toEqual(["Closed", "Needs you", "Waiting on Finance", "Not planned"]);
  expect(eyebrow(pushed.app)).toBe("1 of 4 closed");
  expect(marks(pushed.app).slice(1, 3)).toEqual([[2, "live", "held"], [3, "live", "wait"]]);
  expect(pushed.app.querySelector('.program-line[data-row="3"] .line-mark').getAttribute("data-shape")).toBe("wait");
});

test("membership coverage distinguishes listed rows, gaps and failed reads, and only clears a current consistent report", async () => {
  const page = renderProgram(BOARDS.drafting()).replace("<body>",
    "<body><script>window.deliveryProgramHosted = { subscribe: function (fn) { window.__push = fn; } };</script>");
  const doc = embedded(page);
  const running = line(1, "Building", { listed: true, stops: [1, 2] });
  const ready = line(2, "Ready", { listed: true });
  const complete = { complete: true, listed: 2, unlisted: 0, unfound: 0, stale: 0, problems: [], oldest: "2026-12-03T11:53:00Z" };
  await open(page, { steps: [{ run(window) {
    const coverage = () => window.document.querySelector(".program-coverage").textContent;
    function push(membership, lines = [running, ready], updated = NOW, folder = "current") {
      window.__push({ ...doc, updated, lines, program: { ...doc.program, folder, membership, closed: null } }, {});
      return coverage();
    }
    expect(coverage()).toContain("Coverage unverified");
    const old = "2026-12-03T09:00:00Z";
    const inactive = { ...complete, listed: 1, oldest: null };
    expect(push(inactive, [ready], old, "old")).toContain("Coverage unverified");
    expect(push({ ...inactive, listed: 0 }, [])).toContain("Coverage unverified");
    expect(push(inactive, [ready])).toContain("All accounted for");
    expect(push({ ...inactive, oldest: NOW }, [ready])).toContain("Coverage unverified");
    expect(push({ ...complete, complete: false })).toContain("Coverage unverified");
    expect(push({ ...inactive, problems: [{ cause: "Unavailable" }] }, [line(1, "Closed")])).toContain("Coverage unverified");
    expect(eyebrow(window.document)).toBe("Partial report");
    const stale = { ...running, marks: [{ kind: "stale", why: "Old record" }] };
    const missing = line(2, "Proposed", { listed: true, plan: null, marks: [{ kind: "unfound", why: "No link" }] });
    const extra = line(3, "Building", { listed: false, marks: [{ kind: "unlisted", why: "No row" }] });
    const partial = push({ complete: false, listed: 2, unlisted: 1, unfound: 1, stale: 1,
      problems: [{ cause: "/private/member" }], oldest: old }, [stale, missing, extra]);
    for (const phrase of ["2 listed", "1 outside the plan", "1 not found", "1 stale", "1 failed read"]) {
      expect(partial).toContain(phrase);
    }
    expect(window.document.querySelector(".program-attention").textContent).not.toContain("/private/member");
    const current = push(complete);
    expect(eyebrow(window.document)).toBe("0 of 2 closed");
    for (const phrase of ["2 listed", "All accounted for", "7 min ago", "Report just now"]) expect(current).toContain(phrase);
    for (const report of [partial, push({ ...complete, problems: null }), push({ ...complete, listed: 3 }),
      push(complete, [stale, ready]), push(complete, undefined, "2026-12-03T11:59:00Z")]) {
      expect(report).not.toContain("All accounted for");
    }
    expect(push(complete)).toContain("All accounted for");
    window.Date.now = () => Date.parse("2026-12-03T12:55:00Z");
  } }, { tick: true }, { run(window) {
    const coverage = window.document.querySelector(".program-coverage").textContent;
    expect(coverage).toContain("Report 55 min ago");
    expect(eyebrow(window.document)).toBe("Partial report");
    expect(coverage).not.toContain("All accounted for");
  } }] });
});

test("decision identity, member route and keyboard return survive refresh and removal", async () => {
  const page = renderProgram(BOARDS.needsYou()).replace("<body>",
    "<body><script>window.deliveryProgramHosted = { subscribe: function (fn) { window.__push = fn; } };</script>");
  const doc = embedded(page);
  const lines = JSON.parse(/<script type="application\/json" id="program-lines">([^<]*)</.exec(page)[1]);
  const hosted = `https://views.example/d/${"a".repeat(64)}`;
  lines["1"] = {stories: [], live: hosted, opens: "hosted"};
  lines["2"] = {stories: [], live: null, opens: null};
  const need = { text: "Approve the base merge", rows: [1, 2], since: NOW };
  doc.program.attention.needs = [need, need, {...need, text: "Decide scope"}];
  const [, pushed] = await open(page, {steps: [{run(window) {
    window.__push(doc, lines);
    const find = () => window.document.querySelector(".attention-row");
    function routes(count) {
      const groups = [...window.document.querySelectorAll(".program-routes")];
      expect(groups.length).toBe(count);
      for (const route of groups) {
        expect(route.querySelector("a").getAttribute("href")).toBe(hosted);
        expect(route.querySelector("span").textContent).toContain("Link unavailable");
      }
    }
    routes(3);
    for (const selector of [".attention-row", ".program-routes a"]) {
      const second = () => window.document.querySelectorAll(selector)[1];
      second().focus();
      window.__push(doc, lines);
      expect(window.document.activeElement).toBe(second());
    }
    const other = `https://views.example/d/${"b".repeat(64)}`;
    const both = {...lines, "2": {stories: [], live: other, opens: "hosted"}};
    window.__push(doc, both);
    const members = () => window.document.querySelector(".program-routes").querySelectorAll("a");
    members()[1].focus();
    window.__push(doc, both);
    expect(window.document.activeElement).toBe(members()[1]);
    const reversed = doc.program.attention.needs.map(item => ({...item, rows: [2, 1]}));
    window.__push({...doc, program: {...doc.program, attention: {needs: reversed, waiting: []}}}, both);
    expect(members()[0].href).toBe(other);
    expect(window.document.activeElement).toBe(members()[0]);
    const [one, two, ...rest] = doc.lines;
    const renumbered = doc.program.attention.needs.map(item => ({...item, rows: [1, 3]}));
    window.__push({...doc, lines: [one, {...two, row: 3}],
      program: {...doc.program, attention: {needs: renumbered, waiting: []}}}, {"1": both["1"], "3": both["2"]});
    expect(window.document.activeElement).toBe(members()[1]);
    expect(members()[1].href).toBe(other);
    const moved = [{...two, row: 1}, {...one, row: 2}, ...rest];
    window.__push({...doc, lines: moved}, {...both, "1": both["2"], "2": both["1"]});
    expect(members()[0].href).toBe(other);
    expect(window.document.activeElement).toBe(members()[0]);
    window.__push(doc, lines);
    expect(window.document.activeElement).toBe(find());
    find().focus();
    window.__push(doc, lines);
    expect(window.document.activeElement).toBe(find());
    window.__push({...doc, program: {...doc.program, attention: {needs: [doc.program.attention.needs[2]], waiting: []}}}, lines);
    expect(window.document.activeElement).toBe(find());
    routes(1);
    window.__push({...doc, updated: "2000-01-01T00:00:00Z"}, lines);
    routes(0);
    expect(window.document.querySelector(".program-attention").textContent).toContain("Older report");
    window.__push({...doc, updated: "2000-01-01T00:00:00Z", program: {...doc.program, plan: "other.md"}}, lines);
    routes(3);
    window.__push(doc, lines);
  }}]});
  expect(attention(pushed.app).map(row => row[1])).toEqual(["Approve the base merge", "Approve the base merge", "Decide scope"]);
  expect(pushed.app.querySelector(".program-attention").textContent).toContain("Confirm open decisions in the member report");
  expect(pushed.app.querySelector(".program-coverage").textContent).toContain("Report");
  expect(pushed.app.querySelector(".program-attention").textContent).not.toContain("Needs you");
});

test("a line whose hosted page has fallen behind says so after its key, running or closed, as page out of date since then", async () => {
  const since = Date.parse("2026-12-03T10:00:00Z");
  const identity = { spec: "hosted-delivery-identity/1", receipt: { digest: "a".repeat(64) } };
  const lines = [line(1, "Building", { stops: [1, 3] }), line(2, "Closed", { stops: [2, 2] }), line(3, "Building", { stops: [0, 2] }),
    line(4, "Building", { stops: [0, 1] }), line(5, "Ready", { marks: [{ kind: "stale" }] })];
  const records = {
    1: { ...recordFor(lines[0]), files: { "hosted-identity.json": identity,
      "hosted-status.json": { spec: "hosted-delivery-status/1", state: "failed", code: "network", since } } },
    2: { ...recordFor(lines[1]), files: { "hosted-identity.json": identity,
      "hosted-status.json": { spec: "hosted-delivery-status/1", state: "retrying", code: "network", since } } },
    // A failed page that never said since when, and no publish to fall back on.
    4: { ...recordFor(lines[3]), files: { "hosted-identity.json": { spec: "hosted-delivery-identity/1", receipt: { digest: "a".repeat(64) } },
      "hosted-status.json": { spec: "hosted-delivery-status/1", state: "failed", code: "network" } } },
  };
  const doc = program(lines, { state: "Underway", headline: "Line 1 is running: 1 of 3 stops." });
  const [shown] = await open(renderProgram(doc, { records }));
  const app = shown.app;
  const health = (row) => [...app.querySelectorAll(`.program-line[data-row="${row}"] .line-health`)].map((node) => node.textContent);
  // A plan-side line says no health words, even when it carries the stale mark of a record it couldn't read.
  expect([1, 2, 3, 4, 5].map(health)).toEqual([["page out of date since 10:00"], ["page out of date since 10:00"], [],
    ["page out of date"], []]);
});

test("a member not seen yet says Not found and why, while a plan-side stale line still says nothing", async () => {
  const why = "not seen yet: no record, archive or preview here, no card on origin, and no plan at docs/plans/program/epic-1.md";
  const doc = program([line(1, "Proposed", { marks: [{ kind: "unfound", why }] }),
    line(2, "Planning", { marks: [{ kind: "stale" }] })], { state: "Drafting", headline: "Nothing has started." });
  const [shown] = await open(renderProgram(doc));
  const health = (row) => [...shown.app.querySelectorAll(`.program-line[data-row="${row}"] .line-health`)].map((node) => node.textContent);
  expect([1, 2].map(health)).toEqual([[`Not found: ${why}`], []]);
});

test("a row naming its key but linking no plan says Not found and why, and a line no row names follows the table's", async () => {
  const unlinked = "row 1 names PH-1 but links no plan; PH-1's record claims it for this program";
  const unlisted = "PH-3's record claims docs/plans/program/plan.md but no Epics row names PH-3";
  const closed = "PH-4's archive claims docs/plans/program/plan.md but no Epics row names PH-4";
  const doc = program([line(1, "Proposed", { plan: null, planFile: false, marks: [{ kind: "unfound", why: unlinked }] }),
    line(2, "Planning"),
    line(3, "Idle", { listed: false, marks: [{ kind: "unlisted", why: unlisted }] }),
    line(4, "Closed", { stops: [2, 2], listed: false, marks: [{ kind: "unlisted", why: closed }] })],
  { state: "Underway", headline: "Line 3 is running." });
  const [shown] = await open(renderProgram(doc));
  const rows = [...shown.app.querySelectorAll(".program-line")];
  const health = (row) => [...shown.app.querySelectorAll(`.program-line[data-row="${row}"] .line-health`)].map((node) => node.textContent);
  // A closed line says it too: a line no Epics row names says so whatever its state.
  expect([1, 2, 3, 4].map(health)).toEqual([[`Not found: ${unlinked}`], [], [`Not in the Epics table: ${unlisted}`],
    [`Not in the Epics table: ${closed}`]]);
  // The lines no Epics row names are drawn after the table's lines, marked as such.
  expect(rows.map((node) => node.getAttribute("data-row"))).toEqual(["1", "2", "3", "4"]);
  expect(rows.map((node) => node.classList.contains("mark-unlisted"))).toEqual([false, false, true, true]);
});

/** A rendered hub whose program document carries `ready`, as program-view writes it beside the rest. */
function withReady(ready, doc = BOARDS.releasing()) {
  doc.program.ready = ready;
  return renderProgram(doc);
}
const CHECKED = { base: "integrate/admin-data", default: "main", behind: 0, at: "2026-12-03T11:00:00Z", items: [], resolved: [] };
/** The readiness line: its state's class, what it says, the base it names, each item and the resolved plan files. */
function readiness(app) {
  const box = app.querySelector(".program-ready");
  if (!box) return null;
  return { state: [...box.classList].find((name) => name.startsWith("program-ready-")) ?? null,
    said: box.querySelector(".program-ready-said").textContent,
    base: box.querySelector(".program-ready-base")?.textContent ?? null,
    items: [...box.querySelectorAll(".program-ready-item")].map((item) => [item.getAttribute("data-kind"), item.textContent]),
    resolved: box.querySelector(".program-ready-resolved")?.textContent ?? null };
}
/** No part of the readiness line says Ready on its own: every element's words that name it say Ready for release. */
function neverBareReady(app) {
  const box = app.querySelector(".program-ready");
  for (const node of [box, ...box.querySelectorAll("*")]) {
    const text = node.textContent.trim();
    expect(text === "Ready").toBe(false);
    if (/\bReady\b/.test(text)) expect(text.includes("Ready for release")).toBe(true);
  }
}

test("readiness ready: \"Ready for release: yes\", naming the base it checked and when, with nothing listed", async () => {
  const [shown] = await open(withReady({ state: "ready", ...CHECKED }));
  expect(readiness(shown.app)).toEqual({ state: "program-ready-ready", said: "Ready for release: yes",
    base: "integrate/admin-data, merged with main · checked 3 Dec 11:00 UTC", items: [], resolved: null });
  neverBareReady(shown.app);
  // It stands under the attention list, before the map.
  expect(shown.app.querySelector(".program-attention + .program-ready + .program-map-holder")).toBeTruthy();
});

test("readiness failing: \"Ready for release: no\", each failing item listed under it, and how far the base is behind", async () => {
  const ready = { ...CHECKED, state: "failing", behind: 3, items: [
    { kind: "conflict", name: "skills/delivery-views/assets/program.js", why: null },
    { kind: "build", name: "linear", why: "release.source_validation: source corpus is invalid" },
    { kind: "suite", name: "fullHealth", why: "FAILED (failures=2)" }],
  resolved: ["docs/plans/program/epic-1.md", "docs/plans/program/epic-2.md"] };
  const [shown] = await open(withReady(ready));
  expect(readiness(shown.app)).toEqual({ state: "program-ready-failing", said: "Ready for release: no",
    base: "integrate/admin-data is 3 commits behind main · checked 3 Dec 11:00 UTC",
    items: [["conflict", "conflict in skills/delivery-views/assets/program.js"],
      ["build", "build linear failed: release.source_validation: source corpus is invalid"],
      ["suite", "the full suite failed: FAILED (failures=2)"]],
    resolved: "Plan files resolved to their home's side: docs/plans/program/epic-1.md, docs/plans/program/epic-2.md" });
  neverBareReady(shown.app);
  // One commit is said in the singular, and an item with no line says only what failed.
  const [one] = await open(withReady({ ...ready, behind: 1, items: [{ kind: "build", name: "linear", why: null },
    { kind: "suite", name: "fullHealth", why: null }], resolved: [] }));
  expect(readiness(one.app).base).toBe("integrate/admin-data is 1 commit behind main · checked 3 Dec 11:00 UTC");
  expect(readiness(one.app).items).toEqual([["build", "build linear failed"], ["suite", "the full suite failed"]]);
  expect(readiness(one.app).resolved).toBeNull();
});

test("readiness stale: \"Ready for release: out of date\" with when it was checked, keeping the last run's items", async () => {
  const [shown] = await open(withReady({ ...CHECKED, state: "stale", behind: 2,
    items: [{ kind: "conflict", name: "README.md", why: null }] }));
  expect(readiness(shown.app)).toEqual({ state: "program-ready-stale", said: "Ready for release: out of date, checked 3 Dec 11:00 UTC",
    base: "integrate/admin-data is 2 commits behind main", items: [["conflict", "conflict in README.md"]], resolved: null });
  neverBareReady(shown.app);
});

test("readiness unchecked: \"Ready for release: not checked yet\", naming no base; a document without readiness draws none", async () => {
  const [shown] = await open(withReady({ state: "unchecked", base: null, default: null, behind: null, at: null, items: [], resolved: [] }));
  expect(readiness(shown.app)).toEqual({ state: "program-ready-unchecked", said: "Ready for release: not checked yet",
    base: null, items: [], resolved: null });
  neverBareReady(shown.app);
  const [older] = await open(renderProgram(BOARDS.releasing()));
  expect(readiness(older.app)).toBeNull();
});

test("readiness's words are text, never markup", async () => {
  const [shown] = await open(withReady({ ...CHECKED, state: "failing", base: "<b>base</b>",
    items: [{ kind: "build", name: "<img src=x onerror=alert(1)>", why: "<i>why</i>" }] }));
  expect(shown.app.querySelectorAll(".program-ready b, .program-ready img, .program-ready i")).toHaveLength(0);
  expect(readiness(shown.app).items).toEqual([["build", "build <img src=x onerror=alert(1)> failed: <i>why</i>"]]);
});

test("a closed line names whom its release still waits on and how far its follow-up has come", async () => {
  const closedLine = line(1, "Closed", { stops: [2, 2], dashed: false, waitingOn: ["Finance"],
    followUp: { key: "PH-9", merged: 1, total: 2, state: "waiting" } });
  // Its record, read afresh, holds a standing release wait on Finance from before its close.
  const held = recordFor({ ...closedLine, waitingOn: null });
  held.journal.splice(held.journal.length - 1, 0, { id: 90, at: "2026-12-03T03:00:00Z", kind: "wait.named", subject: null,
    data: { on: "Finance", text: "Finance signs off the release", holds: "release" } });
  const doc = program([closedLine, line(2, "In review", { stops: [1, 3], dashed: false })],
    { state: "Underway", headline: "Line 2 is running: 1 of 3 stops." });
  const [shown] = await open(renderProgram(doc, { records: { 1: held } }));
  expect(rows(shown.app)).toEqual([["1", "Epic 1", "Closed · waiting on Finance"], ["2", "Epic 2", "In review"]]);
  const closed = shown.app.querySelector('.program-line[data-row="1"]');
  expect(closed.querySelector(".mark-follow-up").textContent).toBe("follow-up PH-9: 1 of 2 merged");
  expect(closed.querySelector(".line-facts").classList.contains("wait")).toBe(true);
  expect(shown.app.querySelector('.program-line[data-row="2"] .mark-follow-up')).toBe(null);
  // A follow-up that stopped says so, on main too.
  const later = program([
    line(1, "On main", { stops: [2, 2], dashed: false, followUp: { key: "PH-9", merged: 1, total: 2, state: "stopped" } }),
    line(2, "Building", { stops: [1, 3], dashed: false })],
    { state: "Underway", headline: "Line 2 is running: 1 of 3 stops." });
  const [again] = await open(renderProgram(later));
  expect(rows(again.app)).toEqual([["1", "Epic 1", "On main"], ["2", "Epic 2", "Building"]]);
  expect(again.app.querySelector('.program-line[data-row="1"] .mark-follow-up').textContent)
    .toBe("follow-up PH-9: 1 of 2 merged, stopped");
  expect(again.app.querySelector('.program-line[data-row="2"] .mark-follow-up')).toBe(null);
  // Two parties are counted, and In QA says it too.
  const twice = recordFor({ ...closedLine, state: "In QA", waitingOn: null });
  twice.journal.splice(twice.journal.length - 1, 0, ...["Finance", "Legal"].map((on, index) => ({ id: 90 + index,
    at: "2026-12-03T03:00:00Z", kind: "wait.named", subject: null, data: { on, text: `${on} signs off`, holds: "release" } })));
  const qa = program([line(1, "In QA", { stops: [2, 2], dashed: false, waitingOn: ["Finance", "Legal"] }),
    line(2, "In review", { stops: [1, 3], dashed: false })], { state: "Underway", headline: "Line 2 is running: 1 of 3 stops." });
  const [both] = await open(renderProgram(qa, { records: { 1: twice } }));
  expect(rows(both.app)[0]).toEqual(["1", "Epic 1", "In QA · waiting on 2 people"]);
});

test("a line names each lane's run going on it, with its count when its file is here, and a line with none says nothing", async () => {
  const lines = [line(1, "Building", { stops: [0, 2], dashed: false }), line(2, "Building", { stops: [0, 1], dashed: false })];
  const doc = program(lines, { state: "Underway", headline: "Line 1 is running: 0 of 2 stops." });
  const held = recordFor(lines[0]);
  const began = (id, subject, run, kind) => ({ id, at: "2026-12-03T11:00:00Z", kind: "lane.run.started", lane: "lane-1", subject, data: { run, kind, head: runFile().head, total: 5 } });
  held.journal.push(began(20, "PH-1-1", runFile().run, "check"), began(21, "PH-1-2", "c".repeat(32), "gate"));
  held.files = { "lane-runs/PH-1-1.json": runFile({ advancedAt: "2026-12-03T11:59:00Z" }) };
  const said = (app, row) => [...app.querySelectorAll(`.program-line[data-row="${row}"] .line-run`)].map((node) => [node.textContent, node.classList.contains("failing")]);
  const page = renderProgram(doc, { records: { 1: held } });
  const [{ app }] = await open(page);
  const count = "PH-1-1 checking before hand-off · 3 of 5 · 1 failed · on tests.test_run_delivery_supervisor";
  expect(said(app, 1)).toEqual([[count, true], ["PH-1-2 running the gates", false]]);
  expect(said(app, 2)).toEqual([]);
  expect(page).not.toContain("41712");
  const [stale] = await open(page, { now: "2026-12-06T12:00:00Z" });
  expect(said(stale.app, 1).map(([words]) => words)).toEqual([count + " · running when last updated", "PH-1-2 running the gates · running when last updated"]);
  // A run waiting for the machine says so, from its file.
  held.files = { "lane-runs/PH-1-1.json": runFile({ results: [], done: 0, check: null, waiting: { check: "tests.test_pay", slots: 2, since: "2026-12-03T11:58:00Z" }, advancedAt: "2026-12-03T11:59:00Z" }) };
  const [waits] = await open(renderProgram(doc, { records: { 1: held } }));
  expect(said(waits.app, 1)[0]).toEqual(["PH-1-1 checking before hand-off · 0 of 5 · waiting for room on the machine for tests.test_pay", false]);
  // Once the run ends the line says nothing of it, though its file stays.
  held.journal.push({ id: 22, at: "2026-12-03T11:59:30Z", kind: "lane.run.finished", lane: "lane-1", subject: "PH-1-1", answers: [20], data: {} });
  const [ended] = await open(renderProgram(doc, { records: { 1: held } }));
  expect(said(ended.app, 1)).toEqual([["PH-1-2 running the gates", false]]);
});
