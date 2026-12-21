// orchestrate-work's built-in page prints the story's beats, newest chapter first, in the registry's words.
process.env.TZ = "UTC";

import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import { JSDOM } from "jsdom";

import { ROOT, builtinPage, expect, told } from "./support.mjs";

/** A record as the state tool shows it, holding one of the narrator's journals. */
function shown(name) {
  const folder = path.join(ROOT, "tests", "fixtures", "narrator", name);
  const journal = readFileSync(path.join(folder, "journal.jsonl"), "utf8").split("\n").filter(Boolean).map((line) => JSON.parse(line));
  const state = {
    schemaVersion: "delivery-state/1", version: 1,
    meta: { headline: "A delivery", updatedAt: "2026-11-16T12:00:00Z", checking: { now: null, next: [] } },
    lanes: [], queue: [], planned: [], finish: [], followups: [], leases: [],
  };
  return { state, journal };
}
function drawn(page) {
  const dom = new JSDOM(page, { runScripts: "dangerously" });
  const app = dom.window.document.getElementById("app");
  const said = app.textContent;
  dom.window.close();
  return said.slice(said.indexOf("Story"));
}

test("the built-in page draws the story: its digest, then each chapter newest first with its beats", () => {
  const document = shown("break-stops-a-piece");
  const said = drawn(builtinPage(document));
  expect(said.startsWith("StoryOne piece landed so far. One setback cost 17m.")).toBe(true);
  // Newest first: the landing's chapter, then the start.
  expect(said.indexOf("A landed") < said.indexOf("Getting started")).toBe(true);
  for (const words of ["The main line was repaired", "A was stopped", "The main line broke"]) {
    expect(said).toContain(words);
  }
  expect(said.includes("candidate.stopped")).toBe(false);
});

test("with the registry's path at a copy with a changed head, the built-in page shows the changed words", () => {
  const registry = JSON.parse(readFileSync(path.join(ROOT, "skills", "orchestrate-work", "references", "journal-kinds.json"), "utf8"));
  registry.kinds["base.repaired"].words.head = "The main line was mended";
  const planted = path.join(mkdtempSync(path.join(tmpdir(), "planted-registry-")), "journal-kinds.json");
  writeFileSync(planted, JSON.stringify(registry));
  const said = drawn(builtinPage(shown("break-stops-a-piece"), planted));
  expect(said).toContain("The main line was mended");
  expect(said.includes("The main line was repaired")).toBe(false);
});

/** A story whose beats fold a list on the line map: the lead's notes on a hand-off, and the checks it chose. */
function folding(checks = ["tests.test_one", "tests.test_two", "tests.test_three"]) {
  const head = "b".repeat(40);
  const journal = [
    { id: 1, at: "2026-11-16T09:00:00Z", kind: "record.started", lane: null, subject: null, data: { base: { ref: "main", head: "a".repeat(40) } } },
    { id: 2, at: "2026-11-16T09:05:00Z", kind: "lane.assigned", lane: "lane-1", subject: "change-1", data: { title: "Work one" } },
    { id: 3, at: "2026-11-16T09:30:00Z", kind: "handoff.checked", lane: null, subject: "change-1",
      data: { head, rounds: 1, afterMerge: false, noChange: false, notes: ["The fixture moved.", "One check is slow."] } },
    { id: 4, at: "2026-11-16T09:40:00Z", kind: "check.selected", lane: null, subject: "change-1",
      data: { head, checks, why: "What it touches.", added: [] } },
  ];
  return { ...shown("break-stops-a-piece"), journal };
}
/** Each beat that heads a nested list, with the list's items, on the drawn page. */
function nested(page) {
  const dom = new JSDOM(page, { runScripts: "dangerously" });
  const rows = [...dom.window.document.querySelectorAll("#app li")].filter((li) => li.querySelector(":scope > ul"))
    .map((li) => [li.firstChild.firstChild.textContent, [...li.querySelectorAll(":scope > ul > li")].map((item) => item.textContent)]);
  dom.window.close();
  return rows;
}

test("the built-in page lists a beat's chosen checks and the lead's notes in full, as the line map's fold names them", () => {
  expect(nested(builtinPage(folding()))).toEqual([
    ["The lead chose the checks for change-1", ["tests.test_one", "tests.test_two", "tests.test_three"]],
    ["The lead checked the hand-off of change-1", ["The fixture moved.", "One check is slow."]],
  ]);
});

test("a list holding anything but text is no list on the built-in page, as the line map's fold has none", () => {
  expect(nested(builtinPage(folding(["tests.test_one", 2])))).toEqual([
    ["The lead checked the hand-off of change-1", ["The fixture moved.", "One check is slow."]],
  ]);
});

test("notes held as one string, not a list, are no list on the built-in page, and the page still draws", () => {
  // Told from the journal as it stands, then the entry changed under the story: the page's own guard decides.
  const document = told(folding());
  document.journal.find((entry) => entry.kind === "handoff.checked").data.notes = "one note";
  expect(nested(builtinPage(document))).toEqual([
    ["The lead chose the checks for change-1", ["tests.test_one", "tests.test_two", "tests.test_three"]],
  ]);
});
