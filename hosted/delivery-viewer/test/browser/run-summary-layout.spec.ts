import { test, expect, type Locator, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { fileURLToPath } from "node:url";
import { credentials, startServer } from "../launcher.mjs";

// A round's findings stay inside its card: a fixed finding opened on its inline code and long file references, beside
// a sibling still folded, at a wide desktop and on a phone. The cut is the one a publisher sends for the record, cut by
// the renderer's own projection; the desktop project draws it at 1683x1191 and the mobile one at 390x844.
const [{ repository, token }] = credentials;
const hash = (value: string) => createHash("sha256").update(value).digest("hex");
const TOOLS = fileURLToPath(new URL("../../../../tests/delivery_views_page/page_tools.py", import.meta.url));

const A = "a".repeat(40), B = "b".repeat(40);
const TESTING = "lens.adversarial-testing", CORRECTNESS = "lens.outcome-correctness";
// Long enough that no single line of a desktop card holds it, with nowhere to break but its slashes.
const PATH = "skills/delivery-views/assets/" + "very-long-segment-of-a-generated-path-name/".repeat(3) + "run-summary.css";
// File references read as the renderer reads them, `(path:line, path:line)`, each a reference of its own.
const FIXED = `The grid in \`${PATH}\` lets \`.run-findings > li\` grow past the card (${PATH}:151, ${PATH}:160).`;
const RESOLUTION = `Adopted as written. \`${PATH}\` gives the grid's items \`min-width: 0\` (${PATH}:76, ${PATH}:151).`;
// A sibling short enough to keep its one reference under the renderer's summary cap, so an open finding carries one too.
const REF = "skills/" + "an-unbroken-generated-file-name-".repeat(3) + "run-summary.css";
const SIBLING = `The banner hides the error behind the fold (${REF}:12).`;

function entry(lens: string, round: number, candidate: string, findings: object[], resolved: object[]) {
  return { lens, state: "obtained", binding: { subjectRef: "WORK-1", candidateRef: candidate, round }, result: {
    schemaVersion: "review-lens-result/1", lensId: lens, subjectRef: "WORK-1", candidateRef: candidate, round, evidence: { observed: true },
    outcome: findings.length ? "changes-requested" : "aligned", findings, resolvedFindings: resolved } };
}
/** Round 1 raises two Correctness notes; round 2 fixes the one with the long references and withdraws its sibling. */
function record() {
  const one = { round: 1, outcome: "unresolved", entries: [
    entry(CORRECTNESS, 1, A, [{ id: "C1", severity: "P1", summary: FIXED, state: "open" },
      { id: "C2", severity: "P2", summary: SIBLING, state: "open" }], []),
    entry(TESTING, 1, A, [], [])] };
  const two = { round: 2, outcome: "aligned", entries: [
    entry(CORRECTNESS, 2, B, [], [{ id: "C1", state: "closed", resolution: RESOLUTION, fixCommit: B },
      { id: "C2", state: "withdrawn", resolution: "The banner was never shown on error." }]),
    entry(TESTING, 2, B, [], [])] };
  return { state: { schemaVersion: "delivery-state/1", version: 1, meta: { headline: "Round card", updatedAt: new Date().toISOString(),
    checking: { now: null, next: [] } }, lanes: [], queue: [{ subject: "WORK-1", title: "Work", stage: "merged", head: B, runId: null }],
    planned: [], finish: [], followups: [], leases: [] }, journal: [],
    reviewEvidence: { "WORK-1": { candidateRef: B, digest: "d".repeat(64), outcomes: [one, two] } } };
}
const CONFIG = { spec: "delivery-views-config/1", forges: [{ name: "GitHub", repository: "acme/shop",
  pullUrl: "https://github.com/{repository}/pull/{number}", commitUrl: "https://github.com/{repository}/commit/{sha}" }],
  lenses: { [TESTING]: { name: "Testing" }, [CORRECTNESS]: { name: "Correctness" } } };

function cut(): Record<string, unknown> {
  const said = execFileSync(process.env.PYTHON || "python3", ["-B", TOOLS],
    { input: JSON.stringify({ cut: { document: record(), config: CONFIG } }), encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
  return JSON.parse(said);
}

let runtime: Awaited<ReturnType<typeof startServer>> | undefined, origin: string;
test.beforeAll(async () => {
  runtime = await startServer();
  origin = runtime.origin;
});
test.afterAll(async () => {
  await runtime?.dispose();
});

async function publish(value: Record<string, unknown>): Promise<string> {
  const id = randomBytes(32).toString("hex");
  const route = (action: string) => `${origin}/api/v1/repos/${repository}/deliveries/${id}/${action}`;
  const headers = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
  const opened = await fetch(route("session"), { method: "POST", headers,
    body: JSON.stringify({ mode: "acquire", deliveryKey: "APP-1", ownerId: randomBytes(32).toString("hex") }) });
  expect(opened.status).toBe(200);
  const body = JSON.stringify(value);
  const sent = await fetch(route("snapshots"), { method: "POST", body, headers: { ...headers, "X-Writer-Epoch": "1",
    "X-Snapshot-Sequence": "1", "X-Snapshot-Digest": hash(body), "X-Renderer-Version": "delivery-line-map/3" } });
  expect(sent.status).toBe(200);
  return id;
}

/**
 * Whether an element lies inside its round card, to the half pixel: both boxes as the page lays them out, read together
 * and again until a fold still opening or a live redraw has settled, so a box measured mid-change never decides.
 */
async function inside(what: Locator, name: string) {
  await expect.poll(async () => what.evaluate((node) => {
    const card = node.closest(".run-card");
    if (!card) return "outside any round card";
    const [box, outer] = [node.getBoundingClientRect(), card.getBoundingClientRect()];
    if (!box.width || !outer.width) return "not drawn";
    return box.left >= outer.left - 0.5 && box.right <= outer.right + 0.5 ? "inside"
      : `from ${box.left} to ${box.right}, the card from ${outer.left} to ${outer.right}`;
  }), { message: `${name} lies inside its round card` }).toBe("inside");
}

test("a fixed finding opened on its code and long references, beside a folded sibling, stays inside its round card", async ({ page }, info) => {
  if (info.project.name === "desktop") await page.setViewportSize({ width: 1683, height: 1191 });
  const id = await publish(cut());
  await page.goto(`${origin}/d/${id}`);
  // The round card is the one stop's, in the line's chapter: open it as a reader with a chapter per page does.
  await page.locator(".chapter-tab-button").click();
  await page.locator('#chapter-tab-list a[href="#line"]').click();
  await expect(page.locator("section.chapter#line")).toBeVisible();
  const card = page.locator(".run-card").filter({ has: page.locator(".run-closure-reviewer") }).first();
  const group = card.locator(".run-closure-reviewer").first();
  await expect(group).toBeVisible();
  // The withdrawn sibling stays in sight, folded, with its severity and its chevron at the end of its summary.
  const sibling = group.locator(":scope > .run-findings details.run-closures.is-other").first();
  await expect(sibling).not.toHaveAttribute("open", "");
  // The fixed one folds beneath its lens's count: opened from the keyboard, with its focus ring showing.
  const count = group.locator(":scope > details.run-closure-lens > summary");
  await count.focus();
  await page.keyboard.press("Enter");
  const fixed = group.locator("details.run-closures.is-fixed").first();
  const summary = fixed.locator(":scope > summary");
  await summary.focus();
  await page.keyboard.press("Enter");
  await expect(fixed).toHaveAttribute("open", "");
  expect(await summary.evaluate((node) => node.matches(":focus-visible") && getComputedStyle(node).outlineStyle === "solid")).toBe(true);
  await expect(fixed.locator(".run-closure-fix")).toBeVisible();
  const parts: [Locator, string][] = [
    [fixed, "the fixed finding"], [fixed.locator("xpath=.."), "its row"], [summary, "its summary"],
    [fixed.locator(".run-closure-fix"), "its resolution panel"], [group, "the lens's group, its divider"],
    [sibling, "the folded sibling"], [sibling.locator(":scope > summary"), "the sibling's summary, ending in its chevron"],
    [sibling.locator(".run-closure-sev"), "the sibling's severity"],
  ];
  for (const [what, name] of parts) await inside(what, name);
  // Each code span and file reference wraps where it must: every one of them, opened, lies inside the card too.
  const spans = fixed.locator(".prose-code, .prose-ref");
  expect(await spans.count()).toBeGreaterThanOrEqual(6);
  for (let index = 0; index < await spans.count(); index += 1) {
    await inside(spans.nth(index), `the finding's code or reference ${index + 1}`);
  }
  // The references wrap and stay whole: every character of the path is on the page.
  await expect(fixed.locator(".run-closure-fix")).toContainText(PATH);
  // Round 1, which raised them, still lists both findings open: its references wrap inside its card too.
  // The rounds' beads run beside the card; the first is round 1's, whose card lists the findings it raised.
  await page.locator(".run-bead .run-pick").first().click();
  const first = page.locator(".run-card").filter({ has: page.locator("li.run-finding") }).first();
  const open = first.locator("li.run-finding");
  await expect(open).toHaveCount(2);
  for (let index = 0; index < 2; index += 1) await inside(open.nth(index), `round 1's open finding ${index + 1}`);
  const raised = first.locator("li.run-finding .prose-code, li.run-finding .prose-ref");
  expect(await raised.count()).toBeGreaterThanOrEqual(2);
  await expect(first.locator("li.run-finding .prose-ref")).toHaveCount(1);
  for (let index = 0; index < await raised.count(); index += 1) {
    await inside(raised.nth(index), `round 1's code or reference ${index + 1}`);
  }
});
