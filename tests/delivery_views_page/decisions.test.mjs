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
  const view = {number: 2, reference: "Q-ABC2345", sourceRevision: "revision1", revision: "revision1", headline: "Credit",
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
      if (state.stale) return new Response("", {status: 409});
      state.resolve();
      throw new Error("response lost");
    }
    if (path === "/read") {
      if (view.controls.wait) view.controls.wait = token + "-" + body.serial;
      if (view.controls.pause) view.controls.pause = token + "-" + body.serial;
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
  assert.match(get("app").textContent, /STORE-10.*Q-ABC2345/);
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
  assert.deepEqual(requests, [{grant: approval.grant, scope: approval.scope, proof: approval.proof,
    serial: 2, question: 2, revision: "revision1", choice: "wait", confirmation: token + "-2"}]);
  assert.equal(d.activeElement, get("receipt"));
  assert.doesNotMatch(get("app").textContent, /Answer here|Monitor Needs you/);
  for (const word of ["Answer recorded", receipt.by, receipt.appliedBy, receipt.answer, "paired dashboard", "No work",
    "Revision · " + receipt.revision]) {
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

test("A roster receipt shows who answered, the original reply, who applied it and which revision", async t => {
  const client = await tab(t);
  client.resolve();
  client.view.receipt = {...receipt, via: "message", by: "Ama", actor: "roster-7", answer: "WaIt", revision: "original9"};
  await client.refresh();
  await tick();
  const words = client.get("receipt").textContent;
  for (const phrase of ["From Ama · roster message", "Respondent · roster-7", "Original reply · WaIt", "Recorded by Lead A",
    "Revision · original9", "Wait for review"]) assert.ok(words.includes(phrase), phrase);
  assert.equal(client.requests.length, 0);
});

test("A restricted question shows only the terminal guidance and safe current status", async t => {
  const client = await tab(t);
  for (const name of Object.keys(client.view)) delete client.view[name];
  Object.assign(client.view, {restricted: true, source: {delivery: "STORE-10"}, reference: "Q-ABC2345",
    number: 2, sourceRevision: "revision1", controls: {}});
  for (const [status, wording] of [["open", "Private decision"], ["accepted", "Answer pending"],
    ["recorded", "Answer recorded"]]) {
    Object.assign(client.view, {status, unavailable: "Check the original terminal."});
    await client.refresh();
    await tick();
    const words = client.get("app").textContent;
    assert.ok(words.includes(wording));
    assert.match(words, /Check the original terminal/);
    assert.match(words, /STORE-10.*Q-ABC2345/);
    assert.doesNotMatch(words, /Wait for review|Review the choices|May review wait|Lead A|Operator 7/);
    assert.equal(client.get("option-wait"), null);
    assert.equal(client.get("confirm"), null);
  }
  assert.equal(client.requests.length, 0);
});

test("A previously posted question with an unverified thread keeps only legitimate actions", async t => {
  const client = await tab(t);
  client.view.notice = {status: "held", guidance: "Check the original terminal."};
  for (const [status, guidance] of [["open", /Answer here or talk it over/],
    ["accepted", /Check the pending answer/], ["recorded", /discuss the next step/]]) {
    if (status === "accepted") Object.assign(client.view, {status, receipt: {...receipt, status}, controls: {wait: token}});
    if (status === "recorded") client.resolve();
    await client.refresh();
    await tick();
    const words = client.get("app").textContent;
    assert.match(words, /posted earlier.*original thread cannot be verified now.*Avoid replies there/);
    assert.match(words, guidance);
    assert.doesNotMatch(words, /Notification posted|delivery is unconfirmed|undefined/);
    const recorded = status === "recorded";
    assert.equal(client.get(recorded ? "receipt" : "decision").getAttribute("data-key"),
      client.w.page.key("question", 2));
    assert.equal(Boolean(client.get("option-wait")), !recorded);
    if (recorded) assert.doesNotMatch(words, /Answer here|Complete the original answer/);
  }
  Object.assign(client.view, {status: "open", receipt: null, unavailable: "Read only.", controls: {}});
  await client.refresh();
  await tick();
  assert.match(client.get("app").textContent, /Read only.*Avoid replies there.*original terminal/);
  assert.equal(client.get("option-wait"), null);
  assert.equal(client.requests.length, 0);
});

test("Ordinary read-only and pending questions explain the next step without submitting", async t => {
  const client = await tab(t);
  Object.assign(client.view, {unavailable: "Read only. Return to the lead.", controls: {}});
  await client.refresh();
  await tick();
  assert.equal(client.get("option-wait"), null);
  assert.match(client.get("app").textContent, /Read only. Return to the lead./);
  assert.match(client.get("app").textContent, /Review the choices/);
  assert.match(client.get("app").textContent, /wait · Wait for review/);
  assert.match(client.get("app").textContent, /Monitor Needs you/);
  Object.assign(client.view, {status: "accepted", receipt: {...receipt, status: "accepted"}});
  await client.refresh();
  await tick();
  assert.match(client.get("app").textContent, /Awaiting confirmation/);
  assert.doesNotMatch(client.get("app").textContent, /Answer recorded/);
  client.view.receipt.revision = "previous";
  client.view.unavailable = "Review and confirm a new answer in the original terminal.";
  await client.refresh();
  await tick();
  assert.match(client.get("app").textContent, /Earlier answer out of date/);
  assert.match(client.get("app").textContent, /confirm a new answer in the original terminal/);
  assert.doesNotMatch(client.get("app").textContent, /Awaiting confirmation|Complete the original answer/);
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

test("A scoped pause shows consequences in place and reads back after a lost reply", async t => {
  const client = await tab(t);
  const {view, get, d, requests} = client;
  Object.assign(view, {control: true, current: "Open", text: "Pause starts?", waiting: ["Balance · Waiting"],
    effect: "Work in progress continues.", controls: {pause: token}, options: [{id: "pause", label: "Pause starts"}]});
  client.resolve = () => Object.assign(view, {status: "recorded", controls: {}, current: "Starts paused",
    receipt: {...receipt, choice: "pause", label: "Pause starts", status: "Confirmed", reason: view.effect, before: "Open"}});
  await client.refresh();
  await tick();
  assert.match(get("decision").textContent, /Review payments.*Balance · Waiting/);
  await client.click("review");
  await client.refresh();
  await tick();
  assert.equal(d.activeElement, get("confirm"));
  await client.click("confirm");
  await tick();
  assert.equal(requests.length, 1);
  assert.deepEqual(requests[0], {grant: approval.grant, proof: approval.proof, scope: approval.scope,
    serial: 3, choice: "pause", question: 2, revision: "revision1", confirmation: token + "-3"});
  assert.match(get("receipt").textContent, /Confirmed.*Starts paused/);
  assert.equal(get("confirm"), null);
});

test("A private program receipt keeps the partial result beside every member", async t => {
  const client = await tab(t);
  const {view, get} = client;
  Object.assign(view, {control: true, current: "2 selected of 3 listed", text: "Pause starts?", waiting: [],
    members: [{key: "A", status: "Eligible", reason: "Open"}, {key: "B", status: "Eligible", reason: "Open"},
      {key: "C", status: "Excluded", reason: "Member permission required"}],
    effect: "Work in progress continues.", controls: {pause: token}, options: [{id: "pause", label: "Pause starts"}]});
  client.resolve = () => {
    view.members[0].status = "Confirmed";
    view.members[1].status = "Unknown";
    Object.assign(view, {status: "recorded", controls: {},
      receipt: {...receipt, choice: "pause", label: "Pause starts", status: "Accepted", reason: view.effect, before: "Open"}});
  };
  await client.refresh();
  await tick();
  assert.match(get("app").textContent, /2 selected of 3.*A · Eligible.*C · Excluded/);
  await client.click("review");
  await client.click("confirm");
  await tick();
  assert.match(get("app").textContent, /Accepted.*--recover.*A · Confirmed.*B · Unknown.*C · Excluded/);
  assert.equal(get("confirm"), null);
});

test("Program inspection groups decisions, waits and lead tasks, with separate member return paths", async t => {
  const client = await tab(t);
  const {view, get} = client;
  Object.assign(view, {control: true, current: "Two questions", text: "Program decisions", parties: {Finance: ["A", "B"]},
    members: [{key: "AA-12", status: "Report", reason: "Pair separately", history: "http://127.0.0.1:5829/",
      lead: ["Check integration"], questions: [12, 19].map(number => ({number, since: view.at,
        private: true, notice: "failed", reference: "Q-" + number}))},
      {key: "B", status: "Unavailable", reason: "Check permissions", history: "https://untrusted.example"}],
    restricted: true, controls: {}, effect: "Answer with the lead."});
  await client.refresh();
  await tick();
  const app = get("app");
  assert.match(app.textContent, /Q-12.*Notification failed.*--question 12.*Q-19.*--question 19.*Finance · A, B.*With the lead/);
  view.attention = [{key: "B", subject: "B-4", label: "Check draft changes before merging", holding: true},
    ...view.members[0].questions.slice().reverse().map(item => ({...item, key: "AA-12"}))];
  view.waitSince = {Finance: "2026-01-01T10:00:00Z"};
  await client.refresh();
  await tick();
  assert.match(app.textContent, /B-4 · Blocking · Check draft changes.*Q-19.*--question 19.*Q-12.*--question 12.*Finance · A, B · Since/);
  assert.deepEqual([...app.querySelectorAll("a")].map(link => link.href), ["http://127.0.0.1:5829/"]);
  assert.equal(get("confirm"), null);
});

test("Private inspection starts with coverage and never offers a member action on a roster mismatch", async t => {
  const client = await tab(t);
  const {view, get} = client;
  const missing = key => ({key, status: "Unavailable"});
  const result = {key: "A", status: "Report", history: "http://127.0.0.1:5829/",
    questions: [{reference: "Q-12", number: 12, private: true, since: view.at}]};
  Object.assign(view, {control: true, text: "Program decisions", parties: {}, restricted: true, controls: {}});
  async function show(current, members, effect, membershipIncomplete = false) {
    Object.assign(view, {current, members, effect, membershipIncomplete});
    await client.refresh();
    await tick();
    assert.equal(get("decision").firstElementChild.textContent, current);
    assert.ok(get("decision").textContent.includes(effect));
    assert.equal(get("confirm"), null);
    assert.doesNotMatch(get("app").textContent, /undefined|null/);
  }
  await show("0 of 2 reports available · Open question count unknown", [missing("A"), missing("B")], "Renew inspect permission.");
  assert.doesNotMatch(get("decision").textContent, /answer|0 open/);
  await show("1 of 2 reports available · 1 open question in available reports · Program total unknown",
    [result, missing("B")], "Refresh the missing report.");
  await show("1 of 1 report available · 1 open question", [result], "Open the member’s terminal.");
  assert.equal(get("app").querySelectorAll("a").length, 1);
  assert.equal(get("launch-heading"), null);
  const monitor = "Tokens and money · Monitoring only · Remaining credit unknown";
  view.launches = {spent: 18, allowance: 20, unconfirmed: 2, remaining: 0, free: 1, slots: 3,
    messages: 3, guidance: "Driver verification required at dispatch", warning: 90, monitor,
    hold: "New launches held · Reconcile unconfirmed starts"};
  await show("1 of 1 report available", [result], "Open the member’s terminal.");
  const usage = () => get("decision").querySelector('[aria-labelledby="launch-heading"]');
  assert.deepEqual([...usage().querySelectorAll("dd")].map(d => d.textContent), ["18 of 20", "2", "0", "1 of 3"]);
  assert.match(get("launch-heading").textContent, /90% reached/);
  assert.match(usage().textContent, /Reconcile unconfirmed starts/);
  assert.match(usage().textContent, /Session messages · 3/);
  view.launches = {hold: "Shared launches held", monitor};
  await show("1 of 1 report available", [result], "Check the writer.");
  assert.match(usage().textContent, /Remaining credit unknown/);
  assert.equal(usage().querySelector("dl"), null);
  assert.doesNotMatch(usage().textContent, /Launches left|90%/);
  await show("1 unlisted row · 1 of 1 report available · 1 open question in available reports · Program total unknown",
    [result], "Check the registered roster.", true);
  assert.equal(get("app").querySelectorAll("a").length, 0);
  assert.doesNotMatch(get("app").textContent, /--question|Return to the member/);
});
