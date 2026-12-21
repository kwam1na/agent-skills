import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { JSDOM, ResourceLoader } from "jsdom";

const asset = name => readFileSync(new URL("../../skills/delivery-views/assets/" + name, import.meta.url), "utf8");
const marker = "Private <b id=planted>literal</b>";
const tick = () => new Promise(resolve => setImmediate(resolve));
const decision = {status: "approved", scope: "only-here", grant: "grant-private", proof: "tab-private", ttl: 300};
const line = value => JSON.stringify(value) + "\n";
const challenge = line({code: "ABCD-1234"});
const encode = text => new TextEncoder().encode(text);
const address = "http://127.0.0.1:9999/";
const monitor = "Keep the delivery open or monitor Needs you with the lead.";
const project = {intelligence: "balanced", autonomy: "guided", assurance: "standard"};
const inheritedCopy = "Please recheck the plan using inherited settings. Tell me what can start. Don’t start work yet.";

// Fetch only the page's declared assets, in the browser's order, without opening a network socket.
class LocalAssets extends ResourceLoader {
  fetch(url) {
    const name = url.slice(address.length);
    assert.ok(url.startsWith(address) && ["tokens.css", "preview.css", "page.js", "preview.js"].includes(name));
    const body = name === "tokens.css" ? asset("line-map.css").split(".theme-switch {")[0] : asset(name);
    return Promise.resolve(Buffer.from(body));
  }
}

function privateTab({w, d}) {
  assert.equal(w.location.href, address);
  assert.equal(w.history.length, 1);
  assert.equal(w.history.state, null);
  for (const secret of [decision.grant, decision.proof, decision.scope]) {
    assert.ok(!d.documentElement.outerHTML.includes(secret));
  }
  assert.equal(w.localStorage.length + w.sessionStorage.length, 0);
}

function proposal(edit, {label, program, mode, reviewerOnly, reviewer, approved, notifications, cost, rejected}) {
  const inherited = {...project, ...program};
  const chosen = edit?.useRepositorySettings ? project : {...inherited, ...edit?.preferences};
  const result = values => ({
    mode, execution: mode === "select" ? "unchanged" : "inherited",
    choices: Object.fromEntries(Object.entries(values).map(([axis, value]) => [axis, {value, source: "repository"}])),
    roles: [{role: "executor", class: !reviewerOnly && values.intelligence === "quality" ? "frontier" : "standard",
      model: "writer", floor: "standard", reason: "Eligible", rejected},
      reviewer ?? {role: "reviewer", class: values.intelligence === "quality" ? "frontier" : "advanced",
       model: "reader", floor: "advanced", reason: "Eligible"}],
    permissions: approved ? ["assign"] : [], issues: approved ? [] : ["grant: missing"]
  });
  const approvals = values => values.autonomy === "supervised" ? ["strategy", "assignment"] : ["strategy"];
  const before = approvals(inherited), after = approvals(chosen);
  const eligible = approved && !Object.keys(edit || {}).length;
  const status = eligible ? "eligible" : "asks";
  const story = {title: label, subject: "S-1", lane: "lane-1", waits: [], readiness: {status},
    changes: before.length === after.length ? [] : [{kind: "assignment", before, after}],
    asks: {assignment: after}, pending: {assignment: eligible ? [] : after}, lenses: ["lens.audit", "lens.data"],
    proposal: result(chosen), before: result(inherited), unverifiedRoles: [],
    criteria: [{text: "Credit appears on the balance."}, "The shop can reverse it."],
    coverage: {checks: [{name: "Totals", status: "missing"}], status: "incomplete"},
    minimums: {reviewer: "advanced"}, capabilities: []};
  const active = {title: "Work underway", subject: "S-2", lane: "lane-2", waits: [], readiness: {status: "active"},
    changes: [], asks: {}, pending: {}, proposal: null, before: null, lenses: ["lens.audit"]};
  return {view: {draft: edit || {}, status, outcome: {summary: "A new plan"}, sourceRevision: "v1",
    source: {host: "local"}, stories: [story, active], ready: eligible ? ["S-1"] : [], warnings: [],
    approvals: [{text: "A supervisor checks the totals.", state: "waiting"}, {text: "Confirm scope.", state: "done"}],
    finish: [{text: "A supervisor has checked the totals.", label: "Sales balanced"}],
    guards: [], gates: [], lanes: ["lane-1", "lane-2"], cost, notifications},
    presentation: {first: eligible ? "Review the comparison with the lead." : "Approve the strategy first.",
      checks: chosen.assurance === "thorough" ? ["Extra review"] : [],
      effects: mode === "observe" ? {intelligence: "Recommendations only. The usual model settings still apply."} : {},
      signoffs: ["Sign-off pending — A supervisor checks the totals."],
      stories: [{checks: [], fixed: ["loaded"], reviews: ["audit", "data"]},
        {checks: [], fixed: [], reviews: ["audit"], reason: "Unchanged. Existing work keeps its original assignment."}]}};
}

async function tab(t, {manual = false, pair = true, program = {}, mode = "select", reviewerOnly = false,
  initial = {}, approved = false} = {}) {
  const dom = new JSDOM(asset("preview.html"), {
    url: address, runScripts: "dangerously", resources: new LocalAssets(), pretendToBeVisual: true
  });
  t.after(() => dom.window.close());
  const w = dom.window, d = w.document, el = id => d.getElementById(id);
  w.TextDecoder = TextDecoder;
  w.scrollTo = () => {};
  const jobs = new Map(), waits = new Map(), requests = [];
  w.setInterval = (fn, delay) => jobs.set(delay, fn);
  const controller = {label: marker, status: 200, allowed: true, source: "v1", accessStatus: 200, requests, w, d, el,
    program, mode, reviewerOnly, approved, reduced: true, rejected: [null, null, null],
    cost: {meter: {status: "unknown"}, missing: ["source", "coverage", "range"]},
    notifications: {status: "unverified", guidance: monitor},
    heartbeat: () => jobs.get(1500)(), refresh: () => jobs.get(12000)(),
    click(id) { el(id).focus(); el(id).click(); },
    choose(value) {
      const input = d.querySelector('input[value="' + value + '"]');
      input.focus();
      input.click();
    },
    delay(path = "/read") {
      let release;
      waits.set(path, new Promise(resolve => { release = resolve; }));
      return release;
    }
  };
  w.matchMedia = query => ({matches: query === "(prefers-reduced-motion: reduce)" && controller.reduced});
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
    if (!["/read", "/access"].includes(url) ||
        ["scope", "grant", "proof"].some(key => body[key] !== decision[key])) return reply({}, 403);
    const data = url === "/access" ? {ttl: 250, sourceRevision: controller.source}
      : proposal(body.edit ?? initial, controller);
    const status = url === "/read" ? controller.status : controller.allowed ? controller.accessStatus : 403;
    const wait = waits.get(url);
    waits.delete(url);
    if (wait) await wait;
    return reply(data, status);
  };
  await new Promise(resolve => w.addEventListener("load", resolve, {once: true}));
  assert.deepEqual([...d.scripts].map(tag => [tag.getAttribute("src"), tag.defer]),
    [["/page.js", true], ["/preview.js", true]]);
  assert.equal(requests.length, 0);
  assert.equal(d.body.textContent.includes(marker), false);
  privateTab(controller);
  if (pair) controller.click("pair");
  await tick();
  assert.equal(el("app").hidden, manual || !pair);
  privateTab(controller);
  t.after(() => {
    for (const {url, init, body} of requests) {
      assert.equal(init.method, "POST");
      assert.ok(["/pair", "/read", "/access"].includes(url));
      if (url === "/pair") assert.deepEqual(body, {});
      else for (const key of ["scope", "grant", "proof"]) assert.equal(body[key], decision[key]);
    }
  });
  return controller;
}

test("only the requesting tab receives the decision on its original open response", async t => {
  const here = await tab(t, {manual: true}), other = await tab(t, {manual: true});
  for (const ui of [here, other]) {
    const instruction = ui.el("instruction").textContent;
    assert.match(instruction, /window that showed the preview address/);
    assert.match(instruction, /ask the lead for the comparison in chat/);
    assert.match(instruction, /Keep your code private/);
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
  privateTab(here);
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

test("one change at a time preserves the supervisor, fixed reviews, authority warning and active work", async t => {
  const ui = await tab(t), {el, d} = ui;
  const proposed = () => d.querySelector(".track > li:nth-child(2)");
  function unchanged() {
    assert.match(el("first-step").textContent, /Sign-off pending — A supervisor checks the totals/);
    assert.match(proposed().textContent, /Assignment authority unverified\./);
    const fixed = proposed().querySelector("details").textContent;
    assert.match(fixed, /Additional reviews — audit, data\./);
    assert.ok(fixed.includes("loaded"));
    const active = d.querySelector(".track > li:nth-child(3)");
    assert.equal(active.querySelector(".mark").textContent, "Already in progress");
    assert.match(active.textContent, /Existing work keeps its original assignment\./);
    assert.match(active.textContent, /Additional reviews — audit\./);
    assert.doesNotMatch(active.textContent, /Eligible|reasoning|assignment approval|audit, data/);
  }
  unchanged();
  for (const [choice, transition] of [["quality", "Standard reasoning → Frontier reasoning"],
    ["supervised", "No separate assignment approval → Needs assignment approval"]]) {
    ui.choose(choice);
    await tick();
    unchanged();
    assert.equal(proposed().querySelector(".change").textContent, transition);
    ui.click("discard");
    await tick();
    unchanged();
    assert.equal(proposed().querySelector(".change"), null);
    assert.match(proposed().textContent, /Standard reasoning/);
    assert.equal(proposed().querySelector(".mark").textContent, "Waiting for strategy approval");
  }
});

test("shop examples and evidence come before model details and identifiers", async t => {
  const ui = await tab(t);
  const detail = [...ui.d.querySelectorAll(".track > li:nth-child(2) details p")].map(p => p.textContent);
  assert.deepEqual(detail.slice(0, 6), ["Credit appears on the balance.", "The shop can reverse it.",
    "Additional reviews — audit, data.", "In-app evidence — loaded", "Required evidence — incomplete", "Totals · missing"]);
  assert.ok(detail.findIndex(line => line.includes("writer")) >= 6);
  assert.equal(detail.at(-1), "S-1 · lane-1");
});

test("eligible options have no rejection line and mixed options show each real reason once", async t => {
  const ui = await tab(t);
  const reasons = () => [...ui.d.querySelectorAll(".track details p")].map(p => p.textContent)
    .filter(line => line.includes("Ineligible options"));
  const eligible = reasons();
  ui.rejected = [null, "class-limit", "", "capabilities", null, "class-limit"];
  ui.refresh();
  await tick();
  assert.deepEqual({eligible, mixed: reasons()}, {eligible: [],
    mixed: ["Ineligible options — reasoning level outside the allowed range · missing required capabilities"]});
});

test("the roster shows a reviewer-only change and qualifies inherited execution beside recommendations", async t => {
  for (const mode of ["observe", "select"]) {
    const ui = await tab(t, {mode, reviewerOnly: true}), {d} = ui;
    const step = () => d.querySelector(".track > li:nth-child(2)");
    const field = () => d.querySelector('input[name="intelligence"]').closest("fieldset").textContent;
    ui.choose("quality");
    await tick();
    assert.match(step().querySelector("details").textContent, /Reviewer · Advanced → Frontier · reader/);
    assert.match(step().querySelector("details").textContent, /Executor · Standard · writer/);
    assert.equal(step().querySelector(".change"), null);
    ui.reviewerOnly = false;
    ui.refresh();
    await tick();
    if (mode === "observe") {
      assert.match(field(), /The usual model settings still apply\./);
      assert.equal(step().querySelector(".change").textContent, "Recommended · Standard reasoning → Frontier reasoning");
      assert.match(step().querySelector("details").textContent, /Recommended · Reviewer · Advanced → Frontier · reader/);
    } else {
      assert.doesNotMatch(field(), /The usual model settings still apply/);
      assert.equal(step().querySelector(".change").textContent, "Standard reasoning → Frontier reasoning");
    }
    ui.reviewer = {role: "reviewer", status: "handoff", floor: "advanced", reason: "no-eligible-binding"};
    ui.refresh();
    await tick();
    const roster = step().querySelector("details").textContent;
    assert.match(roster, /Reviewer · Handoff · effort unknown · minimum Advanced/);
    assert.doesNotMatch(roster, /Reviewer · Eligible|Recommended · Reviewer|· reader/);
  }
});

test("monitoring and measurement limits remain visible for every supplied level of evidence", async t => {
  const ui = await tab(t);
  const limits = () => ui.d.querySelector(".constraints").textContent;
  const estimate = {range: [0, 2], unit: "USD", source: "approved rate sheet", coverage: "executor only"};
  const meter = {status: "measured", value: 0, unit: "USD", coverage: "partial"};
  assert.match(limits(), /Notifications unverified\. Keep the delivery open or monitor Needs you with the lead\./);
  assert.match(limits(), /Cost unknown\./);
  assert.match(limits(), /Spending data unknown\./);
  ui.notifications = {status: "verified", guidance: "Current confirmation for this operator."};
  ui.cost = {meter, estimate, missing: []};
  ui.refresh();
  await tick();
  assert.match(limits(), /Notifications verified\. Current confirmation for this operator\./);
  assert.match(limits(), /Estimated 0–2 USD · approved rate sheet · executor only/);
  assert.match(limits(), /Measured 0 USD · partial/);
  assert.doesNotMatch(limits(), /unattended|monitor Needs you|Cost unknown/);
  for (const [status, missing] of [["unverified", "source"], ["absent", "coverage"], ["failed", "range"],
    ["no-listener", "current proposal"], ["lead-only", "current proposal"]]) {
    ui.notifications = {status, guidance: monitor};
    ui.cost = {meter: {status: "unavailable"}, estimate: null, missing: [missing]};
    ui.refresh();
    await tick();
    assert.ok(limits().includes("Notifications " + status + ". " + monitor));
    assert.ok(limits().includes("Missing estimate details — " + missing));
    assert.match(limits(), /Cost unknown\./);
    assert.match(limits(), /Spending data unavailable\./);
    assert.doesNotMatch(limits(), /verified\. Current|unattended|Estimated|rate sheet|executor only|Measured/);
  }
  assert.deepEqual([...new Set(ui.requests.map(r => r.url))], ["/pair", "/read", "/access"]);
});

test("selected controls stay in the tab order and the same change respects both keyboard and reduced motion", async t => {
  const ui = await tab(t), {w, d} = ui;
  const animated = [];
  w.HTMLElement.prototype.animate = function () { animated.push(this.textContent); };
  function reachable() {
    const checked = [...d.querySelectorAll("input:checked")];
    assert.deepEqual(checked.map(n => n.name), ["intelligence", "autonomy", "assurance"]);
    for (const n of checked) {
      assert.equal(n.tabIndex, 0);
      assert.ok(!n.matches(":disabled") && !n.closest("[hidden], [inert]"));
      assert.ok(n.labels[0].textContent.trim());
    }
  }
  for (const theme of ["dark", "light"]) {
    ui.click("theme");
    assert.equal(d.documentElement.dataset.theme, theme);
  }
  for (const [reduced, event, moves] of [[false, "pointerdown", true], [true, "pointerdown", false], [false, "keydown", false]]) {
    ui.reduced = reduced;
    d.dispatchEvent(new w.Event(event));
    animated.length = 0;
    reachable();
    ui.choose("quality");
    await tick();
    assert.equal(animated.includes("Standard reasoning → Frontier reasoning"), moves);
    reachable();
    ui.refresh();
    await tick();
    reachable();
    assert.equal(d.activeElement.value, "quality");
    ui.click("discard");
    await tick();
  }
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
  assert.match(el("conversation").textContent, /Approve a new strategy in the original terminal/);
  assert.match(el("conversation").textContent, /keep the preview as a draft/);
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

test("project settings settle before any override can inherit the wrong program settings", async t => {
  const program = {intelligence: "quality", autonomy: "autonomous"};
  for (const path of ["/read", "/access"]) {
    const ui = await tab(t, {program}), {d, el} = ui;
    const selected = () => [...d.querySelectorAll("input:checked")].map(n => n.value);
    assert.deepEqual(selected(), ["quality", "autonomous", "standard"]);
    const release = ui.delay(path);
    ui.click("project");
    await tick();
    const count = ui.requests.length;
    assert.ok([...d.querySelectorAll("input")].every(n => n.matches(":disabled")));
    ui.choose("thorough");
    assert.equal(ui.requests.length, count);
    assert.equal(el("discard").disabled, false);
    release();
    await tick();
    assert.deepEqual(selected(), ["balanced", "guided", "standard"]);
    ui.choose("thorough");
    await tick();
    assert.deepEqual(selected(), ["balanced", "guided", "thorough"]);
    assert.deepEqual(ui.requests.filter(r => r.url === "/read").at(-1).body.edit,
      {preferences: {...project, assurance: "thorough"}});

    const earlier = ui.delay(path);
    ui.click("project");
    await tick();
    ui.click("discard");
    await tick();
    ui.choose("thorough");
    await tick();
    earlier();
    await tick();
    assert.deepEqual(selected(), ["quality", "autonomous", "thorough"]);
    assert.deepEqual(ui.requests.filter(r => r.url === "/read").at(-1).body.edit,
      {preferences: {assurance: "thorough"}});
  }
});

test("the Guided project removes assignment approval but still needs strategy approval", async t => {
  const ui = await tab(t, {program: {autonomy: "supervised"}}), {d, el} = ui;
  const step = () => d.querySelector(".track > li:nth-child(2)");
  function inherited() {
    assert.equal(el("draft-state").textContent, "Inherited settings");
    assert.equal(d.querySelector('input[name="autonomy"]:checked').value, "supervised");
    assert.equal(step().querySelector(".mark").textContent, "Needs assignment approval");
    assert.doesNotMatch(step().textContent, /No separate assignment approval/);
  }
  inherited();
  ui.click("project");
  await tick();
  assert.equal(el("draft-state").textContent, "Project settings");
  assert.equal(d.querySelector('input[name="autonomy"]:checked').value, "guided");
  assert.equal(step().querySelector(".mark").textContent, "Needs assignment approval → No separate assignment approval");
  assert.match(step().textContent, /Waiting for strategy approval/);
  ui.click("discard");
  await tick();
  inherited();
});

test("the copied request distinguishes inherited, project and explicit settings even when labels match", async t => {
  const ui = await tab(t, {pair: false, approved: true});
  const assignment = () => ui.d.querySelector(".track > li:nth-child(2) .mark").textContent;
  ui.click("back");
  ui.click("copy");
  assert.equal(ui.copied, "Please recheck the plan. Tell me what can start. Don’t start work yet.");
  ui.click("pair");
  await tick();
  ui.click("copy");
  assert.equal(ui.copied, inheritedCopy);
  assert.equal(assignment(), "Eligible for recheck");
  ui.click("project");
  await tick();
  ui.click("copy");
  assert.equal(ui.copied, "Please recheck the plan using only the project settings. Tell me what can start. Don’t start work yet.");
  ui.choose("economy");
  await tick();
  ui.choose("balanced");
  await tick();
  ui.click("copy");
  assert.equal(ui.copied, "Please recheck the plan with Balanced intelligence, Guided autonomy and Standard assurance. Tell me what can start. Don’t start work yet.");
  assert.equal(assignment(), "Waiting for strategy approval");
  ui.click("discard");
  await tick();
  ui.click("copy");
  assert.equal(ui.copied, inheritedCopy);
  assert.equal(assignment(), "Eligible for recheck");
  const partial = await tab(t, {initial: {preferences: {autonomy: "guided"}}});
  partial.click("back");
  partial.click("copy");
  assert.equal(partial.copied, "Please recheck the plan with Guided autonomy. Inherit all other settings. Tell me what can start. Don’t start work yet.");
});

for (const path of ["/read", "/access"]) test("discard invalidates a comparison delayed in " + path, async t => {
  const ui = await tab(t), {d, el} = ui;
  ui.choose("economy");
  await tick();
  ui.choose("thorough");
  await tick();
  ui.click("back");
  ui.click("copy");
  assert.equal(ui.copied, "Please recheck the plan with Economy intelligence and Thorough assurance. Inherit all other settings. Tell me what can start. Don’t start work yet.");
  const old = d.querySelector('input[value="critical"]');
  const send = ui.delay(path);
  ui.choose("supervised");
  await tick();
  assert.equal(ui.requests.at(-1).url, path);
  assert.equal(el("copy").disabled, true);
  assert.doesNotMatch(el("request").textContent, /Economy|Thorough/);
  ui.click("discard");
  await tick();
  assert.equal(d.activeElement.id, "draft-state");
  assert.equal(el("copy").disabled, false);
  function baseline() {
    assert.equal(el("discard").disabled, true);
    assert.equal(el("draft-state").textContent, "Inherited settings");
    assert.doesNotMatch(el("app").textContent, /Extra review|Needs assignment approval/);
    assert.deepEqual([...d.querySelectorAll("input:checked")].map(n => n.value), ["balanced", "guided", "standard"]);
    ui.click("copy");
    assert.equal(ui.copied, inheritedCopy);
  }
  baseline();
  send();
  await tick();
  baseline();
  const count = ui.requests.length;
  old.click();
  await tick();
  assert.equal(ui.requests.length, count);
  ui.refresh();
  await tick();
  baseline();
  assert.deepEqual(ui.requests.filter(r => r.url === "/read").at(-1).body.edit, {});
});

test("a refused older edit cannot close a newer draft under the same grant", async t => {
  const ui = await tab(t), {d, el} = ui;
  const release = ui.delay("/read");
  ui.status = 403;
  ui.choose("quality");
  await tick();
  assert.equal(ui.requests.at(-1).url, "/read");
  ui.status = 200;
  ui.choose("thorough");
  await tick();
  function currentDraft() {
    assert.equal(el("app").hidden, false);
    assert.equal(el("draft-state").textContent, "This draft only");
    assert.deepEqual([...d.querySelectorAll("input:checked")].map(n => n.value), ["quality", "guided", "thorough"]);
    assert.match(el("app").textContent, /Standard reasoning → Frontier reasoning/);
    assert.match(el("app").textContent, /Extra review/);
  }
  currentDraft();
  release();
  await tick();
  currentDraft();
  ui.refresh();
  await tick();
  currentDraft();
  assert.deepEqual(ui.requests.filter(r => r.url === "/read").at(-1).body.edit,
    {preferences: {intelligence: "quality", assurance: "thorough"}});
  ui.status = 403;
  ui.refresh();
  await tick();
  assert.equal(el("app").textContent, "");
  assert.match(el("instruction").textContent, /refused/);
});

test("stale wins over denied in either response order, only within the original pairing", async t => {
  for (const delayed of ["/read", "/access"]) {
    for (const [late, early, rePair] of [[409, 403, false], [403, 409, false], [409, 403, true]]) {
      const ui = await tab(t), {el} = ui;
      const release = ui.delay(delayed);
      ui.status = delayed === "/read" ? late : early;
      ui.accessStatus = delayed === "/read" ? early : late;
      if (delayed === "/access") ui.heartbeat();
      ui.choose("quality");
      if (delayed === "/read") await ui.heartbeat();
      await tick();
      assert.equal(el("app").textContent, "");
      assert.match(el("instruction").textContent, early === 409 ? /stale/ : /refused/);
      if (rePair) {
        ui.accessStatus = ui.status = 200;
        ui.click("pair");
        await tick();
      }
      release();
      await tick();
      if (rePair) {
        assert.equal(el("gate").hidden, true);
        assert.ok(el("app").textContent.includes(marker));
      } else {
        assert.equal(el("app").textContent, "");
        assert.match(el("instruction").textContent, /source changed.*stale/);
        assert.equal(el("pair").hidden, true);
      }
    }
  }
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
  privateTab(ui);
  ui.refresh();
  await tick();
  privateTab(ui);
  w.dispatchEvent(new w.Event("pagehide"));
  privateTab(ui);
  assert.equal(d.body.textContent.includes(marker), false);
  const send = ui.delay();
  w.dispatchEvent(new w.Event("pageshow"));
  assert.equal(el("app").textContent, "");
  send();
  await tick();
  privateTab(ui);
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
