import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {test} from "node:test";
import {JSDOM, ResourceLoader} from "jsdom";
import {ROOT, runSync} from "./render-tools.mjs";

const asset = name => readFileSync(new URL("../../skills/delivery-views/assets/" + name, import.meta.url), "utf8");
const base = "http://127.0.0.1:9876/";
const marker = "Private <b id=planted>literal</b>";
const tick = () => new Promise(resolve => setImmediate(resolve));
const result = {status:"approved", scope:"one-delivery", grant:"private-grant", proof:"private-proof", ttl:300};

class Local extends ResourceLoader {
  fetch(url) {
    assert.ok(url.startsWith(base));
    const name = url.slice(base.length);
    assert.ok(["tokens.css", "preview.css", "retrospective.css", "page.js", "retrospective.js"].includes(name));
    return Promise.resolve(Buffer.from(name === "tokens.css" ? asset("line-map.css").split(".theme-switch {")[0] : asset(name)));
  }
}

function report(revision) {
  const omitted = revision === "omitted", reconciled = revision === "reconciled";
  const complete = revision !== "missing" && !omitted;
  const headline = reconciled ? "USD 2.5 less" : "USD 3 less";
  const coverage = reconciled ? "4/4" : complete || omitted ? "3/3" : "2/3";
  const reason = complete ? headline + " per accepted item." : omitted ? "Incomplete roster." : "Missing receipt.";
  const task = {task:"A", title:marker, lane:"lane-1", interval:[0,420000], durationMs:420000,
    waits:[{reason:"Waiting for checks", interval:[180000,300000]}]};
  const draft = revision === "saved" ? {preferences:{intelligence:"economy", autonomy:"guided", assurance:"standard"}} : null;
  return {view:{sourceRevision:revision, delivery:"Sample", headline:marker, notes:[], draft,
    defaults:{intelligence:"balanced", autonomy:"guided", assurance:"standard"},
    timeline:{startedAt:0, elapsedMs:600000, taskMs:840000, waitMs:180000, parallelMs:240000, commonClock:true,
      overlapWaitMs:60000, tasks:[task], publishedAt:null, accepted:["Balance confirmed"], required:1,
      checks:[{task:"A", name:"suite", result:"failed", waived:true}]},
    comparison:{recommendation:complete ? "economy" : null, reasons:complete ? [] : [omitted ? "attempt-gap" : "meter-gap"],
      inherited:{perAccepted:{USD:10}}, selected:{excluded:omitted ? 1 : 0, perAccepted:complete ? {USD:reconciled ? 7.5 : 7} : null}}},
    presentation:{clock:"10 min elapsed", title:complete ? "Consider Economy" : "We can’t tell yet",
      reason:reason + " Proposed costs recorded for " + coverage + " declared attempts.",
      details:[coverage + " declared costs", complete ? headline : omitted ? "1 additional attempt excluded" : "Missing cost"],
      activity:["One review", "Decisions in the delivery journal · #97"], measured:["0 tokens"],
      checks:["A · suite · journal #96 · failed · waived"],
      status:["Released · unverified"]}};
}

async function paired(t, render = report) {
  const dom = new JSDOM(asset("retrospective.html"), {url:base, resources:new Local(), runScripts:"dangerously",
    pretendToBeVisual:true});
  const w = dom.window, d = w.document;
  t.after(() => w.close());
  const jobs = new Map(), log = [];
  const ui = {w, d, revision:"complete", status:200, jobs, log, el:id => d.getElementById(id)};
  w.setInterval = (fn, delay) => jobs.set(delay, fn);
  w.matchMedia = () => ({matches:true});
  w.scrollTo = () => {};
  w.TextDecoder = TextDecoder;
  w.fetch = async (url, init) => {
    const body = JSON.parse(init.body);
    log.push({url, body});
    assert.equal(init.mode, "same-origin");
    assert.equal(init.cache, "no-store");
    assert.equal(init.redirect, "error");
    assert.equal(init.credentials, "omit");
    if (url === "/pair") {
      assert.deepEqual(body, {});
      return {status:200, body:new ReadableStream({start(stream) {
        stream.enqueue(new TextEncoder().encode('{"code":"ABCD-1234"}\n' + JSON.stringify(result) + "\n"));
        stream.close();
      }})};
    }
    assert.ok(url === "/access" || url === "/read");
    for (const name of ["scope", "proof", "grant"]) assert.equal(body[name], result[name]);
    if (url === "/read") assert.equal(body.edit, null);
    const data = url === "/access" ? {ttl:240, sourceRevision:ui.revision} : render(ui.revision);
    const status = ui.status;
    if (url === "/read" && ui.delayed) {
      const wait = ui.delayed;
      ui.delayed = null;
      await wait;
    }
    return {status, json:async () => data};
  };
  await new Promise(resolve => w.addEventListener("load", resolve, {once:true}));
  assert.equal(log.length, 0);
  assert.equal(ui.el("app").textContent, "");
  ui.el("pair").click();
  await tick();
  assert.ok(d.body.textContent.includes(marker));
  assert.equal(ui.el("planted"), null);
  return ui;
}

function measures(d, selector) {
  return Object.fromEntries([...d.querySelectorAll(selector + " dt")].map(dt => [dt.textContent, dt.nextElementSibling.textContent]));
}

test("the actual check evidence leads with failures and keeps each record accessible across refreshes", async t => {
  const run = runSync(process.env.PYTHON || "python3", ["-B", "-c", [
    "import json, runpy",
    "fixture = runpy.run_path('tests/fixtures/model-selection/retrospective.py')",
    "print(json.dumps(fixture['check_samples']()))",
  ].join("\n")], {cwd:ROOT, encoding:"utf8"});
  assert.equal(run.status, 0, run.stderr);
  const samples = JSON.parse(run.stdout);
  for (const [name, data] of Object.entries(samples)) {
    data.view.headline = marker;
    const {d, el} = await paired(t, () => data);
    const records = () => d.querySelector(".check-evidence");
    const groups = () => [...records().querySelectorAll("details")];
    const suite = "Delivery · Integration suite · bbbbbbbbbb · journal #96 · " +
      (name === "budget" ? "over-budget" : "failed");
    const decision = "Decisions in the delivery journal · #97";
    const warnings = [...records().querySelectorAll(":scope > p")].map(p => p.textContent);
    assert.equal([...d.querySelectorAll(".details p")].filter(p => p.textContent === decision).length, 1);
    assert.doesNotMatch(el("app").textContent, /Private decision|private-log|0 known attempts|0 consultations/);
    assert.match(el("app").textContent, /No local attempts recorded/);
    assert.equal(records().querySelector("h3").nextElementSibling.textContent, warnings[0]);
    assert.ok(groups().every(group => !group.open));
    assert.deepEqual([...records().querySelectorAll("p")].map(p => p.textContent).sort(),
      [...data.presentation.checks].sort());
    const labels = groups().map(group => group.querySelector("summary").textContent);
    if (name === "exceptions") {
      assert.equal(records().querySelector("h3").textContent, "7 check records · 4 failed");
      assert.deepEqual(warnings, [
        "SHOP-1 · totals · aaaaaaaaaa · journal #5 · lane evidence · failed",
        "Delivery · test_retry on base · cccccccccc · journal #90 · failed · passed on retry",
        "SHOP-1 · Base rerun · cccccccccc · journal #91 · candidate failed",
        "SHOP-1 · Base rerun · cccccccccc · journal #92 · pre-existing failure",
        "SHOP-1 · slow · aaaaaaaaaa · journal #93 · timed out",
        "Delivery · Integration suite · bbbbbbbbbb · journal #96 · unreadable",
      ]);
      assert.deepEqual(labels, ["Passed · 1 record"]);
      assert.equal(groups()[0].querySelector("p").textContent, "SHOP-2 · ui · passed");
    } else if (name === "short") {
      assert.equal(records().querySelector("h3").textContent, "5 check records · 2 failed · 1 waived");
      assert.deepEqual(warnings, [suite, "SHOP-1 · totals · aaaaaaaaaa · journal #9 · failed · waived"]);
      assert.deepEqual(labels, ["Partial · 1 record", "Unavailable · 1 record", "Selected · execution unverified · 1 record"]);
    } else {
      assert.equal(data.view.timeline.checks.length, 60);
      const result = name === "budget" ? "over budget" : "failed";
      assert.equal(records().querySelector("h3").textContent, "60 check records · 1 " + result);
      assert.deepEqual(warnings, [suite]);
      assert.deepEqual(labels, ["Lane evidence · passed · 17 records", "Passed · 27 records", "Reused · 15 records"]);
      const passed = () => groups()[1].querySelector("summary");
      passed().click();
      passed().focus();
      el("refresh").click();
      await tick();
      assert.equal(d.activeElement, passed());
      assert.deepEqual(groups().map(group => group.open), [false, true, false]);
      assert.equal(groups()[1].querySelectorAll("p").length, 27);
    }
  }
});

function assertStudy({d, el}, complete) {
  const claim = complete ? /USD 3 less/ : /Missing/;
  const coverage = complete ? /3\/3/ : /2\/3/;
  assert.equal(d.querySelector(".study h3").textContent, complete ? "Consider Economy" : "We can’t tell yet");
  assert.ok(d.querySelector("details").open);
  for (const target of [d.querySelector(".study > .note"), d.querySelector(".study .detail"), el("spoken")]) {
    assert.match(target.textContent, claim);
    assert.match(target.textContent, coverage);
  }
  assert.deepEqual(measures(d, ".study"), {"Inherited per acceptance":"USD 10",
    "Proposed per acceptance":complete ? "USD 7" : "Unknown"});
}

test("refresh retracts a savings claim from details, announcement and chosen draft without losing keyboard focus", async t => {
  const ui = await paired(t);
  const {d, w, el} = ui;
  assert.match(el("spoken").textContent, /USD 3 less/);
  assert.match(el("app").textContent, /failed.*waived/);
  assert.match(el("app").textContent, /journal #96.*failed/);
  assert.match(el("app").textContent, /journal · #97/);
  assert.equal(d.querySelectorAll(".trace .pause").length, 1);
  assert.deepEqual(measures(d, ".together"), {"To acceptance":"10 min", "Summed task time":"14 min",
    "Parallel work":"4 min", "Time with a wait":"3 min"});
  const before = ui.log.length;
  el("choose").click();
  assert.match(el("app").textContent, /save economy complete/);
  assert.equal(ui.log.length, before);
  const summary = d.querySelector("summary");
  summary.click();
  summary.focus();
  assertStudy(ui, true);
  ui.revision = "missing";
  el("refresh").click();
  await tick();
  assert.equal(d.activeElement, d.querySelector("summary"));
  assertStudy(ui, false);
  assert.doesNotMatch(d.body.textContent, /USD 3 less|Consider Economy|save economy/);
  assert.match(el("spoken").textContent, /2\/3/);
  assert.equal(el("choose"), null);
  ui.revision = "restored";
  el("refresh").click();
  await tick();
  assertStudy(ui, true);
  assert.ok(el("choose"));
  assert.doesNotMatch(d.documentElement.outerHTML, /private-grant|private-proof|one-delivery/);
  assert.equal(w.location.href, base);
  assert.equal(w.localStorage.length + w.sessionStorage.length, 0);
});

test("a missing retry withholds the affected price until the roster includes it", async t => {
  const ui = await paired(t);
  const {d, el} = ui;
  d.querySelector("summary").click();
  ui.revision = "omitted";
  await ui.jobs.get(1500)();
  assert.equal(measures(d, ".study")["Inherited per acceptance"], "USD 10");
  assert.equal(measures(d, ".study")["Proposed per acceptance"], "Unknown");
  assert.match(d.querySelector(".detail").textContent, /1 additional attempt excluded/);
  assert.match(el("spoken").textContent, /3\/3 declared/);
  assert.doesNotMatch(d.body.textContent, /USD 3 less|Consider Economy/);
  ui.revision = "reconciled";
  await ui.jobs.get(1500)();
  assert.equal(measures(d, ".study")["Proposed per acceptance"], "USD 7.5");
  assert.match(el("spoken").textContent, /USD 2.5 less.*4\/4/);
  assert.doesNotMatch(d.body.textContent, /additional attempt excluded/);
});

test("hiding a paired page immediately clears its report and speech before revoked access can return", async t => {
  const ui = await paired(t);
  const {w, d, el} = ui;
  assert.match(el("spoken").textContent, /USD 3 less/);
  assert.ok(el("app").textContent.includes(marker));
  w.dispatchEvent(new w.Event("pagehide"));
  assert.equal(el("app").textContent, "");
  assert.equal(el("spoken").textContent, "");
  ui.status = 403;
  w.dispatchEvent(new w.Event("pageshow"));
  await tick();
  assert.ok(!d.body.textContent.includes(marker));
  assert.equal(el("app").textContent, "");
  assert.match(el("instruction").textContent, /refused|ended/);
});

test("focus follows a surviving recommendation but does not switch from Economy to Quality", async t => {
  const qualityRevision = "c".repeat(64);
  const ui = await paired(t, revision => {
    const data = report(revision);
    if (revision === qualityRevision) {
      data.view.comparison.recommendation = "quality";
      data.presentation.title = "Consider Quality";
    }
    return data;
  });
  const {d, el} = ui;
  const original = el("choose");
  original.focus();
  original.click();
  ui.revision = "a".repeat(64);
  await ui.jobs.get(1500)();
  assert.notEqual(el("choose"), original);
  assert.equal(d.activeElement, el("choose"));
  assert.equal(el("choose").textContent, "Draft Economy");
  assert.equal(el("save").hidden, true);
  el("choose").click();
  assert.equal(el("save").querySelector("code").textContent, "save economy " + ui.revision);
  ui.revision = qualityRevision;
  await ui.jobs.get(1500)();
  assert.equal(el("choose").textContent, "Draft Quality");
  assert.equal(d.activeElement, d.querySelector(".study summary"));
  assert.equal(el("save").hidden, true);
  assert.doesNotMatch(el("app").textContent, /save economy/);
  el("choose").click();
  assert.equal(el("save").querySelector("code").textContent, "save quality " + qualityRevision);
});

test("manual refresh clears stale savings during a retry even with focus outside the report", async t => {
  const ui = await paired(t);
  const {d, el} = ui;
  el("choose").click();
  el("refresh").focus();
  let first, retry;
  ui.delayed = new Promise(resolve => { first = resolve; });
  el("refresh").click();
  await tick();
  assert.equal(d.activeElement, el("refresh"));
  assert.match(el("spoken").textContent, /USD 3 less.*3\/3/);
  assert.match(el("app").textContent, /save economy complete/);
  ui.revision = "missing";
  ui.delayed = new Promise(resolve => { retry = resolve; });
  first();
  await tick();
  assert.equal(ui.log.filter(item => item.url === "/read").length, 3);
  assert.equal(el("app").textContent, "");
  assert.equal(el("spoken").textContent, "");
  assert.equal(el("choose"), null);
  assert.equal(d.activeElement, el("refresh"));
  retry();
  await tick();
  assert.match(el("spoken").textContent, /2\/3/);
  assert.doesNotMatch(d.body.textContent, /3\/3|USD 3 less|save economy/);
  assert.equal(el("choose"), null);
  assert.equal(d.activeElement, el("refresh"));
});

for (const outcome of ["surviving choice", "withdrawn choice", "focus moved", "access revoked"]) {
  test("an automatic refresh retries a changing revision with " + outcome, async t => {
    const ui = await paired(t);
    const {d, el} = ui;
    el("choose").focus();
    el("choose").click();
    let first, retry;
    ui.revision = "intermediate";
    ui.delayed = new Promise(resolve => { first = resolve; });
    const update = ui.jobs.get(1500)();
    await tick();
    assert.equal(el("app").textContent, "");
    ui.revision = outcome === "withdrawn choice" ? "missing" : "b".repeat(64);
    ui.delayed = new Promise(resolve => { retry = resolve; });
    first();
    await tick();
    assert.deepEqual(ui.log.filter(item => item.url === "/read").map(item => item.body.serial), [1, 2, 3]);
    assert.equal(el("app").textContent, "");
    assert.equal(el("spoken").textContent, "");
    if (outcome === "focus moved") el("theme").focus();
    if (outcome === "access revoked") {
      ui.status = 403;
      await ui.jobs.get(1500)();
      assert.match(el("instruction").textContent, /refused|ended/);
    }
    retry();
    await update;
    assert.doesNotMatch(d.body.textContent, /save economy (complete|intermediate)/);
    if (outcome === "access revoked") {
      assert.equal(el("app").textContent, "");
      assert.doesNotMatch(el("spoken").textContent, /Consider Economy|USD 3 less/);
      assert.equal(el("choose"), null);
    } else if (outcome === "withdrawn choice") {
      assert.equal(el("choose"), null);
      assert.match(el("spoken").textContent, /2\/3/);
      assert.equal(d.activeElement, d.querySelector(".study summary"));
    } else {
      assert.equal(d.activeElement, el(outcome === "focus moved" ? "theme" : "choose"));
      assert.equal(el("save").hidden, true);
      el("choose").click();
      assert.equal(el("save").querySelector("code").textContent, "save economy " + ui.revision);
    }
  });
}

test("the next evidence check confirms a terminal save and restores the closest surviving keyboard control", async t => {
  const ui = await paired(t);
  const {d, el} = ui;
  const choice = el("choose");
  choice.focus();
  choice.click();
  assert.equal(el("save").hidden, false);
  ui.revision = "saved";
  await ui.jobs.get(1500)();
  assert.equal(d.activeElement, d.querySelector("summary"));
  assert.match(el("spoken").textContent, /Private draft saved · economy.*unchanged/);
  assert.match(el("app").textContent, /Current project · intelligence balanced/);
  assert.match(el("app").textContent, /Private draft · intelligence economy/);
  assert.equal(el("choose"), null);
  const count = ui.log.length;
  choice.click();
  assert.equal(ui.log.length, count);
  ui.revision = "missing";
  await ui.jobs.get(1500)();
  assert.equal(d.activeElement, d.querySelector("summary"));
  assert.doesNotMatch(d.body.textContent, /USD 3 less|Consider Economy|save economy/);
  assert.match(el("spoken").textContent, /2\/3/);
});

test("a revoked viewer cannot recover private text from a delayed refresh or a restored page", async t => {
  const ui = await paired(t);
  let resume;
  ui.delayed = new Promise(resolve => { resume = resolve; });
  ui.el("refresh").click();
  ui.status = 403;
  await ui.jobs.get(1500)();
  assert.equal(ui.el("app").textContent, "");
  resume();
  await tick();
  ui.w.dispatchEvent(new ui.w.Event("pagehide"));
  ui.w.dispatchEvent(new ui.w.Event("pageshow"));
  await tick();
  assert.ok(!ui.d.body.textContent.includes(marker));
  assert.doesNotMatch(ui.el("spoken").textContent, /USD 3 less/);
  assert.match(ui.el("instruction").textContent, /refused|ended/);
});

test("the access check catches a purge while a response is in transit and distinguishes a broken source", async t => {
  const ui = await paired(t);
  let resume, retry;
  ui.delayed = new Promise(resolve => { resume = resolve; });
  ui.el("choose").focus();
  ui.el("refresh").click();
  ui.revision = "missing";
  ui.delayed = new Promise(resolve => { retry = resolve; });
  resume();
  await tick();
  assert.equal(ui.el("app").textContent, "");
  assert.equal(ui.el("spoken").textContent, "");
  retry();
  await tick();
  assert.equal(ui.d.activeElement, ui.d.querySelector(".study summary"));
  assert.doesNotMatch(ui.d.body.textContent, /USD 3 less/);
  assert.match(ui.d.body.textContent, /2\/3/);
  ui.status = 503;
  ui.el("refresh").click();
  await tick();
  assert.equal(ui.el("app").textContent, "");
  assert.match(ui.el("instruction").textContent, /unavailable/);
});
