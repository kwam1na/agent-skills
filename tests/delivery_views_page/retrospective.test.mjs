import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {test} from "node:test";
import {JSDOM, ResourceLoader} from "jsdom";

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
  const complete = revision !== "missing";
  const task = {task:"A", title:marker, lane:"lane-1", interval:[0,420000], durationMs:420000,
    waits:[{reason:"Waiting for checks", interval:[180000,300000]}]};
  const draft = revision === "saved" ? {preferences:{intelligence:"economy", autonomy:"guided", assurance:"standard"}} : null;
  return {view:{sourceRevision:revision, delivery:"Sample", headline:marker, notes:[], draft,
    defaults:{intelligence:"balanced", autonomy:"guided", assurance:"standard"},
    timeline:{startedAt:0, elapsedMs:600000, taskMs:840000, waitMs:180000, parallelMs:240000, commonClock:true,
      overlapWaitMs:60000, tasks:[task], publishedAt:null, accepted:["Balance confirmed"], required:1,
      checks:[{task:"A", name:"suite", result:"failed", waived:true}]},
    comparison:{recommendation:complete ? "economy" : null, reasons:complete ? [] : ["meter-gap"],
      inherited:{perAccepted:{USD:10}}, selected:{perAccepted:complete ? {USD:7} : null}}},
    presentation:{clock:"10 min elapsed", title:complete ? "Consider Economy" : "We can’t tell yet",
      reason:complete ? "USD 3 less per accepted item." : "Missing receipt. Proposed costs recorded for 2/3 attempts.",
      details:[complete ? "USD 3 less" : "2/3 cost receipts"], activity:["One review"], measured:["0 tokens"],
      status:["Released · unverified"]}};
}

async function paired(t) {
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
    const data = url === "/access" ? {ttl:240, sourceRevision:ui.revision} : report(ui.revision);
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

test("refresh retracts a savings claim from details, announcement and chosen draft without losing keyboard focus", async t => {
  const ui = await paired(t);
  const {d, w, el} = ui;
  assert.match(el("spoken").textContent, /USD 3 less/);
  assert.match(el("app").textContent, /failed.*waived/);
  assert.equal(d.querySelectorAll(".trace .pause").length, 1);
  const before = ui.log.length;
  el("choose").click();
  assert.match(el("app").textContent, /save economy complete/);
  assert.equal(ui.log.length, before);
  const summary = d.querySelector("summary");
  summary.click();
  summary.focus();
  ui.revision = "missing";
  el("refresh").click();
  await tick();
  assert.equal(d.activeElement, d.querySelector("summary"));
  assert.ok(d.querySelector("details").open);
  assert.doesNotMatch(d.body.textContent, /USD 3 less|Consider Economy|save economy/);
  assert.match(el("spoken").textContent, /2\/3/);
  assert.equal(el("choose"), null);
  ui.revision = "restored";
  el("refresh").click();
  await tick();
  assert.match(el("spoken").textContent, /USD 3 less/);
  assert.ok(el("choose"));
  assert.doesNotMatch(d.documentElement.outerHTML, /private-grant|private-proof|one-delivery/);
  assert.equal(w.location.href, base);
  assert.equal(w.localStorage.length + w.sessionStorage.length, 0);
});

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
  let resume;
  ui.delayed = new Promise(resolve => { resume = resolve; });
  ui.el("refresh").click();
  ui.revision = "missing";
  resume();
  await tick();
  assert.doesNotMatch(ui.d.body.textContent, /USD 3 less/);
  assert.match(ui.d.body.textContent, /2\/3/);
  ui.status = 503;
  ui.el("refresh").click();
  await tick();
  assert.equal(ui.el("app").textContent, "");
  assert.match(ui.el("instruction").textContent, /unavailable/);
});
