import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { JSDOM } from "jsdom";

const asset = name => readFileSync(new URL("../../skills/delivery-views/assets/" + name, import.meta.url), "utf8");
const marker = "Private <b id=planted>literal</b>";
const tick = () => new Promise(resolve => setImmediate(resolve));
const decision = {status: "approved", scope: "only-here", grant: "grant-private", proof: "tab-private", ttl: 300};
const line = value => JSON.stringify(value) + "\n";
const challenge = line({code: "ABCD-1234"});
const encode = text => new TextEncoder().encode(text);

function proposal(edit, label) {
  const chosen = {intelligence: "balanced", autonomy: "guided", assurance: "standard", ...edit?.preferences};
  const result = values => ({
    choices: Object.fromEntries(Object.entries(values).map(([axis, value]) => [axis, {value, source: "repository"}])),
    roles: [{role: "executor", class: values.intelligence === "quality" ? "frontier" : "standard", floor: "standard"}],
    permissions: ["assign"], issues: []
  });
  const story = {title: label, subject: "S-1", lane: "lane-1", waits: [], readiness: {status: "asks"},
    changes: [], asks: {assignment: ["strategy"]}, pending: {assignment: ["strategy"]},
    proposal: result(chosen), before: result({intelligence: "balanced"}), unverifiedRoles: ["reviewer"],
    coverage: {checks: [], status: "unknown"}, minimums: {reviewer: "advanced"}, capabilities: []};
  return {view: {draft: edit || {}, status: "asks", outcome: {summary: "A new plan"}, sourceRevision: "v1",
    source: {host: "local"}, stories: [story], ready: [], warnings: [],
    approvals: [{text: "A supervisor checks the totals.", state: "waiting"}, {text: "Confirm scope.", state: "done"}],
    finish: [{text: "A supervisor has checked the totals.", label: "Sales balanced"}],
    guards: [], gates: [], lanes: ["lane-1"], cost: {meter: {status: "unknown"}, missing: []},
    notifications: {status: "unverified", guidance: "Monitor with the lead."}},
    presentation: {first: "Approve the strategy first.", checks: chosen.assurance === "thorough" ? ["Extra review"] : [],
      signoffs: ["Sign-off pending — A supervisor checks the totals."],
      stories: [{checks: [], fixed: []}]}};
}

async function tab(t, {manual = false} = {}) {
  const dom = new JSDOM(asset("preview.html"), {
    url: "http://127.0.0.1:9999/", runScripts: "outside-only", pretendToBeVisual: true
  });
  t.after(() => dom.window.close());
  const w = dom.window, d = w.document, el = id => d.getElementById(id);
  w.TextDecoder = TextDecoder;
  w.scrollTo = () => {};
  w.matchMedia = () => ({matches: true});
  const jobs = new Map(), requests = [];
  w.setInterval = (fn, delay) => jobs.set(delay, fn);
  const controller = {label: marker, status: 200, allowed: true, source: "v1", accessStatus: 200, requests, w, d, el,
    heartbeat: () => jobs.get(1500)(), refresh: () => jobs.get(12000)(),
    click(id) { el(id).focus(); el(id).click(); },
    choose(value) {
      const input = d.querySelector('input[value="' + value + '"]');
      input.focus();
      input.click();
    },
    delay() {
      let release;
      controller.wait = new Promise(resolve => { release = resolve; });
      return release;
    }
  };
  w.navigator.clipboard = {writeText: async text => { controller.copied = text; }};
  w.fetch = async (url, init) => {
    const body = JSON.parse(init.body);
    requests.push({url, init, body});
    const reply = (data, status = 200) => ({status, json: async () => data});
    if (url === "/pair") {
      return {status: 200, body: new ReadableStream({start(stream) {
        controller.stream = stream;
        if (!manual) {
          stream.enqueue(encode(challenge + line(decision)));
          stream.close();
        }
      }})};
    }
    if (url === "/access") return reply({ttl: 250, sourceRevision: controller.source},
      controller.allowed ? controller.accessStatus : 403);
    assert.equal(url, "/read");
    const data = proposal(body.edit, controller.label);
    const status = controller.status;
    const wait = controller.wait;
    controller.wait = null;
    if (wait) await wait;
    return reply(data, status);
  };
  w.eval(asset("page.js"));
  w.eval(asset("preview.js"));
  await tick();
  assert.equal(requests.length, 0);
  assert.equal(d.body.textContent.includes(marker), false);
  controller.click("pair");
  await tick();
  assert.equal(el("app").hidden, manual);
  return controller;
}

test("only the requesting tab receives the decision on its original open response", async t => {
  const here = await tab(t, {manual: true}), other = await tab(t, {manual: true});
  for (const ui of [here, other]) {
    assert.match(ui.el("instruction").textContent, /confirm it in the terminal/);
    ui.stream.enqueue(encode(challenge.slice(0, 8)));
    await tick();
    assert.equal(ui.el("code").hidden, true);
    ui.stream.enqueue(encode(challenge.slice(8)));
    await tick();
    assert.equal(ui.el("code").textContent, "ABCD-1234");
    assert.deepEqual(ui.requests.map(r => [r.url, r.body]), [["/pair", {}]]);
    assert.equal(ui.el("app").textContent, "");
  }
  here.stream.enqueue(encode(line(decision).slice(0, -1)));
  await tick();
  assert.equal(here.requests.length, 1);
  here.stream.enqueue(encode("\n"));
  here.stream.close();
  await tick();
  assert.equal(here.el("app").hidden, false);
  assert.equal(other.el("app").hidden, true);
  assert.equal(other.requests.length, 1);
  other.stream.enqueue(encode(line({status: "denied"})));
  other.stream.close();
  await tick();
  assert.match(other.el("instruction").textContent, /refused/);
  assert.equal(other.el("app").textContent, "");
  assert.equal(other.requests.length, 1);
});

test("leaving during pairing abandons the connection and ignores a delayed approval after Back", async t => {
  const ui = await tab(t, {manual: true}), {el, w, stream} = ui;
  stream.enqueue(encode(challenge));
  await tick();
  w.dispatchEvent(new w.Event("pagehide"));
  assert.ok(ui.requests[0].init.signal.aborted);
  w.dispatchEvent(new w.Event("pageshow"));
  assert.equal(el("code").textContent, "");
  ui.click("pair");
  await tick();
  stream.enqueue(encode(line(decision)));
  stream.close();
  await tick();
  assert.deepEqual(ui.requests.map(r => r.url), ["/pair", "/pair"]);
  assert.equal(el("app").textContent, "");
  ui.stream.enqueue(encode(challenge + line(decision)));
  ui.stream.close();
  await tick();
  assert.equal(el("app").hidden, false);
});

test("the first decision shows pending sign-offs and distinguishes planned work from verified readiness", async t => {
  const {el, d} = await tab(t);
  const first = el("first-step").textContent;
  assert.match(first, /Sign-off pending — A supervisor checks the totals/);
  assert.doesNotMatch(first, /Asks first|Confirm scope/);
  assert.match(d.querySelector(".track").textContent, /Waiting for strategy approval/);
  assert.doesNotMatch(d.querySelector(".track").textContent, /Runs on its own/);
  const evidence = d.querySelector(".constraints details").textContent;
  assert.match(evidence, /Sign-off recorded — Confirm scope/);
  assert.match(evidence, /Goal — Sales balanced/);
});

test("the shared controller keeps the focused fold in memory and closes it when access ends", async t => {
  const ui = await tab(t), {d, el, w} = ui;
  const toggle = () => d.querySelector(".track details summary");
  toggle().focus();
  toggle().click();
  assert.equal(toggle().parentElement.open, true);
  ui.refresh();
  await tick();
  assert.equal(toggle().parentElement.open, true);
  assert.equal(d.activeElement, toggle());
  ui.click("back");
  assert.equal(el("back").getAttribute("aria-expanded"), "true");
  assert.equal(el("conversation").hidden, false);
  ui.allowed = false;
  await ui.heartbeat();
  assert.equal(el("back").getAttribute("aria-expanded"), "false");
  assert.equal(el("conversation").hidden, true);
  ui.allowed = true;
  ui.click("pair");
  await tick();
  assert.equal(toggle().parentElement.open, false);
  assert.equal(w.localStorage.length + w.sessionStorage.length, 0);
});

test("read-only choices survive refresh, preserve focus and render the exact text as data", async t => {
  const ui = await tab(t), {d, el, w} = ui;
  assert.ok(el("app").textContent.includes(marker));
  assert.equal(d.querySelector("#planted"), null);
  ui.click("project");
  await tick();
  ui.choose("economy");
  await tick();
  ui.choose("thorough");
  await tick();
  assert.equal(d.activeElement.value, "thorough");
  assert.ok(el("app").textContent.includes("Extra review"));
  ui.label = marker + " refreshed";
  ui.refresh();
  await tick();
  assert.equal(d.activeElement.value, "thorough");
  assert.ok(el("app").textContent.includes(ui.label));
  ui.click("next");
  assert.equal(d.activeElement.id, "first-step");
  assert.match(d.activeElement.textContent, /Approve the strategy/);
  ui.refresh();
  await tick();
  assert.equal(d.activeElement.id, "first-step");
  assert.equal(d.querySelector("#planted"), null);
  assert.equal(d.querySelector('input[name="intelligence"]:checked').value, "economy");
  assert.equal(d.querySelector('input[name="autonomy"]:checked').value, "guided");
  assert.deepEqual(ui.requests.filter(r => r.url === "/read").at(-1).body.edit.preferences,
    {intelligence: "economy", autonomy: "guided", assurance: "thorough"});
  for (const {url, init} of ui.requests) {
    assert.ok(["/pair", "/read", "/access"].includes(url));
    assert.equal(init.mode, "same-origin");
    assert.equal(init.credentials, "omit");
    assert.equal(init.redirect, "error");
    assert.equal(init.cache, "no-store");
    assert.equal(init.referrerPolicy, "same-origin");
    assert.equal(init.referrer, w.location.origin + "/");
  }
  assert.equal(w.localStorage.length + w.sessionStorage.length, 0);
  assert.equal(w.history.length, 1);
  assert.equal(d.documentElement.outerHTML.includes("grant-private"), false);
  assert.equal(d.documentElement.outerHTML.includes("tab-private"), false);
});

test("discard invalidates a delayed comparison and restores a usable copy request and focus", async t => {
  const ui = await tab(t), {d, el} = ui;
  ui.choose("economy");
  await tick();
  ui.choose("thorough");
  await tick();
  ui.click("back");
  ui.click("copy");
  assert.match(ui.copied, /Economy, Guided, Thorough/);
  const old = d.querySelector('input[value="critical"]');
  const send = ui.delay();
  ui.choose("quality");
  assert.equal(el("copy").disabled, true);
  assert.doesNotMatch(el("request").textContent, /Economy|Thorough/);
  ui.click("discard");
  await tick();
  assert.equal(d.activeElement.id, "draft-state");
  assert.equal(el("copy").disabled, false);
  ui.click("copy");
  assert.match(ui.copied, /Balanced, Guided, Standard/);
  send();
  await tick();
  const count = ui.requests.length;
  old.click();
  await tick();
  assert.equal(ui.requests.length, count);
  ui.refresh();
  await tick();
  assert.equal(el("app").textContent.includes("Extra review"), false);
  assert.equal(el("discard").disabled, true);
  assert.equal(d.querySelector('input[name="assurance"]:checked').value, "standard");
  assert.deepEqual(ui.requests.filter(r => r.url === "/read").at(-1).body.edit, {});
});

test("a stale revision cannot be cleared by a response to an earlier edit", async t => {
  const ui = await tab(t);
  const release = ui.delay();
  ui.choose("quality");
  ui.status = 409;
  ui.click("refresh");
  await tick();
  assert.match(ui.el("instruction").textContent, /stale/);
  release();
  await tick();
  ui.refresh();
  await tick();
  assert.equal(ui.el("app").textContent, "");
  assert.match(ui.el("instruction").textContent, /stale/);
});

test("an access loss during a read clears private detail even if that response succeeds", async t => {
  const ui = await tab(t);
  const release = ui.delay();
  ui.choose("quality");
  ui.allowed = false;
  release();
  await tick();
  assert.equal(ui.el("app").textContent, "");
  assert.ok(!ui.d.body.textContent.includes(marker));
  assert.match(ui.el("instruction").textContent, /refused/);
});

test("the final check suppresses a delayed result after registration or observations change", async t => {
  for (const change of [{accessStatus: 409}, {source: "new-revision"}, {source: null}]) {
    const ui = await tab(t);
    const release = ui.delay();
    ui.choose("quality");
    Object.assign(ui, change);
    release();
    await tick();
    assert.equal(ui.requests.at(-1).url, "/access");
    assert.equal(ui.el("app").textContent, "");
    assert.equal(ui.d.body.textContent.includes(marker), false);
    assert.match(ui.el("instruction").textContent, /stale/);
    ui.source = "v1";
    ui.accessStatus = 200;
    ui.refresh();
    await tick();
    assert.equal(ui.el("app").textContent, "");
  }
});

test("local expiry ends access before asking a slow server for an update", async t => {
  const ui = await tab(t);
  const prior = ui.requests.length;
  const end = ui.w.Date.now() + 300000;
  ui.w.Date.now = () => end;
  await ui.heartbeat();
  assert.equal(ui.requests.length, prior);
  assert.equal(ui.el("app").textContent, "");
  assert.equal(ui.d.body.textContent.includes(marker), false);
  assert.match(ui.el("instruction").textContent, /Access ended/);
});

test("a restored page only redraws after a fresh read, and a revoked tab stays empty", async t => {
  const ui = await tab(t), {d, w, el} = ui;
  ui.choose("economy");
  await tick();
  w.dispatchEvent(new w.Event("pagehide"));
  assert.equal(d.body.textContent.includes(marker), false);
  const send = ui.delay();
  w.dispatchEvent(new w.Event("pageshow"));
  assert.equal(el("app").textContent, "");
  send();
  await tick();
  assert.equal(d.querySelector('input[name="intelligence"]:checked').value, "economy");
  const old = ui.delay();
  ui.refresh();
  ui.allowed = false;
  await ui.heartbeat();
  old();
  await tick();
  assert.equal(el("app").textContent, "");
  assert.equal(d.body.textContent.includes(marker), false);
});

test("connection loss is distinct from a refused grant", async t => {
  const ui = await tab(t);
  ui.status = 503;
  ui.refresh();
  await tick();
  assert.match(ui.el("instruction").textContent, /unavailable/);
  assert.doesNotMatch(ui.el("instruction").textContent, /refused/);
  assert.equal(ui.el("app").textContent, "");
});
