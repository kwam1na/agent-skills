// The machine on the line map: its slots, what runs, what waits and what frees the room next, from the block the renderer
// embeds, which its own tests hold to a real ledger. With no block there is no such chapter; a ledger that can't be read
// says so; and a figure is called over only against a limit the lead's live wait reports.
process.env.TZ = "UTC";

import { readFileSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";

import { ROOT, expect, openPage, pageWithRuns, served } from "./support.mjs";
import { BUSY, READ_AT, delivery, machine, withMachine } from "./machine-fixtures.mjs";

const CONFIG = { spec: "delivery-views-config/1" };
const PLAIN = pageWithRuns(delivery(), {}, { config: CONFIG });
const later = (seconds) => new Date(Date.parse(READ_AT) + seconds * 1000).toISOString();
const ago = (minutes) => later(-60 * minutes);
const drawn = async (block, more = {}) => (await openPage(withMachine(PLAIN, block), { now: READ_AT, ...more }))[0].app.querySelector("#machine");
const words = (root, selector) => [...root.querySelectorAll(selector)].map((node) => node.textContent);
const one = (root, selector) => root.querySelector(selector)?.textContent ?? null;

test("a ledger that holds nothing has no block, and the page has no such chapter", async () => {
  const [{ app }] = await openPage(PLAIN, { now: READ_AT });
  expect(app.querySelector("#machine")).toBeNull();
  expect(app.querySelector('.rail a[href="#machine"]')).toBeNull();
  expect(PLAIN).not.toContain('id="delivery-machine"');
});

test("a full machine shows both kinds of claim, its waiters in order, the last five overrides and what frees the room", async () => {
  const at = await drawn(machine());
  expect(one(at, ".kicker")).toBe("Machine · Olorin · shared by every delivery");
  expect(one(at, "h2")).toBe("All 10 slots are taken, and 3 runs are waiting for room.");
  expect(words(at, ".mc-label")).toEqual(["Running now", "Waiting, in the order they'll start", "Last runs started past the line"]);
  expect(words(at, ".mc-count")).toEqual(["10/10 slots", "10 slots wanted"]);
  const claims = [...at.querySelectorAll(".mc-claim")];
  expect(claims.map((claim) => [one(claim, ".mc-name"), one(claim, ".mc-owner"), one(claim, ".mc-time")])).toEqual([
    ["APP-14-load", "APP-10 · APP-14b · shop · 6 slots", "for 1h 22m · no expected end"],
    ["Merge APP-25", "APP-20 · shop · 3 slots", "for 40m · usually 1h"],
    ["14-ev", "no delivery · shop · 1 slot", "for 39m · usually 45m"]]);
  // Each claim spans the slots it holds, the one holding the most has the wash, and only the undated one the wait colour.
  expect(at.querySelector(".mc-grid").style.getPropertyValue("--mc-slots")).toBe("10");
  expect(claims.map((claim) => claim.style.getPropertyValue("--mc-span"))).toEqual(["6", "3", "1"]);
  expect(claims.map((claim) => claim.classList.contains("is-most"))).toEqual([true, false, false]);
  expect(claims.map((claim) => claim.querySelector(".mc-time").classList.contains("is-wait"))).toEqual([true, false, false]);
  // The one too narrow for its words shows its slots, and has them all on a row under the grid.
  expect(claims.map((claim) => one(claim, ".mc-short"))).toEqual([null, null, "1"]);
  expect(words(at, ".mc-narrow li > *")).toEqual(["14-ev", "no delivery · shop · 1 slot", "for 39m · usually 45m"]);
  expect(one(at, ".mc-read")).toBe("Read under 1m ago.");
  expect([...at.querySelectorAll(".mc-row:not(.is-override)")].map((row) => [...row.children].map((cell) => cell.textContent))).toEqual([
    ["", "Checks for APP-21APP-20 · shop", "2 slots", "waiting 26m"],
    ["", "Merge APP-15 and APP-16APP-10 · shop", "4 slots", "waiting 25m"],
    ["", "Base timing for APP-17APP-10 · shop · needs the whole machine", "4 slots", "waiting 6m"]]);
  expect(one(at, ".mc-room")).toBe("Checks for APP-21 can start once 14-ev and Merge APP-25 free their slots, expected in about 20m.");
  expect(words(at, ".is-override .mc-note")).toEqual([3, 4, 5, 6, 7].map((n) => `${n === 6 ? "admitted by hand" : "started at once"}: reason ${n}`));
  expect(one(at, ".is-override .mc-waited")).toBe("5 hours ago");
});

test("a wait takes the wait colour past fifteen minutes, the lead's own limit, and not at it", async () => {
  const at = await drawn(machine((block) => {
    block.waiting = [15, 15 + 1 / 60].map((minutes) => ({ ...block.waiting[0], enqueuedAt: ago(minutes) }));
  }));
  expect([...at.querySelectorAll(".mc-row:not(.is-override) .mc-waited")].map((node) => [node.textContent, node.classList.contains("is-wait")]))
    .toEqual([["waiting 15m", false], ["waiting 15m", true]]);
});

test("load and swap are held only over a limit a live wait reports, and with none they are figures alone", async () => {
  const pressure = async (change) => {
    const at = await drawn(machine(change));
    return [...at.querySelectorAll(".mc-pressure > span:not(.mc-read)")].map((line) => [line.textContent, line.querySelector(".is-held") !== null]);
  };
  expect(await pressure()).toEqual([["Load 26 on 10 cores, over its limit of 20.", true], ["Swap 21 GB, over its limit of 18 GB.", true]]);
  expect(await pressure((block) => { block.limits = null; })).toEqual([["Load 26 on 10 cores.", false], ["Swap 21 GB.", false]]);
  // Each figure has its own limit, and at it a figure isn't over it.
  expect(await pressure((block) => { block.limits = { load: 20 }; })).toEqual([["Load 26 on 10 cores, over its limit of 20.", true], ["Swap 21 GB.", false]]);
  expect(await pressure((block) => { block.load = 20; block.swapUsedBytes = 18 * 2 ** 30; })).toEqual([["Load 20 on 10 cores.", false], ["Swap 18 GB.", false]]);
  // What this system can't read is never a figure, nor called healthy.
  expect(await pressure((block) => { block.load = null; block.cores = null; block.swapUsedBytes = null; })).toEqual([["Load unknown.", false]]);
  expect(await pressure((block) => { block.load = 0; block.swapUsedBytes = 440 * 2 ** 20; })).toEqual([["Load 0 on 10 cores.", false], ["Swap 440 MB.", false]]);
});

test("the figures say how long ago they were read, as they are only as new as the last reading", async () => {
  const at = await drawn(machine((block) => { block.readAt = ago(12); }));
  expect(one(at, ".mc-pressure")).toBe("Load 26 on 10 cores, over its limit of 20.Swap 21 GB, over its limit of 18 GB.Read 12m ago.");
});

test("an unavailable ledger says so and why, naming its machine and nothing else", async () => {
  const at = await drawn(BUSY);
  expect(at.textContent).toBe("Machine · Olorin · shared by every deliveryThe machine's ledger is unavailable."
    + "What runs and what waits can't be shown: another process holds its lock.");
  // A block that isn't one is as unreadable as the ledger.
  expect((await drawn("nonsense")).textContent).toContain("The machine's ledger is unavailable.");
});

test("the sentence says what is taken and who waits, whatever the ledger holds", async () => {
  const said = async (change) => one(await drawn(machine(change)), "h2");
  const keep = (running, waiting) => (block) => { block.running = block.running.slice(running); block.waiting = block.waiting.slice(0, waiting); };
  expect(await said(keep(0, 1))).toBe("All 10 slots are taken, and 1 run is waiting for room.");
  expect(await said(keep(1, 0))).toBe("4 of 10 slots are taken.");
  expect(await said(keep(2, 0))).toBe("1 of 10 slots is taken.");
  expect(await said(keep(3, 0))).toBe("All 10 slots are free.");
  expect(await said((block) => { keep(2, 1)(block); block.running[0].exclusive = true; })).toBe("One run has the whole machine to itself, and 1 run is waiting for room.");
  expect(await said((block) => { keep(2, 0)(block); block.capacity = 1; })).toBe("The only slot is taken.");
  expect(await said((block) => { keep(3, 0)(block); block.capacity = 1; })).toBe("The only slot is free.");
});

test("what frees the room is named with when, or that nobody knows when", async () => {
  const room = async (change) => one(await drawn(machine(change)), ".mc-room");
  expect(await room((block) => { block.waiting = []; })).toBeNull();
  // One run holds it all and gave no end.
  expect(await room((block) => { block.running = [{ ...block.running[0], slots: 10 }]; }))
    .toBe("Nothing starts until APP-14-load frees its ten slots. It gave no expected end, so when that happens is unknown.");
  // The dated runs aren't room enough without the undated one.
  expect(await room((block) => { block.waiting = [{ ...block.waiting[1], slots: 5 }]; }))
    .toBe("Merge APP-15 and APP-16 can't start until APP-14-load frees its six slots. It gave no expected end, so when that happens is unknown.");
  expect(await room((block) => { block.running.forEach((claim) => { claim.expectedEnd = null; }); }))
    .toBe("Checks for APP-21 can't start until more room is free. The runs holding it gave no expected end, so when that happens is unknown.");
  // The first to end is enough.
  expect(await room((block) => { block.waiting[0].slots = 1; })).toBe("Checks for APP-21 can start once 14-ev frees its one slot, expected in about 6m.");
  // Past its usual time a run's end says nothing.
  expect(await room((block) => { block.waiting[0].slots = 1; block.running[2].expectedEnd = ago(3); }))
    .toBe("Checks for APP-21 can start once 14-ev frees its one slot. It has run past its usual time, so when that happens is unknown.");
  // A run that needs the whole machine waits for every other, and one that has it holds even the free slots.
  expect(await room((block) => { block.running.shift(); block.waiting = [block.waiting[2]]; }))
    .toBe("Base timing for APP-17 can start once 14-ev and Merge APP-25 free their slots, expected in about 20m.");
  expect(await room((block) => { block.running = [{ ...block.running[1], slots: 1, exclusive: true }]; }))
    .toBe("Checks for APP-21 can start once Merge APP-25 frees its one slot, expected in about 20m.");
  expect(await room((block) => { block.running = []; })).toBe("Checks for APP-21 can start now.");
  // One run past its time leaves the room unknown, though a later one has its end ahead.
  expect(await room((block) => { block.running[2].expectedEnd = ago(120); }))
    .toBe("Checks for APP-21 can start once 14-ev and Merge APP-25 free their slots. 14-ev has run past its usual time, so when that happens is unknown.");
  expect(await room((block) => { block.running[1].expectedEnd = ago(1); block.running[2].expectedEnd = ago(2); }))
    .toBe("Checks for APP-21 can start once 14-ev and Merge APP-25 free their slots. 14-ev and Merge APP-25 have run past their usual time, so when that happens is unknown.");
  // One that wants more than there is waits for all of it, and more than three runs are counted.
  const four = (block) => {
    block.running = [5, 10, 15, 20].map((minutes, at) => ({ ...block.running[2], label: `run-${at}`, slots: 2, expectedEnd: ago(-minutes) }));
  };
  expect(await room((block) => { four(block); block.waiting[0].slots = 12; }))
    .toBe("Checks for APP-21 can start once four runs free their slots, expected in about 20m.");
  expect(await room((block) => { four(block); block.running.forEach((claim) => { claim.expectedEnd = ago(1); }); block.waiting[0].slots = 12; }))
    .toBe("Checks for APP-21 can start once four runs free their slots. Some of them have run past their usual time, so when that happens is unknown.");
  // Beside another with no end, the run that has the machine to itself is the one in the way.
  expect(await room((block) => { block.running[1].expectedEnd = null; block.running[1].exclusive = true; }))
    .toBe("Checks for APP-21 can't start until Merge APP-25 frees its three slots. It gave no expected end, so when that happens is unknown.");
});

test("a claim the ledger couldn't read, one with a story and more runs than slots are each drawn", async () => {
  const at = await drawn(machine((block) => {
    block.running = [{ label: "unreadable claim 7f", delivery: null, repository: "no repository", slots: 3, exclusive: false, startedAt: null, expectedEnd: null, usualSeconds: null },
      { ...block.running[1], story: "APP-26", slots: 14 }, { ...block.running[1], label: "Checks for APP-26", story: "APP-26" }];
  }));
  expect(words(at, ".mc-claim .mc-owner")).toEqual(["no delivery · no repository · 3 slots", "APP-20 · APP-26 · shop · 14 slots", "APP-20 · shop · 3 slots"]);
  expect(words(at, ".mc-claim .mc-time")[0]).toBe("start unknown · no expected end");
  // With no usual time of its own, a claim's expected end gives it; an override with no reason says only how.
  const bare = await drawn(machine((block) => { block.running[1].usualSeconds = null; block.running[0].exclusive = true; block.overrides[0].why = null; }));
  expect(words(bare, ".mc-claim .mc-time")[1]).toBe("for 40m · usually 1h");
  expect(words(bare, ".mc-claim .mc-owner")[0]).toBe("APP-10 · APP-14b · shop · 6 slots · the whole machine to itself");
  expect(one(bare, ".is-override .mc-note")).toBe("started at once");
  // A claim admitted past the capacity never makes a column of its own.
  expect([...at.querySelectorAll(".mc-claim")].map((claim) => claim.style.getPropertyValue("--mc-span"))).toEqual(["3", "10", "3"]);
  expect(one(at, ".mc-count")).toBe("20/10 slots");
});

test("sixteen slots are a grid and twenty-four are a bar a claim, with the same words", async () => {
  const of = (capacity) => drawn(machine((block) => { block.capacity = capacity; block.running[0].slots = capacity - 4; }));
  const [sixteen, many] = [await of(16), await of(24)];
  expect(sixteen.querySelector(".mc-grid").classList.contains("is-bars")).toBe(false);
  expect(many.querySelector(".mc-grid").classList.contains("is-bars")).toBe(true);
  expect(many.querySelectorAll(".mc-short, .mc-narrow").length).toBe(0);
  expect([...many.querySelectorAll(".mc-claim")].map((claim) => claim.style.getPropertyValue("--mc-span"))).toEqual(["20", "3", "1"]);
  expect(words(many, ".mc-claim .mc-time")).toEqual(words(sixteen, ".mc-claim .mc-time"));
});

test("hostile words stay words", async () => {
  const at = await drawn(machine((block) => { block.running[0].label = "<img src=x onerror=alert(1)>"; block.name = "<b>host</b>"; }));
  expect(at.querySelectorAll("img, b:not(.mc-figure)").length).toBe(0);
  expect(one(at, ".mc-name")).toBe("<img src=x onerror=alert(1)>");
});

test("a closed delivery's page keeps no machine that was busy that day", async () => {
  const closed = pageWithRuns(delivery([[120, "delivery.closed", null]]), {}, { config: CONFIG });
  const [{ app }] = await openPage(withMachine(closed, machine()), { now: READ_AT });
  expect(app.querySelector("#machine")).toBeNull();
});

test("an open page draws the machine as it moves, and turns a reader on it to the first page once it holds nothing", async () => {
  const doc = delivery(), page = served(PLAIN), address = "http://localhost/view/line-map.html#machine";
  const answers = [withMachine(page, BUSY), withMachine(page, machine((block) => { block.waiting = []; })), page];
  const moved = (n) => [{ runs: `{"generation": ${n}}` }, { asked: n }, { wait: 30 }];
  const seen = await openPage(withMachine(page, machine()), { now: READ_AT, store: undefined, server: { document: doc }, rendered: () => answers.shift(),
    address, fetchAt: address, quicker: 1, steps: [{ event: doc }, ...moved(1), ...moved(2), ...moved(3)] });
  const chapter = (shot) => [one(shot.app, "#machine h2"), shot.app.querySelector("#machine").hidden, shot.app.querySelector("#now").hidden];
  expect([seen[1], seen[4], seen[7], seen[10]].map(chapter)).toEqual([
    ["All 10 slots are taken, and 3 runs are waiting for room.", false, true],
    ["The machine's ledger is unavailable.", false, true],
    ["All 10 slots are taken.", false, true],
    [null, true, false]]);
  expect(seen[10].app.querySelector('.rail a[href="#machine"]').hidden).toBe(true);
});

test("a page that may be out of date shows the machine as it was, says so, and foretells nothing", async () => {
  const at = await drawn(machine(), { now: later(3 * 86400) });
  expect(one(at, "h2")).toBe("All 10 slots were taken, and 3 runs were waiting for room, when last updated.");
  expect(words(at, ".mc-label").slice(0, 2)).toEqual(["Running when last updated", "Waiting when last updated, in the order they'd start"]);
  expect(one(at, ".mc-time")).toBe("for 1h 22m · no expected end");
  expect(at.querySelector(".mc-room, .mc-read")).toBeNull();
  const alone = await drawn(machine((block) => { block.running[0].exclusive = true; block.waiting = []; }), { now: later(3 * 86400) });
  expect(one(alone, "h2")).toBe("One run had the whole machine to itself, when last updated.");
  // A claim that started after the last update has run no time by it, never less than none.
  const after = await drawn(machine((block) => { block.running[0].startedAt = later(600); }), { now: later(3 * 86400) });
  expect(one(after, ".mc-time")).toBe("for under 1m · no expected end");
});

/** Every colour a theme's block of the stylesheet gives, by its name. */
function tokens(css, from) {
  const block = css.slice(css.indexOf(from)).split("color-scheme:")[0];
  return Object.fromEntries([...block.matchAll(/--([a-z0-9-]+): ([^;]+);/g)].map(([, name, value]) => [name, value]));
}
const channels = (hex) => [1, 3, 5].map((at) => parseInt(hex.slice(at, at + 2), 16));
const luminance = (rgb) => rgb.map((value) => value / 255).map((value) => (value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4))
  .reduce((sum, value, at) => sum + value * [0.2126, 0.7152, 0.0722][at], 0);
const contrast = (one, other) => { const [low, high] = [luminance(one), luminance(other)].sort((a, b) => a - b); return (high + 0.05) / (low + 0.05); };

test("in both themes every word on the wash, a claim and a sheet has a contrast of at least 4.5 to 1", () => {
  const css = readFileSync(path.join(ROOT, "skills", "delivery-views", "assets", "line-map.css"), "utf8");
  const themes = { light: tokens(css, ":root {"), system: tokens(css, ':root:not([data-theme="light"]) {'), dark: tokens(css, ':root[data-theme="dark"] {') };
  expect(themes.system.wash).toBe(themes.dark.wash);
  for (const [name, theme] of Object.entries(themes)) {
    const stops = [...theme.wash.matchAll(/#[0-9a-f]{6}/g)].map(([hex]) => channels(hex));
    expect(stops.length).toBe(3);
    // The wash between its stops too: a word can sit anywhere on it.
    const wash = [[0, 1], [1, 2]].flatMap(([a, b]) => Array.from({ length: 21 }, (_, step) => stops[a].map((value, at) => value + (stops[b][at] - value) * step / 20)));
    for (const word of ["ink", "soft", "faint", "wait"]) {
      const worst = Math.min(...[...wash, channels(theme.well), channels(theme.lift)].map((ground) => contrast(channels(theme[word]), ground)));
      if (worst < 4.5) throw new Error(`${name}: --${word} is ${worst.toFixed(2)} to 1`);
    }
    if (contrast(channels(theme.held), channels(theme.lift)) < 4.5) throw new Error(`${name}: --held on a sheet`);
  }
});
