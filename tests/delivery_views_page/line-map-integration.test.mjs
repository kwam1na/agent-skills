// A delivery that rejoins its target after its pieces land: the count's two beats under the name, the line past the
// integration base with its four stops and the target beneath, the ledger of proofs pinned to their heads, and the
// journey's share. Each is read from the record's meta.integration and its integration facts alone.
import { readFileSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";

import { REPLAYED_RUNS, ROOT, expect, openPage, pageWithRuns, served, withAcross } from "./support.mjs";
import { LENSES, headOf, item, journal, minute, record } from "./plan-fixtures.mjs";

const NOW = "2026-10-30T12:00:00Z";
const CONFIG = { spec: "delivery-views-config/1", runs: REPLAYED_RUNS };
const KEY = "APP-10";
const INTEGRATION = { base: "integrate/app", target: "main", remote: "origin" };
const [M, H1, H2, H3] = ["merge", "fix-1", "fix-2", "fix-3"].map((name) => headOf(name));

const landed = (subject, at) => [[at, "approve", subject], [at + 1, "candidate.handed", subject], [at + 2, "candidate.merged", subject]];
const merged = (at, head, conflicts = []) => [at, "integration.merged", KEY,
  { data: { target: "main", targetHead: headOf("main-" + at), head, conflicts } }];
const suite = (at, head, result = "passed", extra = {}) => [at, "integration.suite", KEY, { data: { head, result, seconds: 1200, ...extra } }];
const round = (at, head, verdicts = null, number = 1) => [at, "review.round", KEY,
  { round: number, data: { head }, ...(verdicts ? { verdicts } : {}) }];
const requested = (at, head) => [at, "integration.requested", KEY, { data: { changeRequest: "https://github.com/acme/app/pull/7", head } }];
const rejoined = (at) => [at, "integration.landed", KEY, { data: { target: "main", head: headOf("main-final") } }];

function delivery(steps, { open = false, integration = INTEGRATION, finish = [] } = {}) {
  const subjects = ["A", "B"];
  const entries = journal([...landed("A", 10), ...(open ? [] : landed("B", 20)), ...steps]);
  // The integration facts are the lead's, under the delivery's own key, with no lane.
  entries.forEach((entry) => { if (entry.subject === KEY) entry.lane = null; });
  return record({ queue: subjects.map((subject) => item(subject, open && subject === "B" ? "queued" : "merged")), journal: entries, finish,
    meta: { trackerParent: KEY, baseHead: headOf("base"), ...(integration ? { integration } : {}) } });
}
function withDrift(page, drift) {
  return page.replace("<script>\n", `<script type="application/json" id="delivery-integration">${JSON.stringify({ drift })}</script>\n<script>\n`);
}
async function shown(document, drift = null) {
  const page = pageWithRuns(document, {}, { config: CONFIG });
  const [first] = await openPage(drift ? withDrift(page, drift) : page, { now: NOW, store: false });
  return first.app;
}
const count = (app) => app.querySelector("#now .now-sentence").textContent;
const drift = (app) => app.querySelector("#now .say-drift")?.textContent ?? null;
const steps = (app) => [...app.querySelectorAll("#line .mg-step")].map((stop) => [stop.getAttribute("data-step"), stop.getAttribute("data-state")]);
const states = (app) => steps(app).map(([, state]) => state);
// Each step of the rejoin bar names itself, "<step>: <what its latest fact shows>", as the "Before it rejoins" rows did.
const STEP_OF = { caught: "merged", suite: "suite", review: "round", rejoin: "requested" };
const segment = (app, name) => app.querySelector(`#line .mg-step[data-step="${STEP_OF[name]}"]`);
const said = (app, name) => { const label = segment(app, name).getAttribute("aria-label"); return label.slice(label.indexOf(": ") + 2); };
// The heads a step's words name, each with whether a later fact moved the integration on from it.
const struck = (app, name) => [...said(app, name).matchAll(/\b([0-9a-f]{7})(, since moved on)?/g)].map((found) => [found[1], Boolean(found[2])]);
const under = (app) => [...app.querySelectorAll("#line .mg-step-said")].map((line) => line.textContent).join(" ");
const share = (app) => parseFloat(app.querySelector("#now .journey .done").style.width);
const short = (head) => head.slice(0, 7);
const near = (actual, expected) => expect(Math.round(actual * 1000)).toBe(Math.round(expected * 1000));

test("Now says the rejoin's step once every piece has landed, the stories' count while one is open, and the close after the landing", async () => {
  const rejoining = await shown(delivery([merged(30, M)]));
  expect(count(rejoining)).toBe("All 2 stories are in. The full suite runs next.");
  const open = await shown(delivery([], { open: true }));
  expect(count(open)).toBe("1 of 2 stories are in. B is in the queue.");
  // Without a forge to give its address, the change request is named by what it is, and nothing links to it.
  const done = await shown(delivery([merged(30, M), suite(31, M), round(32, M), requested(33, M), rejoined(34)]));
  expect(count(done)).toBe("The change request is in main. The delivery is closing.");
  expect(done.querySelector("#now .now-sentence a")).toBe(null);
  expect(done.querySelector("#line .rejoin")).toBe(null);
  // Rejoined, nothing waits on a change request any more: none is offered under the bar.
  expect(done.querySelector("#line .mg-change-label")).toBe(null);
});

test("the target gaining commits never reaches Now: no count of its moves, its catch-ups or a gap, whatever the renderer embeds", async () => {
  const twice = delivery([merged(30, M), merged(35, H1)]);
  for (const page of [await shown(twice, { moved: 12, behind: 4 }), await shown(twice)]) {
    expect(page.querySelector("#now .say-drift")).toBe(null);
    expect(page.querySelector("#now").textContent).not.toMatch(/moved \d+ commit|caught up|the gap is/);
    expect(count(page)).toBe("All 2 stories are in. The full suite runs next.");
  }
});

test("a page that polls takes in the forge's new word on the change request's checks, with no reload", async () => {
  const document = delivery([merged(30, M), suite(31, M), round(32, M), requested(33, M)]);
  const page = pageWithRuns(document, {}, { config: CONFIG });
  const forge = (checks) => page.replace("<script>\n", `<script type="application/json" id="delivery-integration">${JSON.stringify({ checks })}</script>\n<script>\n`);
  const snapshots = await openPage(forge({ pending: 2, failing: [] }), { now: NOW,
    rendered: forge({ pending: 0, failing: [{ name: "lint", onTarget: false }] }), steps: [{ push: document }, { wait: 3100 }] });
  expect(count(snapshots[0].app)).toBe("All 2 stories are in. The change request's checks are still running.");
  expect(snapshots[0].app.querySelector("#now .now-fact")).toBe(null);
  expect(count(snapshots[2].app)).toBe("All 2 stories are in. The change request waits for your merge.");
  expect(snapshots[2].app.querySelector("#now .now-fact").textContent).toBe("1 forge check fails, and main passes it.");
});

test("the line draws one bar of four steps past the ticks, labelled by the step it is on, and bends into the target at the finish post", async () => {
  const app = await shown(delivery([]));
  expect(steps(app)).toEqual([["merged", "next"], ["suite", "hollow"], ["round", "hollow"], ["requested", "hollow"]]);
  expect([...app.querySelectorAll("#line .mg-step-label")].map((label) => label.textContent)).toEqual(["Rejoin main · main in"]);
  expect([...app.querySelectorAll("#line .mg-step")].map((step) => step.getAttribute("aria-label").split(":")[0]))
    .toEqual(["Main in", "Suite", "Review", "Change request"]);
  // The target is drawn once, from the post, so its name is not repeated and the base's name is not drawn.
  expect([...app.querySelectorAll("#line .mg-target-label")].map((label) => label.textContent)).toEqual(["main"]);
  expect(app.querySelector("#line .mg-base")).toBe(null);
  const target = app.querySelector("#line .mg-target").getAttribute("d");
  const post = app.querySelector("#line .mg-post").getAttribute("d");
  const trunk = app.querySelector("#line .mg-trunk").getAttribute("d");
  // The post stands across the target's start, beneath the main line, where the main line bends into it.
  const [startX, targetY] = /^M(\d+(?:\.\d+)?) (\d+(?:\.\d+)?)H/.exec(target).slice(1).map(Number);
  const [postX, postTop, postBottom] = /^M(\d+(?:\.\d+)?) (\d+(?:\.\d+)?)V(\d+(?:\.\d+)?)$/.exec(post).slice(1).map(Number);
  expect([postX, (postTop + postBottom) / 2]).toEqual([startX, targetY]);
  expect(trunk.endsWith(` ${postX} ${targetY}`)).toBe(true);
  // The bar starts past the last tick.
  const lastTick = Math.max(...[...app.querySelectorAll("#line .mg-tick-mark")].map((mark) => Number(mark.getAttribute("x"))));
  expect(Number(app.querySelector("#line .mg-step").getAttribute("x"))).toBeGreaterThan(lastTick);
  expect(app.querySelector("#line .lines-track").classList.contains("rejoining")).toBe(true);
});

test("a merge stands until the next merge: a later suite at another head strikes nothing of Caught up", async () => {
  const app = await shown(delivery([merged(30, M), suite(31, H2)]));
  expect(states(app)).toEqual(["filled", "filled", "next", "hollow"]);
  expect(struck(app, "caught")).toEqual([[short(M), false]]);
  expect(struck(app, "suite")).toEqual([[short(H2), false]]);
});

test("a fix recorded after a round strikes the round and empties the review stop, and the target in stays filled", async () => {
  const app = await shown(delivery([merged(30, M), suite(31, H1), round(32, H1), suite(33, H3)]));
  expect(states(app)).toEqual(["filled", "filled", "next", "hollow"]);
  expect(struck(app, "review")).toEqual([[short(H1), true]]);
  expect(struck(app, "suite")).toEqual([[short(H3), false]]);
});

test("a round as the newest fact strikes an earlier suite", async () => {
  const app = await shown(delivery([merged(30, M), suite(31, H1), round(32, H2)]));
  expect(struck(app, "suite")).toEqual([[short(H1), true]]);
  expect(struck(app, "review")).toEqual([[short(H2), false]]);
  expect(states(app)).toEqual(["filled", "next", "filled", "hollow"]);
});

test("a catch-up after a fix strikes the suite, the round and the earlier merge", async () => {
  const app = await shown(delivery([merged(30, M), round(31, M), suite(32, H2), merged(33, H3)]));
  expect(struck(app, "suite")).toEqual([[short(H2), true]]);
  expect(struck(app, "review")).toEqual([[short(M), true]]);
  expect(struck(app, "caught")).toEqual([[short(M), true], [short(H3), false]]);
  expect(states(app)).toEqual(["filled", "next", "hollow", "hollow"]);
});

test("a request superseded by a later suite is struck and its stop hollow", async () => {
  const app = await shown(delivery([merged(30, M), requested(31, H1), suite(32, H2)]));
  expect(states(app)).toEqual(["filled", "filled", "next", "hollow"]);
  // A request that no longer stands at the current head is not offered as the open one.
  expect(app.querySelector("#line .mg-change-label")).toBe(null);
  expect(said(app, "rejoin")).toBe("Needs an approving round at the current head.");
});

test("what stands at the current head rings its stop and says what the rejoin still needs", async () => {
  const failed = await shown(delivery([merged(30, M), suite(31, M, "failed")]));
  expect(states(failed)).toEqual(["filled", "danger", "next", "hollow"]);
  expect(said(failed, "suite")).toBe(`failed in 20 minutes at ${short(M)}`);
  expect(said(failed, "rejoin")).toBe("Needs a passing suite at the current head and an approving round at it.");

  const changes = await shown(delivery([merged(30, M), suite(31, M), round(32, M, { [LENSES[0]]: "approve", [LENSES[1]]: "changes" })]));
  expect(states(changes)).toEqual(["filled", "filled", "warning", "next"]);
  expect(said(changes, "review")).toBe(`round 1 ${LENSES[1]} asks for changes, at ${short(M)}`);
  expect(said(changes, "rejoin")).toBe("Needs an approving round at the current head.");

  const over = await shown(delivery([merged(30, M), suite(31, M, "over-budget", { budgetSeconds: 1000 }), round(32, M)]));
  expect(states(over)).toEqual(["filled", "filled", "filled", "next"]);
  expect(said(over, "suite")).toBe(`over-budget in 20 minutes against a budget of 17 minutes at ${short(M)}`);
  expect(said(over, "rejoin")).toBe("Ready. A change request into main can open. The merge is the operator's.");

  const unreadable = await shown(delivery([merged(30, M), suite(31, M, "unreadable")]));
  expect(states(unreadable)).toEqual(["filled", "danger", "next", "hollow"]);
  expect(said(unreadable, "suite").startsWith("unreadable")).toBe(true);
  expect(said(unreadable, "rejoin")).toBe("Needs a passing suite at the current head and an approving round at it.");

  const ready = await shown(delivery([merged(30, M), suite(31, H1), round(32, H1), requested(33, H1)]));
  expect(states(ready)).toEqual(["filled", "filled", "filled", "filled"]);
  expect(said(ready, "rejoin")).toBe(`Ready. The change request https://github.com/acme/app/pull/7 is open at ${short(H1)}. The merge is the operator's.`);
  // Every step is in but it hasn't rejoined: the bar is on its change request, says what it waits on, and links it.
  expect(ready.querySelector("#line .mg-bar-label").textContent).toBe("Rejoin main · change request");
  expect(under(ready)).toBe(`Change request. Ready. The change request https://github.com/acme/app/pull/7 is open at ${short(H1)}. The merge is the operator's.`
    .split(" ").reduce((lines, word) => { const last = lines[lines.length - 1]; if (last && (last + " " + word).length > 34) lines.push(word); else lines[lines.length - 1] = last ? last + " " + word : word; return lines; }, [""])
    .slice(0, 3).join(" "));
  // With no forge configured it is named as text, as every change request on the page is; with one, it is linked.
  expect([ready.querySelector("#line a.mg-change"), ready.querySelector("#line .mg-change-label").textContent])
    .toEqual([null, "Change request https://github.com/acme/app/pull/7"]);
  const forge = { name: "GitHub", repository: "acme/app", pullUrl: "https://github.com/{repository}/pull/{number}",
    commitUrl: "https://github.com/{repository}/commit/{sha}" };
  const readyDoc = delivery([merged(30, M), suite(31, H1), round(32, H1), requested(33, H1)]);
  const [{ app: linked }] = await openPage(pageWithRuns(readyDoc, {}, { config: { ...CONFIG, forges: [forge] } }), { now: NOW, store: false });
  const link = linked.querySelector("#line a.mg-change");
  expect([link.getAttribute("href"), link.getAttribute("target"), link.getAttribute("rel"), link.textContent])
    .toEqual(["https://github.com/acme/app/pull/7", "_blank", "noopener noreferrer", "Change request #7"]);
  expect(link.getAttribute("aria-label")).toBe("Open the change request into main #7");
  // Only the step the bar is on reads now: a failed suite is "now", the review after it "later".
  expect([...failed.querySelectorAll("#line .mg-step")].map((step) => step.getAttribute("data-state"))).toEqual(["filled", "danger", "next", "hollow"]);

  const apart = await shown(delivery([merged(30, M), suite(31, H1), round(32, H2)]));
  expect(said(apart, "rejoin")).toBe("Needs a passing suite and an approving round at one head.");
  // Both at one head that a later request moved on from: what is missing is both, at the current head.
  const moved = await shown(delivery([merged(30, M), suite(31, H1), round(32, H1), requested(33, H2)]));
  expect(said(moved, "rejoin")).toBe("Needs a passing suite at the current head and an approving round at it.");
});

test("the pre-merge rejoin labels stack below the bar while a stopped tally stays above", async () => {
  const app = await shown(record({
    queue: [item("A", "stopped"), item("B", "queued")],
    finish: [{ id: "finish", text: "Finish the delivery", met: false }],
    meta: { trackerParent: KEY, baseHead: headOf("base"), integration: INTEGRATION },
  }));
  const line = app.querySelector("#line .line-merge");
  const tally = line.querySelector(".mg-tally");
  const bar = line.querySelector(".mg-step");
  const label = line.querySelector(".mg-bar-label");
  const next = line.querySelector(".mg-next");
  const status = line.querySelector(".mg-step-said");
  const y = (node) => Number(node.getAttribute("y"));
  expect(tally.textContent).toBe("0 of 2 landed· 1 stopped");
  expect(label.textContent).toBe("Rejoin main · main in");
  expect(y(tally) < y(bar)).toBe(true);
  expect(y(label) >= y(bar) + Number(bar.getAttribute("height")) + 12).toBe(true);
  expect(y(next) - y(label) >= 12).toBe(true);
  expect(y(status) - y(next) >= 12).toBe(true);
  expect(Number(line.getAttribute("height")) > y(status)).toBe(true);
});

test("a step with no fact yet says what will make it, and the bar's own status is the current step's", async () => {
  const app = await shown(delivery([]));
  expect(["caught", "suite", "review", "rejoin"].map((name) => said(app, name))).toEqual([
    "Not yet: the lead merges main in and records it.", "Not yet: the lead runs the full suite at the integration's head.",
    "Not yet: the integration review records its first round.",
    "Needs a passing suite at the current head and an approving round at it."]);
  expect(under(app)).toBe("Main in. Not yet: the lead merges main in and records it.");
  const suiteNext = await shown(delivery([merged(30, M)]));
  expect(under(suiteNext)).toBe("Suite. Not yet: the lead runs the full suite at the integration's head.");
  // The "Before it rejoins" table is gone: the bar holds what it said.
  expect(app.querySelector("#line .rejoin, #line .rejoin-title, #line .rj-row")).toBe(null);
  expect(app.textContent).not.toContain("Before it rejoins");
});

test("the journey's share counts the filled stops, gives back a superseded one, and is full after the landing", async () => {
  const finish = [{ id: "line", text: "The suite passed", met: true }];
  // Two pieces, one met finish line and four stops: 3 of 7 before any stop.
  near(share(await shown(delivery([], { finish }))), 3 / 7 * 100);
  near(share(await shown(delivery([merged(30, M), suite(31, M)], { finish }))), 5 / 7 * 100);
  near(share(await shown(delivery([merged(30, M), suite(31, M), round(32, H1)], { finish }))), 5 / 7 * 100);
  near(share(await shown(delivery([merged(30, M), rejoined(31)], { finish }))), 100);
  // A record without an integration keeps today's share.
  near(share(await shown(delivery([], { finish, integration: null }))), 100);
});

test("a round under the delivery's key on a record without an integration draws nothing of it", async () => {
  const app = await shown(delivery([round(30, M)], { integration: null }));
  expect(count(app)).toBe("All 2 stories are in. The delivery is closing.");
  expect(app.querySelector("#line .mg-step")).toBe(null);
  expect(app.querySelector("#line .rejoin")).toBe(null);
  expect(app.querySelector("#line .mg-target")).toBe(null);
  expect(drift(app)).toBe(null);
});

test("a delivery with a same-epic sibling draws the rejoin while it rejoins, and the epic's post once it closes", async () => {
  // A sibling as reconcile leaves it: read, with one story still open.
  const api = { name: "api", link: "https://views.example/d/" + "a".repeat(64), addedAt: "2026-10-30T10:00:00Z", lastOutcome: "read",
    lastAttemptAt: "2026-10-30T11:55:00Z", readAt: "2026-10-30T11:50:00Z", stories: [{ subject: "API-1", title: "api 1", stage: "building" }] };
  const withSibling = (facts) => {
    const doc = delivery(facts);
    doc.state.siblings = [api];
    return withAcross(doc);
  };
  const approved = Object.fromEntries(LENSES.map((lens) => [lens, "approve"]));
  const width = (app) => app.querySelector("#line .lines-track").style.getPropertyValue("--merge-width");
  for (const facts of [[merged(30, M)], [merged(30, M), suite(31, M), round(32, M, approved), requested(33, M), rejoined(34)]]) {
    const app = await shown(withSibling(facts));
    expect(app.querySelector("#line .lines-track").classList.contains("rejoining")).toBe(true);
    expect(steps(app).length).toBe(4);
    expect(width(app)).toBe(app.querySelector("#line .line-merge").getAttribute("width") + "px");
    expect([app.querySelector("#line .mg-epic"), app.querySelector("#line .mg-epic-post"), app.querySelector("#line .line.sibling")])
      .toEqual([null, null, null]);
    expect(app.querySelector("#line .line-merge").getAttribute("aria-label")).not.toContain("the epic");
  }
  const closed = await shown(withSibling([merged(30, M), suite(31, M), round(32, M, approved), requested(33, M), rejoined(34), [40, "delivery.closed", null]]));
  expect(closed.querySelector("#line .lines-track").classList.contains("rejoining")).toBe(false);
  expect(closed.querySelector("#line .mg-step")).toBe(null);
  expect(width(closed)).toBe(closed.querySelector("#line .line-merge").getAttribute("width") + "px");
  expect(closed.querySelector("#line .mg-epic-post") !== null).toBe(true);
  expect(closed.querySelectorAll("#line .line.sibling").length).toBe(1);
});

// A suite's start, as lead-suite journals it: its head, when it began and, from the last finished run under the same
// budget, how long it usually takes. NOW is minute 360, so a start at minute 326 has run 34 minutes.
const started = (at, head, extra = {}) => [at, "integration.suite.started", KEY,
  { data: { head, startedAt: minute(at), expectedSeconds: 31 * 60, budgetSeconds: 29 * 60, ...extra } }];
const label = (app) => app.querySelector("#line .mg-bar-label").textContent;
const box = (node) => ["x", "width"].map((name) => Number(node.getAttribute(name)));
const usualAt = (app) => Number(app.querySelector("#line .mg-suite-usual").getAttribute("d").match(/^M([\d.]+)/)[1]);
const filledTo = (app) => Number(app.querySelector("#line #mg-suite-clip rect").getAttribute("width"));

test("a suite running at the integration's head draws its step wide and striped, with a tick at its usual time", async () => {
  const app = await shown(delivery([merged(30, M), started(326, M)]));
  expect(label(app)).toBe("Rejoin main · suite running");
  expect(under(app)).toBe(`The full suite is running at ${short(M)}. 34 min, about 31 usual, so 3 over.`);
  // Nothing else is drawn as next while the suite runs.
  expect(states(app)).toEqual(["filled", "running", "hollow", "hollow"]);
  expect(said(app, "suite")).toBe(`running at ${short(M)} for 34 min, about 31 usual, so 3 over`);
  const [suiteX, suiteWidth] = box(segment(app, "suite"));
  const [, caughtWidth] = box(segment(app, "caught"));
  // As the study draws it: the suite takes 104 of the 236 the four steps share, the other three 44 each.
  near(suiteWidth / (suiteWidth + 3 * caughtWidth), 104 / 236);
  expect(app.querySelector("#line .mg-suite-run .mg-stripes .mg-stripe") !== null).toBe(true);
  expect(app.querySelector("#line .mg-suite-run").getAttribute("aria-hidden")).toBe("true");
  // Past its usual time the stripe fills the step, and the tick sits where 31 of 34 minutes falls.
  near(filledTo(app), suiteWidth);
  near(usualAt(app), suiteX + suiteWidth * 31 / 34);
  // The four steps still add up to the bar.
  const last = box(segment(app, "rejoin"));
  near(last[0] + last[1] - box(segment(app, "caught"))[0], 140);
});

test("before its usual time the stripe fills the step as the run nears it, and the sentence names no overrun", async () => {
  const early = await shown(delivery([merged(30, M), started(350, M)]));
  expect(under(early)).toBe(`The full suite is running at ${short(M)}. 10 min, about 31 usual.`);
  const [x, width] = box(segment(early, "suite"));
  near(filledTo(early), width * 10 / 31);
  near(usualAt(early), x + width);
  // Within a minute of the usual time nothing is over yet.
  expect(under(await shown(delivery([merged(30, M), started(329, M)])))).toBe(`The full suite is running at ${short(M)}. 31 min, about 31 usual.`);
  // With no earlier run to go by, it says how long it has run, and draws no tick.
  const first = await shown(delivery([merged(30, M), started(326, M, { expectedSeconds: undefined })]));
  expect(under(first)).toBe(`The full suite is running at ${short(M)}. 34 min.`);
  expect(first.querySelector("#line .mg-suite-usual")).toBe(null);
  near(filledTo(first), box(segment(first, "suite"))[1]);
});

test("a timed suite's finish draws passed solid, over its budget with a cap, and failed in the setback colour", async () => {
  const passed = await shown(delivery([merged(30, M), started(326, M), suite(355, M)]));
  expect(states(passed)).toEqual(["filled", "filled", "next", "hollow"]);
  expect(label(passed)).toBe("Rejoin main · review");
  expect(passed.querySelector("#line .mg-suite-run, #line .mg-suite-usual, #line .mg-suite-over")).toBe(null);
  expect(box(segment(passed, "suite"))[1] > 2 * box(segment(passed, "caught"))[1]).toBe(true);
  const over = await shown(delivery([merged(30, M), started(326, M), suite(355, M, "over-budget", { budgetSeconds: 29 * 60 })]));
  expect(states(over)).toEqual(["filled", "filled", "next", "hollow"]);
  const [x, width] = box(segment(over, "suite"));
  const cap = box(over.querySelector("#line .mg-suite-over"));
  near(cap[0] + cap[1], x + width);
  near(cap[1], width * 10 / 104);
  const failed = await shown(delivery([merged(30, M), started(326, M), suite(355, M, "failed")]));
  expect(states(failed)).toEqual(["filled", "danger", "next", "hollow"]);
  expect(failed.querySelector("#line .mg-suite-run, #line .mg-suite-over")).toBe(null);
  // A suite with no start keeps the even bar, and an untimed run over its budget draws no cap.
  // Once rejoined the bar is done, and draws its four steps even, whatever its last suite was.
  const approved = Object.fromEntries(LENSES.map((lens) => [lens, "approve"]));
  const done = await shown(delivery([merged(30, M), started(326, M), suite(355, M), round(356, M, approved), requested(357, M), rejoined(358)]));
  expect(new Set(["caught", "suite", "review", "rejoin"].map((name) => box(segment(done, name))[1])).size).toBe(1);
  const untimed = await shown(delivery([merged(30, M), suite(355, M, "over-budget", { budgetSeconds: 29 * 60 })]));
  expect(box(segment(untimed, "suite"))[1]).toBe(box(segment(untimed, "caught"))[1]);
  expect(untimed.querySelector("#line .mg-suite-over")).toBe(null);
});

test("a later start or finish supersedes an unfinished start, and a newer head leaves it behind", async () => {
  const again = await shown(delivery([merged(30, M), started(300, M), merged(320, H1), started(326, H1)]));
  expect(under(again)).toBe(`The full suite is running at ${short(H1)}. 34 min, about 31 usual, so 3 over.`);
  const finished = await shown(delivery([merged(30, M), started(326, M), suite(340, M)]));
  expect(finished.querySelector("#line .mg-suite-run")).toBe(null);
  // The target merged in again while the suite ran: that run is of a head the integration moved on from.
  const movedOn = await shown(delivery([merged(30, M), started(326, M), merged(340, H1)]));
  expect(states(movedOn)).toEqual(["filled", "next", "hollow", "hollow"]);
  expect(label(movedOn)).toBe("Rejoin main · suite");
  expect(box(segment(movedOn, "suite"))[1]).toBe(box(segment(movedOn, "caught"))[1]);
  // A finish at another head than the start's draws no timed step.
  const elsewhere = await shown(delivery([merged(30, M), started(326, M), suite(340, H1)]));
  expect(box(segment(elsewhere, "suite"))[1]).toBe(box(segment(elsewhere, "caught"))[1]);
});

test("the running stripe stands still under reduced motion", () => {
  const css = readFileSync(path.join(ROOT, "skills", "delivery-views", "assets", "line-map.css"), "utf8");
  expect(css).toContain("@media (prefers-reduced-motion: reduce) { .mg-stripes { animation: none; } }");
  expect(css).toContain(".mg-stripes { animation: mg-crawl 1.2s linear infinite; }");
});

test("a failed suite's step names the checks that failed, from integration.suite's checks alone", async () => {
  const named = await shown(delivery([merged(30, M), suite(31, M, "failed", { checks: ["web", "api"] })]));
  expect(count(named)).toBe(`The full suite failed at ${short(M)}: web and api failed. The lead is fixing it.`);
  const one = await shown(delivery([merged(30, M), suite(31, M, "failed", { checks: ["web"] })]));
  expect(count(one)).toBe(`The full suite failed at ${short(M)}: web failed. The lead is fixing it.`);
  // A failure that names no check reads as it always has.
  const plain = await shown(delivery([merged(30, M), suite(31, M, "failed")]));
  expect(count(plain)).toBe(`The full suite failed at ${short(M)}. The lead is fixing it.`);
});

// Now's marks for the rejoin, each [label, state], and the integration suite drawn under them.
const nowMarks = (app) => [...app.querySelectorAll("#now .now-mark")].map((mark) => [mark.querySelector(".now-mark-label").textContent, mark.getAttribute("data-state")]);
const nowRun = (app) => app.querySelector("#now .now-runs .now-run");
const approvedBy = () => Object.fromEntries(LENSES.map((lens) => [lens, "approve"]));

test("a suite running at the integration's head is Now's live Suite mark, with its clock, naming its head and what follows", async () => {
  const app = await shown(delivery([merged(30, M), started(326, M)]));
  expect(count(app)).toBe(`All 2 stories are in. The full suite is running at ${short(M)}: 34 min, about 31 usual, so 3 over. The integration review runs once it passes.`);
  expect(nowMarks(app)).toEqual([["Suite · 34 of ~31 min", "live"], ["Review", "todo"], ["Merge", "todo"], ["Landed", "todo"]]);
  // With no earlier run to go by, the mark says how long it has run.
  const first = await shown(delivery([merged(30, M), started(326, M, { expectedSeconds: undefined })]));
  expect(nowMarks(first)[0]).toEqual(["Suite · 34 min", "live"]);
  expect(count(first)).toBe(`All 2 stories are in. The full suite is running at ${short(M)}: 34 min. The integration review runs once it passes.`);
});

test("a suite running after an approving round at the same head is live, and no change request is said to come next", async () => {
  // The close-out this mends: an approved round at the head, then the lead's suite started there.
  const app = await shown(delivery([merged(30, M), round(31, M, approvedBy()), started(326, M)]));
  expect(nowMarks(app)[0]).toEqual(["Suite · 34 of ~31 min", "live"]);
  expect(count(app)).toBe(`All 2 stories are in. The full suite is running at ${short(M)}: 34 min, about 31 usual, so 3 over. The lead opens the change request once it passes.`);
  // A failed run at an earlier head, then a start at the current one: live, not done.
  const again = await shown(delivery([merged(30, M), suite(31, M, "failed"), merged(40, H1), started(326, H1)]));
  expect(nowMarks(again)[0]).toEqual(["Suite · 34 of ~31 min", "live"]);
  expect(count(again)).toContain(`The full suite is running at ${short(H1)}`);
});

test("a failed finish stops the Suite mark until a later run passes, whatever a round says, and no change request comes next", async () => {
  const stopped = [
    delivery([merged(30, M), suite(31, M, "failed")]),
    delivery([merged(30, M), suite(31, M, "failed"), round(32, M, approvedBy())]),
    delivery([merged(30, M), suite(31, M, "failed"), round(32, H1, approvedBy())]),
    delivery([merged(30, M), started(326, M), suite(355, M, "failed", { stopped: true })]),
  ];
  for (const document of stopped) {
    const app = await shown(document);
    expect(nowMarks(app)).toEqual([["Suite", "stop"], ["Review", "todo"], ["Merge", "todo"], ["Landed", "todo"]]);
    expect(count(app)).toBe(`The full suite failed at ${short(M)}. The lead is fixing it.`);
    expect(app.querySelector("#now").textContent).not.toMatch(/change request/);
    expect(nowRun(app)).toBe(null);
  }
  // A later run at the head that passes lets the round's word stand again.
  const passed = await shown(delivery([merged(30, M), suite(31, M, "failed"), suite(33, H1), round(34, H1, approvedBy())]));
  expect(nowMarks(passed).slice(0, 2)).toEqual([["Suite", "done"], ["Review", "done"]]);
  expect(count(passed)).toBe("The review approved. The lead opens the change request next.");
  expect(passed.querySelector("#now .now-runs")).toBe(null);
});

test("the running suite's row draws its head, a clock against the usual time and a bar with the budget marked", async () => {
  const app = await shown(delivery([merged(30, M), started(350, M)]));
  const row = nowRun(app);
  expect(row.querySelector(".ck-run-name").textContent).toBe(`Suite at ${short(M)}`);
  expect(row.querySelector(".ck-run-time").textContent).toBe("10m 00s / ~31m 00s");
  expect(row.querySelector(".sr").textContent).toBe(`Running the full suite at ${short(M)}, which usually takes about 31 minutes`);
  expect(app.querySelector("#now .now-runs").getAttribute("aria-live")).toBe("polite");
  expect(row.classList.contains("over-budget")).toBe(false);
  // The bar spans the usual 31 minutes: 10 filled, the 29-minute budget marked.
  near(parseFloat(row.querySelector(".now-run-fill").style.width), 10 / 31 * 100);
  near(parseFloat(row.querySelector(".now-run-budget").style.left), 29 / 31 * 100);
  expect(row.querySelector(".now-run-bar").getAttribute("aria-hidden")).toBe("true");
  // Past its usual time but inside its budget, it is taking longer than usual, in the wait colour, not over budget.
  const long = nowRun(await shown(delivery([merged(30, M), started(350, M, { expectedSeconds: 5 * 60, budgetSeconds: 60 * 60 })])));
  expect([long.classList.contains("over"), long.classList.contains("over-budget")]).toEqual([true, false]);
  expect(long.querySelector(".sr").textContent).toBe(`Running the full suite at ${short(M)}, which usually takes about 5 minutes, and it is taking longer than usual`);
  near(parseFloat(long.querySelector(".now-run-fill").style.width), 10 / 60 * 100);
  // A start that names no startedAt is timed from the entry's own time.
  const untimed = nowRun(await shown(delivery([merged(30, M), started(350, M, { startedAt: undefined })])));
  expect(untimed.querySelector(".ck-run-time b").textContent).toBe("10m 00s");
  // With neither a usual time nor a budget there is nothing to measure against, and no bar.
  const bare = nowRun(await shown(delivery([merged(30, M), started(350, M, { expectedSeconds: undefined, budgetSeconds: undefined })])));
  expect([bare.querySelector(".now-run-bar"), bare.querySelector(".ck-run-time").textContent]).toEqual([null, "10m 00s"]);
});

test("a run past its budget draws the over-budget state and says so once, as its clock ticks each second", async () => {
  const over = nowRun(await shown(delivery([merged(30, M), started(326, M)])));
  expect(over.classList.contains("over-budget")).toBe(true);
  expect(over.querySelector(".sr").textContent).toBe(`Running the full suite at ${short(M)}, which usually takes about 31 minutes, and it is over its budget of 29 minutes`);
  near(parseFloat(over.querySelector(".now-run-budget").style.left), 29 / 34 * 100);
  // Ticking: the clock moves each second, and the sentence changes only when the run passes its usual time or budget, the
  // page's own redraws included.
  const page = pageWithRuns(delivery([merged(30, M), started(350, M)]), {}, { config: CONFIG });
  const heard = [];
  const at = (when) => [{ run: (window) => { window.Date.now = () => Date.parse(when); } }, { tick: true },
    { run: (window) => heard.push([window.document.querySelector("#now .now-run .ck-run-time b").textContent,
      window.document.querySelector("#now .now-run .sr").textContent, window.document.querySelector("#now .now-run").className]) }];
  await openPage(page, { now: NOW, store: false, steps: [...at("2026-10-30T12:00:01Z"), ...at("2026-10-30T12:19:30Z"), ...at("2026-10-30T12:19:31Z"),
    ...at("2026-10-30T12:21:30Z")] });
  const said = heard.map(([, sentence]) => sentence);
  expect(heard.map(([clock]) => clock)).toEqual(["10m 01s", "29m 30s", "29m 31s", "31m 30s"]);
  expect(said[0]).toBe(`Running the full suite at ${short(M)}, which usually takes about 31 minutes`);
  // Past the 29-minute budget at 29m 30s: said once, and later seconds and minutes leave the sentence as it was.
  expect(said[1]).toBe(`Running the full suite at ${short(M)}, which usually takes about 31 minutes, and it is over its budget of 29 minutes`);
  expect(said[2]).toBe(said[1]);
  expect(said[3]).toBe(said[1]);
  expect(heard.map(([, , className]) => className.includes("over-budget"))).toEqual([false, true, true, true]);
});

test("the last finished run shows as one line: result, tests failed of tests run, duration, any overrun and its log", async () => {
  const failed = suite(31, M, "failed", { seconds: 1500, budgetSeconds: 1200, totals: { ran: 1204, failed: 3 }, log: "https://ci.example/runs/1/log" });
  const running = await shown(delivery([merged(30, M), failed, merged(40, H1), started(326, H1)]));
  const line = running.querySelector("#now .now-runs .now-last");
  expect(line.textContent).toBe(`Last run at ${short(M)}: failed · 3 of 1204 tests failed · 25 min · 5 min over budget · log`);
  expect(line.querySelector("a").getAttribute("href")).toBe("https://ci.example/runs/1/log");
  // The run row comes first, then the last run.
  expect([...running.querySelector("#now .now-runs").children].map((node) => node.className)).toEqual(["ck-run now-run over over-budget", "now-last"]);
  // Stopped on that failure, the row is gone and the line stays; a record that names no tests or log says what it has.
  const stopped = await shown(delivery([merged(30, M), suite(31, M, "failed")]));
  expect(stopped.querySelector("#now .now-runs").textContent).toBe(`Last run at ${short(M)}: failed · 20 min`);
  // The first run of the step has no last run to show.
  expect((await shown(delivery([merged(30, M), started(326, M)]))).querySelector("#now .now-last")).toBe(null);
  // A log on the lead's machine is named as it is, to open there, and links nowhere.
  const local = await shown(delivery([merged(30, M), suite(31, M, "failed", { log: "/tmp/suite.log" })]));
  const named = local.querySelector("#now .now-last");
  expect([named.querySelector("a"), named.querySelector("code").textContent]).toEqual([null, "/tmp/suite.log"]);
  expect(named.textContent).toBe(`Last run at ${short(M)}: failed · 20 min · /tmp/suite.log`);
  // A run stopped part way says so, not that it failed.
  const halted = await shown(delivery([merged(30, M), started(326, M), suite(355, M, "failed", { stopped: true })]));
  expect(halted.querySelector("#now .now-last").textContent).toBe(`Last run at ${short(M)}: stopped · 20 min`);
  // An over-budget run awaiting the call to accept it keeps its line under the marks, with no run row.
  const over = await shown(delivery([merged(30, M), suite(31, M, "over-budget", { seconds: 1800, budgetSeconds: 1740 })]));
  expect([over.querySelector("#now .now-runs .now-last").textContent, over.querySelector("#now .now-run")])
    .toEqual([`Last run at ${short(M)}: passed over budget · 30 min · 1 min over budget`, null]);
});

// A running suite's progress record, as lead-suite's fullHealth keeps it beside the record and render.py embeds it.
const progress = (head, extra = {}) => ({ version: "suite-progress/1", commit: head, units: { done: 2, total: 3 }, passed: 41, final: false,
  found: { failures: [{ id: "tests.test_web.Sum.test_negative", message: "AssertionError: -2 != 2", log: "/state/suite-progress.json.logs/0002-tests.test_web.Sum.log" }],
    totals: { ran: 42, failed: 1, skipped: 0 } }, ...extra });
async function withProgress(document, record) {
  const page = pageWithRuns(document, {}, { config: CONFIG })
    .replace("<script>\n", `<script type="application/json" id="delivery-suite">${JSON.stringify(record)}</script>\n<script>\n`);
  const [first] = await openPage(page, { now: NOW, store: false });
  return first.app;
}

test("the running suite's row draws its progress: units done of all, tests passed and failed, and each failure as it lands", async () => {
  const app = await withProgress(delivery([merged(30, M), started(350, M)]), progress(M));
  const box = app.querySelector("#now .now-runs .now-progress");
  expect(box.querySelector(".now-progress-counts").textContent).toBe("2 of 3 units · 41 tests passed · 1 failed");
  expect(box.classList.contains("failing")).toBe(true);
  const [row] = box.querySelectorAll(".now-failures li");
  expect(row.textContent).toBe("tests.test_web.Sum.test_negative AssertionError: -2 != 2 · /state/suite-progress.json.logs/0002-tests.test_web.Sum.log");
  expect(row.querySelector(".now-failure-id").textContent).toBe("tests.test_web.Sum.test_negative");
  // A log on the lead's machine is named, to open there; one the renderer can reach is a link.
  expect(row.querySelector("a")).toBe(null);
  const linked = await withProgress(delivery([merged(30, M), started(350, M)]),
    progress(M, { found: { failures: [{ id: "a.b", message: "boom", log: "https://ci.example/units/2" }], totals: { ran: 3, failed: 1 }, more: 0 } }));
  expect(linked.querySelector("#now .now-failures a").getAttribute("href")).toBe("https://ci.example/units/2");
  // It sits under the run row, inside the live region, before the last run.
  expect([...app.querySelector("#now .now-runs").children].map((node) => node.className)).toEqual(["ck-run now-run", "now-progress failing"]);
  // Before any unit has finished, the counts say so, and nothing is listed.
  const early = await withProgress(delivery([merged(30, M), started(350, M)]),
    progress(M, { units: { done: 0, total: 3 }, passed: 0, found: { failures: [], totals: { ran: 0, failed: 0, skipped: 0 } } }));
  expect(early.querySelector("#now .now-progress").textContent).toBe("0 of 3 units · 0 tests passed · 0 failed");
  expect(early.querySelector("#now .now-progress").classList.contains("failing")).toBe(false);
  // Failures past the listed ones are counted.
  const many = await withProgress(delivery([merged(30, M), started(350, M)]),
    progress(M, { found: { failures: [{ id: "a.b", message: "boom" }], more: 4, totals: { ran: 9, failed: 5 } } }));
  expect([...many.querySelectorAll("#now .now-failures li")].map((li) => li.textContent)).toEqual(["a.b boom", "and 4 more"]);
  expect(many.querySelector("#now .now-progress-counts").textContent).toBe("2 of 3 units · 41 tests passed · 5 failed");
});

test("a progress record is read only while it is the running suite's: another commit, a final record or no run draw nothing", async () => {
  const running = delivery([merged(30, M), started(350, M)]);
  for (const record of [progress(H1), progress(M, { final: true }), progress(M, { final: true, stopped: true }),
    progress(M, { version: "suite-progress/2" }), { commit: M }, "not a record",
    // As lead-suite starts it, before the suite writes any counts, or under a fullHealth that writes none.
    { version: "suite-progress/1", commit: M, final: false }]) {
    const app = await withProgress(running, record);
    expect(app.querySelector("#now .now-progress")).toBe(null);
    expect(nowRun(app)).not.toBe(null);
  }
  // A run that has ended, stopped part way, leaves its record unread: no run row, no progress.
  const halted = await withProgress(delivery([merged(30, M), started(326, M), suite(355, M, "failed", { stopped: true })]), progress(M));
  expect([halted.querySelector("#now .now-progress"), nowRun(halted)]).toEqual([null, null]);
});

test("an open page takes each new progress record from the refresh that follows a push, so each failure shows as it lands", async () => {
  const running = delivery([merged(30, M), started(350, M)]);
  const withSuite = (record) => served(pageWithRuns(running, {}, { config: CONFIG }))
    .replace("<script>\n", `<script type="application/json" id="delivery-suite">${JSON.stringify(record)}</script>\n<script>\n`);
  const before = progress(M, { units: { done: 1, total: 3 }, passed: 20, found: { failures: [], totals: { ran: 20, failed: 0, skipped: 0 } } });
  const shown = await openPage(withSuite(before), { now: NOW, store: undefined, server: { document: running }, rendered: withSuite(progress(M)),
    quicker: 1, steps: [{ wait: 20 }, { event: running }, { runs: '{"generation": 1}' }, { asked: 1 }, { wait: 30 }] });
  // As the page opened: one unit done, nothing failed yet.
  expect(shown[0].app.querySelector("#now .now-progress-counts").textContent).toBe("1 of 3 units · 20 tests passed · 0 failed");
  const opened = shown.at(-1);
  expect(opened.app.querySelector("#now .now-progress-counts").textContent).toBe("2 of 3 units · 41 tests passed · 1 failed");
  expect([...opened.app.querySelectorAll("#now .now-failures .now-failure-id")].map((node) => node.textContent)).toEqual(["tests.test_web.Sum.test_negative"]);
});

test("a suite whose only failures were known flakes reads as passed, holds no rejoin, and its time is the usual one next", async () => {
  const flakes = [{ id: "tests.test_flaky.Case.test_a", ref: "FLAKE-1" }];
  const flaky = await shown(delivery([merged(30, M), suite(31, M, "flaky", { flakes }), round(32, M, approvedBy())]));
  expect(states(flaky)).toEqual(["filled", "filled", "filled", "next"]);
  expect(said(flaky, "suite")).toBe(`failed only on known flakes in 20 minutes at ${short(M)}`);
  expect(said(flaky, "rejoin")).toBe("Ready. A change request into main can open. The merge is the operator's.");
  expect(nowMarks(flaky).slice(0, 2)).toEqual([["Suite", "done"], ["Review", "done"]]);
  // Before the review, Now says the suite went on past its known flakes, never that it failed.
  const next = await shown(delivery([merged(30, M), suite(31, M, "flaky", { flakes })]));
  expect(count(next)).toBe("The full suite failed only on known flakes, which need no rerun. The integration review runs next.");
  expect(states(next)).toEqual(["filled", "filled", "next", "hollow"]);
  // The next run's start carries the flaky run's time as its usual one, which its clock is drawn against.
  const running = await shown(delivery([merged(30, M), suite(31, M, "flaky", { flakes }), started(326, M, { expectedSeconds: 1200 })]));
  expect(running.querySelector("#line .mg-suite-usual")).not.toBe(null);
});

test("with a sibling's part still open, Now says the rejoin's own sentence until the step lands, and the sibling's rest only once the delivery closes", async () => {
  // The state wrapper's words for this repository's part done, then what the siblings still hold.
  const across = { partDone: ["This repository's part is done.", "web still holds 2 pieces."] };
  const withSibling = (steps) => ({ ...delivery(steps), across });
  const acrossOf = (app) => app.querySelector("#now .say-across")?.textContent ?? null;
  const pending = await shown(withSibling([merged(30, M)]));
  expect([count(pending), acrossOf(pending)]).toEqual(["All 2 stories are in. The full suite runs next.", null]);
  const rejoinedOpen = await shown(withSibling([merged(30, M), suite(31, M), round(32, M), requested(33, M), rejoined(34)]));
  expect([count(rejoinedOpen), acrossOf(rejoinedOpen)]).toEqual(["The change request is in main. The delivery is closing.", null]);
  // Closed, the rejoin's own delivery says more than "this part is done": the sibling's rest sits under it.
  const closed = await shown(withSibling([merged(30, M), suite(31, M), round(32, M), requested(33, M), rejoined(34), [35, "delivery.closed", null]]));
  expect([count(closed), acrossOf(closed)]).toEqual(["Delivered Oct 30: 2 stories into main.", "web still holds 2 pieces."]);
});

/** A delivery of `count` landed stories rejoining its target: enough stories move the ticks, and the bar after them. */
function many(count, steps) {
  const subjects = Array.from({ length: count }, (_, index) => `S${index + 1}`);
  const entries = journal([...subjects.flatMap((subject, index) => landed(subject, 10 + index * 3)), ...steps]);
  entries.forEach((entry) => { if (entry.subject === KEY) entry.lane = null; });
  return record({ queue: subjects.map((subject) => item(subject, "merged")), journal: entries,
    meta: { trackerParent: KEY, baseHead: headOf("base"), integration: INTEGRATION } });
}

test("the rejoin's finish post stands just past its last step stop, wherever the ticks end", async () => {
  const later = (at) => [merged(at, M), suite(at + 1, M), round(at + 2, M), requested(at + 3, M)];
  const gaps = [];
  for (const document of [delivery([]), delivery([merged(30, M)]), delivery(later(30)), many(30, [merged(200, M)]), many(30, later(200))]) {
    const app = await shown(document);
    const post = Number(/^M([\d.]+) /.exec(app.querySelector("#line .mg-post").getAttribute("d"))[1]);
    const ends = [...app.querySelectorAll("#line .mg-step")].map((stop) => Number(stop.getAttribute("x")) + Number(stop.getAttribute("width")));
    expect(ends.length).toBe(4);
    expect(post > Math.max(...ends)).toBe(true);
    gaps.push(post - Math.max(...ends));
  }
  // The post follows the bar: the same short gap after the last stop, however far the longer delivery's ticks run.
  expect(new Set(gaps).size).toBe(1);
  expect(gaps[0] < 100).toBe(true);
});
