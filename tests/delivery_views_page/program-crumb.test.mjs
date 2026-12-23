// Up and across: a delivery that belongs to a program carries `view.program`, drawn as a crumb in the top-left corner
// (the program's name, opening its hub, between steps to the members before and after it in the program's table), and
// Go to lists the hub and every member, this one marked as where the reader is. A member with no page to open is named
// in its step, and in Go to opens the program's hub. A delivery in no program shows neither. Locally the links are the
// live server's; hosted, the hub's /p/ page and the /d/ pages of the members the publisher holds.
import { test } from "node:test";

import { REPLAYED_RUNS, embedded, expect, openPage, pageWithRuns } from "./support.mjs";
import { item, record } from "./plan-fixtures.mjs";

const NOW = "2026-12-04T12:00:00Z";
const CONFIG = { spec: "delivery-views-config/1", runs: REPLAYED_RUNS };
const HUB = "/program/admin-data-layer/";
const PROGRAM = {
  name: "Admin data layer",
  href: HUB,
  previous: { name: "SHFT-7683: Read models", href: "http://127.0.0.1:8411/" },
  next: { name: "SHFT-7750: Reports", href: null },
  members: [
    { name: "SHFT-7683: Read models", href: "http://127.0.0.1:8411/", current: false },
    { name: "SHFT-7691: Write path", href: null, current: true },
    { name: "SHFT-7750: Reports", href: null, current: false },
    { name: "SHFT-7807: Exports", href: "http://127.0.0.1:8412/", current: false },
  ],
};

/** The line map of a small delivery, with `program` as its view's program when given, as render.py embeds it. */
function page(program) {
  const drawn = pageWithRuns(record({ queue: [item("SHFT-7691", "building")] }), {}, { config: CONFIG });
  if (program === undefined) return drawn;
  const block = /<script type="application\/json" id="delivery-view">([^<]*)<\/script>/;
  const view = JSON.parse(block.exec(drawn)[1].replace(/\\u003c/g, "<"));
  return drawn.replace(block, () => `<script type="application/json" id="delivery-view">${embedded({ ...view, program })}</script>`);
}

/** What the corner and Go to show, read from the open page: the crumb's parts, and Go to's rows once it is open. */
async function read(program, steps = []) {
  const seen = {};
  await openPage(page(program), { now: NOW, store: false, steps: [...steps, { run(window) {
    const { document } = window;
    const crumb = document.querySelector(".page-left .crumb");
    seen.crumb = crumb && {
      first: document.querySelector(".page-left").firstElementChild === crumb,
      parts: [...crumb.children].map((node) => ({ tag: node.tagName.toLowerCase(), className: node.className,
        text: node.textContent, href: node.getAttribute("href"), label: node.getAttribute("aria-label") })),
    };
    document.dispatchEvent(new window.KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true }));
    seen.goTo = [...document.querySelectorAll(".launcher-item")].map((row) => ({
      title: row.querySelector(".launcher-title").textContent, here: row.classList.contains("is-here"),
      detail: row.querySelector(".launcher-detail")?.textContent ?? null }));
    seen.groups = [...document.querySelectorAll(".launcher-group")].map((node) => node.textContent);
  } }] });
  return seen;
}

test("a member's corner carries the program's crumb: its hub between steps to the members before and after", async () => {
  const { crumb } = await read(PROGRAM);
  expect(crumb.first).toBe(true);
  expect(crumb.parts).toEqual([
    { tag: "a", className: "crumb-step crumb-prev", text: "‹SHFT-7683: Read models", href: "http://127.0.0.1:8411/",
      label: "Previous delivery: SHFT-7683: Read models" },
    { tag: "a", className: "crumb-program", text: "Admin data layer", href: HUB, label: "Admin data layer, the program's hub" },
    // A neighbour with no page to open is named, and opens nothing.
    { tag: "span", className: "crumb-step crumb-next is-unlinked", text: "SHFT-7750: Reports›", href: null,
      label: "Next delivery: SHFT-7750: Reports" },
  ]);
});

test("the first member has no step back, and the last none forward", async () => {
  const first = await read({ ...PROGRAM, previous: null });
  expect(first.crumb.parts.map((part) => part.className)).toEqual(["crumb-program", "crumb-step crumb-next is-unlinked"]);
  const last = await read({ ...PROGRAM, next: null });
  expect(last.crumb.parts.map((part) => part.className)).toEqual(["crumb-step crumb-prev", "crumb-program"]);
});

test("Go to lists the hub and every member, this delivery marked as where the reader is", async () => {
  const { goTo, groups } = await read(PROGRAM);
  expect(groups).toContain("Admin data layer");
  const program = goTo.slice(goTo.findIndex((row) => row.title === "Admin data layer"));
  expect(program).toEqual([
    { title: "Admin data layer", here: false, detail: "The program's hub" },
    { title: "SHFT-7683: Read models", here: false, detail: null },
    { title: "SHFT-7691: Write path", here: true, detail: null },
    // SHFT-7750 has no page to open: it is listed, and opens the hub, where its line is.
    { title: "SHFT-7750: Reports", here: false, detail: "No page to open here; opens the program's hub" },
    { title: "SHFT-7807: Exports", here: false, detail: null },
  ]);
});

test("hosted, the crumb and Go to link the hub's /p/ page and the held members' /d/ pages alone", async () => {
  const origin = "https://deliveries.example.com";
  const held = origin + "/d/" + "d".repeat(64), other = origin + "/d/" + "e".repeat(64), hub = origin + "/p/" + "c".repeat(64);
  const { crumb, goTo } = await read({
    name: "Admin data layer", href: hub,
    previous: { name: "SHFT-7683: Read models", href: held },
    next: { name: "SHFT-7750: Reports", href: null },
    members: [
      { name: "SHFT-7683: Read models", href: held, current: false },
      { name: "SHFT-7691: Write path", href: other, current: true },
      { name: "SHFT-7750: Reports", href: null, current: false },
    ],
  });
  expect(crumb.parts.map((part) => [part.tag, part.className, part.href])).toEqual([
    ["a", "crumb-step crumb-prev", held], ["a", "crumb-program", hub], ["span", "crumb-step crumb-next is-unlinked", null]]);
  const program = goTo.slice(goTo.findIndex((row) => row.title === "Admin data layer"));
  expect(program.map((row) => [row.title, row.here, row.detail])).toEqual([
    ["Admin data layer", false, "The program's hub"], ["SHFT-7683: Read models", false, null],
    ["SHFT-7691: Write path", true, null], ["SHFT-7750: Reports", false, "No page to open here; opens the program's hub"]]);
});

test("a delivery in no program shows no crumb, and Go to lists no program", async () => {
  const seen = await read(undefined);
  expect(seen.crumb).toBe(null);
  expect(seen.groups).not.toContain("Admin data layer");
  expect(seen.goTo.some((row) => row.title.startsWith("SHFT-7683"))).toBe(false);
});

test("a link the crumb may not follow is drawn as a name alone", async () => {
  const { crumb, goTo } = await read({ ...PROGRAM, href: "javascript:alert(1)",
    previous: { name: "Elsewhere", href: "http://example.com/" },
    members: [{ name: "Elsewhere", href: "//example.com/", current: false }, ...PROGRAM.members.slice(1)] });
  expect(crumb.parts.map((part) => [part.tag, part.href])).toEqual([["span", null], ["span", null], ["span", null]]);
  // With no hub to open either, a member is listed for what it is, and opens nothing.
  expect(goTo.find((row) => row.title === "Elsewhere")).toEqual({ title: "Elsewhere", here: false, detail: "No page to open here" });
  expect(goTo.some((row) => row.title === "Admin data layer")).toBe(false);
});

/** Where the page asks to go when the reader chooses the Go to row titled `title`: Go to opened, the row reached with
 * the arrow keys, Enter pressed; the addresses the page set its location to. */
async function choose(program, title) {
  const result = await openPage(page(program), { now: NOW, store: false, locations: true, steps: [{ run(window) {
    const { document } = window;
    document.dispatchEvent(new window.KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true }));
    const input = document.querySelector(".launcher input");
    const titles = [...document.querySelectorAll(".launcher-item .launcher-title")].map((node) => node.textContent);
    expect(titles).toContain(title);
    const key = (name) => input.dispatchEvent(new window.KeyboardEvent("keydown", { key: name, bubbles: true }));
    for (let turns = 0; turns < titles.length; turns += 1) {
      const selected = document.querySelector(".launcher-item[aria-selected='true'] .launcher-title");
      if (selected && selected.textContent === title) break;
      key("ArrowDown");
    }
    expect(document.querySelector(".launcher-item[aria-selected='true'] .launcher-title").textContent).toBe(title);
    key("Enter");
  } }] });
  return result.locations;
}

test("choosing a member with no page to open in Go to opens the program's hub", async () => {
  expect(await choose(PROGRAM, "SHFT-7750: Reports")).toEqual([HUB]);
  const hub = "https://deliveries.example.com/p/" + "c".repeat(64);
  expect(await choose({ ...PROGRAM, href: hub }, "SHFT-7750: Reports")).toEqual([hub]);
});

test("with a hub link the crumb may not follow, choosing that member goes nowhere", async () => {
  expect(await choose({ ...PROGRAM, href: "javascript:alert(1)" }, "SHFT-7750: Reports")).toEqual([]);
});

test("choosing a held member in Go to opens that member's own page, locally its live view and hosted its /d/ page", async () => {
  expect(await choose(PROGRAM, "SHFT-7683: Read models")).toEqual(["http://127.0.0.1:8411/"]);
  expect(await choose(PROGRAM, "SHFT-7807: Exports")).toEqual(["http://127.0.0.1:8412/"]);
  const origin = "https://deliveries.example.com";
  const held = origin + "/d/" + "d".repeat(64), hub = origin + "/p/" + "c".repeat(64);
  const hosted = { ...PROGRAM, href: hub, previous: { name: "SHFT-7683: Read models", href: held },
    members: [{ name: "SHFT-7683: Read models", href: held, current: false }, ...PROGRAM.members.slice(1)] };
  expect(await choose(hosted, "SHFT-7683: Read models")).toEqual([held]);
  // The row of the delivery the reader is on leaves for nowhere, even when its member entry links its own page.
  expect(await choose(PROGRAM, "SHFT-7691: Write path")).toEqual([]);
  const own = { ...hosted, members: hosted.members.map((member) => member.current ? { ...member, href: origin + "/d/" + "e".repeat(64) } : member) };
  expect(await choose(own, "SHFT-7691: Write path")).toEqual([]);
});
