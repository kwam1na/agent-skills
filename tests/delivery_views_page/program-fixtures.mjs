// Program hub fixtures: delivery-program/1 documents for the plan's scenario boards, member records beside them, and the
// hub's page as `render.py program` draws it from them.
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { RENDER, runSync } from "./render-tools.mjs";

const PYTHON = process.env.PYTHON || "python3";
export const NOW = "2026-12-03T12:00:00Z";

/**
 * One line of a program document. `found` is where its delivery was found; a record or archive line counts stops, and
 * an On main or In QA line names its release. The rest defaults as program.py would build a keyed member.
 */
export function line(row, state, extra = {}) {
  const key = "key" in extra ? extra.key : `PH-${row}`;
  const delivered = ["Running", "On main", "In QA", "Ended", "Closed"].includes(state);
  const base = {
    row, key, title: `Epic ${row}`, plan: key ? `docs/plans/program/epic-${row}.md` : null, scope: "", dependsOn: [],
    cutFrom: null, member: Boolean(key), found: key && delivered ? { source: "record", path: `/nowhere/${row}` } : key && state !== "Proposed" ? { source: "plan" } : { source: "none" },
    state, flags: [], stops: delivered ? [0, 0] : null,
    release: state === "In QA" ? { state, branch: "dev-alt-8", waiting: false } : state === "On main" ? { state, branch: null, waiting: false } : null,
    from: null, dashed: !delivered,
  };
  if (key) {
    base.planFile = state !== "Proposed";
    base.reviewAligned = state === "Ready" || (delivered && extra.reviewAligned !== false);
  }
  return { ...base, ...extra };
}

/** A program document: its state and headline as the state sheet words them, and the repository its plan sits in. */
export function program(lines, { state, headline, note = null, name = "Admin data layer", warnings = [], repository = null }) {
  return { schemaVersion: "delivery-program/1", updated: NOW,
    program: { name, plan: "docs/plans/program/plan.md", folder: "program", default: "main",
      ...(repository ? { repository } : {}), state, headline, note },
    lines, warnings };
}

export const HOSTED = `https://views.example/d/${"a".repeat(64)}`;
export const HOSTED_TWO = `https://views.example/d/${"b".repeat(64)}`;

/**
 * A member from another repository, as program-view builds one: no plan here, its repository, and the hosted page its
 * row links. With `copy`, its state is read from its hosted copy; without, it is plan-side.
 */
export function crossLine(row, state, repository, extra = {}) {
  const delivered = ["Running", "On main", "In QA", "Ended", "Closed"].includes(state);
  return line(row, state, { plan: null, repository, reviewAligned: false, planFile: state !== "Proposed",
    found: delivered ? { source: "hosted", path: `/nowhere/${row}` } : state === "Proposed" ? { source: "none" } : { source: "plan" },
    ...extra });
}

/**
 * Ten lines across three repositories, as program-view builds the plan's Epics table with a Group column: the program
 * fixture with groups. `groups: false` builds the same table without the column.
 */
export function crossProgram({ groups = true } = {}) {
  const group = (name) => (groups ? { group: name } : {});
  return program([
    line(1, "Running", { stops: [3, 5], dashed: false, ...group("Foundations") }),
    crossLine(2, "Planning", "billing", { dependsOn: [1], from: 1, ...group("Foundations") }),
    crossLine(3, "Running", "payroll", { hosted: HOSTED, stops: [2, 4], flags: ["Waiting"], waitingOn: ["lead"], dashed: false, ...group("Money") }),
    crossLine(4, "Planning", "payroll", { hosted: HOSTED_TWO, dependsOn: [3], ...group("Money") }),
    crossLine(5, "Proposed", "billing", { dependsOn: [2, 4], ...group("Money") }),
    line(6, "Closed", { stops: [2, 2], dashed: false, ...group("Foundations") }),
    line(7, "Closed", { stops: [3, 3], dashed: false, ...group("Reports") }),
    crossLine(8, "Closed", "analytics", { hosted: `https://views.example/d/${"c".repeat(64)}`, stops: [4, 4], dashed: false, ...group("Reports") }),
    line(9, "Running", { stops: [1, 2], dashed: false, ...group("Reports") }),
    line(10, "Running", { stops: [0, 3], dashed: false }),
  ], { state: "Underway", headline: "Line 1 is running: 3 of 5 stops.", name: "Admin platform: one release across three repositories",
    repository: "admin" });
}

/** The plan's four boards, as program-view builds them. */
export const BOARDS = {
  drafting: () => program([line(1, "Planning"), line(2, "Proposed"), line(3, "Proposed", { key: null, title: "Reports" }),
    line(4, "Proposed")], { state: "Drafting", headline: "Planning line 1." }),
  needsYou: () => program([
    // Closed, its ship pull request open: Waiting comes from the release program-view read from the forge.
    line(1, "Closed", { flags: ["Waiting"], stops: [3, 3], release: { state: null, branch: null, waiting: true } }),
    line(2, "Running", { flags: ["Needs you"], stops: [5, 7], from: 1, dashed: false }),
    line(3, "Proposed"), line(4, "Proposed")],
    { state: "Needs you", headline: "Line 2 needs you: Approve the base merge." }),
  crossGrouped: () => crossProgram(),
  crossFlat: () => crossProgram({ groups: false }),
  releasing: () => program([
    line(1, "In QA", { stops: [4, 4], dashed: false }),
    line(2, "In QA", { stops: [6, 6], from: 1, dashed: false, cutFrom: "ship/PH-1-main" }),
    line(3, "In QA", { stops: [5, 5], from: 2, dashed: false, cutFrom: "integration-PH-2" }),
    line(4, "Ready", { from: 3, cutFrom: "integration-PH-3" })],
    { state: "Releasing", headline: "3 lines closed; 3 in QA." }),
  // The admin data layer as it closed: four stacked lines with their own titles, longer than the boards' width.
  long: () => program([
    line(1, "In QA", { stops: [8, 8], dashed: false, title: "Lists show skeleton rows on every load, with cached lookups" }),
    line(2, "In QA", { stops: [7, 7], from: 1, dashed: false, cutFrom: "ship/PH-1-main", title: "Remaining paginated lists onto the cache" }),
    line(3, "In QA", { stops: [10, 10], from: 2, dashed: false, cutFrom: "integration-PH-2", title: "Infinite-scroll payroll lists read through the cache" }),
    line(4, "In QA", { stops: [7, 7], from: 3, dashed: false, cutFrom: "integration-PH-3", title: "Detail, edit, form and dialog reads through queries" })],
    { state: "Releasing", headline: "4 lines closed; 4 in QA." }),
  complete: () => program([1, 2, 3, 4].map((row) => line(row, "On main", { stops: [2, 2], dashed: false })),
    { state: "Complete", headline: "Delivered: 4 lines on main." }),
};

// The queue's stages: a story at one of them has been handed off; any other stage is planned work still to come.
const QUEUE_STAGES = ["queued", "syncing", "synced", "checking", "checked", "merging", "merged", "stopped"];

/**
 * A member record's state.json and journal: `stories` as [subject, stage, lane, title?], merged ones landing in turn.
 * A story at a queue stage sits in the queue, handed off; any other is planned work.
 */
export function record(stories) {
  const made = stories.map(([subject, stage, lane, title], order) => ({ order, subject, stage, lane, title: title ?? `Story ${subject}` }));
  const queue = made.filter((story) => QUEUE_STAGES.includes(story.stage));
  const planned = made.filter((story) => !QUEUE_STAGES.includes(story.stage)).map(({ order, ...story }) => story);
  const journal = stories.filter(([, stage]) => stage === "merged")
    .map(([subject], index) => ({ id: index + 1, at: `2026-12-0${1 + (index % 2)}T0${index}:30:00Z`, kind: "candidate.merged", subject }));
  return { state: { queue, planned, finish: [] }, journal };
}

const DELIVERED = ["Running", "On main", "In QA", "Ended", "Closed"];
const minutesBefore = (minutes) => new Date(Date.parse(NOW) - minutes * 60000).toISOString().replace(".000Z", "Z");

/**
 * A member record that reads as the line says, so the hub, which reads every record line afresh, draws it so: its
 * stops as stories, landed or being built; Waiting, unless its release says a ship pull request is open, as a candidate in
 * the queue; Needs you as an item asking `needs`;
 * closed for any state past Running, with every finish line met but for Ended; heard from ten minutes before NOW.
 */
export function recordFor(line, needs = "Approve the base merge") {
  const [done, total] = line.stops ?? [0, 0];
  const flags = line.flags ?? [];
  const stories = [];
  for (let i = 0; i < total; i += 1) {
    // Waiting that no open ship pull request explains is a candidate with a reviewer or a pipeline.
    const queued = flags.includes("Waiting") && !line.release?.waiting && i === done;
    const stage = i < done ? "merged" : queued ? "queued" : "building";
    stories.push([`${line.key}-${i + 1}`, stage, "lane-1", `Story ${i + 1}`]);
  }
  const made = record(stories);
  made.journal.push({ id: made.journal.length + 1, at: minutesBefore(10), kind: "lane.assigned", subject: null });
  if (line.state !== "Running") made.journal.push({ id: made.journal.length + 1, at: minutesBefore(5), kind: "delivery.closed", subject: null });
  made.state.finish = [{ met: line.state !== "Ended" }];
  if (flags.includes("Needs you")) made.needs = { running: true, at: minutesBefore(2), items: [{ text: needs, kind: "question", who: "operator" }] };
  return made;
}

/**
 * The hub's page for a program document, rendered by `render.py program` from program.json in a throwaway folder, its
 * clock at NOW. `records` maps a row to its member record (see `record`), written where its line's found.path then
 * points; any other record or archive line gets `recordFor` it. `servers` maps a row to the address a live server
 * serves it at. Fails on a non-zero exit.
 */
export function renderProgram(doc, { records = {}, servers = {} } = {}) {
  const { page, status, stderr } = renderProgramRaw(doc, { records, servers });
  if (status !== 0) throw new Error(`render.py program exited ${status}: ${stderr}`);
  return page;
}

export function renderProgramRaw(doc, { records = {}, servers = {}, text } = {}) {
  const root = mkdtempSync(path.join(tmpdir(), "program-hub-"));
  try {
    const listed = [];
    const copy = JSON.parse(JSON.stringify(doc));
    for (const line of copy.lines ?? []) {
      const folder = path.join(root, "members", String(line.row));
      const held = records[line.row] ?? (DELIVERED.includes(line.state) && line.found?.path ? recordFor(line) : null);
      if (held) {
        mkdirSync(folder, { recursive: true });
        writeFileSync(path.join(folder, "state.json"), JSON.stringify(held.state));
        writeFileSync(path.join(folder, "journal.jsonl"), held.journal.map((entry) => JSON.stringify(entry)).join("\n") + "\n");
        if (held.needs) writeFileSync(path.join(folder, "needs-you.json"), JSON.stringify(held.needs));
      }
      if (line.found && line.found.path) line.found.path = folder;
      if (servers[line.row]) listed.push({ stateDirectory: folder, live: servers[line.row] });
    }
    const file = path.join(root, "program", "program", "program.json");
    mkdirSync(path.dirname(file), { recursive: true });
    writeFileSync(file, text ?? JSON.stringify(copy, null, 2) + "\n");
    const env = { ...process.env };
    delete env.DELIVERY_LIVE_SERVERS;
    if (listed.length) env.DELIVERY_LIVE_SERVERS = JSON.stringify(listed);
    const result = runSync(PYTHON, ["-B", RENDER, "program", "--program", file, "--now", NOW], { cwd: root, env, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
    return { page: result.stdout, status: result.status, stderr: result.stderr };
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}
