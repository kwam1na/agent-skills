// The program hub on the local live view: the network map (each member a line in its lane colour with its stories as
// stops, stacked lines branching off the line they were cut from, lines converging on each QA station and then main,
// plan-side lines dashed), the headline, the strip and the Lines list, on the shared page controller.
import { test } from "node:test";

import { expect, openPage } from "./support.mjs";
import { BOARDS, HOSTED, HOSTED_TWO, line, program, record, renderProgram, renderProgramRaw } from "./program-fixtures.mjs";

const ADDRESS = "http://localhost/program/program";
async function open(page, scenario = {}) {
  return openPage(page, { store: false, scroll: { y: 0 }, ...scenario });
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
/** Each row of the Lines list: its number, title, state and the reason under it. */
function rows(app) {
  return [...app.querySelectorAll(".program-line")].map((row) => [row.querySelector(".line-number").textContent,
    row.querySelector(".line-title").textContent, row.querySelector(".line-state").textContent,
    row.querySelector(".line-reason")?.textContent ?? null]);
}
function strip(app) {
  return Object.fromEntries([...app.querySelectorAll(".strip-part")].map((part) => [part.getAttribute("data-part"),
    part.querySelector(".strip-said").textContent]));
}
/**
 * The program's sentence: in the heading while a line needs you, else as where the program is, in the strip.
 */
function sentence(app) {
  return (app.querySelector(".program-headline") ?? app.querySelector('.strip-part[data-part="where"] .strip-said'))?.textContent ?? null;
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

test("the Drafting board: the headline, every line dashed and plan-side, nothing coloured", async () => {
  const [shown] = await open(renderProgram(BOARDS.drafting()));
  expect(shown.app.querySelector("h1.title").textContent).toBe("Admin data layer");
  expect(sentence(shown.app)).toBe("Planning line 1.");
  expect(marks(shown.app)).toEqual([[1, "planning", ""], [2, "proposed", ""], [3, "proposed", ""], [4, "proposed", ""]]);
  expect(dashed(shown.app)).toEqual([1, 2, 3, 4]);
  expect(strip(shown.app)).toEqual({ closed: "0 of 4 closed · 0 stories landed", where: "Planning line 1.", needs: "Nothing" });
  // A title-only row is drawn and listed, named by its row, with no key.
  expect(rows(shown.app)[2]).toEqual(["3", "Reports", "Not planned", null]);
  expect(shown.app.querySelector('.program-line[data-row="3"] .line-note').textContent).toBe("No key yet");
  // Each line is named above its track by its row and title, and under it in the mono face by what it is.
  expect(shown.app.querySelector('.map-line[data-row="3"] .map-label').textContent).toBe("3 · Reports");
  expect(shown.app.querySelector('.map-line[data-row="3"] .map-note').textContent).toBe("not planned");
});

test("the Underway-needs-you board: colour only on Needs you (held) and Waiting (wait), and the strip says who", async () => {
  const [shown] = await open(renderProgram(BOARDS.needsYou()));
  expect(sentence(shown.app)).toBe("Line 2 needs you: Approve the base merge.");
  expect(marks(shown.app)).toEqual([[1, "closed", "wait"], [2, "live", "held"], [3, "proposed", ""], [4, "proposed", ""]]);
  expect(rows(shown.app).slice(0, 2)).toEqual([["1", "Epic 1", "Waiting on its ship pull request", null],
    ["2", "Epic 2", "Needs you", "Approve the base merge"]]);
  // While a line needs you the strip leads with it, then the running line's stops, then what waits.
  expect(strip(shown.app)).toEqual({ needs: "Approve the base merge.", running: "5 of 7 stops on line 2 · 1 lane",
    waiting: "Its ship pull request is open" });
  expect([...shown.app.querySelectorAll(".strip-part")].map((part) => part.getAttribute("data-part"))).toEqual(["needs", "running", "waiting"]);
  expect(shown.app.querySelector('.strip-part[data-part="needs"] .strip-label').textContent).toBe("Needs you · line 2");
  expect(shown.app.querySelector('.strip-part[data-part="needs"]').classList.contains("held")).toBe(true);
  // Running 5 of 7: its record holds five landed stories and two being built.
  expect([...shown.app.querySelectorAll('.map-line[data-row="2"] .map-stop')].map((stop) => stop.getAttribute("class")))
    .toEqual(["map-stop done", "map-stop done", "map-stop done", "map-stop done", "map-stop done", "map-stop todo", "map-stop todo"]);
  expect(shown.app.querySelector('.program-line[data-row="2"] .line-count').textContent).toBe("5 merged");
});

test("the Releasing board: each line branches off the one it was cut from, and the QA lines converge on dev-alt-8, then main", async () => {
  const [shown] = await open(renderProgram(BOARDS.releasing()));
  expect(sentence(shown.app)).toBe("3 lines closed; 3 in QA.");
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
  expect(rows(shown.app).map((row) => row.slice(2))).toEqual([["Closed", "in QA at dev-alt-8"], ["Closed", "in QA at dev-alt-8"],
    ["Closed", "in QA at dev-alt-8"], ["Ready", null]]);
});

test("the Complete board: every line runs into main, with no QA station", async () => {
  const [shown] = await open(renderProgram(BOARDS.complete()));
  expect(sentence(shown.app)).toBe("Delivered: 4 lines on main.");
  expect(marks(shown.app)).toEqual([[1, "main", ""], [2, "main", ""], [3, "main", ""], [4, "main", ""]]);
  expect(shown.app.querySelectorAll(".map-station.qa")).toHaveLength(0);
  const main = centre(shown.app.querySelector(".map-station.main"));
  for (const row of [1, 2, 3, 4]) expect(runEnd(shown.app, row)).toEqual([main[0] - 10, main[1]]);
  expect(strip(shown.app)).toEqual({ closed: "4 of 4 closed · 8 stories landed", where: "Delivered: 4 lines on main.", needs: "Nothing" });
});

test("a line cut from a later row is drawn off that row all the same", async () => {
  const doc = program([line(1, "Closed", { stops: [2, 2], dashed: false }), line(2, "Running", { stops: [1, 3], from: 3, dashed: false, cutFrom: "integration-PH-3" }),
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
  // And its state is read from it afresh: this record asks nothing, so line 2 no longer needs you.
  expect(sentence(shown.app)).toBe("Line 2 is running: 2 of 3 stops.");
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
  const doc = program([line(1, "Running", { stops: [0, 1], dashed: false }), line(2, "Ready", { found: { source: "preview", path: "/nowhere/2" } }),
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
  const [, picked, unpicked] = await open(renderProgram(BOARDS.releasing()), { steps: [{ click: '.program-line[data-row="2"] .line-pick' },
    { click: '.program-line[data-row="2"] .line-pick' }] });
  const faded = (shown) => [...shown.app.querySelectorAll(".map-line.faded, .program-line.faded")].map((node) => `${node.tagName.toLowerCase()}:${node.getAttribute("data-row")}`);
  expect(faded(picked)).toEqual(["g:1", "g:3", "g:4", "li:1", "li:3", "li:4"]);
  expect(picked.app.querySelector('.program-line[data-row="2"] .line-pick').getAttribute("aria-pressed")).toBe("true");
  expect(picked.focused).toBe("pick:PH-2");
  expect(faded(unpicked)).toEqual([]);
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
  expect(sentence(picked.app)).toBe("Planning line 1.");
  expect(sentence(redrawn.app)).toBe("Line 2 needs you: Approve the base merge.");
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
  expect(sentence(shots[5].app)).toBe("Delivered: 4 lines on main.");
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

test("a line both needing you and waiting is marked held, and an Ended line counts as closed in the strip", async () => {
  const doc = program([
    line(1, "Running", { flags: ["Needs you", "Waiting"], stops: [1, 3], dashed: false }),
    line(2, "Ended", { stops: [1, 2], dashed: false }), line(3, "Closed", { stops: [2, 2], dashed: false })],
    { state: "Needs you", headline: "Line 1 needs you: Approve the base merge." });
  const [shown] = await open(renderProgram(doc));
  expect(marks(shown.app)).toEqual([[1, "live", "held"], [2, "ended", ""], [3, "closed", ""]]);
  expect(shown.app.querySelector('.program-line[data-row="1"]').classList.contains("held")).toBe(true);
  expect(shown.app.querySelector("p.program-meta").textContent).toBe("docs/plans/program/plan.md · 2 of 3 deliveries closed");
});

test("a re-read whose only change is a member's live server appearing redraws the hub with its link", async () => {
  // One drawing, so the program document is the same text in both: only row 1's live server differs.
  const after = renderProgram(BOARDS.releasing(), { servers: { 1: "127.0.0.1:8001" } });
  const before = after.replace(/(<script type="application\/json" id="program-lines">)([^<]*)/, (all, open, json) => {
    const lines = JSON.parse(json);
    lines["1"] = { ...lines["1"], live: null, opens: null };
    return open + JSON.stringify(lines);
  });
  expect(before).not.toBe(after);
  const shots = await open(before, { store: false, rendered: () => after, address: ADDRESS, fetchAt: ADDRESS,
    steps: [{ run: (window) => window.document.querySelector("h1.program-name").setAttribute("data-seen", "yes") },
      { tick: true }, { asked: 1 }] });
  const last = shots[shots.length - 1];
  expect(shots[1].app.querySelector('.program-line[data-row="1"] a.line-open')).toBeNull();
  expect(last.app.querySelector('.program-line[data-row="1"] a.line-open').getAttribute("href")).toBe("http://127.0.0.1:8001/");
  expect(last.app.querySelector("h1.program-name").hasAttribute("data-seen")).toBe(false);
});

test("on the hosted viewer, a held member's line opens its hosted page, nothing else does, and each new cut redraws", async () => {
  const hostedPage = `https://views.example/d/${"a".repeat(64)}`;
  // The blocks the hosted viewer seeds program.js with: each line found as its kind, its hosted page as its link.
  const lines = { "1": { stories: [], live: hostedPage, opens: "hosted" }, "2": { stories: [], live: null, opens: null },
    "3": { stories: [], live: "http://127.0.0.1:8123/", opens: "hosted" }, "4": { stories: [], live: `https://views.example/p/${"b".repeat(64)}`, opens: "hosted" } };
  const page = renderProgram(BOARDS.releasing()).replace(/(<script type="application\/json" id="program-lines">)[^<]*/, `$1${JSON.stringify(lines)}`)
    .replace("<body>", "<body>\n<script>window.deliveryProgramHosted = { subscribe: function (fn) { window.__push = fn; } };</script>");
  const next = JSON.parse(/<script type="application\/json" id="delivery-program">([^<]*)</.exec(renderProgram(BOARDS.complete()))[1]);
  const [shown, pushed] = await open(page, { steps: [{ run: (window) => window.__push(next, lines) }] });
  const link = shown.app.querySelector('.program-line[data-row="1"] a.line-open');
  expect([link.getAttribute("href"), link.getAttribute("title")]).toEqual([hostedPage, "Open its hosted page"]);
  // A line with no hosted page, a local address or a hub's page under the hosted kind opens nothing.
  for (const row of ["2", "3", "4"]) expect(shown.app.querySelector(`.program-line[data-row="${row}"] a.line-open`)).toBeNull();
  // No story opens on a hosted page: its stops name themselves and link nowhere.
  expect(shown.app.querySelectorAll('.map-line[data-row="1"] a.map-stop-at')).toHaveLength(0);
  expect(sentence(pushed.app)).toBe("Delivered: 4 lines on main.");
  expect(pushed.source).toBe("hosted");
});

test("direction A's heading: the program's name alone in the display type, the rest of its title as a tagline, and a quiet meta line", async () => {
  const split = await open(renderProgram(program([line(1, "Closed", { stops: [2, 2], dashed: false }), line(2, "Proposed")],
    { state: "Releasing", headline: "1 line closed; 0 in QA.", name: "Admin data layer: one way to load, cache and show server data" })));
  const app = split[0].app;
  expect(app.querySelector("h1.program-name").textContent).toBe("Admin data layer");
  expect(app.querySelector("p.program-tagline").textContent).toBe("One way to load, cache and show server data");
  // The meta line names the plan and how many of the deliveries have closed, in that order.
  expect(app.querySelector("p.program-meta").textContent).toBe("docs/plans/program/plan.md · 1 of 2 deliveries closed");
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
    line(2, "Closed", { flags: ["Waiting"], stops: [2, 2], from: 1, dashed: false, release: { state: null, branch: null, waiting: true } }),
    line(3, "Running", { flags: ["Needs you"], stops: [2, 4], from: 2, dashed: false }),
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
  expect(app.querySelector('.map-line[data-row="2"] .map-note').textContent).toBe("PH-2 · closed · ship pull request open");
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
  const doc = program([line(1, "Running", { stops: [1, 3], dashed: true }), line(2, "Proposed")],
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

test("the heading leads a needs-you sentence in the held span, an In QA line ends in a filled circle, and a short map keeps the boards' width", async () => {
  const [held] = await open(renderProgram(BOARDS.needsYou()));
  expect(held.app.querySelector(".program-headline .program-headline-ask").textContent).toBe("Line 2 needs you:");
  const [calm] = await open(renderProgram(BOARDS.releasing()));
  expect(calm.app.querySelector(".program-headline")).toBeNull();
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

test("with nothing in QA or on main, main sits on the last closed line's row, and the calm strip says what waits last", async () => {
  // A fourth, plan-side line moves the rows' middle to 205, so the last closed line's row, 160, is told apart from it.
  const doc = program([line(1, "Closed", { stops: [2, 2], dashed: false }), line(2, "Closed", { stops: [1, 1], dashed: false }),
    line(3, "Running", { stops: [1, 2], dashed: false }), line(4, "Proposed")], { state: "Underway", headline: "Line 3 is running: 1 of 2 stops." });
  const [shown] = await open(renderProgram(doc));
  expect(centre(shown.app.querySelector(".map-station.main"))[1]).toBe(160);
  expect(shown.app.querySelectorAll(".map-station.qa")).toHaveLength(0);
  // Calm: Deliveries, then where it is in the program's own sentence, then Needs you saying nothing.
  expect([...shown.app.querySelectorAll(".strip-part")].map((part) => part.getAttribute("data-part"))).toEqual(["closed", "where", "needs"]);
  // A waiting line with nothing needing you takes the third part.
  const waits = program([line(1, "Closed", { flags: ["Waiting"], stops: [2, 2], dashed: false, release: { state: null, branch: null, waiting: true } })],
    { state: "Releasing", headline: "1 line closed; 0 in QA." });
  const [waiting] = await open(renderProgram(waits));
  expect([...waiting.app.querySelectorAll(".strip-part")].map((part) => part.getAttribute("data-part"))).toEqual(["closed", "where", "waiting"]);
});

test("a running line's mark sits at its start before anything has landed and at its end once everything has, and the strip names what landed last", async () => {
  const none = program([line(1, "Running", { stops: [0, 2], dashed: false })], { state: "Underway", headline: "Line 1 is running: 0 of 2 stops." });
  const all = program([line(1, "Running", { stops: [2, 2], dashed: false })], { state: "Underway", headline: "Line 1 is running: 2 of 2 stops." });
  for (const [doc, before] of [[none, true], [all, false]]) {
    const [shown] = await open(renderProgram(doc));
    const ticks = [...shown.app.querySelectorAll(".map-stop")].map((tick) => Number(tick.getAttribute("x1")));
    const mark = centre(shown.app.querySelector(".map-mark"))[0];
    expect(before ? mark < ticks[0] : mark > ticks[ticks.length - 1]).toBe(true);
  }
  const held = program([line(1, "Running", { flags: ["Needs you"], stops: [2, 3], dashed: false })],
    { state: "Needs you", headline: "Line 1 needs you: Approve the base merge." });
  const [shown] = await open(renderProgram(held));
  expect(shown.app.querySelector('.strip-part[data-part="running"] .strip-note').textContent).toMatch(/^last landed \d+ \w{3} \d\d:\d\d UTC · PH-1-2$/);
});

test("the Lines list's words: a closed line's stories, its state with where it was merged, and a plan-side line's dependencies", async () => {
  const [done] = await open(renderProgram(BOARDS.complete()));
  expect(rows(done.app).map((row) => row.slice(2))).toEqual(Array(4).fill(["Closed", "on main"]));
  expect(done.app.querySelector('.program-line[data-row="1"] .line-count').textContent).toBe("2 merged");
  const doc = program([line(1, "Closed", { stops: [1, 1], dashed: false }), line(2, "Ended", { stops: [1, 2], dashed: false }),
    line(3, "Proposed", { dependsOn: [1] }), line(4, "Planning", { dependsOn: [1, 2, 3] }), line(5, "Ready")],
    { state: "Releasing", headline: "2 lines closed; 0 in QA." });
  const [shown] = await open(renderProgram(doc));
  const count = (row) => shown.app.querySelector(`.program-line[data-row="${row}"] .line-count`).textContent;
  expect([1, 2, 3, 4, 5].map(count)).toEqual(["1 merged", "1 merged", "After 1", "After 1, 2 and 3", ""]);
  expect(rows(shown.app).map((row) => row.slice(2))).toEqual([["Closed", null], ["Ended", "not every finish line met"],
    ["Not planned", null], ["Planning", null], ["Ready", null]]);
  // A plan-side line draws no ticks: what it comes after stands in their place.
  expect(shown.app.querySelectorAll('.program-line[data-row="3"] .tick')).toHaveLength(0);
  // Four cells per row: the mark, the name, the stories and the state.
  expect(shown.app.querySelector('.program-line[data-row="1"]').children).toHaveLength(4);
  expect([1, 2, 3].map((row) => shown.app.querySelector(`.program-line[data-row="${row}"] .line-mark`).getAttribute("data-shape")))
    .toEqual(["closed", "ended", "plan"]);
});

test("the fallbacks: a station not yet started with nothing running stands on the last waiting line's row; with every line plan-side, main stands on the first row; a plan-side note that would run off the map stays under its line", async () => {
  const waiting = (row) => line(row, "Closed", { flags: ["Waiting"], stops: [1, 1], dashed: false, release: { state: null, branch: null, waiting: true } });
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
  const groups = [...app.querySelectorAll(".program-group")].map((block) => [block.querySelector(".program-group-label")?.textContent ?? null,
    [...block.querySelectorAll(".program-line")].map((row) => Number(row.getAttribute("data-row")))]);
  expect(groups).toEqual([["Foundations", [1, 2, 6]], ["Money", [3, 4, 5]], ["Reports", [7, 8, 9]], [null, [10]]]);
  // Under each title, its key and the repository it delivers from: the program's own, or the row's.
  const who = (row) => app.querySelector(`.program-line[data-row="${row}"] .line-key`).textContent;
  expect([1, 2, 3, 8].map(who)).toEqual(["PH-1 · admin", "PH-2 · billing", "PH-3 · payroll", "PH-8 · analytics"]);
  // A member from another repository opens the hosted page its row links, whether or not that page has been read.
  const open3 = app.querySelector('.program-line[data-row="3"] a.line-open');
  expect([open3.getAttribute("href"), open3.getAttribute("title")]).toEqual([HOSTED, "Open its hosted page"]);
  expect(app.querySelector('.program-line[data-row="4"] a.line-open').getAttribute("href")).toBe(HOSTED_TWO);
  expect(app.querySelector('.program-line[data-row="2"] a.line-open')).toBeNull();
  // Its state is read from its hosted copy: two of four merged, waiting on the party its blocked lane names.
  // Line 4 comes after it and hasn't closed, so one line is blocked behind it.
  expect(rows(app).find((row) => row[0] === "3").slice(2)).toEqual(["Waiting on Payroll", "1 blocked behind it"]);
  expect(app.querySelector('.program-line[data-row="3"] .line-mark').getAttribute("data-shape")).toBe("wait");
  expect(app.querySelector('.program-line[data-row="3"] .line-count').textContent).toBe("2 merged");
  // Over the list, how many epics and from how many repositories.
  expect(app.querySelector(".program-lines-count").textContent).toBe("10 epics · 4 repositories");
  // Dependencies across repositories still draw: line 2 leaves line 1, and line 5 says what it comes after.
  expect(points(app, 2)[1]).toBe(70);
  expect(app.querySelector('.program-line[data-row="5"] .line-count').textContent).toBe("After 2 and 4");
  // Ten lane colours, one per row, so no two of the ten started lines share one.
  const started = [1, 3, 6, 7, 8, 9, 10];
  expect(started.map((row) => app.querySelector(`.map-line[data-row="${row}"]`).style.getPropertyValue("--line")))
    .toEqual(started.map((row) => `var(--l${row})`));
});

test("the same program with no groups is one flat list in plan order", async () => {
  const [shown] = await open(renderProgram(BOARDS.crossFlat(), { records: { 3: heldOnLead() } }));
  expect(shown.app.querySelectorAll(".program-group, .program-group-label")).toHaveLength(0);
  expect(shown.app.querySelectorAll("ol.program-lines")).toHaveLength(1);
  expect(rows(shown.app).map((row) => Number(row[0]))).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
});

test("a line's stories are ticks in its colour, as the map draws them: merged solid, handed off faint, to come short, under one count", async () => {
  const records = { 1: record([["PH-1-1", "merged", "lane-1"], ["PH-1-2", "queued", "lane-1"], ["PH-1-3", "planned", "lane-2"]]) };
  const doc = program([line(1, "Running", { stops: [1, 3], dashed: false })], { state: "Underway", headline: "Line 1 is running: 1 of 3 stops." });
  const [shown] = await open(renderProgram(doc, { records }));
  const row = shown.app.querySelector('.program-line[data-row="1"]');
  expect([...row.querySelectorAll(".tick")].map((tick) => tick.className)).toEqual(["tick merged", "tick handed", "tick todo"]);
  expect(row.querySelector(".line-count").textContent).toBe("1 merged · 1 handed off");
  // A running line's reason is what it has in review: the stories handed off and not yet merged.
  expect(row.querySelector(".line-reason").textContent).toBe("1 in review");
  expect([...shown.app.querySelectorAll('.map-line[data-row="1"] .map-stop')].map((stop) => stop.getAttribute("class")))
    .toEqual(["map-stop done", "map-stop handed", "map-stop todo"]);
  expect(shown.app.querySelector('.map-line[data-row="1"] [data-subject="PH-1-2"]').getAttribute("aria-label"))
    .toBe("Story PH-1-2 · lane-1 · handed off (PH-1)");
  // The whole row opens nothing without a page to open; its mark still picks the line.
  expect(row.classList.contains("opens")).toBe(false);
  expect(row.querySelector("button.line-pick .line-mark")).not.toBeNull();
});

test("a line waiting on more than one says how many, and names them under it; a closed line says how long it took", async () => {
  const held = record([["PH-1-1", "merged", "lane-1"], ["PH-1-2", "planned", "lane-2"]]);
  held.state.lanes = [{ id: "lane-1", state: "blocked", waitingOn: "Reviewer A" }, { id: "lane-2", state: "waiting", waitingOn: "finance" },
    { id: "lane-3", state: "blocked", waitingOn: "Reviewer A" }];
  const closed = record([["PH-2-1", "merged", "lane-1"], ["PH-2-2", "merged", "lane-1"]]);
  closed.journal.push({ id: 9, at: "2026-12-02T00:00:00Z", kind: "delivery.closed", subject: null });
  const doc = program([line(1, "Running", { stops: [1, 2], dashed: false, flags: ["Waiting"] }), line(2, "Closed", { stops: [2, 2], dashed: false })],
    { state: "Underway", headline: "Line 1 is running: 1 of 2 stops." });
  const [shown] = await open(renderProgram(doc, { records: { 1: held, 2: closed } }));
  expect(rows(shown.app).map((row) => row.slice(2))).toEqual([["Waiting on 2", "Reviewer A, finance"], ["Closed", "in 25 h 0 min"]]);
  expect(shown.app.querySelector('.program-line[data-row="1"] .line-facts').classList.contains("wait")).toBe(true);
  expect(shown.app.querySelector('.program-line[data-row="2"] .line-facts').classList.contains("off")).toBe(true);
  // Running, waiting and held marks are a ring with a halo in their colour; a closed one an ink dot.
  expect([...shown.app.querySelectorAll('.program-line[data-row="1"] .line-mark circle')].map((c) => c.getAttribute("class"))).toEqual(["halo", "ring"]);
  expect(shown.app.querySelector('.program-line[data-row="1"] .line-mark').getAttribute("data-shape")).toBe("wait");
  // With no repository named anywhere, the count over the list names the epics alone.
  expect(shown.app.querySelector(".program-lines-count").textContent).toBe("2 epics");
});
