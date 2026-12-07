// Moving between a hosted hub and its deliveries reads as one view changing: the shared stylesheets opt the page into
// cross-document view transitions, only for a reader who has not asked for less motion, and name the corner and the
// page's title so they move in place while the rest cross-fades. A name two drawn elements share stops the browser's
// transition, so each name is held by exactly one element on a drawn hub and a drawn delivery page.
process.env.TZ = "UTC";

import { readFileSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";

import { CORPUS, REPLAYED_RUNS, ROOT, expect, openPage, pageWithRuns, readJson } from "./support.mjs";
import { BOARDS, renderProgram } from "./program-fixtures.mjs";

const ASSETS = path.join(ROOT, "skills", "delivery-views", "assets");
const read = (name) => readFileSync(path.join(ASSETS, name), "utf8");
const NO_PREFERENCE = "@media (prefers-reduced-motion: no-preference)";
const NAMES = { "page-corner": [".corner", "body > .theme-switch"], "page-title": ["h1.title"] };

/**
 * A stylesheet as its rules, each with the preludes of the blocks it sits in: `{ within, prelude, declarations }`.
 * Comments are dropped and strings are kept whole, so a brace in either never opens or closes a block.
 */
function rules(css) {
  const found = [];
  const stack = [];
  let text = "";
  for (let at = 0; at < css.length; at += 1) {
    const char = css[at];
    if (char === "/" && css[at + 1] === "*") { at = css.indexOf("*/", at + 2) + 1; if (at === 0) break; continue; }
    if (char === '"' || char === "'") {
      const end = css.indexOf(char, at + 1);
      text += css.slice(at, end + 1);
      at = end;
      continue;
    }
    if (char === "{") { stack.push(text.trim().replace(/\s+/g, " ")); text = ""; continue; }
    if (char === "}") {
      const prelude = stack.pop();
      const declarations = Object.fromEntries(text.split(";").map((part) => part.split(":")).filter((pair) => pair.length >= 2)
        .map(([name, ...value]) => [name.trim(), value.join(":").trim()]));
      found.push({ within: [...stack], prelude, declarations });
      text = "";
      continue;
    }
    if (char === ";" && text.trim().startsWith("@") && !text.includes(":")) { text = ""; continue; }
    text += char;
  }
  return found;
}

/** Where a sheet opts into cross-document view transitions: each `@view-transition` with what it sits in and says. */
function optIns(css) {
  return rules(css).filter((rule) => rule.prelude === "@view-transition")
    .map((rule) => ({ within: rule.within, declarations: rule.declarations }));
}

/** Every view-transition-name a sheet gives, with the selectors that carry it and the blocks they sit in. */
function names(css) {
  const given = {};
  for (const rule of rules(css)) {
    const name = rule.declarations["view-transition-name"];
    if (!name) continue;
    given[name] = [...(given[name] || []), ...rule.prelude.split(",").map((selector) => ({ selector: selector.trim(), within: rule.within }))];
  }
  return given;
}

/** The named selectors' count of matching elements in a drawn page, read inside the page as the browser would. */
const holders = (window) => Object.fromEntries(Object.entries(NAMES).map(([name, selectors]) =>
  [name, selectors.reduce((count, selector) => count + window.document.querySelectorAll(selector).length, 0)]));

test("the line map and the hub opt into view transitions between pages only for a reader who allows motion", () => {
  for (const sheet of ["line-map.css", "program.css"]) {
    expect([sheet, optIns(read(sheet))]).toEqual([sheet, [{ within: [NO_PREFERENCE], declarations: { navigation: "auto" } }]]);
  }
  // No other stylesheet opts in, so a page draws the move only when its own sheets say so.
  for (const sheet of ["history.css", "run-summary.css", "runs.css"]) expect([sheet, optIns(read(sheet))]).toEqual([sheet, []]);
  // Each check is shown red by a sheet that opts in for every reader, or with no navigation.
  expect(optIns("@view-transition { navigation: auto; }")).toEqual([{ within: [], declarations: { navigation: "auto" } }]);
  expect(optIns(`${NO_PREFERENCE} { @view-transition { navigation: none; } }`))
    .toEqual([{ within: [NO_PREFERENCE], declarations: { navigation: "none" } }]);
  expect(optIns("@media (prefers-reduced-motion: reduce) { @view-transition { navigation: auto; } }")[0].within)
    .toEqual(["@media (prefers-reduced-motion: reduce)"]);
  // A brace in a comment or a string opens nothing.
  expect(optIns('/* { */ .a::before { content: "}"; } @view-transition { navigation: auto; }'))
    .toEqual([{ within: [], declarations: { navigation: "auto" } }]);
});

test("the corner and the page's title carry the names, on every page, and nothing else does", () => {
  const given = names(read("line-map.css"));
  expect(Object.fromEntries(Object.entries(given).map(([name, held]) => [name, held.map((one) => one.selector)]))).toEqual(NAMES);
  // Outside any block: the names hold under reduced motion too, where the browser runs no transition to use them.
  for (const held of Object.values(given)) for (const one of held) expect([one.selector, one.within]).toEqual([one.selector, []]);
  for (const sheet of ["program.css", "history.css", "run-summary.css", "runs.css"]) expect([sheet, names(read(sheet))]).toEqual([sheet, {}]);
  // A third holder is caught.
  expect(Object.keys(names(`${read("line-map.css")}\n.kicker { view-transition-name: page-kicker; }`))).toEqual([...Object.keys(NAMES), "page-kicker"]);
});

test("a drawn hub holds each name on exactly one element", async () => {
  let held = null;
  await openPage(renderProgram(BOARDS.releasing()), { store: false, scroll: { y: 0 }, steps: [{ run: (window) => { held = holders(window); } }] });
  expect(held).toEqual({ "page-corner": 1, "page-title": 1 });
  // The hub's title is its program name.
  let title = null;
  await openPage(renderProgram(BOARDS.releasing()), { store: false, scroll: { y: 0 },
    steps: [{ run: (window) => { title = window.document.querySelector("h1.title")?.className; } }] });
  expect(title).toBe("title program-name");
});

test("a drawn delivery holds each name on exactly one element, before and after its corner gathers the theme switch", async () => {
  const source = path.join(CORPUS, "source");
  const journal = readFileSync(path.join(source, "journal.jsonl"), "utf8").trim().split("\n").map((line) => JSON.parse(line));
  const document = { state: readJson(path.join(source, "state.json")), journal, status: { source: "derived", text: "" }, focus: {}, stats: {} };
  const page = pageWithRuns(document, {}, { config: { spec: "delivery-views-config/1", runs: REPLAYED_RUNS } });
  let held = null;
  let corner = null;
  await openPage(page, { now: "2026-10-22T05:10:00Z", steps: [{ run: (window) => {
    held = holders(window);
    corner = window.document.querySelector(".corner .theme-switch") !== null;
  } }] });
  expect(held).toEqual({ "page-corner": 1, "page-title": 1 });
  expect(corner).toBe(true);
  // Before the renderer runs, the theme switch stands alone at the top of the page and holds the corner's name.
  const before = page.replace(/<script[\s\S]*?<\/script>/g, "");
  let alone = null;
  await openPage(before, { now: "2026-10-22T05:10:00Z", steps: [{ run: (window) => { alone = holders(window)["page-corner"]; } }] });
  expect(alone).toBe(1);
});
