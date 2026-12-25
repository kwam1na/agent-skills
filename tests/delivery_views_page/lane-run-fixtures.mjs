// A lane's run as run-delivery leaves it: its two entries, and the file it keeps beside the record while it goes.
// lane-run-file.json is that file in full, held by the renderer's own tests to what the run's writer writes.
import { readFileSync } from "node:fs";
import { record } from "./plan-fixtures.mjs";

const FILE = readFileSync(new URL("./lane-run-file.json", import.meta.url), "utf8");
/** The file of a run three checks into five, one of them failed, with `over` in place of its own fields. */
export function runFile(over = {}) { return { ...JSON.parse(FILE), ...over }; }
export const RUN = runFile().run, HEAD = runFile().head;

/** The entry that begins the run, and the one that ends it, as journal steps; `seat` is a shared record's. */
export const starts = (at, story, over = {}) => [at, "lane.run.started", story, { lane: "lane-3", data: { run: RUN, kind: "check", head: HEAD, total: 5, ...over } }];
export const ends = (at, story, answers, over = {}) => [at, "lane.run.finished", story,
  { lane: "lane-3", answers: [answers], data: { run: RUN, kind: "check", head: HEAD, result: "passed", results: runFile().results.filter((each) => each.result === "passed"), ...over } }];

/** One story in lane 3's hands, with these entries about it, and the lane's own words when given. */
export function laneDelivery(entries, { updatedAt, focus = "", focusAt = null } = {}) {
  const doc = record({ planned: [{ subject: "E1", title: "Work E1", lane: "lane-3", stage: "building" }], journal: entries,
    meta: { trackerParent: "APP-10", updatedAt } });
  doc.state.lanes = [{ id: "lane-3", title: "Lane three", focus, ...(focusAt ? { focusAt } : {}), state: "working", waitingOn: null, since: updatedAt }];
  return doc;
}
/** A drawn page with the runs' block as the renderer places it, for a page made without a state directory. */
export function withLaneRuns(page, runs) {
  return page.replace("<script>\n", () => `<script type="application/json" id="delivery-lane-runs">${JSON.stringify(runs)}</script>\n<script>\n`);
}
