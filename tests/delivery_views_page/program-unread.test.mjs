// A line whose member's hosted page couldn't be read: its row says so, with the reason, what it stands on instead (the
// member's card or an earlier copy) and the time those facts are from, as the hub reads each member's folder again.
import { test } from "node:test";

import { expect, openPage } from "./support.mjs";
import { HOSTED, NOW, crossLine, line, program, recordFor, renderProgram } from "./program-fixtures.mjs";

const REFUSED = { unread: "answered 403" };

test("a row whose page couldn't be read says why, what it stands on and the time its facts are from", async () => {
  const carded = (row, state, phase) => crossLine(row, state, "payroll", { stops: [0, 18], dashed: false,
    found: { source: "card", phase, page: HOSTED, path: "/hub" } });
  const copied = (row) => crossLine(row, "Building", "payroll", { stops: [5, 18], dashed: false, hosted: HOSTED, found: { source: "hosted", path: "/hub" } });
  const card = (phase, at, current) => ({ files: { "hosted-current.json": current,
    "card.json": { spec: "member-card/1", key: "PH-9", plan: "p.md", program: null, slug: "p", phase, page: HOSTED, at, stops: [0, 18] } } });
  const lines = [carded(1, "Idle", "running"), copied(2), carded(3, "Closed", "closed"), copied(4), carded(5, "Idle", "running"),
    line(6, "Building", { stops: [0, 1] })];
  const minutesAgo = (minutes) => Date.parse(NOW) - minutes * 60000;
  const records = {
    1: card("running", "2026-11-30T23:59:00Z", REFUSED),
    2: { ...recordFor(lines[1]), files: { "hosted-current.json": { sourceConfirmedAt: minutesAgo(5), unread: "no answer in 15 seconds" } } },
    3: card("closed", "2026-12-01T09:30:00Z", REFUSED),
    // Read again since: nothing to say.
    4: { ...recordFor(lines[3]), files: { "hosted-current.json": { sourceConfirmedAt: minutesAgo(5) } } },
    5: card("running", new Date(minutesAgo(5)).toISOString(), {}),
  };
  const doc = program(lines, { state: "Underway", headline: "Line 1 is running: 0 of 18 stops." });
  const [shown] = await openPage(renderProgram(doc, { records }), { store: false, scroll: { y: 0 }, now: NOW });
  const health = (row) => [...shown.app.querySelectorAll(`.program-line[data-row="${row}"] .line-health`)]
    .map((node) => node.textContent).filter((words) => words.includes("page"));
  const stamp = (at) => `${new Date(at).getUTCDate()} Dec ${new Date(at).toISOString().slice(11, 16)} UTC`;
  expect([1, 2, 3, 4, 5, 6].map(health)).toEqual([
    ["page couldn't be read (answered 403), so this is its card from 30 Nov 23:59 UTC"],
    [`page couldn't be read (no answer in 15 seconds), so this is an earlier copy from ${stamp(minutesAgo(5))}`],
    ["page couldn't be read (answered 403), so this is its card from 1 Dec 09:30 UTC"],
    [], [], [],
  ]);
});
