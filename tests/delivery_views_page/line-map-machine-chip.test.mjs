// A story that waits for the machine says so on its lane's row and in its panel: its place in line, or whose batch it
// lands in, and, opened, what it needs, what holds the room and what is ahead. One whose claims run says the slots they
// hold. Only a claim the block calls this delivery's own gives a story a chip, and a hosted block's other claims are
// "Another run" and nothing more. The hub draws the same panel from the same script.
process.env.TZ = "UTC";

import { readFileSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";

import { ROOT, expect, openPage, pageWithRuns } from "./support.mjs";
import { READ_AT, delivery, machine, withMachine } from "./machine-fixtures.mjs";
import { BOARDS, NOW as HUB_NOW, line, program, renderProgram } from "./program-fixtures.mjs";

const CONFIG = { spec: "delivery-views-config/1" };
const later = (seconds, from = READ_AT) => new Date(Date.parse(from) + seconds * 1000).toISOString();
const PLAIN = pageWithRuns(delivery(), {}, { config: CONFIG });
const words = (root, selector) => [...(root?.querySelectorAll(selector) ?? [])].map((node) => node.textContent);
const one = (root, selector) => root?.querySelector(selector)?.textContent ?? null;
const see = async (block, more = {}, page = PLAIN) => openPage(withMachine(page, block), { now: READ_AT, ...more });
/** The full reading with its waiting claims, in order, given to this delivery's stories; null leaves a claim another's. */
const waits = (...own) => machine((block) => { own.forEach((claim, at) => { if (claim) Object.assign(block.waiting[at], { ours: true, ...claim }); }); });
const holds = (...own) => machine((block) => { own.forEach((claim, at) => { if (claim) Object.assign(block.running[at], { ours: true, ...claim }); }); });
const row = (shot) => shot.app.querySelector(".person");

test("a waiting story shows its place in line on its lane's row and in its panel, and one in another's batch names it", async () => {
  const block = waits({ story: "APP-21" }, { story: null, stories: ["APP-15", "APP-21"] });
  const [first, panel] = await see(waits(null, { story: "APP-21" }), { steps: [{ click: '[data-subject="APP-21"]' }] });
  expect(words(row(first), ".mc-chip")).toEqual(["Waiting for the machine · 2nd in line"]);
  expect(words(row(first), ".mc-ask-key")).toEqual(["APP-21"]);
  // The panel is the story's own, so the chip there needs no key.
  expect([words(panel.app.querySelector("#detail"), ".mc-chip"), words(panel.app.querySelector("#detail"), ".mc-ask-key")]).toEqual([["Waiting for the machine · 2nd in line"], []]);
  // The first story of a turn has the turn's own place; the next one names it. One claim that waits is said once a story.
  const [batch] = await see(machine((own) => { Object.assign(own.waiting[1], { ours: true, story: null, stories: ["APP-15", "APP-21"] }); }));
  expect(words(row(batch), ".mc-ask-key").map((key, at) => [key, words(row(batch), ".mc-chip")[at]])).toEqual([
    ["APP-15", "Waiting for the machine · 2nd in line"], ["APP-21", "Waiting for the machine · with APP-15"]]);
  const [nearest] = await see(block);
  expect(words(row(nearest), ".mc-chip")).toEqual(["Waiting for the machine · 2nd in line", "Waiting for the machine · 1st in line"]);
});

test("a chip stands on the row of the lane that has its story, and on no other", async () => {
  const doc = delivery();
  doc.state.queue.find((item) => item.subject === "APP-15").lane = "lane-2";
  doc.state.lanes.push({ ...doc.state.lanes[0], id: "lane-2", title: "Lane two" });
  const [shot] = await see(waits({ story: "APP-21" }, { story: "APP-15" }), {}, pageWithRuns(doc, {}, { config: CONFIG }));
  expect([...shot.app.querySelectorAll(".person")].map((person) => [one(person, ".lane-name"), words(person, ".mc-ask-key")])).toEqual([["Lane 1", ["APP-21"]], ["Lane 2", ["APP-15"]]]);
});

test("each place in line is said as people say it", async () => {
  const placed = async (place) => one(row((await see(machine((block) => {
    const filler = { ...block.waiting[0] };
    block.waiting = [...Array.from({ length: place - 1 }, () => ({ ...filler })), { ...filler, ours: true, story: "APP-21" }];
  })))[0]), ".mc-chip");
  const said = [];
  for (const place of [1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 101, 111]) said.push((await placed(place)).split(" · ")[1]);
  expect(said).toEqual(["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd", "101st", "111th"].map((n) => `${n} in line`));
});

test("a story with no claim, one another delivery's claim names, and a closed delivery's show no chip", async () => {
  const none = async (block, page) => (await see(block, { steps: [{ click: '[data-subject="APP-21"]' }] }, page)).flatMap((shot) => words(shot.app, ".mc-chip"));
  expect(await none(machine())).toEqual([]);
  // The same story named by a claim that isn't this delivery's, or says so in any way but `true`.
  expect(await none(machine((block) => { [block.waiting[0], block.running[0]].forEach((claim) => { claim.story = "APP-21"; }); block.waiting[1].stories = ["APP-21"]; }))).toEqual([]);
  expect(await none(waits({ story: "APP-21", ours: "yes" }))).toEqual([]);
  expect(await none(waits({ story: "APP-99" }, { story: null }))).toEqual([]);
  const closed = pageWithRuns(delivery([[120, "delivery.closed", null]]), {}, { config: CONFIG });
  expect(await none(waits({ story: "APP-21" }), closed)).toEqual([]);
  expect(await none({ name: "Olorin", unavailable: "busy" })).toEqual([]);
});

test("the chip is a button that announces its state, opens to why, and stays open and focused through a redraw", async () => {
  const doc = delivery();
  const chip = (window) => window.document.querySelector(".person .mc-chip");
  const seen = [];
  const note = (window) => {
    const button = chip(window), region = window.document.getElementById(button.getAttribute("aria-controls"));
    seen.push([button.tagName, button.type, button.getAttribute("aria-expanded"), region.hidden, window.document.activeElement === button]);
  };
  await see(waits(null, { story: "APP-21" }), { store: undefined, server: { document: doc }, steps: [{ run: note }, { click: ".person .mc-chip" }, { run: note },
    { event: { ...doc, state: { ...doc.state, meta: { ...doc.state.meta, headline: "Moved" } } } }, { run: note }, { click: ".person .mc-chip" }, { run: note }] });
  expect(seen).toEqual([["BUTTON", "button", "false", true, false], ["BUTTON", "button", "true", false, true],
    ["BUTTON", "button", "true", false, true], ["BUTTON", "button", "false", true, true]]);
  // The row's chip and the panel's are two controls, each with a region of its own.
  const [, both] = await see(waits({ story: "APP-21" }), { steps: [{ click: '[data-subject="APP-21"]' }] });
  const controls = [...both.app.querySelectorAll(".mc-chip")].map((button) => button.getAttribute("aria-controls"));
  expect([controls.length, new Set(controls).size, new Set([...both.app.querySelectorAll(".mc-chip")].map((button) => button.getAttribute("data-key"))).size]).toEqual([2, 2, 2]);
  controls.forEach((id) => expect(both.app.querySelectorAll(`[id="${id}"]`).length).toBe(1));
});

test("opened, it says what the step needs, what holds the room and for how long, and what is ahead of it", async () => {
  const why = async (block, more) => {
    const box = row((await see(block, more))[0]).querySelector(".mc-why");
    return { title: one(box, "h4"), needs: one(box, ".mc-why-needs"), holds: words(box, ".mc-why-holds li"), ahead: words(box, ".mc-why-ahead li"),
      heads: words(box, ".mc-label"), note: one(box, ".mc-why-note") };
  };
  expect(await why(waits(null, { story: "APP-21" }))).toEqual({ title: "Why it's waiting", needs: "It needs 4 slots, and none of the 10 is free.",
    holds: ["APP-14-load6 slotsfor 1h 22m · no expected end", "Merge APP-253 slotsfor 40m · usually 1h", "14-ev1 slotfor 39m · usually 45m"],
    ahead: ["Checks for APP-212 slotswaiting 26m"], heads: ["What holds the room", "Ahead of it"], note: "A short run may go first." });
  const first = await why(waits({ story: "APP-21" }));
  expect([first.needs, first.ahead, first.heads]).toEqual(["It needs 2 slots, and none of the 10 is free. Nothing is ahead of it.", [], ["What holds the room"]]);
  // A batch says it is one run for them all, and a run for the whole machine waits for every other.
  const batch = await why(machine((block) => { Object.assign(block.waiting[0], { ours: true, stories: ["APP-15", "APP-21"] }); block.running.pop(); }));
  expect(batch.needs).toBe("It lands with APP-21, in one run that needs 2 slots, and 1 of the 10 is free. Nothing is ahead of it.");
  expect((await why(waits(null, null, { story: "APP-21" }))).needs).toBe("It needs the whole machine, with nothing else running.");
  // A run started past the line can take more than there is, and one alone on the machine leaves none of it free.
  expect((await why(machine((block) => { block.running[0].slots = 8; Object.assign(block.waiting[0], { ours: true, story: "APP-21" }); }))).needs).toBe("It needs 2 slots, and none of the 10 is free. Nothing is ahead of it.");
  const alone = machine((block) => { block.running = [{ ...block.running[1], slots: 1, exclusive: true }]; Object.assign(block.waiting[0], { ours: true, story: "APP-21" }); });
  const held = await why(alone);
  expect([held.needs, held.holds]).toEqual(["It needs 2 slots, and one run has the whole machine to itself. Nothing is ahead of it.", ["Merge APP-25the whole machinefor 40m · usually 1h"]]);
  expect((await why(alone, { now: later(3 * 86400) })).needs).toBe("It needed 2 slots, and one run had the whole machine to itself. Nothing was ahead of it.");
  // So is one ahead that needs all of it.
  expect((await why(machine((block) => { block.waiting[0].exclusive = true; Object.assign(block.waiting[1], { ours: true, story: "APP-21" }); }))).ahead).toEqual(["Checks for APP-21the whole machinewaiting 26m"]);
  const idle = await why(machine((block) => { block.running = []; block.waiting = [{ ...block.waiting[0], ours: true, story: "APP-21" }]; }));
  expect([idle.needs, idle.holds, idle.heads]).toEqual(["It needs 2 slots, and 10 of the 10 are free. Nothing is ahead of it.", [], []]);
});

test("a story whose claims run says the slots they hold and when they end, on the wash, and one that waits too says both", async () => {
  const said = async (block) => words(row((await see(block))[0]), ".mc-chip");
  expect(await said(holds({ story: "APP-21" }))).toEqual(["Holding 6 of 10 slots · no expected end"]);
  expect(await said(holds(null, { story: "APP-21" }))).toEqual(["Holding 3 of 10 slots · for 40m · usually 1h"]);
  expect(await said(holds(null, null, { story: "APP-21" }))).toEqual(["Holding 1 of 10 slots · for 39m · usually 45m"]);
  // Its claims are counted together, and one with no expected end leaves their end unknown.
  expect(await said(holds({ story: "APP-21" }, { story: "APP-21" }))).toEqual(["Holding 9 of 10 slots · no expected end"]);
  expect(await said(holds(null, { story: "APP-21" }, { story: "APP-21" }))).toEqual(["Holding 4 of 10 slots · for 40m · usually 1h"]);
  // The one that ends last says when, whichever of them the ledger lists first.
  expect(await said(machine((block) => { block.running = [2, 1].map((at) => ({ ...block.running[at], ours: true, story: "APP-21" })); }))).toEqual(["Holding 4 of 10 slots · for 40m · usually 1h"]);
  expect(await said(holds({ stories: ["APP-15", "APP-21"] }))).toEqual(["Holding 6 of 10 slots · no expected end", "Holding 6 of 10 slots with APP-15 · no expected end"]);
  expect(await said(machine((block) => { block.running = [{ ...block.running[1], slots: 1, exclusive: true, ours: true, story: "APP-21" }]; }))).toEqual(["Holding the whole machine · for 40m · usually 1h"]);
  const both = machine((block) => { Object.assign(block.running[0], { ours: true, story: "APP-21" }); Object.assign(block.waiting[0], { ours: true, story: "APP-21" }); });
  expect(await said(both)).toEqual(["Holding 6 of 10 slots · no expected end", "Waiting for the machine · 1st in line"]);
  const [shot] = await see(both);
  // What it holds has nothing to open.
  expect([...row(shot).querySelectorAll(".mc-chip")].map((chip) => [chip.tagName, chip.classList.contains("is-holding")])).toEqual([["SPAN", true], ["BUTTON", false]]);
  const css = readFileSync(path.join(ROOT, "skills/delivery-views/assets/line-map.css"), "utf8");
  const rule = (selector) => css.split("\n").find((text) => text.startsWith(`${selector} {`)) ?? "";
  expect(rule(".mc-chip.is-holding")).toContain("background: var(--wash)");
  expect(rule(".mc-chip.is-holding")).toContain("border-color: transparent");
  expect(rule(".mc-chip")).toContain("color: var(--wait)");
  expect(rule(".mc-why")).toContain("padding: 16px; border-radius: 16px");
});

test("a stale page's chips say what was so when last updated, measured to then", async () => {
  const block = machine((own) => { Object.assign(own.running[1], { ours: true, story: "APP-21" }); Object.assign(own.waiting[1], { ours: true, story: "APP-21" }); });
  const [shot] = await see(block, { now: later(3 * 86400) });
  expect(words(row(shot), ".mc-chip")).toEqual(["Held 3 of 10 slots when last updated · for 40m · usually 1h", "Was waiting for the machine when last updated · 2nd in line"]);
  const box = row(shot).querySelector(".mc-why");
  expect([one(box, "h4"), one(box, ".mc-why-needs"), words(box, ".mc-label")]).toEqual(["Why it was waiting", "It needed 4 slots, and none of the 10 was free.", ["What held the room", "Ahead of it"]]);
  expect(words(box, ".mc-why-ahead li")).toEqual(["Checks for APP-212 slotswaiting 26m"]);
  expect(box.querySelector(".mc-why-note")).toBeNull();
});

/** A hosted cut's machine: this delivery's claims by their stories, any other as its slots alone, and no name. */
const HOSTED = { capacity: 10, used: 9, load: 26, cores: 10, swapUsedBytes: 21 * 2 ** 30,
  running: [{ slots: 5 }, { ours: true, stories: ["APP-15"], slots: 3, exclusive: false, startedAt: later(-2400), expectedEnd: later(1200), usualSeconds: 3600 }, { slots: 1 }],
  waiting: [{ slots: 6 }, { ours: true, stories: ["APP-21"], slots: 3, exclusive: false, enqueuedAt: later(-1500) }, { ours: true, stories: [], slots: 2, exclusive: false, enqueuedAt: later(-60) }] };

test("a hosted machine is the lead's, each claim that isn't this delivery's is another run, and nothing is foretold from what it can't see", async () => {
  const [shot] = await see(HOSTED);
  const at = shot.app.querySelector("#machine");
  expect(one(at, ".kicker")).toBe("The lead's machine · shared by every delivery");
  expect(one(at, "h2")).toBe("9 of 10 slots are taken, and 3 runs are waiting for room.");
  expect([...at.querySelectorAll(".mc-claim")].map((claim) => [one(claim, ".mc-name"), one(claim, ".mc-owner"), one(claim, ".mc-time")])).toEqual([
    ["Another run", "5 slots", null], ["APP-15", "this delivery · 3 slots", "for 40m · usually 1h"], ["Another run", "1 slot", null]]);
  expect(words(at, ".mc-row")).toEqual(["Another run6 slotswaiting", "APP-21this delivery3 slotswaiting 25m", "This delivery's runthis delivery2 slotswaiting 1m"]);
  expect(one(at, ".mc-pressure")).toBe("Load 26 on 10 cores.Swap 21 GB.");
  expect(at.querySelector(".mc-room, .mc-read, .is-override")).toBeNull();
  // The reader's story has its chip, whose reason names no more than the panel does.
  expect(words(row(shot), ".mc-chip")).toEqual(["Holding 3 of 10 slots · for 40m · usually 1h", "Waiting for the machine · 2nd in line"]);
  expect(words(row(shot), ".mc-why li")).toEqual(["Another run5 slots", "APP-153 slotsfor 40m · usually 1h", "Another run1 slot", "Another run6 slotswaiting"]);
  const [away] = await see({ unavailable: true });
  expect(away.app.querySelector("#machine").textContent).toBe("The lead's machine · shared by every deliveryThe machine's ledger is unavailable.What runs and what waits can't be shown.");
  // With every claim in sight its own, it can say what frees the room.
  const [own] = await see({ ...HOSTED, running: [{ ...HOSTED.running[1], slots: 9 }], waiting: [HOSTED.waiting[1]] });
  expect(one(own.app, ".mc-room")).toBe("APP-21 can start once APP-15 frees its nine slots, expected in about 20m.");
});

const HUB = () => renderProgram(program([line(1, "Building", { stops: [1, 3] })], { state: "Underway", headline: "Line 1 is running: 1 of 3 stops." }));
const hub = async (page, more = {}) => openPage(page, { now: HUB_NOW, store: false, ...more });
/** The fixture's reading as if taken at the hub's own clock. */
const atHub = (block) => JSON.parse(JSON.stringify(block).replace(/"(20\d\d-[^"]+Z)"/g, (all, at) => `"${new Date(Date.parse(at) - Date.parse(READ_AT) + Date.parse(HUB_NOW)).toISOString()}"`));

test("the hub draws the same panel as the line map, under its lines, in Go to, and nothing for an empty ledger", async () => {
  const block = machine((own) => { own.running[0].ours = true; });
  const [plain] = await hub(HUB());
  expect(plain.app.querySelector("#machine")).toBeNull();
  const [shot] = await hub(withMachine(HUB(), atHub(block)));
  const [map] = await see(block);
  const drawn = (app) => app.querySelector("#machine .inner").innerHTML.replace(/datetime="[^"]*"/g, "");
  expect(drawn(shot.app)).toBe(drawn(map.app));
  expect(one(shot.app, "#machine h2")).toBe("All 10 slots are taken, and 3 runs are waiting for room.");
  expect([...shot.app.children].map((section) => section.id)).toEqual(["program", "lines", "machine"]);
  // Go to opens it, and a program with nothing left to run has none, whatever its page was given.
  const listed = [];
  const list = { steps: [{ click: ".launch-button" }, { run: (window) => listed.push(words(window.document, ".launcher-title").slice(0, 3)) }] };
  await hub(withMachine(HUB(), atHub(block)), list);
  await hub(HUB(), list);
  // Chosen, it is where the reader goes.
  const went = [];
  await hub(withMachine(HUB(), atHub(block)), { steps: [{ click: ".launch-button" }, { click: ".launcher-item", index: 2 }, { run: (window) => went.push(window.location.hash) }] });
  expect(went).toEqual(["#machine"]);
  expect(listed).toEqual([["The map", "Lines", "The machine"], ["The map", "Lines"]]);
  const [complete] = await hub(withMachine(renderProgram(BOARDS.complete()), atHub(block)));
  expect(complete.app.querySelector("#machine")).toBeNull();
  // The hosted hub's own claims are its members', named by their stories.
  const [hosted] = await hub(withMachine(HUB(), { ...atHub(HOSTED) }));
  expect(words(hosted.app, "#machine .mc-owner")).toContain("this program · 3 slots");
  expect(words(hosted.app, "#machine .mc-title")).toEqual(["Another run", "APP-21", "This program's run"]);
});

test("the hub redraws when only the machine moved, drops the panel once nothing runs, and stops its clocks when stale", async () => {
  const page = HUB(), busy = withMachine(page, atHub(machine())), fewer = withMachine(page, atHub(machine((block) => { block.waiting = []; })));
  const answers = [busy, fewer, page];
  const seen = await openPage(busy, { now: HUB_NOW, store: false, rendered: () => answers.shift(), address: "http://localhost/program/program", fetchAt: "http://localhost/program/program",
    steps: [{ tick: true }, { asked: 1 }, { wait: 20 }, { tick: true }, { asked: 2 }, { wait: 20 }, { tick: true }, { asked: 3 }, { wait: 20 }] });
  expect([seen[3], seen[6], seen[9]].map((shot) => one(shot.app, "#machine h2"))).toEqual(["All 10 slots are taken, and 3 runs are waiting for room.", "All 10 slots are taken.", null]);
  // Read again and found the same, the page draws nothing: the panel is the very one it had.
  const kept = [];
  await openPage(busy, { now: HUB_NOW, store: false, rendered: () => busy, address: "http://localhost/program/program", fetchAt: "http://localhost/program/program",
    steps: [{ run: (window) => { window.document.querySelector("#machine").marked = true; } }, { tick: true }, { asked: 1 }, { wait: 20 }, { run: (window) => kept.push(window.document.querySelector("#machine").marked) }] });
  expect(kept).toEqual([true]);
  const [stale] = await hub(busy, { now: later(3 * 86400, HUB_NOW) });
  expect([one(stale.app, "#machine h2"), one(stale.app, "#machine .mc-time")]).toEqual(["All 10 slots were taken, and 3 runs were waiting for room, when last updated.", "for 1h 22m · no expected end"]);
});

test("a hosted hub draws each cut's machine as it is pushed", async () => {
  const page = HUB().replace("<body>", "<body>\n<script>window.deliveryProgramHosted = { subscribe: function (fn) { window.__push = fn; } };</script>");
  const read = (id) => JSON.parse(new RegExp(`id="${id}">([^<]*)<`).exec(page)[1]);
  const push = (block) => ({ run: (window) => window.__push(read("delivery-program"), read("program-lines"), block) });
  const seen = await hub(page, { steps: [push(atHub(HOSTED)), push(undefined)] });
  expect(seen.map((shot) => one(shot.app, "#machine .kicker"))).toEqual([null, "The lead's machine · shared by every delivery", null]);
});

test("a page that loads the line map or the hub without the machine's script still draws, with no machine and no chip", async () => {
  const script = readFileSync(path.join(ROOT, "skills/delivery-views/assets/machine.js"), "utf8");
  const without = (page) => { expect(page).toContain(script); return page.replace(script, ""); };
  const [map] = await see(waits({ story: "APP-21" }), {}, without(PLAIN));
  const [program] = await hub(withMachine(without(HUB()), atHub(machine())));
  expect([one(map.app, ".person .lane-name"), map.app.querySelector("#machine, .mc-chip"), one(program.app, "h1"), program.app.querySelector("#machine")])
    .toEqual(["Lane 1", null, "Admin data layer", null]);
});
