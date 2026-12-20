// The line map's behaviour, ported from the suite of the TypeScript page it was taken from.
process.env.TZ = "UTC";

import { spawnSync } from "node:child_process";
import { readFileSync, rmSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";

import { CORPUS, RENDER, REPLAYED_RUNS, ROOT, block, embedded, expect, openPage, pageWithRuns, readJson, renderIn, repository, runSync, served, summarize, told } from "./support.mjs";
import { FIX, readings, reportView } from "./round-reports.mjs";

const SOURCE = path.join(CORPUS, "source");
const NOW = Date.parse("2026-10-22T05:10:00Z");

/** The configuration the suite renders under: one tracker, one forge, the replayed runs and two named lenses. */
export const CONFIG = {
  spec: "delivery-views-config/1",
  tracker: { name: "Tracker", issueUrl: "https://tracker.example/issue/{key}", keyPattern: "^PAY-[0-9]+$" },
  forges: [{ name: "GitHub", repository: "acme/shop", pullUrl: "https://github.com/{repository}/pull/{number}", commitUrl: "https://github.com/{repository}/commit/{sha}" }],
  runs: REPLAYED_RUNS,
  lenses: { "lens.outcome-correctness": { name: "Correctness" }, "lens.adversarial-testing": { name: "Testing" } },
};

/** The line map for a document and run summaries, under the suite's configuration unless another is given. */
function render(document, runs = {}, options = {}) {
  return pageWithRuns(document, runs, { config: CONFIG, ...options });
}

// Each reviewer chip on the round card as [its name, the verdict it states only where it differs from the round's].
function reviewers(scope) {
  return [...scope.querySelectorAll(".run-card .run-lens")].map((lens) => [lens.querySelector(".run-lens-name")?.textContent,
    lens.querySelector(".run-lens-verdict")?.textContent ?? null]);
}
const HOSTILE = "</script><img src=x onerror=alert(1)> <b>bold</b> next line & \"quoted\" </script x </SCRIPT/ <!--<script>";

/** The fixture record as the render wrapper hands it to a renderer. */
function fixtureDocument() {
  const state = readJson(path.join(SOURCE, "state.json"));
  const journal = readFileSync(path.join(SOURCE, "journal.jsonl"), "utf8").trim().split("\n").map((line) => JSON.parse(line));
  return {
    state,
    journal,
    status: {
      source: "derived",
      text: "Checking Retry card payments once on a dropped connection, 3 of 6 checks done · last landed PAY-2358 at 2026-10-22T04:26:00Z · blocked: backend (waiting on the dev backend lease) · stopped: PAY-2360 · next: PAY-2363",
    },
    focus: {},
    stats: {
      "PAY-2358": { rounds: 2, roundsSource: "reported", waitSeconds: 120, checkToMergeSeconds: 840, totalSeconds: 4860, outcome: "merged" },
      "PAY-2361": { rounds: 3, roundsSource: "reported", waitSeconds: 60 },
    },
    estimates: { "PAY-2363": { position: 1, expectedStart: "2026-10-22T05:19:22Z" } },
  };
}

/**
 * The page run as a browser would, with the clock fixed and, when the scenario gives one, a fake live store in
 * place; each snapshot is { app, text, focused, source }.
 */
function open(document, scenario = {}, page = render(document)) {
  return openPage(page, { now: new Date(NOW).toISOString(), store: false, ...scenario });
}

test("opts in to the live server and loads nothing but its three faces", async () => {
  const page = render(fixtureDocument());
  const head = page.slice(0, page.indexOf("</head>"));
  expect(head).toContain('<meta name="delivery-state-live">');
  expect(page.indexOf('<meta name="delivery-state-live">')).toBeLessThan(page.indexOf("<script"));
  // A url() names a part of the page itself, such as the gradient a checked stop's stream is drawn with, never an address.
  expect(page).not.toMatch(/\ssrc=|@import|url\((?!#)/);
  const hrefs = page.match(/\shref="[^"]*"/g);
  expect(hrefs).toHaveLength(1);
  expect(hrefs[0]).toMatch(/^ href="https:\/\/fonts\.googleapis\.com\/css2\?/);
  // The only other addresses are the links the renderer worked out from the configuration, for ticket ids, change
  // requests and commits such as the base head, each the configured tracker's or forge's template filled in.
  const links = block(page, "delivery-links");
  const linked = [...Object.values(links.issues), ...Object.values(links.changes).map((change) => change.href), ...Object.values(links.commits)];
  expect(linked.length).toBeGreaterThan(10);
  expect(Object.keys(links.commits)).toContain(fixtureDocument().state.meta.baseHead);
  expect(linked.every((href) => /^https:\/\/(tracker\.example\/issue\/PAY-[0-9]+|github\.com\/acme\/shop\/(pull\/[0-9]+|commit\/[0-9a-f]{40}))$/.test(href))).toBe(true);
  const addresses = [...new Set(page.match(/https:\/\/[a-z.]+\/[^"\s]*/g))];
  expect(addresses.filter((address) => !address.startsWith("https://fonts.googleapis.com/css2?")).sort())
    .toEqual([...new Set(linked)].sort());
});

test("draws the run as a line map, chapter by chapter", async () => {
  const [{ app }] = await open(fixtureDocument());
  const chapter = (id) => app.querySelector(`#${id}`);
  expect([...app.querySelectorAll(".rail a")].map((link) => link.getAttribute("aria-label"))).toEqual(
    ["Now", "The line", "Who", "What's left", "What happened", "Parked"]);

  // Now: how far the run has got, what is being checked, and what needs attention.
  const now = chapter("now");
  expect(now.querySelector("h1.title")?.textContent).toBe("Checkout resilience");
  // The tracker item the delivery is listed under opens in the tracker.
  expect(now.querySelector(".kicker a")?.getAttribute("href")).toBe("https://tracker.example/issue/PAY-2354");
  // Now leads with where it stands: the stories in, and the one being checked, linked to its ticket.
  expect(now.querySelector(".now-sentence")?.textContent).toBe("1 of 8 stories are in. PAY-2361 is being checked.");
  expect(now.querySelector(".now-sentence a")?.getAttribute("href")).toBe("https://tracker.example/issue/PAY-2361");
  // What landed last is the chapter's second fact, after the stories landed: its title, then its ticket, its pull request and how long ago.
  expect(now.querySelector(".facts > .fact:nth-child(2)")?.textContent).toBe("Last landedHold the cart through a payment redirectPAY-2358 · #1101 · 44 minutes ago");
  const checking = now.querySelector(".checking").textContent;
  expect(now.querySelector(".checking .ck-h-words")?.textContent).toBe("Checking · PAY-2361");
  expect(checking).toContain("Retry card payments once on a dropped connection");
  // Up to twelve checks read in groups: the running one in its own row, then those waiting, then those completed.
  expect(now.querySelector(".ck-run .sr")?.textContent).toContain("Running storefront build");
  expect([...now.querySelectorAll(".ck-step")].map((step) => step.className.replace("ck-step ", ""))).toEqual(
    ["pending", "pending", "passed", "passed", "reused"]);
  expect(checking).toContain("Running storefront build · 2m 30s of about 4m");
  expect(checking).not.toContain("longer than usual");
  expect(now.querySelector(".checking .ck-count")?.textContent).toBe("3/6");
  expect(now.querySelector(".checking .ck-chosen > summary")?.textContent).toBe("3 done, 2 waiting · started 6m ago");
  expect(checking).toContain("Up next: Keep the order number on the receipt page · Record the payment provider's reference");
  // A stopped piece, a blocked lane, a source's report and a silent source reach the supervisor's "Needs you", which this
  // record has none of: the page draws no list of its own.
  expect(now.querySelector(".attention, .needs-you")).toBeNull();
  expect(now.querySelector(".since")?.textContent).toBe("Saved viewUpdated just nowbase aaaaaaa");

  // The line: one row per lane, a stop per piece, drawn by where the piece stands.
  const line = chapter("line");
  expect([...line.querySelectorAll(".line .name b")].map((name) => name.textContent)).toEqual(
    ["Payments", "Storefront", "Backend", "Not yet assigned"]);
  // An open piece keeps its stop; the landed one folds into its row's bar, and every piece is a tick on the main line.
  const stops = Object.fromEntries([...line.querySelectorAll(".stop-btn")].map((stop) => [stop.getAttribute("data-subject"), stop.className.replace("stop-btn ", "").trim()]));
  expect(stops).toEqual({
    "PAY-2361": "now", "PAY-2360": "held", "PAY-2362": "now", "PAY-2364": "active",
    "PAY-2363": "ready", "PAY-2365": "active", "PAY-2366": "later",
  });
  expect([...line.querySelectorAll(".seg.fold")].map((fold) => fold.textContent)).toEqual(["1 in"]);
  const ticks = Object.fromEntries([...line.querySelectorAll(".mg-tick")].map((tick) => [tick.getAttribute("data-subject"), tick.getAttribute("data-state")]));
  expect(ticks).toEqual({
    "PAY-2358": "landed", "PAY-2361": "queued", "PAY-2360": "stopped", "PAY-2362": "queued", "PAY-2364": "review",
    "PAY-2363": "queued", "PAY-2365": "building", "PAY-2366": "planned",
  });
  // The detail starts on what is being checked, in the tracker's own words.
  const detail = line.querySelector("#detail").textContent;
  expect(detail).toContain("Retry card payments once on a dropped connection");
  // The building lane labels the panel; under the title, the ticket, the change request and where the piece stands.
  expect(line.querySelector("#detail .d-owner")?.textContent).toBe("Payments lane");
  expect(line.querySelector("#detail .d-meta")?.textContent).toBe("PAY-2361 · #1106 · Being checked before merge · Checking since 6 minutes ago");
  expect(line.querySelector('#detail a.pr-num')?.getAttribute("href")).toBe("https://github.com/acme/shop/pull/1106");
  expect(line.querySelector('.stop-label a[data-ticket="PAY-2361"]')?.getAttribute("href")).toBe("https://tracker.example/issue/PAY-2361");
  expect(detail).toContain("A dropped connection during card payment retries once, without charging twice.");
  expect(detail).toContain("3 review rounds");

  // Who: each lane, its state and what it is on, and the leases held.
  const who = chapter("who");
  expect(who.querySelector("h2")?.textContent).toBe("1 working, 1 stopped, 2 inactive.");
  expect([...who.querySelectorAll(".chip")].map((chip) => chip.textContent)).toEqual(["In merge queue", "In review", "Blocked", "Standing by"]);
  expect(who.textContent).toContain("waiting on the dev backend lease");
  expect(who.querySelector(".leases")?.textContent).toBe("dev-backend held by lead for 25m");

  // What's left: the pieces to go, by lane, and the finish line.
  const left = chapter("left");
  expect(left.querySelector(".left-number")?.textContent).toBe("7pieces to go");
  expect(left.querySelectorAll(".dots i").length).toBe(8);
  expect(left.querySelectorAll(".dots i.open").length).toBe(7);
  expect([...left.querySelectorAll(".after div")].map((line) => line.textContent)).toEqual([
    "MetA dropped connection during payment never charges twice",
    "NextEvery payment state shows a clear next step",
    "ThenThe webhook replay recovers a missed payment",
  ]);

  // What happened: the story, opening at its Story depth while the delivery runs, chapters newest first, each beat in
  // full, and the landing marked as one.
  const happened = chapter("happened");
  const story = block(render(fixtureDocument()), "delivery-state").story;
  const beats = [...happened.querySelectorAll(".beat")];
  expect(beats.map((beat) => beat.getAttribute("data-beat")).sort()).toEqual(story.beats.filter((beat) => beat.altitudes.includes("story")).map((beat) => beat.id).sort());
  expect([...happened.querySelectorAll(".chapter-of")].map((chapter) => chapter.getAttribute("data-chapter"))).toEqual(story.chapters.map((chapter) => chapter.id).reverse());
  expect(beats.filter((beat) => beat.querySelector(".g")?.className === "g merge")).toHaveLength(1);
  expect(happened.querySelector(".title").textContent).toBe(story.digest.words.head);

  // Parked: the follow-ups.
  expect(chapter("parked").textContent).toContain("Measure checkout drop-off by payment state");
});

test("Who counts assigned lanes as reservations and reports every recorded state without implying a launch", async () => {
  const doc = fixtureDocument();
  doc.state.queue = [];
  doc.state.meta.checking = {};
  doc.journal = [];
  const lanes = doc.state.lanes.slice(0, 2);
  doc.state.lanes = lanes.map((lane) => ({ ...lane, focus: "", state: "assigned" }));
  const mixed = structuredClone(doc);
  mixed.state.lanes = ["assigned", "working", "reviewing", "waiting", "blocked", "done", "idle", "handed", "new"].map(
    (state, n) => ({ id: "lane-" + n, title: "Group " + n, state }));
  const [initial, next] = await open(doc, { store: { read: "pending" }, steps: [{ push: mixed }] });
  expect(initial.app.querySelector("#who h2").textContent).toBe("2 assigned.");
  expect(initial.app.querySelector("#who").textContent).not.toMatch(/working|running/i);
  expect(initial.app.querySelector("#now a[href='#who']").textContent).toContain("2 assigned");
  expect(next.app.querySelector("#who h2").textContent).toBe("2 working, 1 assigned, 1 waiting, 1 stopped, 3 inactive, 1 unknown.");
  expect(next.app.querySelectorAll("#who .person")).toHaveLength(9);
});

test("What's left lists eight pieces and counts the rest, and a row picks its piece on the line", async () => {
  const document = fixtureDocument();
  const queued = document.state.queue.find((entry) => entry.stage === "queued");
  for (const number of [2380, 2381, 2382]) {
    document.state.queue.push({ ...queued, subject: `PAY-${number}`, title: `Piece ${number}`, order: number, head: null, changeRequest: null });
  }
  // A piece is chosen on its stop and its tick alike; landed, its tick is what is chosen and focused.
  const pressed = (snapshot) => [...new Set([...snapshot.app.querySelectorAll('#line :is(.stop-btn, .mg-tick)[aria-pressed="true"]')].map((stop) => stop.getAttribute("data-subject")))];
  const [shown, picked] = await open(document, { steps: [{ click: "#left .left-groups li:nth-child(3) .left-title" }] });
  const rows = [...shown.app.querySelectorAll("#left .left-groups > li:not(.left-more)")];
  expect(rows).toHaveLength(8);
  expect(shown.app.querySelector("#left .left-more")?.textContent).toBe("and 2 more");
  const subject = rows[2].querySelector("[data-ticket]").getAttribute("data-ticket");
  expect(pressed(shown)).not.toEqual([subject]);
  expect(pressed(picked)).toEqual([subject]);
});

test("says when the checks being run were chosen by the lead, with the lead's reason", async () => {
  const plain = (await open(fixtureDocument()))[0].app.querySelector(".checking").textContent;
  expect(plain).not.toContain("chosen by the lead");
  const document = fixtureDocument();
  const subject = document.state.meta.checking.now.subject;
  const item = document.state.queue.find((entry) => entry.subject === subject);
  item.checkSelection = { by: "lead", head: item.head, reason: "only the retry path changed" };
  const [{ app }] = await open(document);
  expect(app.querySelector(".checking").textContent).toContain(
    "Checks chosen by the lead, not the usual selection: only the retry path changed");
  item.checkSelection = { by: "provider" };
  const [{ app: provider }] = await open(document);
  expect(provider.querySelector(".checking").textContent).not.toContain("chosen by the lead");
});

/** The fixture with the piece being checked under the lead's own selection and, when given, these steps. */
function chosenByLead(reason, steps) {
  const document = fixtureDocument();
  const subject = document.state.meta.checking.now.subject;
  const item = document.state.queue.find((entry) => entry.subject === subject);
  item.checkSelection = { by: "lead", head: item.head, reason };
  if (steps) { document.state.meta.checking.now.steps = steps; }
  return document;
}

/** Seventeen untimed checks, one failed and one running: the sheet counts them in a line and lists none by name. */
const SEVENTEEN = Array.from({ length: 17 }, (_, index) => ({ label: `shop.check.${index}`,
  state: index === 2 ? "failed" : index < 8 ? "passed" : index === 8 ? "running" : index === 5 ? "reused" : "pending" }));
SEVENTEEN[5].state = "reused";

/** A check list's rows as the sheet draws them: each row's state, what a screen reader hears first, and its name. */
const rowsOf = (list) => [...list.querySelectorAll(":scope > li")].map((row) => [row.className, row.querySelector(".sr")?.textContent, row.textContent]);

/** Whether a rule of the page's own stylesheet cuts this element to one line: read on the live page, since a
 * snapshot is a copy without the page's styles. */
const styleRules = (rules) => [...rules].flatMap((rule) => (rule.cssRules ? styleRules(rule.cssRules) : [rule]));
/** Whether a rule's selector matches the element: one jsdom can't read, such as a ::highlight, matches nothing. */
const ruleMatches = (node, rule) => { try { return node.matches(rule.selectorText); } catch (error) { return false; } };
const cutToOneLine = (node) => [...node.ownerDocument.styleSheets].flatMap((sheet) => styleRules(sheet.cssRules))
  .filter((rule) => rule.style && (rule.style.getPropertyValue("white-space") === "nowrap" || rule.style.getPropertyValue("text-overflow") === "ellipsis"))
  .some((rule) => ruleMatches(node, rule));

/** The lead's note, by its words, among the sheet's folds and lines. */
const leadNote = (app) => [...app.querySelectorAll(".checking > .ck-chosen, .checking > .ck-chosen-line")]
  .find((node) => (node.querySelector(":scope > summary") || node).textContent.startsWith("Checks chosen by the lead"));

test("the lead's note opens to the sheet's own check list when the sheet only counts the checks", async () => {
  const document = chosenByLead("only the retry path changed", SEVENTEEN);
  const summary = ".checking > details.ck-chosen > summary";
  const [closed, opened, paged] = await open(document, { steps: [{ click: summary }, { click: ".checking > details.ck-chosen .ck-page-step:last-child" }] });
  // The sheet counts the run in a line and lists nothing by name.
  expect(closed.app.querySelector(".checking > .ck-s")?.textContent).toMatch(/^6 passed, 1 reused, 1 failed, 1 running, 8 waiting/);
  expect(closed.app.querySelectorAll(".checking .ck-list")).toHaveLength(1);
  const note = leadNote(opened.app);
  expect(note.tagName).toBe("DETAILS");
  expect(note.hasAttribute("open")).toBe(true);
  expect(note.querySelector(":scope > summary").textContent).toBe("Checks chosen by the lead, not the usual selection: only the retry path changed");
  // The sheet's own list: by state, what waits (and what failed) first, then what passed and was reused, ten to a page.
  const shown = note.querySelector("ol.ck-list");
  expect(rowsOf(shown)).toEqual([
    ["ck-step failed", "failed: ", "failed: shop.check.2"],
    ...[9, 10, 11, 12, 13, 14, 15, 16].map((n) => ["ck-step pending", "waiting: ", `waiting: shop.check.${n}`]),
    ["ck-step passed", "passed: ", "passed: shop.check.0"],
  ]);
  expect(shown.getAttribute("start")).toBe("1");
  expect(note.querySelector(".ck-pager .ck-page-where")?.textContent).toBe("1–10 of 16");
  const next = leadNote(paged.app).querySelector("ol.ck-list");
  expect(rowsOf(next).map((row) => row[2])).toEqual(["passed: shop.check.1", "passed: shop.check.3", "passed: shop.check.4",
    "passed: shop.check.6", "passed: shop.check.7", "reused: shop.check.5 · reused"]);
  expect(next.getAttribute("start")).toBe("11");
  expect(leadNote(paged.app).querySelector(".ck-pager .ck-page-where")?.textContent).toBe("11–16 of 16");
});

test("the pager's button keeps keyboard focus as it turns the page, and through a redraw", async () => {
  // Twenty-five checks, three pages, so "next" is still there to hold focus on the second.
  const many = Array.from({ length: 25 }, (_, index) => ({ label: `shop.check.${index}`, state: "pending" }));
  const document = chosenByLead("only the retry path changed", many);
  const summary = ".checking > details.ck-chosen > summary";
  const next = ".checking > details.ck-chosen .ck-page-step:last-child";
  const named = [];
  const say = { run(window) { named.push(window.document.activeElement?.getAttribute("aria-label")); } };
  const snaps = await open(document, { steps: [{ click: summary }, { click: next }, say, { tick: true }, say] });
  // On the second page "Previous checks" comes first and is enabled: focus is on "Next checks", by its key and its name.
  expect([snaps[2].focused, snaps[4].focused, named]).toEqual(["pager:next", "pager:next", ["Next checks", "Next checks"]]);
});

test("the page of checks a reader turned to is the one shown after the page redraws itself", async () => {
  const document = chosenByLead("only the retry path changed", SEVENTEEN);
  const summary = ".checking > details.ck-chosen > summary";
  const snaps = await open(document, { steps: [{ click: summary }, { click: ".checking > details.ck-chosen .ck-page-step:last-child" }, { tick: true }] });
  const ticked = leadNote(snaps[3].app);
  expect([ticked.querySelector(".ck-pager .ck-page-where")?.textContent, ticked.querySelector("ol.ck-list").getAttribute("start")]).toEqual(["11–16 of 16", "11"]);
});

/** Fourteen checks that have not failed, ten passed, one running and three waiting; timed as the runner times them, from
 * the run's start, one after another, or with no times at all. */
function fourteen(timed) {
  const at = (minutes) => new Date(Date.parse("2026-10-22T04:30:00Z") + minutes * 60000).toISOString();
  return Array.from({ length: 14 }, (_, index) => ({ label: `shop.check.${index}`,
    state: index < 10 ? "passed" : index === 10 ? "running" : "pending",
    ...(timed && index < 10 ? { startedAt: at(index), finishedAt: at(index + 1) } : timed && index === 10 ? { startedAt: at(10) } : {}) }));
}

test("on a long run that hasn't failed, the note opens to the list only when the sheet draws its run line", async () => {
  for (const timed of [true, false]) {
    const document = chosenByLead("only the retry path changed", fourteen(timed));
    if (timed) { document.state.meta.checking.now.startedAt = "2026-10-22T04:30:00Z"; }
    const [{ app }] = await open(document, { steps: [{ click: ".checking > details.ck-chosen > summary" }] }).then((shots) => shots.slice(1));
    const note = leadNote(app);
    const lists = [...app.querySelectorAll(".checking ol.ck-list")];
    expect(lists).toHaveLength(1);
    if (timed) {
      // The run on the clock names no check: the note is where they are read by name.
      expect(app.querySelector(".checking svg.run-line")).not.toBeNull();
      expect(note.tagName).toBe("DETAILS");
      expect(note.contains(lists[0])).toBe(true);
      expect(note.querySelector(".ck-pager .ck-page-where")?.textContent).toBe("1–10 of 13");
    } else {
      // Untimed, the sheet lists them in its own fold: the note says its reason in one line.
      expect(app.querySelector(".checking svg.run-line")).toBeNull();
      expect([note.tagName, note.className]).toEqual(["P", "ck-chosen-line"]);
      expect(lists[0].closest("details.ck-chosen > summary")).toBeNull();
      expect(lists[0].closest("details.ck-chosen").querySelector(":scope > summary").textContent).toMatch(/^10 done, 3 waiting/);
    }
  }
});

test("the lead's note is one line when the sheet already lists the checks, so the list is there once", async () => {
  const reason = "only the retry path changed, and the payment provider's sandbox is down for the afternoon, so the " +
    "contract checks that call it are left to tomorrow's run rather than failing on the sandbox today";
  let cut = null, typed = null;
  const [{ app }] = await open(chosenByLead(reason), { steps: [{ run(window) {
    const line = leadNote(window.document.querySelector("#app"));
    cut = cutToOneLine(line);
    // It reads as the sheet's other quiet lines do: their small faint type, and no paragraph's margins.
    const rules = [...window.document.styleSheets].flatMap((sheet) => styleRules(sheet.cssRules)).filter((rule) => rule.style && ruleMatches(line, rule));
    typed = ["font-size", "color", "margin"].map((name) => rules.map((rule) => rule.style.getPropertyValue(name)).filter(Boolean).pop() || null);
  } }] });
  const note = leadNote(app);
  expect(note.tagName).toBe("P");
  expect(note.className).toBe("ck-chosen-line");
  // Whole, and never cut to one line: nothing opens it.
  expect(note.textContent).toBe("Checks chosen by the lead, not the usual selection: " + reason);
  expect(cut).toBe(false);
  expect(typed).toEqual(["13px", "var(--faint)", "0"]);
  expect(app.querySelectorAll(".checking ol.ck-list")).toHaveLength(1);
  expect(note.querySelector("ol.ck-list")).toBeNull();
});

test("a lead's reason too long for one line reads whole once its note is opened", async () => {
  const reason = "the provider's sandbox is down for the afternoon, so the contract checks that call it are left to tomorrow's run";
  const seen = [];
  const look = { run(window) {
    const summary = leadNote(window.document.querySelector("#app")).querySelector(":scope > summary");
    seen.push([summary.textContent, cutToOneLine(summary)]);
  } };
  await open(chosenByLead(reason, SEVENTEEN), { steps: [look, { click: ".checking > details.ck-chosen > summary" }, look] });
  const [closed, opened] = seen;
  const words = (one) => one;
  // Cut to one line while closed, and whole once opened.
  expect(words(closed)).toEqual(["Checks chosen by the lead, not the usual selection: " + reason, true]);
  expect(words(opened)).toEqual(["Checks chosen by the lead, not the usual selection: " + reason, false]);
});

test("a batch's note opens to each piece's reason, then to the run's checks when the sheet only counts them", async () => {
  const batched = (steps) => {
    const document = fixtureDocument();
    const members = { batch: ["PAY-2361", "PAY-2362"] };
    document.state.queue[3].stage = "checking";
    document.journal.push(
      { at: "2026-10-22T05:05:00Z", id: 11, kind: "check.started", lane: "payments", subject: "PAY-2361", data: members },
      { at: "2026-10-22T05:05:00Z", id: 12, kind: "check.started", lane: "storefront", subject: "PAY-2362", data: members },
    );
    const piece = (subject) => document.state.queue.find((entry) => entry.subject === subject);
    piece("PAY-2361").checkSelection = { by: "lead", head: piece("PAY-2361").head, reason: "only the retry path changed" };
    piece("PAY-2362").checkSelection = { by: "lead", head: piece("PAY-2362").head, reason: "copy only" };
    if (steps) { document.state.meta.checking.now.steps = steps; }
    return document;
  };
  const reasons = (note) => [...note.querySelectorAll(".ck-chosen-list li")].map((row) => row.textContent);
  const expected = ["Retry card payments once on a dropped connectiononly the retry path changed", "Keep the order number on the receipt pagecopy only"];
  // The sheet lists the checks itself: the note opens to the reasons alone.
  const [{ app: listing }] = await open(batched());
  const short = leadNote(listing);
  expect(short.querySelector(":scope > summary").textContent).toBe("Checks chosen by the lead, not the usual selection · for both pieces");
  expect(reasons(short)).toEqual(expected);
  expect(short.querySelector("ol.ck-list")).toBeNull();
  expect(listing.querySelectorAll(".checking ol.ck-list")).toHaveLength(1);
  // The sheet only counts them: the reasons, then the same list.
  const [{ app: counting }] = await open(batched(SEVENTEEN));
  const long = leadNote(counting);
  expect(reasons(long)).toEqual(expected);
  const body = [...long.querySelector(".ck-rest").children].map((node) => node.className);
  expect(body).toEqual(["ck-chosen-list", "ck-list", "ck-pager"]);
  expect(rowsOf(long.querySelector("ol.ck-list"))[0]).toEqual(["ck-step failed", "failed: ", "failed: shop.check.2"]);
  expect(counting.querySelectorAll(".checking ol.ck-list")).toHaveLength(1);
});

test("says when the piece being checked runs on the fallback because the lead chose no checks, naming it", async () => {
  const document = fixtureDocument();
  const subject = document.state.meta.checking.now.subject;
  const item = document.state.queue.find((entry) => entry.subject === subject);
  item.checkSelection = { by: "provider", fallback: ["full-suite", "lint"] };
  const [{ app }] = await open(document);
  const panel = app.querySelector(".checking");
  expect(panel.querySelector(".ck-fallback")?.textContent).toBe(
    "Checking on the fallback, full-suite, lint: the lead selected no checks");
  expect(panel.textContent).not.toContain("chosen by the lead");
  // The provider's own selection, and a lead's, say nothing of the fallback.
  for (const selection of [{ by: "provider" }, { by: "lead", head: item.head, reason: "only the retry path changed" }]) {
    item.checkSelection = selection;
    const [{ app: other }] = await open(document);
    expect(other.querySelector(".checking .ck-fallback")).toBeNull();
  }
});

test("in a batch, the fallback note names the pieces on the fallback, or says it is every piece", async () => {
  const document = fixtureDocument();
  const members = { batch: ["PAY-2361", "PAY-2362"] };
  document.state.queue[3].stage = "checking";
  document.journal.push(
    { at: "2026-10-22T05:05:00Z", id: 11, kind: "check.started", lane: "payments", subject: "PAY-2361", data: members },
    { at: "2026-10-22T05:05:00Z", id: 12, kind: "check.started", lane: "storefront", subject: "PAY-2362", data: members },
  );
  const fallback = { by: "provider", fallback: ["full-suite"] };
  const piece = (subject) => document.state.queue.find((entry) => entry.subject === subject);
  piece("PAY-2362").checkSelection = fallback;
  const [{ app: one }] = await open(document);
  expect(one.querySelector(".checking .ck-h-words")?.textContent).toBe("Being checked together · 2 pieces");
  expect(one.querySelector(".checking .ck-fallback")?.textContent).toBe(
    "Checking on the fallback, full-suite for Keep the order number on the receipt page: the lead selected no checks");
  piece("PAY-2361").checkSelection = fallback;
  const [{ app: both }] = await open(document);
  expect(both.querySelector(".checking .ck-fallback")?.textContent).toBe(
    "Checking on the fallback, full-suite for every piece: the lead selected no checks");
});

test("shows a ticket's own title and summary when its id is hovered, wherever the id appears", async () => {
  const document = fixtureDocument();
  document.state.tickets["PAY-2360"] = { title: "Calm decline message", summary: HOSTILE };
  const [start, onStop, left, onFeed, onParked, onHostile] = await open(document, {
    steps: [
      { hover: '#line .stop-label [data-ticket="PAY-2361"]' },
      { leave: '#line .stop-label [data-ticket="PAY-2361"]' },
      { hover: '#happened .beat [data-ticket="PAY-2358"]' },
      { hover: '#parked [data-ticket="PAY-2370"]' },
      { hover: '#line .stop-label [data-ticket="PAY-2360"]' },
    ],
  });
  const card = (snapshot) => snapshot.app.querySelector(".issue-card");
  expect(card(start).hasAttribute("hidden")).toBe(true);
  // A ticket the tracker summarised: its id, its title, then its summary.
  expect(card(onStop).hasAttribute("hidden")).toBe(false);
  expect([...card(onStop).children].map((node) => node.textContent)).toEqual([
    "PAY-2361", "Retry card payments once on a dropped connection", "A dropped connection during card payment retries once, without charging twice.",
  ]);
  expect(card(left).hasAttribute("hidden")).toBe(true);
  // Without a tracker summary, the record's own title.
  expect([...card(onFeed).children].map((node) => node.textContent)).toEqual(["PAY-2358", "Hold the cart through a payment redirect"]);
  expect([...card(onParked).children].map((node) => node.textContent)).toEqual(["PAY-2370", "Measure checkout drop-off by payment state"]);
  // The tracker's words stay text.
  expect(card(onHostile).querySelector(".ic-s")?.textContent).toBe(HOSTILE);
  expect(card(onHostile).querySelector("img")).toBeNull();
  // Every place an id appears is a link to its issue, so it can be focused to show its card.
  const ids = [...onStop.app.querySelectorAll("[data-ticket]")];
  expect(ids.length).toBeGreaterThan(10);
  expect(ids.every((id) => id.getAttribute("href") === `https://tracker.example/issue/${id.getAttribute("data-ticket")}`)).toBe(true);
});

test("lists a long run's checks by name, ten to a page, when the record has no check times, with the running one named", async () => {
  const document = fixtureDocument();
  document.state.meta.checking.now.steps = Array.from({ length: 36 }, (_, index) => ({
    label: `shop.check.${index}`, state: index < 4 ? "passed" : index === 4 ? "running" : "pending",
  }));
  document.state.meta.checking.now.steps[4].startedAtUnreadable = true;
  const [{ app }] = await open(document);
  // No times to place, so no run line, and nothing stands in for one: the checks are listed by name, a page at a time.
  expect(app.querySelector(".run-line")).toBeNull();
  expect(app.querySelector(".ck-bar")).toBeNull();
  expect(app.querySelectorAll(".ck-list li")).toHaveLength(10);
  expect(app.querySelector(".ck-pager .ck-page-where")?.textContent).toBe("1–10 of 35");
  document.state.meta.checking.now.steps[4].startedAt = "2026-10-22T05:09:00Z";
  const [{ app: timed }] = await open(document);
  expect(timed.querySelector(".checking").textContent).toContain("Running shop.check.4 · 1m");
  expect(timed.querySelector(".checking .ck-chosen > summary")?.textContent).toMatch(/^4 done, 31 waiting/);
});

test("puts failed checks first, says the piece won't merge from this run, and sets the lead's notes beside them", async () => {
  const document = fixtureDocument();
  const ids = Array.from({ length: 20 }, (_, index) => `shop.check.${(0x2e5d2ef738e98520n + BigInt(index)).toString(16)}`);
  const states = ids.map((_, index) => (index === 3 || index === 9 ? "failed" : index === 5 ? "reused" : index < 12 ? "passed" : index === 12 ? "running" : "pending"));
  // As the runner times them: one after another from the run's start, the second failure a long one.
  const at = (minutes) => new Date(Date.parse("2026-10-22T04:30:00Z") + minutes * 60000).toISOString();
  document.state.meta.checking.now.startedAt = at(0);
  document.state.meta.checking.now.steps = ids.map((label, index) => ({
    label, state: states[index],
    ...(index < 12 ? { startedAt: at(index), finishedAt: at(index === 9 ? 19 : index + 1) } : index === 12 ? { startedAt: "2026-10-22T04:50:00Z" } : {}),
  }));
  document.state.queue[2].checks = ids.map((id, index) => ({
    id, state: states[index], ...(states[index] === "failed" ? { log: `logs/00${index}-${id}.log` } : {}), ...(index === 9 ? { failures: ["harness-behavior stop.log"], detail: "exit 1 after 2 retries" } : {}),
  }));
  // Each failure the queue journaled, and the lead's notes, each naming among its causes the failure it is about.
  const failed = (id, at, index) => ({ at, id, kind: "check.failed", lane: "payments", subject: "PAY-2361", because: [10],
    data: { check: ids[index], timedOut: false, failing: [], more: 0, log: `logs/00${index}-${ids[index]}.log` } });
  const note = (id, at, kind, subject, data, because) => ({ at, id, kind, lane: null, subject, data, ...(because ? { because } : {}) });
  document.journal.push(
    failed(11, at(4), 3), failed(12, at(19), 9),
    note(13, "2026-10-22T05:06:00Z", "blocker.recorded", "PAY-2361", { text: "Already failing on main, the motion inventory test" }, [11]),
    note(14, "2026-10-22T05:06:30Z", "decision.recorded", "PAY-2361", { text: "Load flake, not a code failure", why: "It passed alone on a quiet machine." }, [12]),
    note(15, "2026-10-22T05:07:00Z", "decision.recorded", "PAY-2361", { text: "Verdict: this will not merge from this run", why: "Two checks failed." }),
    // Caused by a failure on this piece, but about another piece: it stays out.
    note(16, "2026-10-22T05:07:30Z", "decision.recorded", "PAY-2363", { text: "About another piece", why: "It shares the check." }, [11]),
    note(17, "2026-10-22T04:20:00Z", "blocker.recorded", "PAY-2361", { text: "From an earlier run" }, [11]),
    // Its words name a failed check, but nothing ties it to that check's failure: it is a note about the piece.
    note(18, "2026-10-22T05:08:00Z", "decision.recorded", "PAY-2361", { text: `Unrelated: ${ids[9]}`, why: "Publishing passed." }),
  );
  const [{ app }] = await open(document);
  const checking = app.querySelector(".checking");
  // The outcome comes from the check states alone, said once, in the header; the counts are the sheet's last line.
  expect(checking.querySelector(".ck-h-words")?.textContent).toBe("Won't merge from this run · PAY-2361");
  expect(checking.querySelector(".ck-verdict")).toBeNull();
  // Now's sentence says what the sheet says.
  expect(app.querySelector("#now .now-sentence")?.textContent).toMatch(/ PAY-2361 won't merge from this run\.$/);
  // The run on the clock: a capsule per started check, failed stops numbered as the list,
  // the running one at now with its time so far, and the waiting ones trailing off.
  const line = checking.querySelector("svg.run-line");
  expect(line.querySelectorAll(".rl-seg")).toHaveLength(13);
  expect([...line.querySelectorAll(".rl-num")].map((number) => number.textContent)).toEqual(["1", "2"]);
  // Clock skew: an end before its start, and a running check that seems to start after now, draw as points.
  const skewed = JSON.parse(JSON.stringify(document));
  skewed.state.meta.checking.now.steps[2].finishedAt = "2026-10-22T04:20:00Z";
  skewed.state.meta.checking.now.steps[12].startedAt = "2026-10-22T06:00:00Z";
  // A note with no readable time is left out too.
  skewed.journal.push(note(19, "not a time", "blocker.recorded", "PAY-2361", { text: "Undated" }, [11]));
  const [{ app: skewedApp }] = await open(skewed);
  expect([...skewedApp.querySelectorAll(".ck-fails li")].map((failure) => failure.querySelectorAll(".ck-note").length)).toEqual([1, 1]);
  const values = [...skewedApp.querySelectorAll(".run-line *")].flatMap((node) => [...node.attributes].map((attribute) => attribute.value));
  expect(values.filter((value) => /NaN|Infinity/.test(value))).toEqual([]);
  expect(skewedApp.querySelectorAll(".run-line .rl-seg")).toHaveLength(13);
  // A run that has not started by the viewer's clock has no line to draw.
  const ahead = JSON.parse(JSON.stringify(document));
  ahead.state.meta.checking.now.startedAt = "2026-10-22T05:10:00Z";
  const [{ app: aheadApp }] = await open(ahead);
  expect(aheadApp.querySelector(".run-line")).toBeNull();
  // Nothing stands in for it, and the page says nothing about the record's clocks: the failures and the counts carry it.
  expect(aheadApp.querySelector(".ck-bar")).toBeNull();
  expect(aheadApp.querySelectorAll(".ck-fails li")).toHaveLength(2);
  expect(aheadApp.querySelector(".checking").textContent).not.toContain("clock is ahead");
  // A reused or skipped check never ran here, so the runner gives it no time; the line is still drawn from the rest.
  const reusedUntimed = JSON.parse(JSON.stringify(document));
  delete reusedUntimed.state.meta.checking.now.steps[5].startedAt;
  delete reusedUntimed.state.meta.checking.now.steps[5].finishedAt;
  reusedUntimed.state.meta.checking.now.steps[11].state = "skipped";
  delete reusedUntimed.state.meta.checking.now.steps[11].startedAt;
  delete reusedUntimed.state.meta.checking.now.steps[11].finishedAt;
  const [{ app: reusedApp }] = await open(reusedUntimed);
  expect(reusedApp.querySelector(".run-line")).not.toBeNull();
  expect(reusedApp.querySelector(".ck-bar")).toBeNull();
  // A started check with no time can't be placed, so no line is drawn rather than leave it out, nothing stands in for
  // it, and the failed checks keep their numbers in the list.
  const untimed = JSON.parse(JSON.stringify(document));
  delete untimed.state.meta.checking.now.steps[3].startedAt;
  delete untimed.state.meta.checking.now.steps[3].finishedAt;
  const [{ app: untimedApp }] = await open(untimed);
  expect(untimedApp.querySelector(".run-line")).toBeNull();
  expect(untimedApp.querySelector(".ck-bar")).toBeNull();
  expect(untimedApp.querySelector(".checking").textContent).not.toContain("times missing");
  expect([...untimedApp.querySelectorAll(".ck-fails .g.num")].map((number) => number.textContent)).toEqual(["1", "2"]);
  expect([...checking.querySelectorAll(".ck-fails .g.num")].map((number) => number.textContent)).toEqual(["1", "2"]);
  expect(line.querySelector(".rl-time.running")?.textContent).toBe("20m 00s so far");
  expect([...line.querySelectorAll(".rl-tick")].map((tick) => tick.textContent)).toContain("7 waiting");
  expect(line.getAttribute("aria-label")).toContain("2 failed, 7 waiting");
  // Failed first, each with its log, its failing tests and the lead's note on it; the rest are counts.
  const failures = [...checking.querySelectorAll(".ck-fails li")];
  expect(failures.map((failure) => failure.querySelector(".ck-f")?.textContent)).toEqual([`Failed: ${ids[3]}`, `Failed: ${ids[9]}`]);
  expect(failures[0].querySelector(".ck-log")?.textContent).toBe(`Log: logs/003-${ids[3]}.log`);
  expect([...failures[0].querySelectorAll(".ck-note")].map((note) => note.textContent)).toEqual(["Work was blocked on PAY-2361. Already failing on main, the motion inventory test"]);
  expect(failures[1].textContent).toContain("Failing: harness-behavior stop.log");
  expect(failures[1].textContent).toContain("exit 1 after 2 retries");
  // Notes from before this run are left out.
  expect(checking.textContent).not.toContain("From an earlier run");
  expect([...failures[1].querySelectorAll(".ck-note")].map((note) => note.textContent)).toEqual(["Load flake, not a code failure. It passed alone on a quiet machine."]);
  // A note on the piece that names no failed check follows the list; another piece's note stays out.
  expect([...checking.querySelectorAll(".ck-more .ck-note")].map((note) => note.textContent)).toEqual([
    "Verdict: this will not merge from this run. Two checks failed.", `Unrelated: ${ids[9]}. Publishing passed.`]);
  expect(checking.textContent).not.toContain("About another piece");
  expect(checking.querySelectorAll(".ck-step")).toHaveLength(0);
  expect(checking.textContent).toContain("9 passed, 1 reused, 2 failed, 1 running, 7 waiting");
  // A running check with no usual time shows its time so far, without alarm.
  const running = checking.querySelector(".ck-run");
  expect(running.querySelector(".sr").textContent).toBe(`Running ${ids[12]} · 20m so far`);
  expect(running.className).toBe("ck-run");
});

test("names each check by the title its provider gave, by its id where none was given, and cuts a long title short", async () => {
  const document = fixtureDocument();
  const now = document.state.meta.checking.now;
  const long = "Behaviour scenario: shop-storefront-composition " + "x".repeat(200);
  const titles = { "webapp typecheck": "Webapp typecheck (tsc)", "storefront build": "Storefront build <img src=x onerror=alert(1)>", "checkout end-to-end": long };
  now.steps.forEach((step) => { if (titles[step.label]) { step.title = titles[step.label]; } });
  document.state.queue[1].checks[0].title = "Webapp e2e (Playwright)";
  const [{ app }, stopped] = await open(document, { steps: [{ click: ':is(.stop-btn, .mg-tick)[data-subject="PAY-2360"]' }] });
  const checking = app.querySelector(".checking");
  // Titled checks show their title; the old ones beside them, with no title, keep their id.
  const shown = [...checking.querySelectorAll(".ck-step")].map((step) => step.textContent);
  const cut = long.slice(0, 79) + "…";
  expect(shown).toEqual(["waiting: " + cut, "waiting: payments behavior scenarios",
    "passed: Webapp typecheck (tsc)", "passed: checkout unit tests", "reused: convex audit · reused"]);
  // The full title is there to read on the cut one, and the id stays the check's name for everything that matches on it.
  expect(checking.querySelector(".ck-step.pending").getAttribute("title")).toBe(long);
  // Record text never becomes markup.
  expect(checking.querySelector(".ck-run .sr").textContent).toMatch(/^Running Storefront build <img src=x onerror=alert\(1\)> · /);
  expect(checking.querySelector("img")).toBeNull();
  // A failed check, in the stopped piece's detail and in the failed list, goes by its title too.
  expect(stopped.app.querySelector("#detail").textContent).toContain("Webapp e2e (Playwright) failed: declined card shows the retry button");
  // An uncut title needs nothing more to read; only a cut one carries the whole.
  expect([...checking.querySelectorAll(".ck-step[title]")]).toHaveLength(1);
  const failing = JSON.parse(JSON.stringify(document));
  const typecheck = failing.state.meta.checking.now.steps.find((step) => step.label === "webapp typecheck");
  typecheck.state = "failed";
  // The unit tests start first and run alongside the typecheck, which takes the row below.
  Object.assign(failing.state.meta.checking.now.steps.find((step) => step.label === "checkout unit tests"),
    { title: "Checkout unit tests (vitest)", startedAt: "2026-10-22T05:04:00Z" });
  const [failedShown, hovered] = await open(failing, { steps: [{ hover: ".rl-seg.failed" }] });
  const fails = [...failedShown.app.querySelectorAll(".ck-fails li")];
  expect(fails.map((entry) => entry.querySelector(".ck-f").textContent)).toEqual(["Failed: Webapp typecheck (tsc)"]);
  expect(fails[0].getAttribute("data-check")).toBe("webapp typecheck");
  // Pointing at a check on the run line names it, and the check it ran alongside, by title.
  const card = hovered.app.querySelector(".issue-card");
  expect(card.querySelector("b").textContent).toBe("Webapp typecheck (tsc)");
  expect([...card.querySelectorAll(".ic-s")].map((line) => line.textContent)).toContain("Ran alongside Checkout unit tests (vitest)");
  // A running check that finishes since the last draw rests on its result, by title.
  const later = JSON.parse(JSON.stringify(document));
  Object.assign(later.state.meta.checking.now.steps.find((step) => step.label === "storefront build"),
    { state: "passed", finishedAt: "2026-10-22T05:09:30Z" });
  const [, pushed] = await open(document, { store: {}, steps: [{ push: later }] });
  expect(pushed.app.querySelector(".ck-run.settled .ck-run-name")?.textContent).toBe("Storefront build <img src=x onerror=alert(1)> passed");
});

test("draws a passed post-merge fullHealth and a provider's refused selection in the history, never as raw kinds", async () => {
  const document = fixtureDocument();
  document.journal.push(
    { at: "2026-10-22T05:08:00Z", id: 11, kind: "base.verified", lane: null, subject: null,
      data: { source: "fullHealth", head: "a".repeat(40), after: "PAY-2358" } },
    { at: "2026-10-22T05:09:00Z", id: 12, kind: "selection.refused", lane: "payments", subject: "PAY-2361",
      data: { detail: "The provider refused PAY-2361's checks: no checks match the diff" } },
  );
  const [shown] = await open(document);
  // The feed's words are the story chapter's: only that it draws both entries is pinned, and that neither is a raw kind.
  for (const at of ["2026-10-22T05:08:00Z", "2026-10-22T05:09:00Z"]) {
    expect(shown.app.querySelector(`#happened .beat > time[datetime="${at}"]`) !== null).toBe(true);
  }
  const words = shown.app.querySelector("#happened .story").textContent;
  for (const raw of ["base.verified", "selection.refused"]) {
    expect(words.includes(raw)).toBe(false);
  }
});

test("says in one line what failed and that the main line reruns it, and when that should end by the failed check's own history", async () => {
  const document = fixtureDocument();
  const now = document.state.meta.checking.now;
  Object.assign(now.steps.find((step) => step.label === "storefront build"), { state: "failed", finishedAt: "2026-10-22T05:06:50Z" });
  now.baseRerun = { startedAt: "2026-10-22T05:07:00Z", checks: ["storefront build"] };
  // Two checks in the history: the end is the rerun's start plus the failed check's last time, not the other's.
  document.state.meta.checkHistory = { checks: { "storefront build": { seconds: [300, 600], flakes: 0 },
                                                 "payments unit": { seconds: [60], flakes: 0 } }, runs: [] };
  const rerun = async () => (await open(document))[0].app.querySelector(".checking .ck-rerun")?.textContent;
  const said = (checks, them, when) => checks + " failed. The main line is rerunning " + them + " to tell whose failure it is" + when + ".";
  expect(await rerun()).toBe(said("storefront build", "it", " · about 7 minutes left"));
  // How the lead may end it sooner is the lead's to know: the page names no way to end it, and no command.
  const [shown] = await open(document);
  expect(shown.app.querySelector(".checking .ck-rerun-alt")).toBeNull();
  expect(shown.app.querySelector(".checking").textContent).not.toMatch(/\blead-[a-z]+|--[a-z]|To end it sooner/);
  // With no history for the failed check there is no expected end, never a guess: it says when the rerun started.
  delete document.state.meta.checkHistory.checks["storefront build"];
  expect(await rerun()).toBe(said("storefront build", "it", " · started 3 minutes ago"));
  // Two rerun checks end after both their last times; one of them without history leaves the end out.
  document.state.meta.checkHistory.checks["storefront build"] = { seconds: [300], flakes: 0 };
  document.state.meta.checkHistory.checks["payments unit"] = { seconds: [120], flakes: 0 };
  document.state.meta.checking.now.baseRerun.checks = ["storefront build", "payments unit"];
  expect(await rerun()).toBe(said("storefront build and payments unit", "them", " · about 4 minutes left"));
  // Started at 05:07 and read at 05:10: one past its expected end says by how much, one due now says about now.
  for (const [build, unit, when] of [[60, 0, " · should have ended 2 minutes ago"], [120, 60, " · should end about now"]]) {
    document.state.meta.checkHistory.checks["storefront build"] = { seconds: [build], flakes: 0 };
    document.state.meta.checkHistory.checks["payments unit"] = { seconds: [unit], flakes: 0 };
    expect(await rerun()).toBe(said("storefront build and payments unit", "them", when));
  }
  delete document.state.meta.checkHistory.checks["payments unit"];
  expect(await rerun()).toBe(said("storefront build and payments unit", "them", " · started 3 minutes ago"));
  // Without a running rerun nothing of it shows.
  delete document.state.meta.checking.now.baseRerun;
  expect(await rerun()).toBeUndefined();
});

test("says a piece whose check failed is waiting on the main line's rerun, on the line, in its detail and in the now block", async () => {
  const document = fixtureDocument();
  const now = document.state.meta.checking.now;
  const building = now.steps.find((step) => step.label === "storefront build");
  Object.assign(building, { state: "failed", finishedAt: "2026-10-22T05:06:50Z" });
  now.baseRerun = { startedAt: "2026-10-22T05:07:00Z", checks: ["storefront build"] };
  document.journal.push(
    { at: "2026-10-22T05:06:55Z", id: 11, kind: "check.failed", lane: "payments", subject: "PAY-2361", because: [10],
      data: { check: "storefront build", timedOut: false, failing: ["build.Step.test_bundle"], more: 0, log: "logs/storefront-build.log" } },
    { at: "2026-10-22T05:07:00Z", id: 12, kind: "base.rerun.started", lane: "payments", subject: "PAY-2361", because: [11],
      data: { checks: ["storefront build"], base: { ref: "main", head: "a".repeat(40) } } },
  );
  const steps = [{ click: ':is(.stop-btn, .mg-tick)[data-subject="PAY-2361"]' }];
  const [first, shown] = await open(document, { steps });
  const checking = first.app.querySelector(".checking");
  expect(checking.querySelector(".ck-h-words")?.textContent).toBe("Failed · rerunning on the main line · PAY-2361");
  expect(checking.querySelector(".ck-rerun")?.textContent)
    .toBe("storefront build failed. The main line is rerunning it to tell whose failure it is · started 3 minutes ago.");
  expect(first.app.querySelector("#now .now-sentence")?.textContent).toMatch(/ PAY-2361 failed a check, now being rerun on the main line\.$/);
  // The header already says it failed; the counts are the sheet's last line, so no verdict line repeats them.
  expect(checking.querySelector(".ck-verdict")).toBeNull();
  const stop = first.app.querySelector(':is(.stop-btn, .mg-tick)[data-subject="PAY-2361"]');
  expect(stop.getAttribute("aria-label")).toBe("Retry card payments once on a dropped connection, Failed · rerunning on the main line");
  const meta = shown.app.querySelector("#detail .d-meta");
  expect(meta.querySelector(".d-stage").textContent).toContain("Failed · rerunning on the main line · Waiting on the rerun since 3 minutes ago");
  expect(meta.querySelector(".d-stage-time").getAttribute("aria-label")).toBe("Recorded base rerun start: 2026-10-22T05:07:00Z");
  // The piece's merge check lists the rerun after the failure, and names it as the last step.
  const history = shown.app.querySelector("#detail .mh");
  expect(history.querySelector("summary .mh-sub").textContent).toMatch(/^ · Trying the main line 3 minutes ago · /);
  expect([...history.querySelectorAll("li span")].map((row) => row.textContent).slice(-2))
    .toEqual(["storefront build failed: Failing: build.Step.test_bundle", "Checking the main line too: storefront build, at aaaaaaa"]);
  // Its verdict is drawn in the feed and reads as the merge check's last step.
  const verdict = JSON.parse(JSON.stringify(document));
  verdict.journal.push({ at: "2026-10-22T05:09:00Z", id: 13, kind: "base.rerun.finished", lane: "payments", subject: "PAY-2361", because: [12],
    data: { base: { ref: "main", head: "a".repeat(40) }, seconds: 120, verdict: "candidate_failed", results: [{ check: "storefront build", result: "passed" }] } });
  const [, verdictShown] = await open(verdict, { steps });
  expect(verdictShown.app.querySelector('#happened .beat > time[datetime="2026-10-22T05:09:00Z"]') !== null).toBe(true);
  expect(verdictShown.app.querySelector("#detail .mh summary .mh-sub").textContent).toMatch(/^ · Main line tried a minute ago · /);
  // Rendered between the panel's write and the started entry, the wait's time comes from the panel.
  const unjournaled = JSON.parse(JSON.stringify(document));
  unjournaled.journal = unjournaled.journal.filter((entry) => entry.kind !== "base.rerun.started");
  const [, unjournaledShown] = await open(unjournaled, { steps });
  expect(unjournaledShown.app.querySelector("#detail .d-stage-time").getAttribute("aria-label")).toBe("Recorded base rerun start: 2026-10-22T05:07:00Z");
  // A piece the panel names that is no longer being checked is not waiting on a rerun.
  const settled = JSON.parse(JSON.stringify(document));
  settled.state.queue[2].stage = "checked";
  const [settledShown] = await open(settled);
  expect(settledShown.app.querySelector(':is(.stop-btn, .mg-tick)[data-subject="PAY-2361"]').getAttribute("aria-label"))
    .toBe("Retry card payments once on a dropped connection, Checked, about to merge");
  // A batch keeps its own header, and the rerun line still says the run is waiting on the main line.
  const batch = JSON.parse(JSON.stringify(document));
  const members = { batch: ["PAY-2361", "PAY-2362"] };
  batch.state.queue[3].stage = "checking";
  batch.journal.push(
    { at: "2026-10-22T05:05:00Z", id: 13, kind: "check.started", lane: "payments", subject: "PAY-2361", data: members },
    { at: "2026-10-22T05:05:00Z", id: 14, kind: "check.started", lane: "storefront", subject: "PAY-2362", data: members },
  );
  const [batchShown] = await open(batch);
  // A batch with a failed check won't land as one, said in its header; the rerun line says the same for a batch.
  expect(batchShown.app.querySelector(".checking .ck-h-words")?.textContent).toBe("Won't land as one · 2 pieces");
  expect(batchShown.app.querySelector(".checking .ck-rerun")?.textContent)
    .toBe("storefront build failed. The main line is rerunning it to tell whose failure it is · started 3 minutes ago.");
  expect(batchShown.app.querySelector(".checking .ck-rerun-alt")).toBeNull();
  // The same failure before the rerun starts, or once it is over, is a check that failed, not a wait on the main line.
  delete document.state.meta.checking.now.baseRerun;
  const [before] = await open(document);
  expect(before.app.querySelector(".checking .ck-h-words")?.textContent).toBe("Won't merge from this run · PAY-2361");
  expect(before.app.querySelector(".checking .ck-rerun")).toBeNull();
  expect(before.app.querySelector(':is(.stop-btn, .mg-tick)[data-subject="PAY-2361"]').getAttribute("aria-label"))
    .toBe("Retry card payments once on a dropped connection, Being checked before merge");
  // A rerun the panel names for another piece says nothing about this one.
  document.state.meta.checking.now.baseRerun = { startedAt: "2026-10-22T05:07:00Z", checks: ["storefront build"] };
  document.state.meta.checking.now.subject = "PAY-2362";
  const [other] = await open(document);
  expect(other.app.querySelector(':is(.stop-btn, .mg-tick)[data-subject="PAY-2361"]').getAttribute("aria-label"))
    .toBe("Retry card payments once on a dropped connection, Being checked before merge");
});

test("puts a note under a check whose name ends in punctuation, by the failure the note names", async () => {
  const document = fixtureDocument();
  document.state.meta.checking.now.steps[1] = { label: "lint(webapp)", state: "failed" };
  document.journal.push(
    { at: "2026-10-22T05:05:30Z", id: 11, kind: "check.failed", lane: "payments", subject: "PAY-2361", because: [10],
      data: { check: "lint(webapp)", timedOut: false, failing: [], more: 0, log: "logs/lint-webapp.log" } },
    { at: "2026-10-22T05:06:00Z", id: 12, kind: "decision.recorded", lane: null, subject: "PAY-2361", because: [11],
      data: { text: "Flaky", why: "It passes alone." } });
  const [{ app }] = await open(document);
  expect([...app.querySelectorAll('.ck-fails li[data-check="lint(webapp)"] .ck-note')].map((note) => note.textContent)).toEqual(["Flaky. It passes alone."]);
});

test("drops the chips for the failed-first list even when there are only a few checks", async () => {
  const document = fixtureDocument();
  document.state.meta.checking.now.steps[1].state = "failed";
  const [{ app }] = await open(document);
  expect(app.querySelectorAll(".ck-step")).toHaveLength(0);
  expect(app.querySelectorAll(".ck-fails li")).toHaveLength(1);
});

test("says when a running check has gone past its usual time", async () => {
  const document = fixtureDocument();
  document.state.meta.checking.now.steps[4].startedAt = "2026-10-22T05:00:00Z";
  const [{ app }] = await open(document);
  const running = app.querySelector(".ck-run");
  // The sentence a screen reader hears; on screen the name and a clock, past the usual time.
  expect(running.querySelector(".sr").textContent).toBe("Running storefront build · 10m of about 4m, longer than usual");
  expect(running.querySelector(".ck-run-time b").textContent).toBe("10m 00s");
  expect(running.className).toContain("over");
});

test("never lets record text become markup", async () => {
  const document = fixtureDocument();
  document.state.meta.headline = HOSTILE;
  document.state.queue[0].title = HOSTILE;
  document.state.lanes[0].focus = HOSTILE;
  document.state.lanes[0].title = HOSTILE;
  document.journal[0].data = { title: HOSTILE, note: HOSTILE };
  // The tracker's own words win over the record's titles, so they are made hostile too.
  document.state.tickets["PAY-2361"] = { title: HOSTILE, summary: HOSTILE };
  const page = render(document);
  expect(page).not.toContain("</script><img");
  expect(page).not.toContain("\u2028");
  expect(page).not.toContain("\u2029");
  // The embedded record holds no raw "<" at all, so no spelling of a closing tag or comment can end it.
  expect(embedded(document)).not.toContain("<");
  const [{ app, text }] = await open(document);
  expect(app.querySelector("img")).toBeNull();
  // The hostile <b>bold</b> never becomes an element of its own.
  expect([...app.querySelectorAll("b")].filter((node) => node.textContent === "bold")).toHaveLength(0);
  expect(app.querySelector("#now h1.title")?.textContent).toBe(HOSTILE);
  expect(text).toContain("</script><img src=x onerror=alert(1)>");
  expect(JSON.parse(embedded({ text: HOSTILE }))).toEqual({ text: HOSTILE });
});

test("shows a stop's run in its detail: rounds, verdicts, findings, waits and timings, as runs view gives them", async () => {
  const view = readJson(path.join(SOURCE, "run-view.json"));
  const summary = summarize(view, { runId: "run-7", status: "incomplete", open: true, durationSeconds: 3000, bytes: 4000 });
  // PAY-2361 is being checked, so its detail is the one shown first; its queue element names run-7.
  const [{ app }] = await open(fixtureDocument(), {}, render(fixtureDocument(), { "run-7": summary }));
  const run = app.querySelector("#detail .d-run");
  expect(run).not.toBeNull();
  const text = run.textContent;
  // The card's state line says where the story is, so the summary's count of notes raised is left to the reports.
  expect(app.querySelector("#detail .d-state .d-now")?.textContent).toBe("Being checked before it lands");
  expect(run.querySelector(".run-story")).toBeNull();
  const beads = [...run.querySelectorAll(".run-track .run-bead")];
  expect(beads.map((bead) => [bead.className, bead.querySelector(".run-dot")?.textContent, bead.querySelector(".run-badge")?.textContent ?? null])).toEqual([
    ["run-bead is-changes", "1", "3"],
    ["run-bead is-approve", "2", "1"],
  ]);
  expect(beads[0].querySelector(".run-badge")?.className).toBe("run-badge is-p1");
  expect(beads[0].querySelector("time")?.getAttribute("datetime")).toBe("2026-10-22T04:40:00.000Z");
  expect(beads[1].querySelector("time")?.textContent).toBe("18 min later");
  // The card opens on the latest round; picking the first bead swaps it in.
  expect(run.querySelector(".run-card .run-card-head b")?.textContent).toBe("Round 2");
  const [, picked] = await open(fixtureDocument(), { steps: [{ click: "#detail .run-pick" }] }, render(fixtureDocument(), { "run-7": summary }));
  const card = picked.app.querySelector("#detail .run-card");
  expect(card.querySelector(".run-card-head b")?.textContent).toBe("Round 1");
  expect(card.querySelector(".run-card-outcome")?.textContent).toBe("Changes requested");
  expect(reviewers(card)).toEqual([["Testing", null], ["Correctness", "approved"]]);
  expect(card.querySelector(".run-card-total")?.textContent).toBe("3 notes");
  expect([...card.querySelectorAll(".run-sev")].map((note) => note.textContent)).toEqual(["1 serious", "2 moderate"]);
  expect([...picked.app.querySelectorAll("#detail .run-pick")].map((pick) => pick.getAttribute("aria-pressed"))).toEqual(["true", "false"]);
  expect(run.querySelector(".run-live.is-waiting")?.textContent).toBe("Waiting on Lead input");
  expect(text).toContain("Now: verify");
  // The run's own id is the product's, not the reader's, so the block does not show it.
  expect(run.querySelector(".run-id")).toBeNull();
  // The timing bar below says how long it took in all, so the run block does not repeat it.
  expect(text).not.toContain("In all");
  // A stop with no run shows the state alone, as before.
  const [, merged] = await open(fixtureDocument(), { steps: [{ click: ':is(.stop-btn, .mg-tick)[data-subject="PAY-2358"]' }] }, render(fixtureDocument(), { "run-7": summary }));
  expect(merged.app.querySelector("#detail .d1")?.textContent).toBe("Hold the cart through a payment redirect");
  expect(merged.app.querySelector("#detail .d-run")).toBeNull();
  expect(merged.text).not.toContain("Run unavailable");
});

test("takes a live page's runs from the view the server renders after a push", async () => {
  const view = readJson(path.join(SOURCE, "run-view.json"));
  const summary = summarize(view, { runId: "run-7", status: "incomplete", open: true, durationSeconds: 3000, bytes: 4000 });
  const later = fixtureDocument();
  const [before, pushed, refreshed] = await open(fixtureDocument(), {
    rendered: render(later, { "run-7": summary }),
    store: { read: "pending" },
    steps: [{ push: later }, { wait: 3300 }],
  });
  expect(before.app.querySelector("#detail .d-run-none")?.textContent).toBe("Run run-7 unavailable.");
  // The push redraws at once, with the runs the page already has...
  expect(pushed.app.querySelector("#detail .d-run")).toBeNull();
  // ...and the runs follow from the re-rendered view.
  expect(refreshed.app.querySelector("#detail .d-run .run-track")).not.toBeNull();
  expect(refreshed.app.querySelector("#detail .d-run .run-story")).toBeNull();
});

test("says quietly that a run is unavailable when it could not be read, and still draws the page", async () => {
  for (const runs of [{}, { "run-7": { runId: "run-7", unavailable: true } }, undefined]) {
    const [{ app }] = await open(fixtureDocument(), {}, render(fixtureDocument(), runs));
    expect(app.querySelector("#detail .d-run")).toBeNull();
    expect(app.querySelector("#detail .d-run-none")?.textContent).toBe("Run run-7 unavailable.");
    expect(app.querySelector("#line")?.textContent).toContain("Retry card payments once on a dropped connection");
  }
});

test("never lets run text become markup", async () => {
  const hostileView = {
    spec: "run-view/1",
    sections: [
      { id: "waiting", items: [{ label: HOSTILE, fields: [{ label: HOSTILE, value: HOSTILE }] }] },
      { id: "reviews", items: [{ label: HOSTILE, fields: [{ label: "Round", value: "1" }, { label: "Verdict", value: HOSTILE }] }] },
      { id: "evidence", items: [{ label: "review.round.closed", fields: [{ label: "Reported at", value: HOSTILE },
        { label: "Observation", value: JSON.stringify({ round: 1, outcome: HOSTILE, findings: { P0: 1, P1: 0, P2: 0, P3: 0 } }) }] }] },
      { id: "activity-history", items: [{ label: "x", fields: [{ label: "Phase", value: HOSTILE }, { label: "Last observed", value: "2026-10-22T05:00:00Z" }] }] },
    ],
  };
  const summary = summarize(hostileView, { runId: "run-7", status: HOSTILE });
  const page = render(fixtureDocument(), { "run-7": summary, [HOSTILE]: summary });
  expect(page).not.toContain("</script><img");
  expect(page).not.toContain("\u2028");
  // The record, the runs, the native reviews, the links and the view's configuration, then the program.
  expect(page.match(/<\/script>/gi)).toHaveLength(6);
  const [{ app }] = await open(fixtureDocument(), {}, page);
  const run = app.querySelector("#detail .d-run");
  expect(run.querySelector("img")).toBeNull();
  // The hostile <b>bold</b> never becomes an element; the card's own round heading is the only <b>.
  expect([...run.querySelectorAll("b")].filter((node) => node.textContent === "bold")).toHaveLength(0);
  expect(run.textContent).toContain("</script><img src=x onerror=alert(1)>");
  // An outcome that is not a known verdict is reported in its own words, as text.
  const outcome = run.querySelector(".run-card-outcome");
  expect(outcome.textContent).toBe(`Reported as ${HOSTILE}`);
  expect(outcome.children).toHaveLength(0);
  expect(run.querySelector(".run-bead.is-unknown .run-pick")?.getAttribute("aria-label")).toBe(`Round 1, reported as ${HOSTILE}, 1 critical note`);
});

test("lists each reviewer's findings on its round, and on the confirming round the fixes, each commit linked", async () => {
  const view = reportView();
  const summary = summarize(view, { runId: "run-7", status: "incomplete", open: true, durationSeconds: 3000, bytes: 4000 }, readings());
  const page = render(fixtureDocument(), { "run-7": summary });
  const [latest, first] = await open(fixtureDocument(), { steps: [{ click: "#detail .run-pick" }] }, page);
  const findings = (card) => [...card.querySelectorAll(".run-reviewer")].map((group) => [
    group.querySelector(".run-lens-name")?.textContent,
    [...group.querySelectorAll(".run-finding")].map((item) => [item.className, item.querySelector(".run-finding-text")?.textContent,
      item.querySelector(".run-fate")?.textContent ?? null]),
  ]);
  // Round 1 lists each reviewer's findings, worst first, and says once below what became of them.
  const one = first.app.querySelector("#detail .run-card");
  expect(findings(one)).toEqual([
    ["Testing", [["run-finding is-p1", "A retry after a timeout charges twice.", null], ["run-finding is-p2", "No test covers a dropped second attempt.", null]]],
    ["Correctness", [["run-finding is-p2", "The receipt keeps the first attempt's total.", null]]],
  ]);
  // Each severity is said once, as a band over its findings, with the fate they share: here each band holds one.
  expect([...one.querySelectorAll(".run-band")].map((band) => band.textContent)).toEqual(["Serious · fixed", "Moderate · open", "Moderate · dropped"]);
  expect(one.querySelector(".run-settled")?.textContent).toBe("1 of this round's 3 notes was fixed in abc1234, and round 2 confirmed it. 1 is still open.");
  // Counts are the findings' own, so the card does not repeat them.
  expect(one.querySelector(".run-card-notes")).toBeNull();
  // Round 2, the confirming round, names the fix it confirmed, linked to its commit.
  const two = latest.app.querySelector("#detail .run-card");
  expect(findings(two)).toEqual([
    ["Testing", []],
    // Every finding on the round is still open, so the line says it once and the finding carries no state.
    ["Correctness", [["run-finding is-p3", "The retry log line repeats the order id.", null]]],
  ]);
  expect(two.querySelector(".run-reviewer .run-quiet")?.textContent).toBe("nothing raised");
  expect(two.querySelector(".run-settled")?.textContent).toBe("This round confirmed 2 earlier notes: 1 fixed in abc1234, 1 withdrawn.");
  const link = two.querySelector(".run-settled a.run-commit");
  expect(link.getAttribute("href")).toBe(`https://github.com/acme/shop/commit/${FIX}`);
  expect(link.getAttribute("rel")).toBe("noopener noreferrer");
});

test("shows a round's counts with a quiet note when its report could not be read", async () => {
  const view = reportView();
  const summary = summarize(view, { runId: "run-7", status: "incomplete", open: true, durationSeconds: 3000, bytes: 4000 },
    readings({ "artifact-round-2": null }));
  const [{ app }] = await open(fixtureDocument(), {}, render(fixtureDocument(), { "run-7": summary }));
  const card = app.querySelector("#detail .run-card");
  expect([...card.querySelectorAll(".run-card-notes > *")].map((part) => part.textContent)).toEqual(["1 note", "1 minor", "details unavailable"]);
  expect(card.querySelector(".run-finding")).toBeNull();
});

test("never lets report text become markup, nor a fix commit become a link unless it is a commit id", async () => {
  const round = { round: 1, at: "2026-10-22T04:40:00Z", outcome: "changes", findings: { P0: 1, P1: 0, P2: 0, P3: 0 },
    raised: [{ id: HOSTILE, lens: HOSTILE, severity: HOSTILE, summary: HOSTILE, state: HOSTILE, deferredIssue: null }],
    settled: [{ id: "x", state: "fixed", fixCommit: "javascript:alert(1)", deferredIssue: null }, { id: "y", state: "fixed", fixCommit: FIX, deferredIssue: null }] };
  const summary = { runId: "run-7", ticket: null, open: true, status: null, startedAt: null, lastAt: null, durationSeconds: null, rounds: 1, findings: null, roundDetail: [round] };
  const [{ app }] = await open(fixtureDocument(), {}, render(fixtureDocument(), { "run-7": summary }));
  const card = app.querySelector("#detail .run-card");
  expect(card.querySelector("img")).toBeNull();
  expect([...card.querySelectorAll("b")].filter((node) => node.textContent === "bold")).toHaveLength(0);
  // A summary stored without a full stop gets one.
  expect(card.querySelector(".run-finding-text")?.textContent).toBe(`${HOSTILE}.`);
  // Its fate is its band's, said in the band's own text.
  expect(card.querySelector(".run-band")?.textContent).toBe(`Minor · ${HOSTILE}`);
  // The javascript-shaped commit stays text; only the real commit id is linked.
  expect([...card.querySelectorAll("a")].map((link) => link.getAttribute("href"))).toEqual([`https://github.com/acme/shop/commit/${FIX}`]);
  expect([...card.querySelectorAll("code.run-commit")].map((code) => code.textContent)).toEqual(["javascr"]);
});

test("keeps keyboard focus on the round picked, by updating the beads in place", async () => {
  const view = readJson(path.join(SOURCE, "run-view.json"));
  const summary = summarize(view, { runId: "run-7", status: "incomplete", open: true, durationSeconds: 3000, bytes: 4000 });
  const [, picked] = await open(fixtureDocument(), { steps: [{ click: "#detail .run-pick" }] }, render(fixtureDocument(), { "run-7": summary }));
  expect(picked.focused).toBe("round:run-7:1");
  expect([...picked.app.querySelectorAll("#detail .run-pick")].map((pick) => pick.getAttribute("aria-pressed"))).toEqual(["true", "false"]);
  expect(picked.app.querySelector("#detail .run-card .run-card-head b")?.textContent).toBe("Round 1");
});

test("keeps the picked round through a live redraw", async () => {
  const view = readJson(path.join(SOURCE, "run-view.json"));
  const summary = summarize(view, { runId: "run-7", status: "incomplete", open: true, durationSeconds: 3000, bytes: 4000 });
  const [, picked, pushed] = await open(fixtureDocument(), { store: { read: "pending" }, steps: [{ click: "#detail .run-pick" }, { push: fixtureDocument() }] },
    render(fixtureDocument(), { "run-7": summary }));
  expect(picked.app.querySelector("#detail .run-card .run-card-head b")?.textContent).toBe("Round 1");
  expect(pushed.app.querySelector("#detail .run-card .run-card-head b")?.textContent).toBe("Round 1");
  expect([...pushed.app.querySelectorAll("#detail .run-pick")].map((pick) => pick.getAttribute("aria-pressed"))).toEqual(["true", "false"]);
});

test("shows the latest round when the picked one is past the run's rounds", async () => {
  const round = (number) => ({ round: number, at: `2026-10-22T04:${10 + number}:00Z`, outcome: "changes", findings: null });
  const summary = (count) => ({ runId: "run-7", ticket: null, open: true, status: null, startedAt: null, lastAt: null, durationSeconds: null,
    rounds: count, findings: null, roundDetail: Array.from({ length: count }, (_, index) => round(index + 1)) });
  const [, picked, pushed, refreshed] = await open(fixtureDocument(), {
    rendered: render(fixtureDocument(), { "run-7": summary(2) }),
    store: { read: "pending" },
    steps: [{ click: "#detail .run-pick", index: 2 }, { push: fixtureDocument() }, { wait: 3300 }],
  }, render(fixtureDocument(), { "run-7": summary(3) }));
  expect(picked.app.querySelector("#detail .run-card .run-card-head b")?.textContent).toBe("Round 3");
  expect(pushed.app.querySelector("#detail .run-card .run-card-head b")?.textContent).toBe("Round 3");
  // The run's summary now has two rounds, so the third cannot be shown: the latest is.
  expect(refreshed.app.querySelectorAll("#detail .run-pick")).toHaveLength(2);
  expect(refreshed.app.querySelector("#detail .run-card .run-card-head b")?.textContent).toBe("Round 2");
  expect([...refreshed.app.querySelectorAll("#detail .run-pick")].map((pick) => pick.getAttribute("aria-pressed"))).toEqual(["false", "true"]);
});

test("takes a round's lens verdicts from the record's review.round entry only when the run gives none", async () => {
  const document = fixtureDocument();
  const entry = (round, verdicts) => ({ at: "2026-10-22T04:59:00Z", id: 10 + round, kind: "review.round", lane: "payments",
    subject: "PAY-2361", data: { round, startedAt: "2026-10-22T04:50:00Z", finishedAt: "2026-10-22T04:59:00Z", verdicts, findings: { P0: 0, P1: 0, P2: 0, P3: 0 } } });
  document.journal.push(entry(1, { "lens.outcome-correctness": "approve", "lens.adversarial-testing": "changes" }), entry(2, { "lens.outcome-correctness": "changes" }));
  const summary = { runId: "run-7", ticket: null, open: true, status: null, startedAt: null, lastAt: null, durationSeconds: null, rounds: 2, findings: null,
    roundDetail: [
      { round: 1, at: "2026-10-22T04:40:00Z", outcome: "changes", findings: null },
      { round: 2, at: "2026-10-22T04:58:00Z", outcome: "approve", findings: null, verdicts: { "lens.outcome-correctness": "approve" } },
    ] };
  const [latest, first] = await open(document, { steps: [{ click: "#detail .run-pick" }] }, render(document, { "run-7": summary }));
  // The run's own verdicts stand over the record's.
  expect(reviewers(latest.app.querySelector("#detail"))).toEqual([["Correctness", null]]);
  expect(reviewers(first.app.querySelector("#detail"))).toEqual([["Testing", null], ["Correctness", "approved"]]);
});

test("fills a lens the run leaves out or calls unknown from the record, keeps the run's own, and reads a missing outcome from them", async () => {
  const document = fixtureDocument();
  document.journal.push({ at: "2026-10-22T04:59:00Z", id: 11, kind: "review.round", lane: "payments", subject: "PAY-2361",
    data: { round: 1, startedAt: "2026-10-22T04:50:00Z", finishedAt: "2026-10-22T04:59:00Z",
      verdicts: { "lens.outcome-correctness": "changes", "lens.adversarial-testing": "approve", "lens.perf": "approve" }, findings: { P0: 0, P1: 0, P2: 0, P3: 0 } } });
  const summary = { runId: "run-7", ticket: null, open: true, status: null, startedAt: null, lastAt: null, durationSeconds: null, rounds: 1, findings: null,
    roundDetail: [{ round: 1, at: "2026-10-22T04:40:00Z", outcome: null, findings: null,
      verdicts: { "lens.outcome-correctness": "approve", "lens.adversarial-testing": "unknown" } }] };
  const [shown] = await open(document, {}, render(document, { "run-7": summary }));
  const detail = shown.app.querySelector("#detail");
  // Correctness keeps the run's approve over the record's changes; Testing's unknown and the missing Perf take the
  // record's approve; every lens approving, the round with no outcome reads as approved, so no chip differs from it.
  expect(detail.querySelector(".run-card").textContent).toContain("Round 1Approved");
  expect(reviewers(detail)).toEqual([["Testing", null], ["Correctness", null], ["Perf", null]]);
});

test("tells each round's time from the round before it, and colours each badge by its worst note", async () => {
  // The page runs in UTC with Date.now fixed at NOW, so its "yesterday" and "today" are NOW's UTC days.
  const now = new Date(NOW);
  const yesterdayNoon = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() - 1, 12, 0));
  const todayLate = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), 0, 30));
  const start = Date.parse("2026-10-15T10:00:00Z");
  const at = (offsetMinutes) => new Date(start + offsetMinutes * 60000).toISOString();
  const summary = {
    runId: "run-7", ticket: null, open: false, status: null, startedAt: yesterdayNoon.toISOString(), lastAt: todayLate.toISOString(), durationSeconds: null,
    rounds: 9, findings: null,
    roundDetail: [
      { round: 5, at: at(0), outcome: "changes", findings: { P0: 1, P1: 0, P2: 2, P3: 0 } },
      { round: 6, at: at(0.25), outcome: "changes", findings: { P0: 0, P1: 0, P2: 1, P3: 1 } },
      { round: 7, at: at(0.25 + 125), outcome: "changes", findings: { P0: 0, P1: 0, P2: 0, P3: 2 } },
      { round: 8, at: at(0.25 + 125 + 3 * 1440), outcome: "changes", findings: { P0: 0, P1: 0, P2: 0, P3: 0 } },
      { round: 9, at: at(60), outcome: "approve", findings: null,
        verdicts: { "lens.outcome-correctness": "approve", "lens.adversarial-testing": "changes", "lens.security": "blocked" } },
    ],
  };
  const [{ app }] = await open(fixtureDocument(), {}, render(fixtureDocument(), { "run-7": summary }));
  const run = app.querySelector("#detail .d-run");
  // The card leaves the count of notes raised to the reports; the rounds keep their own numbers.
  expect(run.querySelector(".run-story")).toBeNull();
  expect([...run.querySelectorAll(".run-bead .run-dot")].map((dot) => dot.textContent)).toEqual(["5", "6", "7", "8", "9"]);
  // A landed story's card has no state line, so the summary's own sentence still counts by the rounds' own numbers.
  const landedCard = async (runs) => {
    const landed = fixtureDocument();
    landed.state.queue.find((entry) => entry.subject === "PAY-2361").stage = "merged";
    const [, shown] = await open(landed, { steps: [{ click: ':is(.stop-btn, .mg-tick)[data-subject="PAY-2361"]' }] }, render(landed, { "run-7": runs }));
    expect(shown.app.querySelector("#detail .d-state")).toBeNull();
    return shown.app.querySelector("#detail .d-run .run-story")?.textContent;
  };
  expect(await landedCard(summary)).toBe("Approved on round 9 · 1 critical note, 3 moderate notes, 3 minor notes raised");
  const beads = [...run.querySelectorAll(".run-bead")];
  expect(beads.map((bead) => bead.querySelector(".run-badge")?.className ?? null)).toEqual(
    ["run-badge is-p0", "run-badge is-p2", "run-badge is-p3", null, null]);
  const times = beads.map((bead) => bead.querySelector(".run-at")?.textContent ?? "");
  expect(times.slice(1, 4)).toEqual(["moments later", "2 h 5 min later", "3 days later"]);
  // A round that closed before the one before it shows its own time instead of a gap.
  expect(times[4]).not.toMatch(/later$/);
  expect(times[4]).toMatch(/[0-9]+:[0-9]{2} [ap]m$/);
  // A round every lens approved with notes still open says that, and only a missing outcome reads as not reported.
  const told = await open(fixtureDocument(), {}, render(fixtureDocument(), { "run-7": { ...summary, rounds: 2, roundDetail: [
    { round: 1, at: at(0), outcome: null, findings: { P0: 0, P1: 0, P2: 0, P3: 0 } },
    { round: 2, at: at(5), outcome: "notes-open", findings: { P0: 0, P1: 0, P2: 0, P3: 5 }, verdicts: { "lens.outcome-correctness": "approve", "lens.adversarial-testing": "approve" } }] } }));
  const toldRun = told[0].app.querySelector("#detail .d-run");
  // The card leaves the summary's sentence to the reports; the beads, picks and round card still say notes are open.
  expect(toldRun.querySelector(".run-story")).toBeNull();
  expect(await landedCard({ ...summary, rounds: 2, roundDetail: [
    { round: 1, at: at(0), outcome: null, findings: { P0: 0, P1: 0, P2: 0, P3: 0 } },
    { round: 2, at: at(5), outcome: "notes-open", findings: { P0: 0, P1: 0, P2: 0, P3: 5 }, verdicts: { "lens.outcome-correctness": "approve", "lens.adversarial-testing": "approve" } }] }))
    .toBe("Round 2 approved, notes open · 5 minor notes raised");
  expect([...toldRun.querySelectorAll(".run-bead")].map((bead) => bead.className)).toEqual(["run-bead is-unknown", "run-bead is-notes-open"]);
  expect([...toldRun.querySelectorAll(".run-pick")].map((pick) => pick.getAttribute("aria-label"))).toEqual(
    ["Round 1, outcome not reported, nothing raised", "Round 2, approved, notes open, 5 minor notes"]);
  expect(toldRun.querySelector(".run-card").className).toBe("run-card is-notes-open");
  expect(toldRun.querySelector(".run-card-outcome")?.textContent).toBe("Approved, notes open");
  // A lens verdict that is neither approval nor changes is shown as said.
  expect([...run.querySelectorAll(".run-card .run-lens")].map((lens) => lens.className)).toEqual(
    ["run-lens is-changes", "run-lens is-approve", "run-lens is-unknown"]);
  expect(reviewers(run)).toEqual([["Testing", "asked for changes"], ["Correctness", null], ["Security", "blocked"]]);
  // A run that began yesterday and ended today says both days.
  expect(run.querySelector(".run-start")?.textContent).toBe("yesterday 12:00 pm");
  expect(run.querySelector(".run-end")?.textContent).toBe("today 12:30 am");
});

test("draws whatever the record has, and says so when it has nothing to draw", async () => {
  for (const document of [{ state: {} }, { state: { meta: {}, queue: null, lanes: "x" }, journal: [null, 3] }, { state: { meta: { checking: { now: { steps: [null, {}] } } } } }]) {
    const [{ app }] = await open(document);
    expect(app.querySelector("#now h1.title")?.textContent).toBe("Delivery");
    // No tracker item and no start: the kicker is only the repository the configuration names, never an empty line.
    expect(app.querySelector("#now .kicker")?.textContent).toBe("acme/shop");
    expect(app.querySelector("#line")?.textContent).toContain("No work on the line yet.");
    expect(app.querySelector("#left .left-number")?.textContent).toBe("0pieces to go");
  }
  expect((await open({}))[0].text).toContain("The delivery record could not be read.");
});

test("follows the live store: its pushes, its read, and its connection", async () => {
  const later = fixtureDocument();
  later.state.meta.headline = "Checkout resilience, later";
  later.state.queue[2].stage = "merged";
  const [before, pushed, down, ignored] = await open(fixtureDocument(), {
    store: { read: "pending" },
    steps: [{ push: later }, { status: false }, { push: { nope: true } }],
  });
  const headline = (snapshot) => snapshot.app.querySelector("#now h1.title")?.textContent;
  expect(headline(before)).toBe("Checkout resilience");
  expect(headline(pushed)).toBe("Checkout resilience, later");
  expect(pushed.app.querySelector("#now .now-sentence")?.textContent).toBe("2 of 8 stories are in. PAY-2362 is being checked.");
  expect(pushed.source).toBe("live");
  expect(pushed.app.querySelector(".since")?.textContent).toContain("Live");
  expect(down.app.querySelector(".since")?.textContent).toContain("Reconnecting. Showing the last update.");
  expect(headline(down)).toBe("Checkout resilience, later");
  // A pushed answer that is not a record changes nothing.
  expect(headline(ignored)).toBe("Checkout resilience, later");
});

test("marks what changed since the last update, as the earlier map did", async () => {
  const later = fixtureDocument();
  later.state.queue[2].stage = "merged";
  later.state.meta.checking = { now: null, next: [] };
  later.state.lanes[1].state = "handed";
  later.state.followups.push({ id: "f-new", title: "Show the retry count to support", reference: "PAY-2399" });
  later.journal.push({ at: "2026-10-22T05:09:00Z", id: 11, kind: "candidate.merged", lane: "payments", subject: "PAY-2361", data: { head: "6".repeat(40) } });
  // Pushed as the live server sends a record: with the story the narrator tells of it.
  const [, pushed] = await open(fixtureDocument(), { store: { read: "pending" }, steps: [{ push: told(later) }] });
  const app = pushed.app;
  // The story that just landed lands as its tick on the line, and its row's folded bar grows to take it in.
  expect(app.querySelector('#line .stop-btn[data-subject="PAY-2361"]')).toBeNull();
  expect(app.querySelector('.mg-tick[data-subject="PAY-2361"]')?.getAttribute("class")).toBe("mg-tick landed landing");
  expect([...app.querySelectorAll("#line .seg.fold")].map((fold) => [fold.className, fold.textContent])).toEqual([["seg fold grew", "2 in"]]);
  expect(app.querySelector(".journey .mark")?.className).toContain("moved");
  expect(app.querySelector(".left-number")?.textContent).toBe("6pieces to go");
  expect(app.querySelectorAll(".dots i.closing")).toHaveLength(1);
  expect([...app.querySelectorAll(".person.changed h3")].map((name) => name.textContent)).toEqual(["Storefront"]);
  // The story's new beat arrives as a new row does; the beats it already held stay as they were.
  expect([...app.querySelectorAll("#happened .beat.fresh > time")].map((time) => time.getAttribute("datetime"))).toEqual(["2026-10-22T05:09:00Z"]);
  expect([...app.querySelectorAll(".parked li.fresh")].map((item) => item.textContent)).toEqual(["PAY-2399Show the retry count to support"]);
  expect(app.querySelector("#now .facts > .fact:nth-child(2)")?.textContent).toBe("Last landedRetry card payments once on a dropped connectionPAY-2361 · #1106 · a minute ago");
});

test("shows pieces checked as one batch together, each with its change request", async () => {
  // As the runner writes a batch: every member in checks, one journal start per member, each with its own time.
  const batch = () => {
    const document = fixtureDocument();
    const members = { batch: ["PAY-2361", "PAY-2362"] };
    document.state.queue[3].stage = "checking";
    document.state.meta.checking.now.title = "Batch of 2: PAY-2361, PAY-2362";
    document.journal.push(
      { at: "2026-10-22T05:05:00.120431Z", id: 11, kind: "check.started", lane: "payments", subject: "PAY-2361", data: members },
      { at: "2026-10-22T05:05:00.187902Z", id: 12, kind: "check.started", lane: "storefront", subject: "PAY-2362", data: members },
    );
    return document;
  };
  const [{ app }] = await open(batch());
  const checking = app.querySelector(".checking");
  expect(checking.querySelector(".ck-h .ck-h-words")?.textContent).toBe("Being checked together · 2 pieces");
  expect(app.querySelector("#now .now-sentence")?.textContent).toMatch(/ PAY-2361 and PAY-2362 are being checked together\.$/);
  expect([...checking.querySelectorAll(".ck-members li a")].map((link) => link.getAttribute("href"))).toEqual([
    "https://github.com/acme/shop/pull/1106", "https://github.com/acme/shop/pull/1107"]);
  expect(checking.textContent).toContain("One test run for all of them; each lands only if it matches what was tested");
  expect(app.querySelector("#detail .d-batch")?.textContent).toBe("Checked together with PAY-2362; lands in order once the shared test run passes.");

  // The first member lands: it stays listed as landed while the other is still in checks.
  const landing = batch();
  landing.state.queue[2].stage = "merged";
  landing.state.meta.checking.now.subject = "PAY-2362";
  const [{ app: landingApp }] = await open(landing);
  expect(landingApp.querySelector(".ck-h .ck-h-words")?.textContent).toBe("Landing together · 1 of 2 in");
  expect(landingApp.querySelector(".ck-members li.in")?.textContent).toContain("landed");

  // A member sent back to the queue leaves one piece in checks: that is a solo check, not the old batch.
  const split = batch();
  split.state.queue[3].stage = "queued";
  const [{ app: splitApp }] = await open(split);
  expect(splitApp.querySelector(".ck-h .ck-h-words")?.textContent).toBe("Checking · PAY-2361");
  // A failed batch still lands the pieces ahead of the one that broke it; the failures carry every member's logs.
  const failing = batch();
  failing.state.meta.checking.now.steps = [{ label: "shop.check.aa", state: "failed" }, { label: "shop.check.bb", state: "running" }];
  failing.state.queue[3].checks = [{ id: "shop.check.aa", state: "failed", log: "logs/batch-aa.log" }];
  failing.journal.push({ at: "2026-10-22T05:05:50Z", id: 13, kind: "check.failed", lane: "storefront", subject: "PAY-2362", because: [12],
    data: { check: "shop.check.aa", timedOut: false, failing: [], more: 0, log: "logs/batch-aa.log" } },
  { at: "2026-10-22T05:06:00Z", id: 14, kind: "blocker.recorded", lane: null, subject: "PAY-2362", because: [13], data: { text: "shop.check.aa fails on the receipt page." } });
  const [{ app: failingApp }] = await open(failing);
  // The outcome is the header's; below it only what the header can't say: what can still land.
  expect(failingApp.querySelector(".ck-h-words")?.textContent).toBe("Won't land as one · 2 pieces");
  expect(failingApp.querySelector(".ck-verdict")?.textContent).toBe("The pieces ahead of the one that broke it can still land.");
  expect(failingApp.querySelector(".ck-fails li")?.textContent).toContain("Log: logs/batch-aa.log");
  expect(failingApp.querySelector(".ck-fails li .ck-note")?.textContent).toBe("Work was blocked on PAY-2362. shop.check.aa fails on the receipt page.");

  // A member carried out of a failed batch and checked again on its own is not in the old batch any more.
  const carried = batch();
  carried.state.queue[2].stage = "merged";
  carried.state.meta.checking.now = { subject: "PAY-2362", title: "Keep the order number on the receipt page", startedAt: "2026-10-22T05:09:00Z", steps: [] };
  carried.journal.push({ at: "2026-10-22T05:09:00.004211Z", id: 13, kind: "check.started", lane: "storefront", subject: "PAY-2362", data: {} });
  const [{ app: carriedApp }] = await open(carried);
  expect(carriedApp.querySelector(".ck-h .ck-h-words")?.textContent).toBe("Checking · PAY-2362");
  expect(carriedApp.querySelector("#detail .d-batch")).toBeNull();
  // The same batch started twice counts each member once, and a lane's note between the starts changes nothing.
  const twice = batch();
  const [first, second] = twice.journal.slice(-2);
  twice.journal.push({ ...first, id: 13 }, { at: "2026-10-22T05:05:00.150000Z", id: 14, kind: "decision.recorded", lane: "ops", subject: null,
    data: { text: "A note", why: "The lane said so." } }, { ...second, id: 15 });
  const [{ app: twiceApp }] = await open(twice);
  expect(twiceApp.querySelector(".ck-h .ck-h-words")?.textContent).toBe("Being checked together · 2 pieces");
  // Pieces in checks that the latest batch start does not cover are not a batch either.
  const [{ app: solo }] = await open(fixtureDocument());
  expect(solo.querySelector(".ck-h .ck-h-words")?.textContent).toBe("Checking · PAY-2361");
});

test("keeps a hand-over the lead has not accepted apart from the work ready to check", async () => {
  const document = fixtureDocument();
  document.state.queue[4].pending = true;
  document.state.meta.checking = { now: null, next: [] };
  const [{ app }] = await open(document);
  expect(app.querySelector(':is(.stop-btn, .mg-tick)[data-subject="PAY-2363"]')?.className).toBe("stop-btn ready pending");
  const checking = app.querySelector(".checking").textContent;
  expect(checking).not.toContain("ready to be checked");
  expect(checking).toContain("1 more is waiting for the lead to accept the hand-over.");
  expect(app.querySelector(':is(.stop-btn, .mg-tick)[data-subject="PAY-2363"]')?.getAttribute("aria-label")).toContain("Handed over, waiting for the lead to accept");
});

test("shows a lead's status whole, and a broken main line as needing attention", async () => {
  const document = fixtureDocument();
  document.status = { source: "override", text: "Pausing merges · back after the deploy", expiresAt: "2026-10-22T06:00:00Z" };
  document.journal.push({ at: "2026-10-22T05:08:00Z", id: 11, kind: "base.broken", lane: null, subject: null, data: { source: "queue", detail: "Typecheck fails on main" } });
  const [{ app }] = await open(document);
  expect(app.querySelector(".say")?.textContent).toBe("Pausing merges · back after the deploy");
  expect(app.querySelector(".attention")).toBeNull();  // the supervisor's "Needs you" names the break; the page words none
});

test("keeps a newer push over a late read, and works with a store that cannot subscribe or report status", async () => {
  const pushed = fixtureDocument();
  pushed.state.meta.headline = "Pushed";
  const read = fixtureDocument();
  read.state.meta.headline = "Read late";
  const headline = (snapshot) => snapshot.app.querySelector("#now h1.title")?.textContent;
  const [, afterPush, afterRead] = await open(fixtureDocument(), { store: { read: "manual" }, steps: [{ push: pushed }, { resolve: read }] });
  expect(headline(afterPush)).toBe("Pushed");
  expect(headline(afterRead)).toBe("Pushed");
  const [, noSubscribe] = await open(fixtureDocument(), { store: { read, subscribeThrows: true }, steps: [{ wait: 20 }] });
  expect(headline(noSubscribe)).toBe("Read late");
  const [, noStatus] = await open(fixtureDocument(), { store: { read: "pending", onStatusThrows: true }, steps: [{ push: pushed }] });
  expect(headline(noStatus)).toBe("Pushed");
});

test("keeps the chosen stop, the open history, every open fold and keyboard focus through an update", async () => {
  const later = fixtureDocument();
  later.state.meta.headline = "Later";
  const page = render(fixtureDocument());
  // Opening the history by its summary moves focus there; focus goes back to the stop before the update.
  const [, chosen, opened, , pushed] = await open(fixtureDocument(), {
    store: { read: "pending" },
    steps: [{ click: ':is(.stop-btn, .mg-tick)[data-subject="PAY-2358"]' }, { click: "#detail details.mh summary" },
      { click: ':is(.stop-btn, .mg-tick)[data-subject="PAY-2358"]' }, { push: later }],
  }, page);
  // A piece is chosen on its stop and its tick alike; landed, its tick is what is chosen and focused.
  const pressed = (snapshot) => [...new Set([...snapshot.app.querySelectorAll('#line :is(.stop-btn, .mg-tick)[aria-pressed="true"]')].map((stop) => stop.getAttribute("data-subject")))];
  expect(pressed(chosen)).toEqual(["PAY-2358"]);
  expect(chosen.app.querySelector("#detail .d1")?.textContent).toBe("Hold the cart through a payment redirect");
  expect(opened.app.querySelector("#detail details.mh")?.hasAttribute("open")).toBe(true);
  expect(pressed(pushed)).toEqual(["PAY-2358"]);
  expect(pushed.app.querySelector("#detail details.mh")?.hasAttribute("open")).toBe(true);
  expect(pushed.focused).toBe("PAY-2358");
  // Every fold is the page's one fold, and each keeps its own place: the checking sheet's list stays open too.
  const [, sheet, redrawn] = await open(fixtureDocument(), {
    store: { read: "pending" }, steps: [{ click: "#now .ck-chosen > summary" }, { push: later }] }, page);
  expect(sheet.app.querySelector("#now .ck-chosen")?.hasAttribute("open")).toBe(true);
  expect(redrawn.app.querySelector("#now .ck-chosen")?.hasAttribute("open")).toBe(true);
});

test("draws again on a status only when the connection changes, so an open card stays open", async () => {
  const hover = { hover: '#line .stop-label [data-ticket="PAY-2361"]' };
  const [, , opened, repeated, dropped] = await open(fixtureDocument(), {
    store: { read: "pending" },
    steps: [{ push: fixtureDocument() }, hover, { status: true }, { status: false }],
  });
  const card = (snapshot) => snapshot.app.querySelector(".issue-card");
  expect(card(opened).hasAttribute("hidden")).toBe(false);
  // The adapter reports "connected" with every pushed record; a status already shown draws nothing.
  expect(card(repeated).hasAttribute("hidden")).toBe(false);
  // A real change of connection draws again, and a redraw closes the card.
  expect(card(dropped).hasAttribute("hidden")).toBe(true);
});

// Re-derived for the page controller's rule that pointing names and lights but never picks (decision 6): a stop picked by
// a click is kept through an update, and pointing at another stop on the way changes neither the pick nor the panel.
test("keeps a stop chosen by a click through an update, whatever the pointer passes over", async () => {
  const later = fixtureDocument();
  later.state.meta.headline = "Later";
  const [, chosen, pointed, pushed] = await open(fixtureDocument(), { store: { read: "pending" }, steps: [
    { click: ':is(.stop-btn, .mg-tick)[data-subject="PAY-2358"]' }, { hover: '.stop-btn' }, { push: later }] });
  for (const shot of [chosen, pointed, pushed]) {
    expect(shot.app.querySelector("#detail .d1")?.textContent).toBe("Hold the cart through a payment redirect");
    expect(shot.app.querySelector('.stop-btn').getAttribute("aria-pressed")).toBe("false");
  }
});

test("links only the configured tracker's ids and the first forge's change requests, and opens them apart from the page", async () => {
  const document = fixtureDocument();
  document.state.followups.push({ id: "f-x", title: "Look-alike", reference: "PAY-1x" }, { id: "f-y", title: "Spaced", reference: " PAY-2370" });
  document.state.queue[0].changeRequest = "evil#1";
  document.state.queue[1].changeRequest = "shop #2";
  document.state.queue[3].changeRequest = "shop#1/../x";
  const subjects = ["PAY-2358", "PAY-2360", "PAY-2362"];
  const [{ app }, ...panels] = await open(document, { steps: subjects.map((subject) => ({ click: `#line :is(.stop-btn, .mg-tick)[data-subject="${subject}"]` })) });
  for (const reference of ["PAY-1x", " PAY-2370"]) {
    const node = [...app.querySelectorAll("#parked [data-ticket]")].find((id) => id.getAttribute("data-ticket") === reference);
    expect(node.tagName).toBe("SPAN");
    expect(node.getAttribute("tabindex")).toBe("0");
  }
  // Each piece's change request, as its panel names it, opened from its stop or, once landed, its tick.
  const numbers = panels.map((panel) => panel.app.querySelector("#detail .d-meta .pr-num"));
  expect(numbers.map((node) => [node.tagName, node.textContent])).toEqual(
    [["SPAN", "evil#1"], ["SPAN", "shop #2"], ["SPAN", "shop#1/../x"]]);
  const outside = [...app.querySelectorAll("a[href^='https://']")];
  expect(outside.length).toBeGreaterThan(10);
  expect(outside.every((link) => link.getAttribute("target") === "_blank" && link.getAttribute("rel") === "noopener noreferrer")).toBe(true);
});

test("labels same-forge pull request URLs by number with repository-aware accessible names", async () => {
  // One configured origin/template supports arbitrary repositories without per-repository entries.
  const config = { ...CONFIG, forges: [...CONFIG.forges,
    { name: "GitHub", repository: "acme/tools", pullUrl: "https://github.com/{repository}/pull/{number}", commitUrl: "https://github.com/{repository}/commit/{sha}" },
    { name: "Bitbucket", repository: "acme/web", pullUrl: "https://bitbucket.org/{repository}/pull-requests/{number}", commitUrl: "https://bitbucket.org/{repository}/commits/{sha}" }] };
  const document = fixtureDocument();
  document.state.queue[0].changeRequest = "https://github.com/acme/shop/pull/1147";
  document.state.queue[1].changeRequest = "https://github.com/acme/tools/pull/122";
  document.state.queue[2].changeRequest = "https://bitbucket.org/acme/web/pull-requests/42";
  document.state.queue[3].changeRequest = "https://github.com.evil.example/acme/shop/pull/9";
  document.state.queue[4].changeRequest = "https://github.com/acme/elsewhere/pull/7";
  const subjects = document.state.queue.slice(0, 5).map((element) => element.subject);
  const [, ...panels] = await open(document, { steps: subjects.map((subject) => ({ click: `#line :is(.stop-btn, .mg-tick)[data-subject="${subject}"]` })) },
    render(document, {}, { config }));
  // Each piece's change request, as its panel names it.
  const byPanel = Object.fromEntries(subjects.map((subject, i) => [subject, panels[i].app.querySelector("#detail .d-meta .pr-num")]));
  const number = (subject) => byPanel[subject];
  expect(subjects.map(number).map((node) => [node.tagName, node.textContent, node.getAttribute("href")])).toEqual([
    ["A", "#1147", "https://github.com/acme/shop/pull/1147"],
    ["A", "#122", "https://github.com/acme/tools/pull/122"],
    ["A", "#42", "https://bitbucket.org/acme/web/pull-requests/42"],
    ["SPAN", "https://github.com.evil.example/acme/shop/pull/9", null],
    ["A", "#7", "https://github.com/acme/elsewhere/pull/7"],
  ]);
  for (const [index, repository] of [[0, "acme/shop"], [1, "acme/tools"], [2, "acme/web"], [4, "acme/elsewhere"]]) {
    const link = number(subjects[index]);
    expect(link.hasAttribute("title")).toBe(false);
    expect(link.getAttribute("aria-label")).toBe(`Open pull request ${repository} ${link.textContent}`);
  }
});

test("leaves a pull request URL with a trailing slash, and a URL off the forge's pull path, as text", async () => {
  const document = fixtureDocument();
  document.state.queue[0].changeRequest = "https://github.com/acme/shop/pull/1147/";
  document.state.queue[1].changeRequest = "https://github.com/acme/shop/pull-requests/5";
  const [, ...panels] = await open(document, { steps: ["PAY-2358", "PAY-2360"].map((subject) => ({ click: `#line :is(.stop-btn, .mg-tick)[data-subject="${subject}"]` })) });
  expect(panels.map((panel) => panel.app.querySelector("#detail .d-meta .pr-num")).map((node) => [node.tagName, node.textContent, node.getAttribute("href")])).toEqual([
    // The configured pull path has no trailing slash, so the URL is not one it matches.
    ["SPAN", "https://github.com/acme/shop/pull/1147/", null],
    ["SPAN", "https://github.com/acme/shop/pull-requests/5", null],
  ]);
});

test("filters the story by tab, each the beats of one tone, keeping focus on the tab", async () => {
  const story = block(render(fixtureDocument()), "delivery-state").story;
  const [, decisions, landed, problems, back] = await open(fixtureDocument(), {
    steps: [{ click: '#happened [data-tab="decisions"]' }, { click: '#happened [data-tab="landed"]' }, { click: '#happened [data-tab="problems"]' },
      { click: '#happened [data-tab="all"]' }],
  });
  const shown = (snapshot) => [...snapshot.app.querySelectorAll("#happened [data-beat]")].map((row) => row.getAttribute("data-beat")).sort();
  const toned = (tone) => story.beats.filter((beat) => beat.altitudes.includes("story") && (!tone || beat.tone === tone)).map((beat) => beat.id).sort();
  expect(shown(decisions)).toEqual(toned("decision"));
  expect(shown(landed)).toEqual(toned("landed"));
  expect(shown(problems)).toEqual(toned("problem"));
  expect(shown(back)).toEqual(toned(null));
  expect(toned("decision").length && toned("landed").length && toned("problem").length).toBeTruthy();
  expect(landed.focused).toBe("landed");
  expect(landed.app.querySelector('#happened [data-tab="landed"]')?.getAttribute("aria-pressed")).toBe("true");
  expect(back.focused).toBe("all");
});

test("names a failed check among the problems while its stop is still being worked out", async () => {
  const document = fixtureDocument();
  document.journal.push({ id: 11, at: "2026-10-22T07:00:00Z", kind: "check.failed", lane: "payments", subject: "PAY-2361", because: [10],
    data: { check: "suite", timedOut: false, failing: ["test_alpha"], more: 0, log: "logs/suite.log" } });
  const [, problems] = await open(document, { steps: [{ click: '#happened [data-tab="problems"]' }] });
  const entry = [...problems.app.querySelectorAll("#happened .beat")].find((row) => row.textContent.includes("test_alpha"));
  expect(entry?.querySelector(".beat-said").textContent).toBe("suite failed");
  expect(entry?.querySelector(".g").className).toBe("g stop");
});

test("finds nothing for record values that name built-in properties, and keeps them out of class names", async () => {
  const document = fixtureDocument();
  document.state.lanes[0].id = "constructor";
  document.state.lanes[0].title = "";
  document.state.queue[0].lane = "constructor";
  document.state.lanes[1].state = "toString";
  document.state.lanes[2].state = "x rail";
  document.state.queue[1].stage = "valueOf";
  document.state.queue[2].subject = 2361;
  document.state.meta.checking.now.subject = 2361;
  for (const step of document.state.meta.checking.now.steps) step.state = "chip now";
  const [{ app, text }] = await open(document);
  expect(text).not.toContain("[native code]");
  expect(text).not.toContain("[object Object]");
  expect([...app.querySelectorAll(".chip")].map((chip) => chip.className)).toEqual(["chip handed", "chip", "chip", "chip idle"]);
  expect(new Set([...app.querySelectorAll(".ck-step")].map((step) => step.className))).toEqual(new Set(["ck-step pending"]));
  // An unknown stage is neither ready nor being checked.
  expect(app.querySelector(':is(.stop-btn, .mg-tick)[data-subject="PAY-2360"]')?.className.trim()).toBe("stop-btn unknown");
  // A number for a subject still names its stop and is still the one being checked.
  expect(app.querySelector(':is(.stop-btn, .mg-tick)[data-subject="2361"]')?.className.trim()).toBe("stop-btn now");
  expect(app.querySelector(':is(.stop-btn, .mg-tick)[data-subject="2361"]')?.getAttribute("aria-pressed")).toBe("true");
});

test("reads unreadable times as unknown, never as the start of time", async () => {
  const document = fixtureDocument();
  document.state.meta.updatedAt = "not a time";
  document.state.meta.checking.now.steps[4].startedAt = 12345;
  document.state.meta.checking.now.startedAt = "soon";
  document.state.lanes[3].since = "a while back";
  document.state.leases[0].since = null;
  const [{ app }] = await open(document);
  // With no readable update time, the base head is the fact's value and nothing says when.
  expect(app.querySelector(".since .fact-value")?.textContent).toBe("base aaaaaaa");
  expect(app.querySelector(".since .fact-detail")).toBeNull();
  expect(app.querySelector(".ck-run .sr")?.textContent).toBe("Running storefront build");
  expect(app.querySelector(".leases")?.textContent).toBe("dev-backend held by lead");
  expect(app.querySelectorAll(".person")[3]?.querySelector(".on")).toBeNull();
  expect(app.querySelector(".checking")?.textContent).not.toMatch(/started|[0-9]{3,}d/);
});

test("lists checks by name, ten to a page, says a run is stale after ninety minutes", async () => {
  const steps = (length) => Array.from({ length }, (_, index) => ({ label: `check ${index}`, state: "pending" }));
  const document = fixtureDocument();
  document.state.meta.checking.now.steps = steps(10);
  const ten = (await open(document))[0].app;
  expect([ten.querySelectorAll(".ck-list li").length, ten.querySelector(".ck-pager")]).toEqual([10, null]);
  document.state.meta.checking.now.steps = steps(13);
  const thirteen = (await open(document))[0].app;
  expect([thirteen.querySelectorAll(".ck-list li").length, thirteen.querySelector(".ck-page-where")?.textContent]).toEqual([10, "1–10 of 13"]);
  expect(thirteen.querySelector(".ck-bar")).toBeNull();
  document.state.meta.updatedAt = "2026-10-22T03:40:00Z";
  expect((await open(document))[0].app.querySelector(".since")?.className.trim()).toBe("fact since");
  document.state.meta.updatedAt = "2026-10-22T03:41:00Z";
  expect((await open(document))[0].app.querySelector(".since")?.className.trim()).toBe("fact since");
  document.state.meta.updatedAt = "2026-10-22T03:39:00Z";
  const stale = (await open(document))[0].app.querySelector(".since");
  expect(stale.className).toBe("fact since stale");
  expect(stale.querySelector(".fact-value").textContent).toBe("No update for 1h 31m");
});

test("follows the live server through the adapter it injects into the page", async () => {
  // The page exactly as the server serves it at /view/: the adapter goes in right after the opt-in marker.
  const served = runSync("python3", ["-B", "-c", [
    "import sys; sys.path.insert(0, sys.argv[1]); import render_state as r",
    "sys.stdin.reconfigure(encoding='utf-8'); sys.stdout.reconfigure(encoding='utf-8', newline='\\n')",
    "page = sys.stdin.read()",
    "sys.stdout.write(page.replace(r.LIVE_OPT_IN, r.LIVE_OPT_IN + '\\n<script>\\n' + r._LIVE_ADAPTER + '\\n</script>', 1))",
  ].join("\n"), path.join(ROOT, "skills", "orchestrate-work", "scripts")], { input: render(fixtureDocument()), encoding: "utf8" });
  expect(served.status).toBe(0);
  expect(served.stdout).toContain("new EventSource(\"/events\")");
  const onServer = fixtureDocument();
  onServer.state.meta.headline = "From the server";
  const written = fixtureDocument();
  written.state.meta.headline = "Just written";
  const [, read, pushed, dropped] = await open(fixtureDocument(), { server: { document: onServer }, steps: [{ wait: 20 }, { event: written }, { dropped: true }] }, served.stdout);
  const headline = (snapshot) => snapshot.app.querySelector("#now h1.title")?.textContent;
  expect(headline(read)).toBe("From the server");
  expect(read.app.querySelector(".since")?.textContent).toContain("Connected, waiting for updates");
  expect(headline(pushed)).toBe("Just written");
  expect(pushed.app.querySelector(".since")?.textContent).toContain("Live");
  expect(dropped.app.querySelector(".since")?.textContent).toContain("Reconnecting. Showing the last update.");
  expect(headline(dropped)).toBe("Just written");
});

test("the delivery's name heads the page, without a ticket key the kicker already links, over a one-line kicker", async () => {
  const named = (headline, parent) => {
    const document = fixtureDocument();
    document.state.meta.headline = headline;
    if (parent === undefined) { delete document.state.meta.trackerParent; } else { document.state.meta.trackerParent = parent; }
    return document;
  };
  const shown = async (document) => (await open(document))[0].app;
  // The kicker's own ticket, or no ticket at all: the key goes, and what remains starts with a capital.
  expect((await shown(named("PAY-2354: checkout resilience", "PAY-2354"))).querySelector("#now h1.title").textContent)
    .toBe("Checkout resilience");
  expect((await shown(named("PAY-2354: checkout resilience"))).querySelector("#now h1.title").textContent)
    .toBe("Checkout resilience");
  // A key that doesn't open the name is part of it, and stays.
  expect((await shown(named("Fix PAY-2354: checkout resilience"))).querySelector("#now h1.title").textContent)
    .toBe("Fix PAY-2354: checkout resilience");
  // Another ticket's key says something the kicker doesn't, so it stays.
  const other = await shown(named("PAY-2354: checkout resilience", "PAY-9"));
  expect(other.querySelector("#now h1.title").textContent).toBe("PAY-2354: checkout resilience");
  // The kicker is the ticket and the time, with no state word; with no ticket it is the time alone.
  const kicker = other.querySelector("#now .kicker");
  // The repository leads, then the tracker item, linked, then how long it has run.
  expect([kicker.firstChild.className, kicker.querySelector("a")?.textContent]).toEqual(["kicker-repo", "PAY-9"]);
  expect(kicker.textContent).toMatch(/^acme\/shop · PAY-9 · Started .+ ago$/);
  expect((await shown(named("Checkout resilience"))).querySelector("#now .kicker").textContent).toMatch(/^acme\/shop · Started .+ ago$/);
  // The headline is the name; where the delivery stands is Now's sentence, right under it.
  expect(other.querySelector("#now h1.title .now-sentence")).toBeNull();
  expect(other.querySelector("#now h1.title").nextElementSibling.className).toBe("now-state");
  // It never wraps: a kicker too long for its line ends in an ellipsis.
  const css = readFileSync(path.join(ROOT, "skills/delivery-views/assets/line-map.css"), "utf8");
  // A chapter arrives by fading its rows in; nothing slides.
  expect(css).toContain(".chapter.arrive .inner > * { animation: arrive-fade var(--move) var(--ease) both; }");
  expect(css).toContain("@keyframes arrive-fade { from { opacity: .25; } to { opacity: 1; } }");
  expect(css).not.toMatch(/@keyframes rise\b/);
  expect(css).toContain(".kicker { font-size: 12px; line-height: 16px; font-weight: 500; color: var(--faint); letter-spacing: 0.01em; "
    + "white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }");
  // The name leads in the display face at its largest; Now's sentence rides beside the marks as their caption, in the
  // text face, past a hairline under the name.
  expect(css).toContain(".chapter-now .title { font-size: clamp(38px, 6vw, 64px); font-weight: 300; line-height: 1.04; max-width: 17ch;");
  expect(css).toContain(".now-state { display: grid; grid-template-columns: minmax(240px, 420px) minmax(0, 1fr); "
    + "grid-template-areas: \"marks said\" \"marks fact\";");
  expect(css).toContain(".now-sentence { grid-area: said; margin: -3px 0 0; font-family: var(--text); font-weight: 400;");
  expect(css).not.toContain("steps back to a quiet second line");
  // The skill's page says the same opening.
  const skill = readFileSync(path.join(ROOT, "skills/delivery-views/SKILL.md"), "utf8").replace(/\s+/g, " ");
  expect(skill).toContain("Now's headline is the delivery's name, under its kicker. Beneath it a status row says where the "
    + "delivery stands: up to four marks, with one sentence beside them naming the stage and who it waits on, and at most "
    + "one fact under that sentence.");
  expect(skill).toContain("Now's sentence says \"Delivered <day>: N stories landed.\" only when every piece and every live plan "
    + "unit landed");
  expect(skill).toContain("The line map shows the first as Now's sentence, and the siblings' sentences below it; the Markdown view and "
    + "the built-in page say them as they are.");
});

test("reads the live record once it is open, and says when it cannot", async () => {
  const later = fixtureDocument();
  later.state.meta.headline = "Read from the live record";
  const [, read] = await open(fixtureDocument(), { store: { read: later }, steps: [{ wait: 20 }] });
  expect(read.app.querySelector("#now h1.title")?.textContent).toBe("Read from the live record");
  expect(read.source).toBe("live");
  expect(read.app.querySelector(".since")?.textContent).toContain("Connected, waiting for updates");
  const [, refused] = await open(fixtureDocument(), { store: { read: "reject" }, steps: [{ wait: 20 }] });
  expect(refused.text).toContain("Live record unreadable. Showing the saved view.");
});

test("prints the page for a document on stdin, and nothing for anything else", async () => {
  // A runs command that answers nothing, so the fixture's run-7 is no run this repository recorded.
  const root = repository({ config: CONFIG, runsCommands: {} });
  try {
    const good = renderIn(root, fixtureDocument());
    expect(good.status).toBe(0);
    expect(good.page).toContain('<meta name="delivery-state-live">');
    // The runs command cannot read run-7, so it is unavailable.
    expect(block(good.page, "delivery-runs")).toEqual({ "run-7": { runId: "run-7", unavailable: true } });
    // renderIn sends its document as JSON, so the raw text goes to the same command directly.
    for (const bad of ["not json", "[1]", "null"]) {
      const result = runSync("python3", ["-B", RENDER, "line-map", "--config", ".agents/delivery-views.json", "--binding", ".agents/orchestration.json"],
        { cwd: root, input: bad, encoding: "utf8" });
      expect(result.status).toBe(1);
      expect(result.stdout).toBe("");
      expect(result.stderr).toContain("line-map:");
    }
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});

test("shows a planned story's bound run's rounds before its hand-off", async () => {
  // The record a lane leaves once it binds its run with bind-run: the planned element carries the run, nothing is queued.
  const planned = (runId) => ({ state: { lanes: [], queue: [], planned: [{ subject: "PAY-2370", title: "Work in flight", lane: "storefront",
    stage: "review", ...(runId ? { runId } : {}) }] }, journal: [] });
  const round = { round: 1, at: "2026-10-22T04:40:00Z", outcome: "changes", findings: { P0: 0, P1: 1, P2: 0, P3: 0 },
    raised: [{ id: "F1", lens: "lens.adversarial-testing", severity: "P1", summary: "A row reaches the wait by the wrong path", state: "open",
      deferredIssue: null }], settled: [] };
  const summary = { runId: "run-9", ticket: null, open: true, status: null, startedAt: null, lastAt: null, durationSeconds: null, rounds: 1,
    findings: null, roundDetail: [round] };
  const [bound] = await open(planned("run-9"), {}, render(planned("run-9"), { "run-9": summary }));
  expect(bound.app.querySelector("#detail .d-run-none")).toBeNull();
  expect(bound.app.querySelector("#detail .run-card .run-card-head b")?.textContent).toBe("Round 1");
  expect(bound.app.querySelector("#detail .run-finding-text")?.textContent).toBe("A row reaches the wait by the wrong path.");
  // Without a bound run the same stop has nothing to show until the lane reduces a round.
  const [unbound] = await open(planned(null), {}, render(planned(null), { "run-9": summary }));
  expect(unbound.app.querySelector("#detail .run-card")).toBeNull();
  expect(unbound.app.querySelector("#detail .d-run-none")?.textContent)
    .toBe("No review rounds yet. Each round shows here as soon as the lane reduces it, before the hand-off.");
});

test("a runs event re-fetches the line map's runs at once, without the three seconds a push waits", async () => {
  const page = render(fixtureDocument());
  const live = served(page);
  // Quickened: the three-second wait is held and never runs, so only a re-read that waits for nothing is seen.
  const result = await open(fixtureDocument(), { store: undefined, server: { document: fixtureDocument() }, rendered: live, quicker: 1,
    steps: [{ wait: 20 }, { runs: '{"generation": 1}' }, { asked: 1 }] }, live);
  expect(result.fetched.length >= 1).toBe(true);
});
