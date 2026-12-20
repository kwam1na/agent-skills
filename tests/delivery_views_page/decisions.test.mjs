import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { JSDOM, ResourceLoader } from "jsdom";

const asset = name => readFileSync(new URL("../../skills/delivery-views/assets/" + name, import.meta.url));
const address = "http://127.0.0.1:8088/";
const tick = () => new Promise(resolve => setImmediate(resolve));
const marker = "May review wait? <i id='owned'>Literal</i>";
const token = "one-use-confirmation";
const approval = {status: "approved", grant: "secret-grant", proof: "secret-proof", ttl: 300, scope: "secret-scope"};
const receipt = {via: "dashboard", by: "Operator 7", appliedBy: "Lead A", answer: "Wait for review",
  effectAt: "2026-11-11T14:59:00Z", acceptedAt: "2026-11-11T14:55:00Z", choice: "wait", operation: "op1",
  revision: "revision1", status: "recorded", entry: 42};
class Assets extends ResourceLoader {
  fetch(url) {
    assert.ok(url.startsWith(address));
    const name = url.slice(address.length);
    return Promise.resolve(name === "tokens.css" ? Buffer.from(asset("line-map.css").toString().split(".theme-switch {")[0]) : asset(name));
  }
}

async function tab(t) {
  const dom = new JSDOM(asset("decisions.html"), {
    url: address, runScripts: "dangerously", resources: new Assets(), pretendToBeVisual: true
  });
  t.after(() => dom.window.close());
  const w = dom.window, d = w.document, jobs = {};
  w.matchMedia = () => ({matches: true});
  w.scrollTo = () => {};
  w.TextDecoder = TextDecoder;
  w.setInterval = (fn, delay) => { jobs[delay] = fn; };
  const view = {number: 2, sourceRevision: "revision1", revision: "revision1", headline: "Credit",
    source: {delivery: "STORE-10"}, subject: "STORE-11", title: "Check the balance", text: marker,
    options: [{id: "wait", label: "Wait for review"}, {id: "next", label: "Ask for a new review"}],
    controls: {wait: token, next: "other-confirmation"}, recommendation: "Wait while the other task continues.",
    at: "2026-11-11T14:00:00Z", owner: "Operator", continues: ["Review payments"], holding: true,
    notice: {status: "absent", guidance: "Monitor Needs you with the lead."}, status: "open", receipt: null};
  const state = {w, d, view, requests: [], allowed: true, refresh: () => jobs[12000](), beat: () => jobs[1500](),
    get: id => d.getElementById(id),
    async click(id) { this.get(id).focus(); this.get(id).click(); await tick(); },
    resolve() { Object.assign(view, {status: "recorded", receipt, controls: {}}); }};
  w.fetch = async (path, options) => {
    assert.equal(options.mode, "same-origin");
    assert.equal(options.cache, "no-store");
    assert.equal(options.credentials, "omit");
    const body = JSON.parse(options.body);
    if (path === "/pair") return new Response(JSON.stringify({code: "AABB-CCDD"}) + "\n" + JSON.stringify(approval) + "\n");
    if (!state.allowed) return new Response("", {status: 403});
    if (path === "/answer") {
      state.requests.push(body);
      assert.equal(body.confirmation, token);
      assert.equal(body.choice, "wait");
      assert.equal(body.question, 2);
      assert.equal(body.revision, "revision1");
      if (state.stale) return new Response("", {status: 409});
      state.resolve();
      throw new Error("response lost");
    }
    if (path === "/read") {
      const reply = Response.json({view});
      if (state.delay) await state.delay;
      return reply;
    }
    assert.equal(path, "/access");
    return Response.json({ttl: 300, sourceRevision: view.sourceRevision});
  };
  await new Promise(resolve => w.addEventListener("load", resolve, {once: true}));
  await state.click("pair");
  await tick();
  assert.equal(d.querySelector("#app h1").textContent, marker);
  assert.equal(state.get("owned"), null);
  return state;
}

test("Confirmation is local, survives refresh, and a lost response reads the receipt once", async t => {
  const client = await tab(t);
  const {d, w, get, requests} = client;
  assert.match(get("app").textContent, /Answer here or talk it over with the lead/);
  await client.click("option-wait");
  assert.equal(d.querySelector("#decision h2").textContent, "Wait for review");
  assert.equal(requests.length, 0);
  const detached = get("confirm");
  assert.equal(d.activeElement, detached);
  await client.refresh();
  await tick();
  assert.equal(d.activeElement, get("confirm"));
  assert.notEqual(get("confirm"), detached);
  detached.click();
  assert.equal(requests.length, 0);
  await client.click("cancel");
  assert.equal(d.activeElement, get("option-wait"));
  await client.click("option-wait");
  await client.click("confirm");
  await tick();
  assert.equal(requests.length, 1);
  assert.equal(d.activeElement, get("receipt"));
  assert.doesNotMatch(get("app").textContent, /Answer here|Monitor Needs you/);
  for (const word of ["Answer recorded", receipt.by, receipt.appliedBy, receipt.answer, "dashboard", "No work"]) {
    assert.ok(get("receipt").textContent.includes(word), word);
  }
  assert.equal(get("confirm"), null);
  assert.equal(w.location.href, address);
  assert.equal(w.history.state, null);
  assert.equal(w.history.length, 1);
  assert.equal(w.localStorage.length + w.sessionStorage.length, 0);
  for (const value of [approval.grant, approval.scope, approval.proof, token]) {
    assert.ok(!d.documentElement.outerHTML.includes(value));
  }
});

test("A competing reply replaces the confirmation, while revoked and restored pages stay clear", async t => {
  const client = await tab(t);
  const {d, w, view, get, requests} = client;
  await client.click("option-wait");
  const old = get("confirm");
  client.resolve();
  view.receipt = {...receipt, via: "session", by: "Other operator"};
  await client.refresh();
  await tick();
  assert.equal(d.activeElement, get("receipt"));
  assert.match(get("receipt").textContent, /Other operator/);
  old.click();
  assert.equal(requests.length, 0);
  let release;
  client.delay = new Promise(resolve => { release = resolve; });
  client.refresh();
  await tick();
  w.dispatchEvent(new w.PageTransitionEvent("pagehide", {persisted: true}));
  client.allowed = false;
  release();
  w.dispatchEvent(new w.PageTransitionEvent("pageshow", {persisted: true}));
  await tick();
  assert.equal(get("app").textContent, "");
  assert.ok(!d.body.textContent.includes("Other operator"));
  assert.ok(!d.body.textContent.includes(marker));
  assert.match(get("instruction").textContent, /Pair|terminal/);
});

test("Read-only, restricted and pending questions have a next step and never submit on refresh", async t => {
  const client = await tab(t);
  for (const reason of ["Read only. Return to the lead.", "Use the original session."]) {
    Object.assign(client.view, {unavailable: reason, controls: {}});
    await client.refresh();
    await tick();
    assert.ok(client.get("app").textContent.includes(reason));
    assert.equal(client.get("option-wait"), null);
    assert.match(client.get("app").textContent, /Review the choices/);
    assert.match(client.get("app").textContent, /wait · Wait for review/);
    assert.match(client.get("app").textContent, /Monitor Needs you/);
  }
  Object.assign(client.view, {status: "accepted", receipt: {...receipt, status: "accepted"}});
  await client.refresh();
  await tick();
  assert.match(client.get("app").textContent, /Awaiting confirmation/);
  assert.doesNotMatch(client.get("app").textContent, /Answer recorded/);
  assert.equal(client.requests.length, 0);
});

test("A stale confirmation retires the decision and explains how to check the current record", async t => {
  const client = await tab(t);
  client.stale = true;
  await client.click("option-wait");
  await client.click("confirm");
  await tick();
  assert.equal(client.requests.length, 1);
  assert.equal(client.get("app").textContent, "");
  assert.match(client.get("instruction").textContent, /decision changed.*original terminal/);
  assert.equal(client.get("pair").hidden, true);
  assert.equal(client.get("confirm"), null);
});
