// The plan's decisions after it was approved: what changed, every decision, and the calls made on each.
process.env.TZ = "UTC";

import { readFileSync } from "node:fs";
import { test } from "node:test";

import { expect, openPage, pageWithRuns, planEnd, told } from "./support.mjs";
import { finishLine, minute, planFor, record, unit } from "./plan-fixtures.mjs";

const CONFIG = { spec: "delivery-views-config/1" };
const NOW = "2026-10-30T12:00:00Z";
const DECISIONS = [
  { n: 1, head: "What counts as code" },
  { n: 4, head: "The rule is tightened in steps.", body: ["Each step must lose no reader.", { items: ["Code only.", "See decision 7."] }], kept: true },
  { n: 6, head: "The replay.", body: ["At least ten merged stories."] },
  { n: 7, head: "The halving", body: ["At least halved, or you accept the number."], kept: true },
];
const SUPERSEDED = [{ heading: "Sensors", text: "The suite runs on the budget machine." },
  { heading: "Approval handoffs", text: "You decide these, on the replay evidence.", decisions: [4, 7] }];
const call = (id, data, extra = {}) => ({ id, at: minute(id * 10), kind: "decision.recorded", lane: null, subject: null, data, ...extra });
const REPLAY = call(1, { text: "Only this machine's archives were read.", why: "The other was offline.", decides: [6], outcome: "changed", by: "lead" });
const SENSORS = call(2, { text: "The suite runs untimed.", why: "Which tests pass doesn't depend on it.", supersedes: ["Sensors"], by: "operator" });
const HANDOFFS = call(3, { text: "Your calls went to the lead.", why: "You let the lead decide.", supersedes: ["Approval handoffs"], by: "operator" });
const ROUTINE = call(4, { text: "Asked for another round.", why: "The head moved." });
const STEPS = call(5, { text: "Steps (a) and (b) adopted.", why: "Step (c) loses readers.", decides: [4], outcome: "settled", by: "lead" }, { subject: "A" });
const HALVING = call(6, { text: "Accepted at 38 checks, not 30.", why: "Only step (c) gets under 30.", decides: [7], outcome: "not-met", by: "lead" },
  { at: "2026-10-31T04:12:00Z" });
const CALLS = [REPLAY, SENSORS, HANDOFFS, ROUTINE, STEPS, HALVING];

function delivery(calls = CALLS, members = { decisions: DECISIONS, superseded: SUPERSEDED }, meta = {}) {
  const lines = [finishLine("landed", { criteria: [], proofs: ["merged"] })];
  const document = record({ planned: [{ subject: "A", title: "Work A", lane: "lane-1", stage: "planned" }], journal: calls, meta,
    finish: lines.map((line) => ({ id: line.id, text: line.text, met: false })) });
  return { document, plan: { ...planFor([unit("A"), unit("B")], { finish: lines }), ...members } };
}
async function shown({ document, plan }, steps = [], scenario = {}) {
  return openPage(pageWithRuns(document, {}, { config: CONFIG, plan }), { now: NOW, store: false, steps, ...scenario });
}
const FOLD = '#plan .plan-fold[data-fold="decisions"]';
const texts = (app, selector) => [...app.querySelectorAll(selector)].map((node) => node.textContent);
const openOnes = (app) => [...app.querySelectorAll(`${FOLD} details[open]`)].map((node) => node.getAttribute("data-n"));

test("each changed part has a row with what is true now, why and the day, and no journal number", async () => {
  const [{ app }] = await shown(delivery());
  const box = app.querySelector("#plan .plan-changed");
  expect(box.querySelector("h3").textContent).toBe("Changed since you approved it");
  const rows = [...box.querySelectorAll("details")];
  expect(rows.map((row) => [".dc-name", ".dc-said", ".dc-why", ".dc-day"].map((part) => row.querySelector(`summary ${part}`).textContent))).toEqual([
    ["Decision 6 · The replay", "Only this machine's archives were read.", "The other was offline.", "Oct 30"],
    ["Sensors", "The suite runs untimed.", "Which tests pass doesn't depend on it.", "Oct 30"],
    ["Approval handoffs", "Your calls went to the lead.", "You let the lead decide.", "Oct 30"]]);
  // Only the row that moved the operator's calls is marked, in words as well as by its dot.
  expect(rows.map((row) => row.querySelector("summary .dc-kept-dot")?.textContent ?? null)).toEqual([null, null, "One of your calls went to the lead."]);
  expect(rows.map((row) => row.open)).toEqual([false, false, false]);
  expect(planEnd(app).textContent ?? "").not.toContain("Superseded by decision");
  expect(app.querySelector("#plan").textContent).not.toContain("Superseded by decision");
});

test("a changed part opens to what the plan said, why, the calls that followed, who and when", async () => {
  const [{ app }] = await shown(delivery());
  const rows = [...app.querySelectorAll("#plan .plan-changed details")];
  const facts = (row) => [...row.querySelectorAll(".dc-fact")].map((fact) => [fact.querySelector(".dc-label").textContent, fact.lastChild.textContent]);
  expect(facts(rows[0])).toEqual([["Plan said", "At least ten merged stories."], ["Why", "The other was offline."]]);
  expect(facts(rows[1])).toEqual([["Plan said", "The suite runs on the budget machine."], ["Why", "Which tests pass doesn't depend on it."]]);
  expect(facts(rows[2])).toEqual([["Plan said", "You decide these, on the replay evidence."], ["Why", "You let the lead decide."],
    ["Then", "Steps (a) and (b) adopted.Made by the lead. Step (c) loses readers." +
      "Accepted at 38 checks, not 30.Made by the lead. Only step (c) gets under 30."]]);
  expect(rows.map((row) => row.querySelector(".dc-by").textContent)).toEqual(["The lead · Oct 30 · in the story", "You · Oct 30 · in the story",
    "You · Oct 30, then Oct 31 · in the story"]);
});

test("a change says what the approved plan said, not a later edit, and says so when that couldn't be read", async () => {
  const edited = [{ ...DECISIONS[2], body: ["Only this machine's."], said: ["At least ten merged stories.", { items: ["From both."] }] }, DECISIONS[3]];
  const [{ app }] = await shown(delivery([REPLAY], { decisions: edited }));
  expect(texts(app, "#plan .dc-fact")).toEqual(["Plan saidAt least ten merged stories.From both.", "Plan says nowOnly this machine's.", "WhyThe other was offline."]);
  expect(texts(app, "#plan-decision-6 .pd-body > p").slice(0, 3)).toEqual(["At least ten merged stories.", "The plan has been reworded since the delivery started. It now says:", "Only this machine's."]);
  expect(app.querySelector("#plan-decision-6 .pd-mark").textContent).toBe("Reworded since the start");
  const note = "The plan as the delivery started couldn't be read, so this goes by the plan's current words.";
  const [now] = await shown(delivery([REPLAY], { decisions: DECISIONS, wordsFrom: "current" }));
  expect(texts(now.app, "#plan .dc-label")).toEqual(["Plan says now", "Why"]);
  expect([texts(now.app, "#plan .plan-changed .dc-note"), texts(now.app, `${FOLD} .dc-note`)]).toEqual([[note], [note]]);
  // With nothing kept and nothing changed, nothing rests on the approved words.
  const [none] = await shown(delivery([], { decisions: DECISIONS.slice(0, 1), wordsFrom: "current" }));
  expect(none.app.querySelector("#plan .dc-note")).toBeNull();
});

test("a decision or heading the plan gained since the start is marked, with the day its text gives", async () => {
  const gained = [DECISIONS[0], { n: 13, head: "A call names its decision.", body: ["Added on 2026-10-25."], added: "2026-10-25", kept: true },
    { n: 14, head: "Undated", added: true }, { n: 15, head: "Last year's", added: "2025-12-25" }, { ...DECISIONS[3], keptSince: true }];
  const on = call(1, { text: "Three facts.", why: "The canvas.", decides: [13], titles: ["A call names its decision."], outcome: "changed", by: "operator", supersedes: ["Late"] });
  const [{ app }] = await shown(delivery([on], { decisions: gained, superseded: [{ heading: "Late", text: "New.", added: true }] }));
  expect(texts(app, `${FOLD} .pd-line`).slice(1, 4)).toEqual(["13A call names its decision.Added Oct 25Changed · Oct 30", "14UndatedAdded since the start", "15Last year'sAdded Dec 25, 2025"]);
  expect(texts(app, "#plan .dc-fact")).toEqual(["Plan saysAdded on 2026-10-25.Added Oct 25, so these are its words today.", "WhyThe canvas.",
    "Plan saysNew.Added since the start, so these are its words today.", "WhyThe canvas."]);
  expect(texts(app, "#plan-decision-7 .dc-note")).toEqual(["The plan kept this for you after the delivery started."]);
  expect(app.querySelector("#plan-decision-1 .pd-mark")).toBeNull();
});

test("a renumbered plan keeps each call with the decision it named, and a dropped decision doesn't vanish", async () => {
  // The halving was 7 and is now 6; the replay is gone, and 7 is another decision now.
  const decisions = [{ n: 6, head: "The `halving`", body: ["At least halved."], kept: true, was: 7 }, { n: 7, head: "Another rule.", body: ["New."], added: true }];
  const removedDecisions = [{ n: 6, head: "The replay.", kept: true, body: ["Ten stories, as decision 7 has it."] }];
  const titled = (entry, title) => ({ ...entry, data: { ...entry.data, titles: [title] } });
  const lost = call(7, { text: "Set aside.", why: "Asked.", decides: [9], titles: ["A rule since dropped"], outcome: "settled", by: "lead" });
  const operators = { ...REPLAY, data: { ...REPLAY.data, by: "operator" } };
  const calls = [titled(operators, "The replay."), titled(HALVING, "THE HALVING"), lost];
  const [{ app }, gone] = await shown(delivery(calls, { decisions, removedDecisions }), [{ click: "#plan .plan-kept a" }]);
  expect([...app.querySelectorAll(`${FOLD} .pd`)].map((row) => [row.id, row.querySelector(".pd-head").textContent, row.querySelector(".pd-mark")?.textContent ?? null, [...row.querySelectorAll(".pd-what")].map((what) => what.textContent)])).toEqual([
    ["plan-decision-6", "The halving", "Was decision 7", ["Accepted at 38 checks, not 30."]],
    ["plan-decision-7", "Another rule.", "Added since the start", []],
    ["plan-decision-was-6", "The replay.", "No longer in the plan", ["Only this machine's archives were read."]],
    ["plan-decision-was-9-3", "A rule since dropped", "No longer in the plan", ["Set aside."]]]);
  expect(texts(app, "#plan .dc-name")).toEqual(["Decision 6 · The replay"]);
  expect(openOnes(app)).toEqual(["6"]);
  expect(gone.focused).toBe("fold:decision:6");
  // It says what has its number now, and a number in its old words is no link to that.
  expect(texts(app, "#plan-decision-was-6 .dc-note")).toEqual(["Decision 6 is now “The halving”."]);
  expect(app.querySelector("#plan-decision-was-6 .pd-ref")).toBeNull();
  // A call the lead made on a dropped decision that was the operator's is as much theirs.
  const [mine] = await shown(delivery([titled(REPLAY, "The replay.")], { decisions, removedDecisions }));
  expect(mine.app.querySelector("#plan .plan-kept a").getAttribute("href")).toBe("#plan-decision-was-6");
  expect(openOnes(mine.app)).toEqual(["was-6"]);
  // A superseded section's "Then" holds calls on what it kept, never one on the decision that has the number now.
  const reused = call(8, { text: "Unrelated.", why: "Asked.", decides: [7], titles: ["Another rule."], by: "lead" });
  const kept = call(9, { text: "The halving stands.", why: "Asked.", decides: [6], titles: ["The halving"], by: "lead" });
  const [then] = await shown(delivery([HANDOFFS, reused, kept], { decisions, removedDecisions: [{ n: 7, head: "Gone", kept: true }],
    superseded: [{ heading: "Approval handoffs", decisions: [6, 7] }] }));
  expect(texts(then.app, "#plan .dc-then .dc-said")).toEqual(["The halving stands."]);
  // A decision both reworded and renumbered says both.
  const both = await shown(delivery([], { decisions: [{ ...decisions[0], said: ["Halved."] }] }));
  expect(both[0].app.querySelector("#plan-decision-6 .pd-mark").textContent).toBe("Was decision 7, reworded since the start");
});

test("a part changed twice shows the latest, with the change before it when opened", async () => {
  const again = call(7, { text: "The suite runs on both.", why: "One was too slow.", supersedes: ["Sensors"], by: "lead" });
  const undone = call(8, { text: "Both archives were read.", why: "It came back.", decides: [6, 6], outcome: "changed" });
  const settled = call(9, { text: "The replay stands.", why: "It covers ten.", decides: [6], outcome: "settled", by: "operator" });
  const [{ app }] = await shown(delivery([REPLAY, SENSORS, again, undone, settled]));
  const rows = [...app.querySelectorAll("#plan .plan-changed details")];
  expect(rows.map((row) => row.querySelector(".dc-said").textContent)).toEqual(["Both archives were read.", "The suite runs on both."]);
  expect(rows.map((row) => texts(row, ".dc-fact").filter((words) => /^(Before|Then)/.test(words)))).toEqual([
    ["BeforeOnly this machine's archives were read. The other was offline.", "ThenThe replay stands. It covers ten."],
    ["BeforeThe suite runs untimed. Which tests pass doesn't depend on it."]]);
  // An entry that names no decider names none.
  expect(rows[0].querySelector(".dc-by").textContent).toBe("Oct 30 · in the story");
});

test("only calls made after the change follow it, rows keep the plan's order, and another year is said", async () => {
  const before = call(1, { text: "Kept as it was.", why: "No need yet.", decides: [6], outcome: "settled", by: "lead" }, { at: "2025-12-24T06:00:00Z" });
  const seven = call(2, { text: "Halved by a third.", why: "Enough.", decides: [7], outcome: "changed", by: "operator" }, { at: "2025-12-25T06:00:00Z" });
  const loose = call(4, { text: "Looked again.", why: "Asked.", decides: [6], by: "lead" });
  const [{ app }] = await shown(delivery([before, seven, { ...REPLAY, id: 3, at: minute(5) }, loose]));
  expect(texts(app, "#plan .dc-name")).toEqual(["Decision 6 · The replay", "Decision 7 · The halving"]);
  expect(texts(app, "#plan .dc-day")).toEqual(["Oct 30", "Dec 25, 2025"]);
  expect(texts(app.querySelector("#plan-changed-d6"), ".dc-then")).toEqual(["Looked again. Asked."]);
  // A call that gives no outcome doesn't take the last one's away; alone, it says only that a call was made.
  expect(app.querySelector("#plan-decision-6 .pd-tag").textContent).toBe("Changed · Oct 30");
  const [alone] = await shown(delivery([loose]));
  expect(alone.app.querySelector("#plan-decision-6 .pd-tag").textContent).toBe("Call made · Oct 30");
});

test("superseding the section that kept decisions marks its row before the lead has made any of them", async () => {
  const [{ app }] = await shown(delivery([HANDOFFS]));
  expect(app.querySelector("#plan .plan-changed summary .dc-kept-dot").textContent).toBe("One of your calls went to the lead.");
  expect(app.querySelector("#plan .plan-kept")).toBeNull();
});

test("a row whose change or later call was the lead's on a kept decision is marked, and the operator's own isn't", async () => {
  const on = (id, by, outcome) => call(id, { text: `Call ${id}.`, why: "Asked.", decides: [7], outcome, by });
  const dots = async (calls, meta) => texts((await shown(delivery(calls, undefined, meta)))[0].app, "#plan-changed-d7 summary .dc-kept-dot");
  expect(await dots([on(1, "lead", "changed")])).toEqual(["One of your calls went to the lead."]);
  expect(await dots([on(1, "operator", "changed"), on(2, "lead", "settled")], { collab: { key: "FX", seats: {} } })).toEqual(["One of the operator's calls went to the lead."]);
  expect(await dots([on(1, "operator", "changed"), on(2, "operator", "settled")])).toEqual([]);
});

test("the marks are drawn in the Line Map's own tokens", () => {
  const css = readFileSync(new URL("../../skills/delivery-views/assets/line-map.css", import.meta.url), "utf8");
  const rule = (selector) => css.split("\n" + selector + " {")[1]?.split("}")[0] ?? "";
  for (const [selector, ...held] of [[".dc-kept-dot", "width: 7px", "height: 7px", "background: var(--wait)"], [".pd-call", "border-left: 2px solid var(--ink)"],
    [".pd-call.kept", "border-left-color: var(--wait)", "background: color-mix(in oklab, var(--wait) 9%, var(--paper))"], [".pd-body .pd-kept", "font-size: 12px", "color: var(--wait)"],
    [".pd-head", "font-size: 15px", "color: var(--ink)"], [".pd-body", "font-size: 14px", "color: var(--soft)"], [".pd-tag", "font-size: 13px", "color: var(--faint)"], [".pd-call .dc-by", "font-size: 12px"]]) {
    for (const part of held) expect([selector, part, rule(selector).includes(part)]).toEqual([selector, part, true]);
  }
});

test("a decision whose earlier words were left out of a large plan is still reworded, and today's words don't stand in for them", async () => {
  const cut = [{ ...DECISIONS[2], said: [] }, { ...DECISIONS[3], body: [] }];
  const { document, plan } = delivery([REPLAY, call(2, { ...HALVING.data, outcome: "changed" })], { decisions: cut });
  const [{ app }] = await openPage(pageWithRuns(document, {}, { config: CONFIG, planBlock: { plan, clipped: { changes: 0, texts: 2 } } }), { now: NOW, store: false });
  expect(texts(app, "#plan .dc-label")).toEqual(["Plan says now", "Why", "Why"]);
  expect(app.querySelector("#plan-decision-6 .pd-mark").textContent).toBe("Reworded since the start");
  // With today's words left out as well, it promises none.
  const bare = { plan: { ...plan, decisions: [{ ...DECISIONS[2], said: [], body: [] }] }, clipped: { changes: 0, texts: 2 } };
  const [both] = await openPage(pageWithRuns(document, {}, { config: CONFIG, planBlock: bare }), { now: NOW, store: false });
  expect(texts(both.app, "#plan-decision-6 .pd-body > p")).toEqual(["The plan has been reworded since the delivery started."]);
});

test("a plan still under review shows no calls and nothing changed, since nobody approved it", async () => {
  const { document, plan } = delivery();
  const preview = { plan: "docs/plans/fx.md", commit: "a".repeat(40), approval: "agents-only", layout: "delivery", decisions: ["One.", "Two."] };
  const [{ app }] = await shown({ document, plan: { ...plan, preview } });
  expect(app.querySelector("#plan .plan-kept, #plan .plan-changed, #plan .pu-superseded, #plan .pd-tag, #plan .pf-called")).toBeNull();
  expect(texts(app, `${FOLD} .pd-head`)).toEqual(["One.", "Two."]);
});

test("every plan decision shows after approval with the plan's own number, where it stands, its rule and its calls", async () => {
  const [{ app }] = await shown(delivery());
  const fold = app.querySelector(FOLD);
  expect(fold.querySelector("summary").textContent).toBe("Decisions43 with calls since you approved the plan");
  const rows = [...fold.querySelectorAll(".plan-decisions > li")];
  expect(rows.map((row) => [row.id, row.querySelector(".pd-n").textContent, row.querySelector(".pd-head").textContent, row.querySelector(".pd-tag")?.textContent ?? null]))
    .toEqual([["plan-decision-1", "1", "What counts as code", null], ["plan-decision-4", "4", "The rule is tightened in steps.", "Settled · Oct 30"],
      ["plan-decision-6", "6", "The replay.", "Changed · Oct 30"], ["plan-decision-7", "7", "The halving", "Not met · Oct 31"]]);
  // The plan's rule comes first, then the call: what, why, who and when.
  expect([...rows[2].querySelector(".pd-body").children].map((node) => node.textContent)).toEqual(["At least ten merged stories.",
    "Only this machine's archives were read.The other was offline.The lead · Oct 30, 6:10 am · in the story"]);
  expect(rows[2].querySelector(".pd-call.kept, .dc-kept-dot")).toBeNull();
  expect(rows[1].querySelector(".pd-call .dc-by").textContent).toBe("The lead, on A · Oct 30, 6:50 am · in the story");
  // A decision numbered 7 in a list of four is still a reference.
  expect(rows[1].querySelector(".pd-ref").getAttribute("href")).toBe("#plan-decision-7");
  expect(app.querySelector("#plan").textContent).not.toContain("Asked for another round.");
});

test("a call the lead made on a decision kept for the operator starts open, marked, and is named under the title", async () => {
  const [{ app }] = await shown(delivery());
  expect(app.querySelector(FOLD).open).toBe(true);
  expect(openOnes(app)).toEqual(["4", "7"]);
  const panel = app.querySelector("#plan-decision-7 .pd-call.kept");
  expect(texts(panel, "p")).toEqual(["Kept for you in the plan · made by the lead", "Accepted at 38 checks, not 30.", "Only step (c) gets under 30.",
    "The lead · Oct 31, 4:12 am · in the story"]);
  expect(app.querySelector("#plan-decision-7 .pd-tag .dc-kept-dot") === null).toBe(false);
  const line = app.querySelector("#plan .plan-kept");
  expect(line.textContent).toBe("Two of your calls were made for you, the latest: Accepted at 38 checks, not 30. Review it · also decision 4");
  expect([...line.querySelectorAll("a")].map((node) => node.getAttribute("href"))).toEqual(["#plan-decision-7", "#plan-decision-4"]);
  // One alone, in its own words.
  const [one] = await shown(delivery([HALVING]));
  expect(one.app.querySelector("#plan .plan-kept").textContent).toBe("One of your calls was made for you: Accepted at 38 checks, not 30. Review it");
});

test("one call on two decisions marks only the one kept for the operator, and two of one title are told apart by number", async () => {
  const twins = [DECISIONS[2], DECISIONS[3], { n: 8, head: "The replay.", body: ["Again."] }];
  const both = call(1, { text: "Both moved.", why: "Asked.", decides: [8, 7], titles: ["The replay.", "The halving"], outcome: "settled", by: "lead" });
  const [{ app }] = await shown(delivery([both], { decisions: twins }));
  expect(openOnes(app)).toEqual(["7"]);
  expect([6, 7, 8].map((n) => { const row = app.querySelector(`#plan-decision-${n}`); return [row.querySelectorAll(".pd-call").length, row.querySelectorAll(".dc-kept-dot").length]; })).toEqual([[0, 0], [1, 1], [1, 0]]);
});

test("a call the operator made, or one naming nobody, on a kept decision marks nothing and leaves everything shut", async () => {
  for (const by of ["operator", undefined]) {
    const { by: _, ...data } = HALVING.data;
    const [{ app }] = await shown(delivery([call(1, { ...data, ...(by ? { by } : {}) })]));
    expect(app.querySelector("#plan .plan-kept")).toBeNull();
    expect(app.querySelector(FOLD).open).toBe(false);
    expect(openOnes(app)).toEqual([]);
    expect(app.querySelector("#plan .dc-kept-dot, #plan .pd-call.kept")).toBeNull();
    expect(app.querySelector("#plan-decision-7 .dc-by").textContent).toBe(`${by ? "You · " : ""}Oct 30, 6:10 am · in the story`);
  }
});

test("review it goes to the decision, and a decision and a row open by click and by keyboard", async () => {
  const [, shut, reviewed, row, keyed] = await shown(delivery(), [{ click: "#plan-decision-7 summary" }, { click: "#plan .plan-kept a" },
    { click: "#plan-changed-h1 summary" }, { run: (window) => {
      // Enter on a summary is a click of its own to a browser: the page must not swallow it.
      const summary = window.document.querySelector("#plan-decision-6 summary");
      summary.focus();
      const down = new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true });
      if (summary.dispatchEvent(down)) summary.click();
    } }]);
  expect(openOnes(shut.app)).toEqual(["4"]);
  expect(openOnes(reviewed.app)).toEqual(["4", "7"]);
  expect(reviewed.focused).toBe("fold:decision:7");
  expect(row.app.querySelector("#plan-changed-h1").open).toBe(true);
  expect(openOnes(keyed.app)).toEqual(["4", "6", "7"]);
  // The open state is the browser's to announce: each is a summary of its own details.
  expect([...keyed.app.querySelectorAll("#plan .dc-line, #plan summary.pd-line")].every((node) => node.tagName === "SUMMARY" && node.parentElement.tagName === "DETAILS")).toBe(true);
});

test("open all counts a decision that started open, and what the reader shuts stays shut on the next record", async () => {
  const some = await shown(delivery(), [{ click: `${FOLD} .pd-all` }, { click: `${FOLD} .pd-all` }]);
  expect(some.map(({ app }) => [openOnes(app), app.querySelector(`${FOLD} .pd-all`).textContent])).toEqual([[["4", "7"], "Open all"],
    [["4", "6", "7"], "Close all"], [[], "Open all"]]);
  const only = delivery([HALVING], { decisions: [DECISIONS[3]] });
  const all = await shown(only);
  expect(all[0].app.querySelector(`${FOLD} .pd-all`).textContent).toBe("Close all");
  const { document, plan } = delivery();
  const more = delivery([...CALLS, call(7, { text: "Measured again.", why: "Asked.", decides: [7], by: "lead" }, { at: "2026-10-31T05:00:00Z" })]).document;
  const [, , after] = await shown({ document, plan }, [{ click: "#plan-decision-7 summary" }, { push: told(more) }], { store: {} });
  expect(texts(after.app, "#plan-decision-7 .pd-what")).toEqual(["Accepted at 38 checks, not 30.", "Measured again."]);
  expect(openOnes(after.app)).toEqual(["4"]);
  const [, , outer] = await shown({ document, plan }, [{ click: `${FOLD} > summary` }, { push: told(more) }], { store: {} });
  expect(outer.app.querySelectorAll("#plan-decision-7 .pd-call").length).toBe(2);
  expect(outer.app.querySelector(FOLD).open).toBe(false);
});

test("a call's link shows its entry in the story, past a filter that hides it", async () => {
  const { document, plan } = delivery([...CALLS, { id: 7, at: minute(80), kind: "base.repaired", lane: null, subject: null, data: { source: "lead", head: "a".repeat(40) } }]);
  const [, , gone] = await shown({ document, plan }, [{ click: '#happened [data-tab="landed"]' }, { click: "#plan-decision-6 .dc-story" }]);
  const beat = gone.app.querySelector('#happened [data-beat][tabindex="-1"]');
  expect(beat.textContent).toContain("Only this machine's archives were read.");
  expect(gone.app.querySelector('#happened [data-tab="all"]').getAttribute("aria-pressed")).toBe("true");
});

test("a superseded story and finish line say so where they stand, with the day and the way to what changed", async () => {
  const both = call(1, { text: "Replace the audit", why: "The release check covers it.", supersedes: ["A. Work A", "Finish line"] });
  const [first, followed] = await shown(delivery([both]), [{ click: "#left .pm-superseded a" }]);
  expect(texts(first.app, "#left .pm-superseded")).toEqual(["Superseded · Oct 30 · what changed"]);
  expect([...first.app.querySelectorAll("#plan .plan-all .plan-unit")].map((row) => row.querySelector(".pu-superseded")?.textContent ?? null))
    .toEqual(["Superseded · Oct 30 · what changed", null]);
  expect(followed.focused).toBe("fold:changed:h2");
  expect(followed.app.querySelector("#plan-changed-h2").open).toBe(true);
});

test("a record and a plan from before these facts draw as they did, and a superseded heading says what, why and when", async () => {
  const old = [ROUTINE, call(5, { text: "Replace the audit", why: "The release check covers it.", supersedes: ["Design"] })];
  const [{ app }] = await shown(delivery(old, {}));
  expect(app.querySelector(FOLD)).toBeNull();
  expect(app.querySelector("#plan .plan-kept, #plan .dc-kept-dot")).toBeNull();
  expect(texts(app, "#plan .plan-changed summary")).toEqual(["DesignReplace the auditThe release check covers it.Oct 30"]);
  expect(texts(app, "#plan .dc-label")).toEqual(["Why"]);
  expect(app.querySelector("#plan .dc-by").textContent).toBe("Oct 30 · in the story");
  // Decisions with nothing done to them show with no tag and no count of calls.
  const [plain] = await shown(delivery([ROUTINE]));
  expect(plain.app.querySelector(`${FOLD} summary`).textContent).toBe("Decisions4");
  expect(plain.app.querySelector("#plan .plan-changed, #plan .pd-tag, #plan .plan-kept")).toBeNull();
  // With no such call and no such member, the chapter is the one an earlier page drew.
  const [none] = await shown(delivery([ROUTINE], {}));
  expect(none.app.querySelector(`#plan .plan-changed, ${FOLD}`)).toBeNull();
});

test("a call on a number the plan no longer has still shows as a change, and never fails the chapter", async () => {
  const stray = call(1, { text: "Dropped.", why: "Not needed.", decides: [9], outcome: "changed", by: "lead" });
  const odd = call(2, { text: "Named nothing.", why: "Nothing.", decides: [], outcome: "changed", by: "lead" });
  const [{ app }] = await shown(delivery([stray, odd]));
  expect(texts(app, "#plan .dc-name")).toEqual(["Decision 9"]);
  expect(app.querySelector(`${FOLD} summary`).textContent).toBe("Decisions4");
});

test("a call's words never become markup, and a shared record names the operator", async () => {
  const [{ app }] = await shown(delivery([call(1, { ...HALVING.data, text: "<b id='x'>38</b> `checks`" }), HANDOFFS], undefined,
    { collab: { key: "FX", seats: {} } }));
  expect(app.querySelector("#plan #x")).toBeNull();
  expect(app.querySelector("#plan .plan-kept b").textContent).toBe("<b id='x'>38</b> checks");
  expect(app.querySelector("#plan .plan-kept").textContent.startsWith("One of the operator's calls was made for them: ")).toBe(true);
  expect(app.querySelector("#plan .plan-changed h3").textContent).toBe("Changed since approval");
  expect(app.querySelector("#plan .pd-kept").textContent).toBe("Kept for the operator in the plan · made by the lead");
  expect(app.querySelector("#plan .dc-by").textContent.startsWith("The operator · ")).toBe(true);
});
