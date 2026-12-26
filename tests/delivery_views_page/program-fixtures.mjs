// Program hub fixtures: delivery-program/1 documents for the plan's scenario boards, member records beside them, and the
// hub's page as `render.py program` draws it from them.
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { RENDER, runSync } from "./render-tools.mjs";

const PYTHON = process.env.PYTHON || "python3";
export const NOW = "2026-12-03T12:00:00Z";

// A line's states with a record or archive behind it: the closed ones, and the ones of a record still running.
export const CLOSED = ["On main", "In QA", "Ended", "Closed"];
export const RUNNING = ["Needs you", "Waiting", "Merging", "In review", "Building", "Idle"];
const DELIVERED = [...CLOSED, ...RUNNING];

/**
 * One line of a program document. `found` is where its delivery was found; a record or archive line counts stops, and
 * an On main or In QA line names its release. The rest defaults as program.py would build a keyed member. The hub reads
 * every record line afresh, so what a line's record holds (`recordFor`) decides its state, marks and parties.
 */
export function line(row, state, extra = {}) {
  const key = "key" in extra ? extra.key : `PH-${row}`;
  const delivered = DELIVERED.includes(state);
  const base = {
    row, key, title: `Epic ${row}`, plan: key ? `docs/plans/program/epic-${row}.md` : null, scope: "", dependsOn: [],
    cutFrom: null, member: Boolean(key), found: key && delivered ? { source: "record", path: `/nowhere/${row}` } : key && state !== "Proposed" ? { source: "plan" } : { source: "none" },
    state, marks: [], stops: delivered ? [0, 0] : null,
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
  const delivered = DELIVERED.includes(state);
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
    line(1, "Building", { stops: [3, 5], dashed: false, ...group("Foundations") }),
    crossLine(2, "Planning", "billing", { dependsOn: [1], from: 1, ...group("Foundations") }),
    crossLine(3, "Waiting", "payroll", { hosted: HOSTED, stops: [2, 4], waitingOn: ["Payroll"], dashed: false, ...group("Money") }),
    crossLine(4, "Planning", "payroll", { hosted: HOSTED_TWO, dependsOn: [3], ...group("Money") }),
    crossLine(5, "Proposed", "billing", { dependsOn: [2, 4], ...group("Money") }),
    line(6, "Closed", { stops: [2, 2], dashed: false, ...group("Foundations") }),
    line(7, "Closed", { stops: [3, 3], dashed: false, ...group("Reports") }),
    crossLine(8, "Closed", "analytics", { hosted: `https://views.example/d/${"c".repeat(64)}`, stops: [4, 4], dashed: false, ...group("Reports") }),
    line(9, "Building", { stops: [1, 2], dashed: false, ...group("Reports") }),
    line(10, "Building", { stops: [0, 3], dashed: false }),
  ], { state: "Underway", headline: "Line 1 is running: 3 of 5 stops.", name: "Admin platform: one release across three repositories",
    repository: "admin" });
}

/** The plan's four boards, as program-view builds them. */
export const BOARDS = {
  drafting: () => program([line(1, "Planning"), line(2, "Proposed"), line(3, "Proposed", { key: null, title: "Reports" }),
    line(4, "Proposed")], { state: "Drafting", headline: "Planning line 1." }),
  needsYou: () => program([
    // Closed, its ship pull request open, from the release program-view read from the forge: the operator's to merge.
    line(1, "Closed", { stops: [3, 3], release: { state: null, branch: null, waiting: true } }),
    line(2, "Needs you", { stops: [5, 7], from: 1, dashed: false }),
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
  stressGrouped: () => stress(),
  stressFlat: () => stress({ groups: false }),
};

// The thirty-line program's ten parties, each named that many hours before NOW, longest wait first.
export const PARTY_HOURS = { "Reviewer A": 96, Finance: 72, "Product owner": 70, Security: 48, Legal: 46, "Data team": 24,
  Vendor: 22, "Reviewer B": 9, "Reviewer C": 5, "Support lead": 2 };
const hoursBefore = (hours) => new Date(Date.parse(NOW) - hours * 3600000).toISOString().replace(".000Z", "Z");

/**
 * Thirty lines in four plan groups with every state and health mark, waiting on ten parties, as the stress mockup draws
 * them. Eight closed: four in Foundation fold, Spend's and Billing's one each stay lines, Reporting's two fold.
 * `groups: false` builds the same table with no Group column, where all eight fold together.
 */
export function stress({ groups = true } = {}) {
  const at = (name) => (groups ? { group: name } : {});
  const run = (row, state, stops, name, extra = {}) => line(row, state, { stops, dashed: false, ...at(name), ...extra });
  const shut = (row, n, name, extra = {}) => line(row, "Closed", { stops: [n, n], dashed: false, ...at(name), ...extra });
  return program([
    shut(1, 3, "Foundation"),
    run(2, "Waiting", [0, 4], "Foundation", { waitingOn: ["Reviewer A"] }),
    run(3, "Merging", [3, 5], "Foundation", { waitingOn: ["Reviewer B"] }),
    shut(4, 5, "Foundation"),
    shut(5, 4, "Foundation"),
    run(6, "Waiting", [2, 4], "Foundation", { waitingOn: ["Security"] }),
    shut(7, 2, "Foundation"),
    run(8, "Building", [1, 3], "Foundation", { waitingOn: ["Reviewer C"] }),
    run(9, "Waiting", [0, 2], "Spend", { waitingOn: ["Product owner"] }),
    run(10, "In review", [5, 6], "Spend", { waitingOn: ["Reviewer B"], marks: [{ kind: "listener" }] }),
    shut(11, 3, "Spend"),
    run(12, "Waiting", [0, 3], "Spend", { waitingOn: ["Product owner", "Reviewer A"] }),
    run(13, "Needs you", [1, 3], "Spend", { needs: "Pick an export format for line 13" }),
    run(14, "Building", [0, 3], "Spend", { marks: [{ kind: "quiet" }] }),
    line(15, "Ready", { dependsOn: [10, 12], ...at("Spend") }),
    run(16, "Waiting", [0, 3], "Billing", { waitingOn: ["Finance"] }),
    run(17, "Waiting", [0, 3], "Billing", { waitingOn: ["Reviewer A", "Finance"], marks: [{ kind: "stale" }] }),
    run(18, "Needs you", [0, 0], "Billing", { dependsOn: [1, 17], needs: "Start line 18's plan" }),
    line(19, "Proposed", { dependsOn: [4, 18], ...at("Billing") }),
    shut(20, 4, "Billing"),
    run(21, "Waiting", [0, 2], "Billing", { waitingOn: ["Legal"] }),
    run(22, "In review", [2, 4], "Billing", { waitingOn: ["Reviewer B"] }),
    run(23, "Waiting", [0, 3], "Billing", { waitingOn: ["Finance"] }),
    run(24, "Waiting", [0, 3], "Reporting", { waitingOn: ["Data team"] }),
    shut(25, 3, "Reporting"),
    run(26, "Waiting", [0, 2], "Reporting", { waitingOn: ["Reviewer A"] }),
    line(27, "Planning", { ...at("Reporting") }),
    run(28, "Waiting", [0, 1], "Reporting", { waitingOn: ["Legal", "Security", "Reviewer A", "Support lead"] }),
    run(29, "Waiting", [0, 3], "Reporting", { waitingOn: ["Vendor"] }),
    shut(30, 3, "Reporting"),
  ], { state: "Needs you", headline: "Line 13 needs you: Pick an export format for line 13.", name: "Large sample program",
    repository: "admin" });
}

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

const minutesBefore = (minutes) => new Date(Date.parse(NOW) - minutes * 60000).toISOString().replace(".000Z", "Z");

/**
 * A member record that reads as the line says, so the hub, which reads every record line afresh, draws it so: its stops
 * as stories, landed or still to come; the stage of the first still to come as its state says (queued for Merging, at
 * review for In review, being built for Building, planned otherwise); a lane waiting on each party it names, since
 * PARTY_HOURS says; an item for the operator asking `needs` for Needs you; its health marks (the lead's not-listening
 * item, a list last written two hours ago, or nothing in its journal for seven hours); closed for a closed state, with
 * every finish line met but for Ended; otherwise heard from ten minutes before NOW.
 */
export function recordFor(line, needs = "Approve the base merge") {
  const [done, total] = line.stops ?? [0, 0];
  const marks = (line.marks ?? []).map((mark) => mark.kind);
  const next = { Merging: "queued", "In review": "review", Building: "building" }[line.state] ?? "planned";
  const stories = [];
  for (let i = 0; i < total; i += 1) {
    stories.push([`${line.key}-${i + 1}`, i < done ? "merged" : i === done ? next : "planned", "lane-1", `Story ${i + 1}`]);
  }
  const made = record(stories);
  made.journal.push({ id: made.journal.length + 1, at: marks.includes("quiet") ? hoursBefore(7) : minutesBefore(10),
    kind: "lane.assigned", subject: null });
  if (CLOSED.includes(line.state)) made.journal.push({ id: made.journal.length + 1, at: minutesBefore(5), kind: "delivery.closed", subject: null });
  made.state.finish = [{ met: line.state !== "Ended" }];
  made.state.lanes = (line.waitingOn ?? []).map((party, index) => ({ id: `lane-${index + 2}`, state: "waiting", waitingOn: party,
    since: hoursBefore(PARTY_HOURS[party] ?? 1) }));
  const items = [];
  if (line.state === "Needs you") items.push({ text: line.needs ?? needs, kind: "question", who: "operator", since: minutesBefore(30) });
  if (marks.includes("listener")) items.push({ text: "The lead isn't reading its wakes.", kind: "listener", who: "lead" });
  made.needs = { running: true, at: marks.includes("stale") ? hoursBefore(2) : minutesBefore(2), items };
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
        // A member read from its card alone holds no record: only `files`, its card among them.
        if (held.state) {
          writeFileSync(path.join(folder, "state.json"), JSON.stringify(held.state));
          writeFileSync(path.join(folder, "journal.jsonl"), held.journal.map((entry) => JSON.stringify(entry)).join("\n") + "\n");
        }
        if (held.needs) writeFileSync(path.join(folder, "needs-you.json"), JSON.stringify(held.needs));
        // What else its folder holds beside the record, such as its hosted publisher's files. A hosted copy holds when
        // its page last confirmed the cut, as program-view keeps it: a minute ago, unless told otherwise.
        const confirmed = line.found?.source === "hosted" ? { "hosted-current.json": { sourceConfirmedAt: Date.parse(NOW) - 60000 } } : {};
        for (const [name, value] of Object.entries({ ...confirmed, ...(held.files ?? {}) })) {
          mkdirSync(path.dirname(path.join(folder, name)), { recursive: true });
          writeFileSync(path.join(folder, name), JSON.stringify(value));
        }
      }
      if (line.found && line.found.path) line.found.path = folder;
      delete line.needs; // the fixture's words for its record's item, never a member of program.json
      if (servers[line.row]) listed.push({ stateDirectory: folder, live: servers[line.row] });
    }
    const file = path.join(root, "program", "program", "program.json");
    mkdirSync(path.dirname(file), { recursive: true });
    writeFileSync(file, text ?? JSON.stringify(copy, null, 2) + "\n");
    // A ledger of its own, holding nothing: the page would otherwise draw whatever runs on this machine.
    const env = { ...process.env, AGENT_SKILLS_MACHINE_DIR: path.join(root, "machine") };
    delete env.DELIVERY_LIVE_SERVERS;
    if (listed.length) env.DELIVERY_LIVE_SERVERS = JSON.stringify(listed);
    const result = runSync(PYTHON, ["-B", RENDER, "program", "--program", file, "--now", NOW], { cwd: root, env, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
    return { page: result.stdout, status: result.status, stderr: result.stderr };
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}
