// The runs page, rendered by the shipped renderer from the runtime's captured output (tests/fixtures/run-events/runs) and opened as a browser would.
import assert from "node:assert/strict";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { ROOT, RUNS_CORPUS, block, expect, openPage, readJson, renderRunsPage, served } from "./support.mjs";

process.env.TZ = "UTC";
// The goldens are drawn with no plan preview, whatever the shell running the lane holds.
delete process.env.DELIVERY_PLAN_PREVIEWS;

const COMMANDS = readJson(path.join(RUNS_CORPUS, "runs-commands.json"));
const ABSENT = { spec: "delivery-state-absent/1" };
const INSIDE_PLAN = "run-open-execute-inside-plan-1";
const AGENT = "run-open-waiting-on-an-agent-1";
const REVIEW_AGAIN = "run-open-review-entered-again-1";
const EXECUTE_AGAIN = "run-open-execute-entered-again-1";
const ENDED = "run-ended-plan-then-execute-1";
const LEFT_OPEN = "run-displaced-then-partial-1";
const PARTIAL = "run-displaced-then-partial-2";
// The exact bytes of the data line the live server sends with `event: runs`.
const RUNS_EVENT = '{"generation": 1}';

const PAGE = renderRunsPage(ABSENT, { runsCommands: COMMANDS });

function runNode(app, runId) { return app.querySelector(`[data-run="${runId}"]`); }
function stagesOf(app, runId) { return [...runNode(app, runId).querySelectorAll(".stage")].map((node) => node.getAttribute("data-stage")); }
function ringed(app, runId) { return [...runNode(app, runId).querySelectorAll(".stage.current")].map((node) => node.getAttribute("data-stage")); }

test("Now lists the open runs before the ended ones, each newest first", async () => {
  const [shown] = await openPage(PAGE);
  assert.deepEqual([...shown.app.querySelectorAll("#now [data-run]")].map((node) => node.getAttribute("data-run")),
    [INSIDE_PLAN, EXECUTE_AGAIN, REVIEW_AGAIN, AGENT]);
  // Two ended runs, and the run they displaced: the newest first.
  assert.deepEqual([...shown.app.querySelectorAll("#ended [data-run]")].map((node) => node.getAttribute("data-run")),
    [ENDED, LEFT_OPEN, PARTIAL]);
  assert.deepEqual([...shown.app.querySelectorAll("[data-run]")].map((node) => node.getAttribute("data-section")),
    ["now", "now", "now", "now", "ended", "ended", "ended"]);
});

test("Needs you appears only on the unresolved human wait, and the agent wait still says what and what next", async () => {
  const [shown] = await openPage(PAGE);
  assert.deepEqual([...shown.app.querySelectorAll(".needs-you")].map((node) => node.closest("[data-run]").getAttribute("data-run")), [INSIDE_PLAN]);
  assert.match(runNode(shown.app, INSIDE_PLAN).querySelector(".wait.needs").textContent,
    /^Needs you Pushing the branch needs the operator's grant\. Next: Grant the push or keep the branch local\.$/);
  const agent = runNode(shown.app, AGENT).querySelector(".wait");
  assert.equal(agent.textContent, "Waiting on agent A subagent is reproducing the failure. Next: Compare its observation with the prediction.");
  assert.equal(agent.querySelector(".needs-you"), null);
  // The ended run's wait was resolved before it ended, so it shows none.
  assert.equal(runNode(shown.app, ENDED).querySelector(".wait"), null);
});

test("a run's line draws exactly its stages, the current one ringed, and never a runtime phase", async () => {
  const [shown] = await openPage(PAGE);
  assert.deepEqual(stagesOf(shown.app, INSIDE_PLAN), ["plan", "execute", "review"]);
  assert.deepEqual(ringed(shown.app, INSIDE_PLAN), ["execute"]);
  assert.equal(runNode(shown.app, INSIDE_PLAN).querySelector('[data-stage="verify"], [data-stage="prepare"]'), null);
  assert.equal(runNode(shown.app, INSIDE_PLAN).querySelector(".doing").textContent, "Fix the round's finding.");
  // Each re-entry draws each stage once, in first-entry order, with the stage entered again ringed.
  assert.deepEqual(stagesOf(shown.app, REVIEW_AGAIN), ["plan", "execute", "review"]);
  assert.deepEqual(ringed(shown.app, REVIEW_AGAIN), ["review"]);
  assert.deepEqual(stagesOf(shown.app, EXECUTE_AGAIN), ["plan", "execute", "review"]);
  assert.deepEqual(ringed(shown.app, EXECUTE_AGAIN), ["execute"]);
  assert.deepEqual(ringed(shown.app, ENDED), []);
});

test("the displaced run shows under the ended runs as left open and replaced", async () => {
  const [shown] = await openPage(PAGE);
  const left = shown.app.querySelector(`#ended [data-run="${LEFT_OPEN}"]`);
  assert.match(left.querySelector(".state").textContent, /^Left open, replaced · /);
  assert.equal(shown.app.querySelector(`#now [data-run="${LEFT_OPEN}"]`), null);
  assert.match(runNode(shown.app, PARTIAL).querySelector(".state").textContent, /^Ended partial · /);
});

test("the detail panel draws the gates, decisions, blockers, change request, rounds and result", async () => {
  const index = [...(await openPage(PAGE))[0].app.querySelectorAll("[data-run]")].findIndex((node) => node.getAttribute("data-run") === ENDED);
  const [closed, opened] = await openPage(PAGE, { steps: [{ click: "[data-run] > .run-head", index }] });
  assert.equal(runNode(closed.app, ENDED).querySelector(".run-detail").hasAttribute("hidden"), true);
  const panel = runNode(opened.app, ENDED).querySelector(".run-detail");
  assert.equal(panel.hasAttribute("hidden"), false);
  assert.deepEqual([...panel.querySelectorAll(".gate")].map((gate) => gate.textContent),
    ["scripts/validate-registry.py pass 4s", "scripts/run-tests.py fail 10m 15s"]);
  // The decision as the run recorded it: its fork, then its choice.
  const decided = JSON.parse(COMMANDS[`runs show ${ENDED} --json`]).events.find((event) => event.kind === "decision.recorded").payload;
  assert.equal(panel.querySelector(".decisions").textContent, `${decided.fork}: ${decided.choice}`);
  assert.equal(panel.querySelector(".blockers").textContent, "One deferral has no tracked follow-up. review.deferral-untracked");
  assert.equal(panel.querySelector(".change a").getAttribute("href"), "https://github.com/example/repository/pull/1");
  assert.ok(panel.querySelector(".run-card, .run-summary, [class^='run-']"), "the run summary's rounds are drawn");
  assert.match(panel.textContent, /Round 1/);
  assert.equal(panel.querySelector(".result").textContent, "complete · 152352 subagent-tokens · coverage partial");
  assert.equal(panel.querySelector(".history-link a").getAttribute("href"), "delivery-history.html");
});

test("a displaced run's panel says it has no result, never that it is still running", async () => {
  const [shown] = await openPage(PAGE);
  assert.equal(runNode(shown.app, LEFT_OPEN).querySelector(".result").textContent, "No result recorded.");
  assert.equal(runNode(shown.app, INSIDE_PLAN).querySelector(".result").textContent, "Still running.");
});

test("a page told the store isn't watched says so", async () => {
  const [shown] = await openPage(renderRunsPage(ABSENT, { runsCommands: COMMANDS, watched: "unwatched" }));
  assert.match(shown.app.querySelector(".unwatched").textContent, /^Runs aren't being watched/);
  assert.equal((await openPage(PAGE))[0].app.querySelector(".unwatched"), null);
});

test("through the injected adapter, a runs event re-fetches the page and the open panel shows the new gate", async () => {
  const before = served(PAGE);
  const show = JSON.parse(COMMANDS[`runs show ${INSIDE_PLAN} --json`]);
  show.events.push({ version: "run-event/2", eventId: "gate-tests", runId: INSIDE_PLAN, seq: 17, at: "2026-11-20T08:00:03Z",
    kind: "gate.reported", actor: { role: "executor" }, attestation: "self",
    payload: { command: "scripts/run-tests.py", outcome: "pass", durationMs: 2500 } });
  const after = served(renderRunsPage(ABSENT, { runsCommands: { ...COMMANDS, [`runs show ${INSIDE_PLAN} --json`]: JSON.stringify(show) } }));
  const gates = (snapshot) => [...runNode(snapshot.app, INSIDE_PLAN).querySelectorAll(".gate code")].map((node) => node.textContent);
  // Opened at the front page, as the live server serves it while there is no record: once a record reads, "/" is the line
  // map, so the page reads itself again from its own view, and nothing answers anywhere else.
  const result = await openPage(before, { server: { document: {} }, rendered: after, address: "http://localhost/",
    fetchAt: "/view/runs.html", steps: [{ click: "[data-run] > .run-head", index: 0 }, { runs: RUNS_EVENT, wait: 50 }] });
  const [, opened, pushed] = result;
  assert.deepEqual(gates(opened), ["scripts/validate-registry.py"]);
  assert.equal(runNode(pushed.app, INSIDE_PLAN).querySelector(".run-detail").hasAttribute("hidden"), false);
  assert.deepEqual(gates(pushed), ["scripts/validate-registry.py", "scripts/run-tests.py"]);
  assert.deepEqual(result.fetched, ["/view/runs.html"]);
});

test("a pushed record re-fetches the runs page too, so a run's piece follows the record", async () => {
  const result = await openPage(served(PAGE), { server: { document: {} }, rendered: served(PAGE), address: "http://localhost/",
    fetchAt: "/view/runs.html", steps: [{ event: { state: {} }, wait: 50 }] });
  assert.deepEqual(result.fetched, ["/view/runs.html"]);
});

test("with no record, the line map and history say so, link the runs page's view when served, and reload on a record", async () => {
  const pages = ["line-map", "history"].map((view) => renderRunsPage(ABSENT, { runsCommands: COMMANDS, view }));
  for (const page of pages) {
    const [file] = await openPage(page, { store: null });
    assert.equal(file.app.querySelector("h1").textContent, "No delivery is under way.");
    assert.equal(file.app.querySelector("#runs-link").getAttribute("href"), "runs.html");
    const opened = await openPage(served(page), { server: { document: {} }, rendered: page, steps: [{ wait: 5 }, { event: { state: {} } }] });
    const [servedAt, waited] = opened;
    assert.equal(servedAt.app.querySelector("#runs-link").getAttribute("href"), "/view/runs.html");
    assert.equal(waited.app.querySelector("h1").textContent, "No delivery is under way.");
    // One reload in all: the pushed record's.
    assert.equal(opened.navigations.length, 1);
  }
});

test("the runs golden pins the page whole", async () => {
  const golden = path.join(RUNS_CORPUS, "golden.json");
  // The page says when each round ran relative to today, so the golden is read at the view's own asOf, not today.
  const [shown] = await openPage(PAGE, { now: "2026-11-20T10:00:00Z" });
  const captured = { block: block(PAGE, "delivery-run-page"), view: block(PAGE, "delivery-run-page-view"), text: shown.text };
  if (process.env.RECAPTURE_RUNS_GOLDEN === "1" || !existsSync(golden)) {
    writeFileSync(golden, JSON.stringify(captured, null, 2) + "\n");
    assert.fail("captured the runs golden; check it in and run again");
  }
  assert.deepEqual(captured, readJson(golden));
});

// The plan previews the live server names, as render.py runs reads them from DELIVERY_PLAN_PREVIEWS.
const PREVIEWS = [
  { live: "127.0.0.1:4100", plan: "docs/plans/2026-11-23-a.md", title: "Plan A", hosted: "https://views.example/d/" + "a".repeat(64) },
  // A preview whose preview.json could not be read: no title and no hosted link, and its plan is its folder's name.
  { live: "127.0.0.1:4101", plan: "b-slug" },
];

function renderWithPreviews(previews, runsCommands = COMMANDS) {
  process.env.DELIVERY_PLAN_PREVIEWS = JSON.stringify(previews);
  try { return renderRunsPage(ABSENT, { runsCommands }); } finally { delete process.env.DELIVERY_PLAN_PREVIEWS; }
}

function previewRows(app) {
  return [...app.querySelectorAll("#previews .preview")].map((row) => ({
    plan: row.getAttribute("data-plan"), name: row.querySelector(".preview-name b").textContent,
    links: [...row.querySelectorAll(".preview-links a")].map((link) => [link.textContent, link.getAttribute("href")]) }));
}

test("with no preview there is no Plans in review section", async () => {
  const [shown] = await openPage(PAGE);
  assert.equal(shown.app.querySelector("#previews"), null);
  assert.doesNotMatch(shown.text, /Plans in review/);
});

test("Plans in review lists one row per preview, before Now, with its local and, when named, hosted link", async () => {
  const [shown] = await openPage(renderWithPreviews(PREVIEWS));
  const section = shown.app.querySelector("#previews");
  assert.equal(section.querySelector("h2").textContent, "Plans in review");
  assert.ok(section.compareDocumentPosition(shown.app.querySelector("#now")) & 4, "Plans in review comes before Now");
  assert.deepEqual(previewRows(shown.app), [
    { plan: "docs/plans/2026-11-23-a.md", name: "Plan A",
      links: [["Live view", "http://127.0.0.1:4100/"], ["Hosted view", "https://views.example/d/" + "a".repeat(64)]] },
    { plan: "b-slug", name: "b-slug", links: [["Live view", "http://127.0.0.1:4101/"]] },
  ]);
  // The plan file is shown under a title, never twice.
  assert.equal(section.querySelectorAll(".preview-name small").length, 1);
  // One sentence, then one sheet; links are named for a reader, and nothing carries a native tooltip.
  assert.equal(section.querySelector(".say").textContent,
    "These plans are being reviewed by agents before any delivery takes them up; each has its own live view.");
  assert.equal(section.querySelectorAll(".preview-sheet").length, 1);
  assert.deepEqual([...section.querySelectorAll("a")].map((link) => link.getAttribute("aria-label")),
    ["Live view of Plan A", "Hosted view of Plan A", "Live view of b-slug"]);
  assert.equal(section.querySelector("[title]"), null);
  // The runs are listed as without a preview.
  assert.deepEqual([...shown.app.querySelectorAll("#now [data-run]")].map((node) => node.getAttribute("data-run")),
    [INSIDE_PLAN, EXECUTE_AGAIN, REVIEW_AGAIN, AGENT]);
});

test("a runs event that brings a preview draws Plans in review without a reload", async () => {
  const result = await openPage(served(PAGE), { server: { document: {} }, rendered: served(renderWithPreviews(PREVIEWS.slice(0, 1))),
    address: "http://localhost/", fetchAt: "/view/runs.html", steps: [{ runs: RUNS_EVENT, wait: 50 }] });
  const [before, after] = result;
  assert.equal(before.app.querySelector("#previews"), null);
  assert.deepEqual(previewRows(after.app).map((row) => row.name), ["Plan A"]);
  assert.equal(after.app.querySelector("#previews .say").textContent,
    "A plan is being reviewed by agents before any delivery takes it up; it has its own live view.");
  assert.equal(result.navigations.length, 0);
});

test("a preview's title reads as the line map's prose: a quoted name is code", async () => {
  const [shown] = await openPage(renderWithPreviews([{ live: "127.0.0.1:4102", plan: "c.md", title: "Serve `plan-view` links" }]));
  const title = shown.app.querySelector("#previews .preview-name b");
  assert.equal(title.textContent, "Serve plan-view links");
  assert.equal(title.querySelector("code.prose-code").textContent, "plan-view");
  assert.equal(title.querySelector("a[aria-label]"), null);
  assert.equal(shown.app.querySelector("#previews .preview-live").getAttribute("aria-label"), "Live view of Serve plan-view links");
});

// The runs page under the page controller (page.js): it draws through page.redraw, so a push or a runs event keeps the
// reader's place, open rows and focus, and its rows open through page.fold, keyed by run.
const listed = JSON.parse(COMMANDS["runs list --json"]);
/** The page before INSIDE_PLAN was listed: the run a push then adds sits above every ended run. */
const FEWER = renderRunsPage(ABSENT, { runsCommands: { ...COMMANDS,
  "runs list --json": JSON.stringify({ ...listed, runs: listed.runs.filter((run) => run.runId !== INSIDE_PLAN) }) } });
const live = (page, steps, scenario = {}) => openPage(served(page), { server: { document: {} }, rendered: served(PAGE),
  address: "http://localhost/", fetchAt: "/view/runs.html", ...scenario, steps });
const headOf = (window, runId) => window.document.querySelector(`[data-run="${runId}"] > .run-head`);
/** Where the run's head stands in the window, and the window's scroll. */
const standing = (window, runId) => ({ top: headOf(window, runId).getBoundingClientRect().top, y: window.scrollY });

test("a push and a runs event leave the reader's place, and a run added above leaves the run they were at where it stood", async () => {
  const seen = [];
  const at = (label) => ({ run(window) { seen.push([label, standing(window, ENDED)]); } });
  const scrolled = { run(window) { window.scrollTo({ top: window.scrollY + headOf(window, ENDED).getBoundingClientRect().top - 40, behavior: "instant" }); } };
  await live(PAGE, [scrolled, at("scrolled"), { event: { state: {} }, wait: 50 }, at("pushed"), { runs: RUNS_EVENT, wait: 50 }, at("runs")],
    { layout: { height: 120 } });
  const [[, before]] = seen;
  expect(seen).toEqual([["scrolled", before], ["pushed", before], ["runs", before]]);
  const added = [];
  await live(FEWER, [scrolled, { run(window) { added.push(standing(window, ENDED)); } }, { event: { state: {} }, wait: 50 },
    { run(window) { added.push(standing(window, ENDED), window.document.querySelectorAll("#now [data-run]").length); } }],
  { layout: { height: 120 } });
  expect([added[1].top, added[2]]).toEqual([added[0].top, 4]);
  expect(added[1].y > added[0].y).toBe(true);
});

test("focus on an ended run's head stays on that run when a push adds a run above it, and two open rows stay open", async () => {
  const seen = [];
  await live(FEWER, [{ click: `[data-run="${LEFT_OPEN}"] > .run-head` }, { click: `[data-run="${ENDED}"] > .run-head` },
    { event: { state: {} }, wait: 50 },
    { run(window) {
      const active = window.document.activeElement;
      seen.push(active.closest("[data-run]")?.getAttribute("data-run"), active.getAttribute("data-key"),
        [LEFT_OPEN, ENDED].map((runId) => headOf(window, runId).getAttribute("aria-expanded")),
        window.document.querySelectorAll("#now [data-run]").length);
    } }]);
  expect(seen).toEqual([ENDED, `fold:run:${ENDED}`, ["true", "true"], 4]);
});

test("a deep link to Ended or to a run opens there through the controller, and the run's panel opens", async () => {
  for (const [name, opens] of [["ended", null], [ENDED, ENDED]]) {
    const [shown] = await openPage(PAGE, { rendered: PAGE, address: `http://localhost/view/runs.html#${name}`, layout: { height: 120 },
      steps: [{ run(window) {
        const box = window.document.getElementById(name).getBoundingClientRect();
        expect([name, window.scrollY > 0, box.top >= 0 && box.top < 120]).toEqual([name, true, true]);
      } }] });
    expect(shown.app.querySelectorAll('.run-head[aria-expanded="true"]').length).toBe(opens ? 1 : 0);
    if (opens) expect(runNode(shown.app, opens).querySelector(".run-detail").hasAttribute("hidden")).toBe(false);
  }
});

test("links away from the runs page are left to the browser", async () => {
  const kept = [];
  await openPage(renderWithPreviews(PREVIEWS), { steps: [{ run(window) {
    for (const link of window.document.querySelectorAll(".kicker a, #previews a")) {
      // The window hears the click last: what the page did with it is read there, then the leaving jsdom can't do is stopped.
      window.addEventListener("click", (event) => { if (event.defaultPrevented) kept.push(link.textContent); event.preventDefault(); }, { once: true });
      link.dispatchEvent(new window.MouseEvent("click", { bubbles: true, cancelable: true }));
    }
    kept.push(window.document.querySelectorAll(".kicker a, #previews a").length);
  } }] });
  expect(kept).toEqual([5]);
});

const FOCUSABLE = "#app :is(a[href], button, summary, input, select, [tabindex])";
test("every focusable control on the runs page, with previews, every run open and one that can't be read, carries a key", async () => {
  const missing = [];
  // AGENT can't be read: its head opens nothing, and is keyed all the same.
  const unread = Object.fromEntries(Object.entries(COMMANDS).filter(([command]) => command !== `runs show ${AGENT} --json`));
  let head = null;
  await openPage(renderWithPreviews(PREVIEWS, unread), { steps: [{ run(window) {
    head = headOf(window, AGENT).getAttribute("data-key");
    for (const head of window.document.querySelectorAll(".run-head")) head.click();
    for (const node of window.document.querySelectorAll(FOCUSABLE)) {
      if (!node.getAttribute("data-key")) missing.push(`${node.tagName.toLowerCase()}.${(node.getAttribute("class") || "").split(" ")[0]}`);
    }
  } }] });
  expect([missing, head]).toEqual([[], `run:${AGENT}`]);
});

/** Each line of `runs.js` and `history.js` that does what `pattern` finds, as "file:line". */
function found(pattern, sources) {
  return Object.entries(sources).flatMap(([name, source]) => source.split("\n").flatMap((line, index) =>
    !/^\s*\/\//.test(line) && pattern.test(line) ? [`${name}:${index + 1}`] : []));
}
const PAGES = Object.fromEntries(["runs.js", "history.js"].map((name) => [name, readFileSync(path.join(ROOT, "skills", "delivery-views", "assets", name), "utf8")]));
const DISCLOSES = /\.hidden\s*=[^=]|aria-expanded|["']hidden["']/;
const STORES = /localStorage|sessionStorage/;

test("the runs and history pages open and shut their rows only through page.fold, and read no storage", () => {
  expect([found(DISCLOSES, PAGES), found(STORES, PAGES)]).toEqual([[], []]);
  for (const planted of ["detail.hidden = true;", 'button.setAttribute("aria-expanded", "true");', 'detail.removeAttribute("hidden");']) {
    expect([planted, found(DISCLOSES, { ...PAGES, "runs.js": `${PAGES["runs.js"]}\n${planted}` }).length]).toEqual([planted, 1]);
  }
  expect(found(STORES, { ...PAGES, "history.js": `${PAGES["history.js"]}\nlocalStorage.getItem("x");` }).length).toBe(1);
});

test("local choices on both live pages retain the open attempt through receipt updates and drop removed rows", async () => {
  const { CORPUS, pageWithRuns } = await import("./support.mjs");
  const state = readJson(path.join(CORPUS, "source/state.json"));
  const doc = { state, journal: [], focus: {}, stats: {} };
  const map = pageWithRuns(doc);
  const row = {
    run: INSIDE_PLAN, subject: "PAY-2361", delivery: state.meta.trackerParent, role: "executor", attemptId: "a".repeat(32),
    selected: { host: "codex", disposition: "substituted", model: "selected", effort: "medium" },
    requested: { floor: "standard", preference: "advanced", effort: "high", reasons: ["risk"] }
  };
  function local(page, complete) {
    const receipt = complete ? { status: "completed", observed: { source: "host-response", model: "actual", effort: "low" },
      cost: { value: 0, coverage: "partial", unit: "USD" }, usage: { value: 18, unit: "tokens", coverage: "full" } } : null;
    const match = { ...row, subject: "PAY-2362", attemptId: "b".repeat(32), run: AGENT, selected: { ...row.selected, disposition: "explicit" },
      receipt: { status: "completed", observed: { source: "host-session", model: "selected", effort: "medium" } } };
    const data = { delivery: row.delivery, attempts: [{ ...row, receipt }, match],
      consultations: [{ delivery: row.delivery, story: row.subject, obligation: "correctness", assessment: "frontier", outcome: "timeout" }] };
    return withModels(page, data);
  }
  const shared = pageWithRuns({ ...doc, state: { ...state, meta: { collab: { key: row.delivery } }, queue: [], planned: [] } });
  const empty = { attempts: [], consultations: [], delivery: row.delivery, coverage: "incomplete" };
  const [missing] = await openPage(withModels(shared, empty), { layout: {} });
  assert.match(missing.text, /No model choices recorded in this clone · Incomplete coverage/);
  const [present] = await openPage(local(shared, true), { layout: {} });
  assert.match(present.text, /Reported by host/);
  for (const [trackerParent, key, count] of [[row.delivery, "OTHER", 1], ["OTHER", row.delivery, 0],
    [undefined, row.delivery, 1], [undefined, "OTHER", 0]]) {
    const meta = { trackerParent, collab: { key } };
    const mixed = pageWithRuns({ ...doc, state: { ...state, meta, queue: [], planned: [] } });
    const [shown] = await openPage(local(mixed, true), { layout: {} });
    assert.equal(shown.app.querySelectorAll("#who .model-choices").length, count);
  }
  for (const base of [PAGE, map]) {
    function identity(w) {
      const boxes = w.document.querySelectorAll(".model-choices");
      assert.equal(boxes.length, 2);
      assert.deepEqual([...boxes].map((box) => base === PAGE ? box.closest("[data-run]").dataset.run :
        box.closest(".person").querySelector("h3").textContent), base === PAGE ? [INSIDE_PLAN, AGENT] : ["Payments", "Storefront"]);
      assert.equal(boxes[0].querySelectorAll("details").length, 2);
      assert.equal(boxes[1].querySelectorAll("details").length, 1);
      assert.ok(boxes[0].textContent.includes(row.attemptId));
      assert.ok(boxes[0].textContent.includes("correctness"));
      assert.ok(boxes[1].textContent.includes("b".repeat(32)));
      const facts = Object.fromEntries([...boxes[1].querySelectorAll("dt")].map((label) => [label.textContent, label.nextElementSibling.textContent]));
      assert.equal(facts.Requested, "standard minimum · effort high");
      assert.equal(facts.Selected, "codex · selected · effort medium");
      assert.equal(facts.Observed, "selected · effort medium");
      assert.equal(facts.Substitution, "None observed");
    }
    for (const width of [360, 1440]) {
      let releaseOld;
      const old = new Promise((resolve) => { releaseOld = resolve; });
      const answers = [local(base, true), old, base];
      const steps = [
        { run(w) {
          w.innerWidth = width;
          identity(w);
          w.dispatchEvent(new w.Event("resize"));
          const choice = w.document.querySelector(".model-choices summary");
          assert.match(choice.textContent, /Awaiting a host report/);
          assert.match(choice.parentNode.textContent, /advanced requested · Substituted · source unknown/);
          if (base === map) { assert.ok(choice.closest(".person")); }
          choice.focus();
          choice.click();
        } },
        { runs: RUNS_EVENT, wait: 80 },
        { run(w) {
          const box = w.document.querySelector(".model-choices");
          identity(w);
          if (base === PAGE) {
            assert.equal(w.document.querySelectorAll(".model-choices").length, 2);
            assert.equal(box.closest("[data-run]").dataset.run, INSIDE_PLAN);
            assert.ok(!box.textContent.includes("PAY-2362"));
            const other = runNode(w.document, AGENT).querySelector(".model-choices");
            assert.ok(other.textContent.includes("None observed"));
            assert.ok(!other.textContent.includes("PAY-2361"));
          }
          assert.equal(box.querySelector("details").open, true);
          assert.equal(w.document.activeElement, box.querySelector("summary"));
          assert.match((base === map ? w.document.getElementById("who") : box).textContent, /This clone only · Incomplete coverage/);
          for (const fact of ["risk", "Reported by host", "Host used a different model and effort",
            "standard minimum · effort high", "selected · effort medium", "actual · effort low",
            "completed", "0 USD · partial", "18 tokens · full", "Consultation · frontier · Timed out"]) {
            assert.ok(box.textContent.includes(fact), fact);
          }
          const consult = [...box.querySelectorAll("details")].find((row) => row.textContent.includes("Consultation"));
          assert.match(consult.textContent, /Lead · Resolve the outstanding question/);
        } },
        { runs: RUNS_EVENT }, { asked: 2 },
        { runs: RUNS_EVENT, wait: 80 },
        { run(w) { assert.equal(w.document.querySelector(".model-choices"), null); releaseOld(local(base, true)); } },
        { wait: 50 },
        { run(w) { assert.equal(w.document.querySelector(".model-choices"), null); } },
      ];
      await openPage(served(local(base, false)), { server: { document: doc }, layout: {}, rendered: () => answers.shift(),
        ...(base === PAGE ? { address: "http://localhost/", fetchAt: "/view/runs.html" } : {}), steps });
    }
    const token = Math.floor(Date.now() / 1000 + 1800) + "-" + "f".repeat(64);
    const pathName = base === PAGE ? "/view/runs.html" : "/view/line-map.html";
    const reported = local(base, false).replace('"receipt":null', '"receipt":{"status":"completed","reported":{"model":"claim","effort":"low"}}');
    let finishFailure;
    const delayedFailure = new Promise((resolve) => { finishFailure = resolve; });
    const answers = [local(base, false), local(base, true), reported, { refuse: 503, body: "" },
      reported, delayedFailure, local(base, true)];
    const result = await openPage(served(base), { server: { document: doc }, address: "http://localhost" + pathName + "#local-models=" + token,
      layout: {}, fetchAt: pathName, rendered: () => answers.shift(), steps: [
        { asked: 1 }, { wait: 60 },
        { run(w) {
          assert.ok(!w.location.href.includes(token));
          assert.match(w.document.querySelector(".model-choices").textContent, /pending/);
        } },
        { tick: true }, { asked: 2 }, { wait: 60 },
        { run(w) { assert.match(w.document.querySelector(".model-choices").textContent, /Reported by host/); } },
        { tick: true }, { asked: 3 }, { wait: 60 },
        { run(w) {
          const evidence = w.document.querySelector(".model-choices").textContent;
          assert.match(evidence, /Observedunknown · effort unknownSelf-reportclaim · effort low/);
        } },
        { tick: true }, { asked: 4 }, { wait: 60 },
        { run(w) { assert.equal(w.document.querySelector(".model-choices"), null); } },
        { tick: true }, { asked: 5 }, { wait: 60 },
        { run(w) { assert.match(w.document.querySelector(".model-choices").textContent, /Self-reportclaim/); } },
        { tick: true }, { asked: 6 }, { tick: true }, { asked: 7 }, { wait: 60 },
        { run(w) {
          assert.match(w.document.querySelector(".model-choices").textContent, /Reported by host/);
          finishFailure({ refuse: 403, body: "" });
        } },
        { wait: 50 },
        { run(w) { assert.match(w.document.querySelector(".model-choices").textContent, /Reported by host/); } },
      ] });
    for (const options of result.fetchOptions) {
      assert.equal(options.headers["X-Local-Models"], token);
      assert.equal(options.redirect, "error");
      assert.equal(options.cache, "no-store");
    }
  }
});

test("Who explains the recorded minimum, separates retry evidence and retains a focused assignment through a reorder", async () => {
  const { CORPUS, pageWithRuns } = await import("./support.mjs");
  const state = readJson(path.join(CORPUS, "source/state.json"));
  state.meta.collab = { key: "OTHER-1" };
  const story = "PAY-2365", title = "Check the balance before sending a receipt";
  state.tickets[story] = { title };
  const doc = { state, journal: [], focus: {}, stats: {} };
  const map = pageWithRuns(doc);
  const first = { story, subject: "private-slot", delivery: state.meta.trackerParent, role: "executor",
    assignmentId: "a".repeat(32), attemptId: "1".repeat(32), startedAt: Date.parse("2026-10-22T04:41:00Z"),
    selected: { class: "advanced", host: "codex", surface: "subagent", disposition: "explicit", model: "ledger", effort: "deep" },
    requested: { roleFloor: "standard", floor: "advanced", preference: "advanced", effort: "high",
      reasons: ["role", "risk"], risks: ["financial"], posture: "economy" },
    receipt: { status: "completed", elapsedMs: 60000, endedAt: Date.parse("2026-10-22T04:42:00Z"),
      observed: { source: "host-response", model: "ledger", effort: "deep" }, cost: { value: 4, unit: "USD", coverage: "full" } } };
  const retry = { ...first, previous: first.attemptId, attemptId: "2".repeat(32),
    receipt: { ...first.receipt, observed: { source: "host-response", model: "ledger" },
      cost: { value: 0, unit: "USD", coverage: "full" } } };
  const other = { ...first, story: "PAY-2364", attemptId: "3".repeat(32), assignmentId: "b".repeat(32),
    requested: null, selected: { host: "claude-code", disposition: "inherited", model: "frontier" },
    receipt: { status: "completed", observed: { source: "host-metadata", effort: "high" } } };
  const covered = { ...other, receipt: { ...other.receipt, billing: { source: "account", kind: "subscription" } } };
  const meters = { tokens: { measured: 3, total: 600, partial: 1 }, USD: { measured: 2, total: 4, partial: 0 } };
  const data = { attempts: [first, retry, other], delivery: first.delivery, consultations: [], meters, knownAttempts: 3 };
  const privatePage = (value) => withModels(map, value);
  const confirmed = { ...retry, receipt: { ...retry.receipt, observed: first.receipt.observed },
    supplements: { effort: { value: "deep", source: "host-metadata", at: Date.parse("2026-10-22T04:50:00Z") } } };
  const disputed = { ...data, attempts: [covered, first], disputes: [{ ...retry, conflict: true, receipt: undefined, selected: undefined }],
    meters: { tokens: { measured: 2, total: 400, partial: 0 }, USD: { measured: 1, total: 4, partial: 0 } } };
  const reserved = structuredClone(doc);
  reserved.state.lanes = [{ id: "lane-1", state: "assigned", title: "Sales" }];
  reserved.state.queue = [];
  reserved.state.planned = [{ subject: story, lane: "lane-1", stage: "planned" }];
  const earlier = { ...first, assignmentId: "z".repeat(32), attemptId: "4".repeat(32), story: "SHOP-2",
    receipt: { status: "refused" }, selected: { host: "codex", disposition: "refused" } };
  const plan = readJson(path.join(CORPUS, "plan-review/plan.json"));
  plan.units[0].subject = story;
  plan.finish = [{ id: "refunds", label: "Refunds reconcile", text: "Reconcile receipts with refunds",
    covers: { criteria: "all", proofs: ["review"] } }];
  reserved.state.finish = [{ id: "refunds", met: false }];
  const reservedPage = withModels(pageWithRuns(reserved, {}, { planBlock: { plan } }),
    { ...data, attempts: [first, earlier], meters: undefined });
  const [planned] = await openPage(reservedPage, { layout: {} });
  assert.match(planned.app.querySelector("#who h2").textContent, /1 assigned/);
  const linked = planned.app.querySelector(".person .model-choices summary").textContent;
  assert.match(linked, /Attempt completed · Awaiting a start report from Lane 1/);
  assert.match(linked, /Model and effort confirmed/);
  assert.equal(planned.app.querySelector(".person .model-choices a[href='#plan']").textContent, "Refunds reconcile");
  assert.doesNotMatch(linked, /Not started/);
  assert.match(planned.app.querySelector("#now").textContent, /1 refused/);
  assert.match(planned.app.querySelector("#who").textContent, /Refused/);
  assert.doesNotMatch(planned.app.querySelector("#now").textContent, /Model and effort confirmed for 2/);
  const pages = [privatePage({ ...data, attempts: [covered, confirmed, first] }), privatePage(disputed), map];
  const metersOf = (who) => [...who.querySelectorAll(".model-meter")].map((node) => node.textContent);
  function billingOfOther(who, expected) {
    const detail = [...who.querySelectorAll(".model-choices details")].find((row) => row.textContent.includes(other.attemptId));
    assert.equal(detail.querySelector(".model-class").textContent, "Class unknown");
    const facts = Object.fromEntries([...detail.querySelectorAll("dt")].map((label) => [label.textContent, label.nextElementSibling.textContent]));
    assert.equal(facts.Billing, expected);
    assert.equal(facts.Cost, "unknown");
  }
  let focus;
  await openPage(served(privatePage(data)), { server: { document: doc }, layout: {}, now: "2026-10-22T05:10:00Z",
    motion: { reduced: true }, rendered: () => pages.shift(), steps: [
      { run(w) {
        const who = w.document.getElementById("who");
        assert.deepEqual(metersOf(who), ["600 tokens · 3 of 3 · 1 partial", "4 USD · 2 of 3"]);
        assert.match(who.textContent, /1 retry/);
        assert.match(who.textContent, /This clone only/);
        const attempt = [...who.querySelectorAll(".model-choices details")].find((row) => row.textContent.includes(retry.attemptId));
        const button = attempt.querySelector("summary");
        assert.equal(button.querySelector("strong").textContent, title);
        assert.equal(button.querySelector(".model-class").textContent, "Advanced selected");
        assert.match(button.textContent, /Model confirmed · Effort unknown/);
        assert.doesNotMatch(button.textContent, /private-slot|PAY-2365/);
        assert.match(attempt.textContent, /Standard to Advanced/);
        assert.match(attempt.textContent, /financial/);
        assert.doesNotMatch(attempt.textContent, /task requires/i);
        assert.ok(attempt.querySelector(".model-rise"));
        assert.match(attempt.textContent, /the dev backend lease/);
        assert.match(attempt.textContent, /0 USD · full/);
        billingOfOther(who, "unknown");
        assert.match(who.textContent, /Effort confirmed · Model unknown/);
        assert.match(w.document.getElementById("now").textContent, /Effort unconfirmed for 1 attempt/);
        focus = button.getAttribute("data-key"); button.focus(); button.click();
      } },
      { runs: RUNS_EVENT, wait: 90 },
      { run(w) {
        const button = w.document.activeElement;
        assert.equal(button.getAttribute("data-key"), focus);
        assert.ok(button.closest("details").open);
        assert.match(button.textContent, /Model and effort confirmed/);
        assert.match(button.closest("details").textContent, /Host metadata/);
        assert.match(button.closest("details").textContent, /Last confirmed2026-10-22 04:50:00 UTC/);
        billingOfOther(w.document.getElementById("who"), "Subscription · Account report");
        assert.match(button.closest("details").textContent, /0 USD · full/);
        assert.doesNotMatch(w.document.getElementById("now").textContent, /Effort unconfirmed/);
      } },
      { runs: RUNS_EVENT, wait: 90 },
      { run(w) {
        assert.match(w.document.getElementById("who").textContent, /Conflicting reports/);
        assert.match(w.document.getElementById("now").textContent, /1 disputed/);
        assert.deepEqual(metersOf(w.document.getElementById("who")), ["400 tokens · 2 of 3", "4 USD · 1 of 3"]);
        assert.equal(w.document.activeElement.getAttribute("data-key"), focus);
      } },
      { runs: RUNS_EVENT, wait: 90 },
      { run(w) {
        assert.doesNotMatch(w.document.getElementById("app").textContent, /400 tokens|Conflicting reports|ledger|1 disputed/);
        assert.match(w.document.getElementById("who").textContent, /the dev backend lease/);
      } },
    ] });
});

test("private assignment details name both sides of a wait and separate policy effort from the host report", async () => {
  const { pageWithRuns } = await import("./support.mjs");
  const subject = "SHOP-12", related = "Show the remaining balance on the receipt";
  const state = { meta: { trackerParent: "SHOP-10" }, queue: [], lanes: [{ id: "lane-1", state: "assigned" }],
    planned: [{ subject, title: "Record credit on a balance", lane: "lane-1", stage: "planned" },
      { subject: "SHOP-13", title: "Older plan wording", stage: "planned" },
      { subject: "SHOP-14", title: "Reconcile existing credit", stage: "planned" }],
    tickets: { "SHOP-13": { title: related }, lead: { title: "Misleading lead title" },
      "SHOP-15": { title: "Mentioned only in prose" }, "lane-1": { title: "A lane is not a ticket" } } };
  const waits = [{ subject, on: "SHOP-14", words: "Waiting for SHOP-14." },
    { subject, on: "lead", words: "Waiting for the lead to confirm SHOP-15." },
    { subject, on: "lane-1", cause: "review", words: "Waiting for review." }];
  const waitedOn = [{ subject, by: ["SHOP-13"], words: "Waited on by SHOP-13." },
    { subject, by: ["SHOP-14", "SHOP-16"], words: "Waited on by SHOP-14 and SHOP-16." }];
  const map = pageWithRuns({ state, journal: [], waits, waitedOn });
  const attempt = { subject, role: "executor", attemptId: "a".repeat(32), delivery: state.meta.trackerParent,
    requested: { floor: "advanced", preference: "advanced", effort: "medium" },
    selected: { host: "claude-code", disposition: "substituted", class: "advanced", model: "ledger", effort: "deep" },
    receipt: { status: "completed", observed: { source: "host-response", model: "ledger" } } };
  const data = { delivery: attempt.delivery, attempts: [attempt], consultations: [] };
  const [local] = await openPage(withModels(map, data), { layout: {} });
  const detail = local.app.querySelector("#who .model-choices details");
  const words = detail.querySelector(".model-wait").textContent;
  for (const wait of [...waits, ...waitedOn]) { assert.ok(words.includes(wait.words)); }
  assert.ok(words.includes("Waited on by SHOP-13. · " + related));
  assert.match(words, /Waiting for SHOP-14\. · Reconcile existing credit/);
  assert.match(words, /Reconcile existing credit \(SHOP-14\)/);
  assert.doesNotMatch(words, /Older plan wording|Misleading lead title|Mentioned only in prose|A lane is not a ticket/);
  assert.equal(words.split("SHOP-16").length, 2);
  assert.match(detail.querySelector("summary").textContent, /Model confirmed · Effort unknown/);
  assert.match(detail.textContent, /Policy kept the Advanced class and changed the effort setting/);
  assert.match(detail.textContent, /Host effort unconfirmed/);
  assert.doesNotMatch(detail.textContent, /Host used a different/);
  const [shared] = await openPage(map, { layout: {} });
  assert.equal(shared.app.querySelector(".model-wait"), null);
  const row = local.app.querySelector("#who .person").cloneNode(true);
  row.querySelector(".model-choices").remove();
  assert.equal(row.textContent, shared.app.querySelector("#who .person").textContent);
});

function withModels(page, data) {
  return page.replace("</head>", '<script type="application/json" id="delivery-models">' + JSON.stringify(data) + "</script></head>");
}

test("a live line map retires all run-only evidence on a document change, even with an old read in flight", async () => {
  const { pageWithRuns } = await import("./support.mjs");
  const subject = "SHOP-1";
  function record(runId, source) {
    const state = { meta: {}, lanes: [{ id: "lane-1", state: "working" }],
      planned: [{ subject, lane: "lane-1", stage: "building" }], queue: [] };
    if (source === "queue") state.queue.push({ ...state.planned.pop(), stage: "checking", order: 1 });
    state[source][0].runId = runId;
    return { state, journal: [] };
  }
  function evidence(run, total) {
    return { delivery: null, attempts: [{ run, subject, role: "executor", attemptId: run,
      receipt: { status: "completed", observed: { model: run, effort: "high", source: "host-response" } } }],
      meters: { USD: { total, measured: 1, partial: 0 } } };
  }
  const first = record("run-a", "planned"), next = record("run-b", "queue");
  const page = pageWithRuns(first), a = evidence("run-a", 73), b = evidence("run-b", 94);
  let release;
  const responses = [new Promise((resolve) => { release = resolve; }), withModels(page, b),
    withModels(page, { ...b, disputes: [{ ...a.attempts[0], conflict: true }] })];
  function empty(w) {
    assert.equal(w.document.querySelector(".model-choices, .model-overview"), null);
    assert.doesNotMatch(w.document.getElementById("app").textContent, /73 USD|94 USD|Model and effort confirmed/);
  }
  function current(w) {
    assert.match(w.document.querySelector("#who .model-choices").textContent, /run-b/);
    assert.match(w.document.querySelector("#who .model-meter").textContent, /94 USD/);
    assert.doesNotMatch(w.document.getElementById("app").textContent, /73 USD|run-a/);
  }
  await openPage(served(withModels(page, a)), { server: { document: first }, layout: {}, rendered: () => responses.shift(), steps: [
    { run(w) { assert.match(w.document.querySelector("#who .model-meter").textContent, /73 USD/); } },
    { runs: RUNS_EVENT }, { asked: 1 }, { event: next },
    { run(w) { empty(w); release(withModels(page, { ...a, meters: { USD: { total: 74, measured: 1 } } })); }, wait: 60 },
    { run: empty }, { runs: RUNS_EVENT }, { asked: 2, wait: 60 }, { run: current },
    { event: record("run-b", "lanes") }, { run: current },
    { runs: RUNS_EVENT }, { asked: 3, wait: 60 }, { run: empty },
  ] });
});

test("private assignment follows fresh guidance then the reassigned lane's first unexcused check", async () => {
  const { pageWithRuns } = await import("./support.mjs");
  const subject = "SHOP-12", delivery = "SHOP-10";
  const state = { meta: { trackerParent: delivery }, lanes: [{ id: "lane-1", state: "idle" }, { id: "lane-2", state: "working" }],
    planned: [], queue: [{ subject, stage: "stopped", order: 1, lane: "lane-1", assignedLane: "lane-2",
      checks: [{ id: "excused", state: "failed", known: "FIX-1" }, { id: "flake", state: "failed", flake: ["FIX-2"] },
        { id: "balance-check", state: "timed_out" }, { id: "later-failure", state: "failed" }] }] };
  const doc = { state, journal: [] };
  const map = withModels(pageWithRuns(doc), { delivery, attempts: [{ delivery, subject, role: "executor", attemptId: "one" }] });
  function page(staleAfter) {
    const needs = { running: true, staleAfter, items: [{ subject, holding: true, who: "lead", text: "Waiting for finance.",
      said: { who: "Finance", clears: "Confirm the opening balance" } }] };
    return map.replace("</head>", '<script type="application/json" id="delivery-needs">' + JSON.stringify(needs) + "</script></head>");
  }
  const summary = (w) => w.document.querySelector("#who .model-choices summary").textContent;
  await openPage(served(page("2026-10-22T05:15:00Z")), { now: "2026-10-22T05:10:00Z", server: { document: doc },
    layout: {}, rendered: page("2026-10-22T05:00:00Z"), steps: [
      { run(w) { assert.match(summary(w), /Finance · Confirm the opening balance/); } },
      { runs: RUNS_EVENT, wait: 80 },
      { run(w) {
        assert.match(summary(w), /Lane 2 · Resolve balance-check/);
        assert.doesNotMatch(summary(w), /Finance|excused|flake|later-failure/);
      } },
    ] });
});

test("private assignment links a marked outcome while its proof is missing or waived", async () => {
  const { CORPUS, pageWithRuns } = await import("./support.mjs");
  const plan = readJson(path.join(CORPUS, "plan-review/plan.json"));
  const subject = plan.units[0].subject, delivery = "SHOP-10", head = "a".repeat(40);
  plan.proofKinds.push({ id: "in-app", label: "In-app check", source: "producer" });
  plan.units[0].proofs = ["in-app"];
  plan.finish = [{ id: "refunds", label: "Refunds reconcile", text: "Reconcile receipts with refunds",
    covers: { criteria: "all", proofs: ["in-app"] } }];
  const state = { meta: { trackerParent: delivery }, lanes: [{ id: "lane-1", state: "working" }],
    queue: [{ subject, head, lane: "lane-1", stage: "stopped", order: 1 }], planned: [], finish: [{ id: "refunds", met: true }] };
  const models = { delivery, attempts: [{ delivery, subject, role: "executor", attemptId: "one" }] };
  for (const [status, words] of [["todo", "Marked complete, proof missing"], ["waived", "Marked complete with a waiver"],
    ["done", "Complete"], ["stale", "Marked complete, proof missing"]]) {
    plan.evidence = { [subject]: { "in-app": status === "stale" ? { state: "done", head: "b".repeat(40) } :
      { state: status, head, reason: "Checked separately" } } };
    const map = pageWithRuns({ state, journal: [] }, {}, { planBlock: { plan } });
    const [shown] = await openPage(withModels(map, models), { layout: {} });
    assert.equal(shown.app.querySelector("#left .pm-state").textContent, words);
    assert.equal(shown.app.querySelector("#who .model-choices a[href='#plan']")?.textContent,
      status === "done" ? undefined : "Refunds reconcile", status);
  }
});

test("private assignment explains a task-imposed increase without exposing internal reason codes", async () => {
  const { pageWithRuns } = await import("./support.mjs");
  const subject = "SHOP-12", delivery = "SHOP-10";
  const state = { meta: { trackerParent: delivery }, lanes: [{ id: "lane-1", state: "working" }], queue: [],
    planned: [{ subject, lane: "lane-1", stage: "building" }] };
  const data = { delivery, attempts: [{ delivery, subject, role: "executor", attemptId: "one",
    requested: { roleFloor: "standard", floor: "frontier", preference: "frontier", reasons: ["role", "task-minimum"] } }] };
  const [shown] = await openPage(withModels(pageWithRuns({ state, journal: [] }), data), { layout: {} });
  assert.match(shown.app.querySelector("#who .model-reason").textContent, /Standard to Frontier\. The task requires this minimum\./);
  assert.doesNotMatch(shown.app.querySelector("#who .model-facts").textContent, /task-minimum/);
});

test("private assignment only asks the lead for a decision on active consultations", async () => {
  const { pageWithRuns } = await import("./support.mjs");
  const subject = "SHOP-12", delivery = "SHOP-10";
  const state = { meta: { trackerParent: delivery }, lanes: [{ id: "lane-1", state: "working" }], queue: [],
    planned: [{ subject, lane: "lane-1", stage: "building" }] };
  const data = { delivery, attempts: [],
    consultations: ["timeout", "no-stronger-pair"].map((outcome) => ({
      delivery, story: subject, obligation: outcome, outcome, assessment: "frontier" })) };
  const attempts = [INSIDE_PLAN, ENDED].map((run) => ({ delivery, subject, run, role: "executor", attemptId: run }));
  const [runs] = await openPage(withModels(PAGE, { ...data, attempts }), { layout: {} });
  for (const run of [INSIDE_PLAN, ENDED]) {
    const box = runNode(runs.app, run).querySelector(".model-choices");
    assert.match(box.textContent, /Consultation · frontier · Timed out/);
    assert.match(box.textContent, /Consultation · frontier · No stronger model available/);
    if (run === ENDED) {
      assert.match(box.textContent, /Handed back to the lead/);
      assert.doesNotMatch(box.textContent, /Resolve the outstanding question/);
    } else { assert.match(box.textContent, /Lead · Resolve the outstanding question/); }
  }
  const closed = { kind: "delivery.closed", at: "2026-10-22T05:10:00Z" };
  const merged = { ...state, planned: [], queue: [{ subject, lane: "lane-1", order: 1, stage: "merged" }] };
  const settled = { ...state, planned: [{ ...state.planned[0], stage: "settled" }] };
  const doc = { state, journal: [] };
  function advice(active) {
    return { run(w) {
      const rows = [...w.document.querySelectorAll("#who .model-choices details")].filter((row) => row.textContent.includes("Consultation"));
      assert.equal(rows.length, 2);
      for (const row of rows) {
        assert.equal(row.lastElementChild.textContent, active ? "Lead · Resolve the outstanding question" : "Handed back to the lead");
      }
    } };
  }
  await openPage(served(withModels(pageWithRuns(doc), data)), { layout: {}, server: { document: doc }, steps: [
    advice(true), { event: { state: merged, journal: [] } }, advice(false),
    { event: { state: settled, journal: [] } }, advice(false), { event: { state, journal: [closed] } }, advice(false),
    { event: { state, journal: [closed, { kind: "lane.assigned" }] } }, advice(true),
  ] });
});

test("a late response cannot restore local inspection after expiry, page exit or loss of the live connection", async () => {
  const { CORPUS, pageWithRuns } = await import("./support.mjs");
  const state = readJson(path.join(CORPUS, "source/state.json"));
  const doc = { state, journal: [], focus: {}, stats: {} };
  const expires = Math.floor(Date.now() / 1000 + 1800);
  const token = expires + "-" + "a".repeat(64);
  for (const base of [PAGE, pageWithRuns(doc)]) {
    const servedPage = served(base);
    const page = base === PAGE ? "/view/runs.html" : "/view/line-map.html";
    const data = { delivery: state.meta.trackerParent, attempts: [{ run: INSIDE_PLAN, role: "executor", delivery: state.meta.trackerParent,
      subject: "PAY-2361", attemptId: "b".repeat(32), selected: { model: "private-slot", host: "codex" },
      receipt: { status: "completed", observed: { source: "host-response", model: "private-host" } } }],
      consultations: [], knownAttempts: 1, meters: { USD: { measured: 1, total: 4731, partial: 0 } } };
    const local = withModels(base, data);
    for (const loss of ["expiry", "visibility", "exit", "disconnect", 401, 403]) {
      let release, expire;
      const late = new Promise((resolve) => { release = resolve; });
      const refused = typeof loss === "number";
      const answers = [local, late, { refuse: loss, body: "" }, local];
      function cleared(w) {
        assert.equal(w.document.querySelector(".model-choices"), null, String(loss));
        assert.doesNotMatch(w.document.getElementById("app").textContent, /private-host|private-slot|4731/);
        assert.equal(w.document.getElementById("delivery-models"), null);
        assert.ok(w.document.querySelector(base === PAGE ? "[data-run]" : ".person"));
      }
      const result = await openPage(servedPage, { server: { document: doc }, layout: {},
        now: new Date((expires - 1800) * 1000).toISOString(),
        holdTimeout(run, delay) {
          if (delay !== 1800000) return false;
          expire = run;
          return true;
        },
        address: "http://localhost" + page + "#local-models=" + token, fetchAt: page, rendered: () => answers.shift(),
        steps: [
          { asked: 1, wait: 50 },
          { run(w) { assert.match(w.document.getElementById("app").textContent, /private-host/); } },
          { tick: true }, { asked: 2 },
          ...(refused ? [{ tick: true }, { asked: 3, wait: 40 }] :
            loss === "disconnect" ? [{ dropped: true }] : [{ run(w) {
              if (loss === "exit") { w.dispatchEvent(new w.Event("pagehide")); }
              else {
                w.Date.now = () => expires * 1000;
                if (loss === "expiry") { assert.equal(typeof expire, "function"); expire(); }
                else w.document.dispatchEvent(new w.Event("visibilitychange"));
              }
            } }]),
          { run(w) { cleared(w); release(local); }, wait: 50 },
          { run: cleared },
          ...(refused ? [{ tick: true }, { asked: 4, wait: 50 }, { run: cleared }] : []),
        ] });
      assert.deepEqual(result.fetchOptions.map((options) => options.headers["X-Local-Models"]),
        refused ? [token, token, token, undefined] : [token, token]);
    }
  }
});
