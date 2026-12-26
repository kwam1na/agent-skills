import { test, expect, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { createHash, randomBytes } from "node:crypto";
import { credentials, startServer } from "../launcher.mjs";

// What holds in every browser the suite runs, WebKit included: a hosted hub or delivery page draws its content with
// no data request first and never shows loading words. While a page waits for its cut, served without its block, it
// shows its skeleton, and its pending bar only after 300ms, which then stays at least 400ms.
const [{ repository, token }] = credentials;
const hash = (value: string) => createHash("sha256").update(value).digest("hex");
const read = (path: string) => JSON.parse(readFileSync(new URL(`../../../../tests/fixtures/delivery-views/hosted/${path}`, import.meta.url), "utf8"));

let runtime: Awaited<ReturnType<typeof startServer>> | undefined, origin: string;
test.beforeAll(async () => {
  runtime = await startServer();
  origin = runtime.origin;
});
test.afterAll(async () => {
  await runtime?.dispose();
});

async function publish(value: Record<string, any>, renderer: string, deliveryKey: string): Promise<string> {
  const id = randomBytes(32).toString("hex");
  const route = (action: string) => `${origin}/api/v1/repos/${repository}/deliveries/${id}/${action}`;
  const headers = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
  const opened = await fetch(route("session"), { method: "POST", headers,
    body: JSON.stringify({ mode: "acquire", deliveryKey, ownerId: randomBytes(32).toString("hex") }) });
  expect(opened.status).toBe(200);
  const body = JSON.stringify(value);
  const sent = await fetch(route("snapshots"), { method: "POST", body, headers: { ...headers, "X-Writer-Epoch": "1",
    "X-Snapshot-Sequence": "1", "X-Snapshot-Digest": hash(body), "X-Renderer-Version": renderer } });
  expect(sent.status).toBe(200);
  return id;
}
function delivery() {
  const body = read("valid-dissent-markup.json");
  body.document.state.meta.headline = "Drawn everywhere";
  return body;
}
const PAGES = [
  { kind: "delivery", path: "d", renderer: "delivery-line-map/3", key: "APP-1", body: delivery, drawn: "#app .chapter-now", words: "Drawn everywhere" },
  { kind: "hub", path: "p", renderer: "program-hub/1", key: "program.admin", body: () => read("program/valid-releasing.json"), drawn: ".map-line", words: "Admin data layer" },
] as const;

/**
 * Watches the page from its first script on: whether loading words are ever seen (anywhere but the status node while
 * it only announces), when the pending bar's animation started and when it showed, when the bar left, and when the
 * page drew. Each frame, and as the bar leaves, it samples how the bar looks: its opacity and the colour of its sweep.
 */
async function watch(page: Page, drawn: string) {
  await page.addInitScript((selector: string) => {
    const seen = { loadingSeen: [] as string[], skeleton: false, startAt: null as number | null, shownAt: null as number | null,
      removedAt: null as number | null, drawnAt: null as number | null,
      looks: [] as { at: number; opacity: number; sweep: string }[] };
    Object.assign(window, { __seen: seen });
    document.addEventListener("animationstart", (event) => {
      if (event.animationName !== "hosted-pending-show" || seen.shownAt !== null) return;
      seen.shownAt = performance.now();
      const own = (event.target as Element).getAnimations().find((a) => (a as CSSAnimation).animationName === "hosted-pending-show");
      seen.startAt = own?.startTime === null || own?.startTime === undefined ? null : Number(own.startTime);
    }, true);
    const sample = (bar: Element) => seen.looks.push({ at: performance.now(), opacity: Number(getComputedStyle(bar).opacity),
      sweep: getComputedStyle(bar, "::after").backgroundColor });
    // Sampled once more as it leaves, after it has said it showed: a loaded runner can take every frame between the two.
    const remove = Element.prototype.remove;
    Element.prototype.remove = function (this: Element) {
      if (this.classList.contains("hosted-pending") && seen.shownAt !== null) sample(this);
      remove.call(this);
    } as typeof remove;
    const look = (framed: boolean) => {
      const bar = document.querySelector(".hosted-pending");
      // Sampled in a frame, after the frame's animation events, so a bar seen showing has already said so.
      if (framed && bar) sample(bar);
      const status = document.getElementById("hosting-status");
      const app = document.getElementById("app");
      if (app && /Loading/.test(app.innerText)) seen.loadingSeen.push(`#app: ${app.innerText.slice(0, 80)}`);
      if (status && /Loading/.test(status.textContent ?? "") && !status.classList.contains("hosted-announce"))
        seen.loadingSeen.push("the status node, shown");
      if (document.querySelector(".hosted-skeleton")) seen.skeleton = true;
      if (seen.removedAt === null && document.body && !document.querySelector(".hosted-pending") && seen.skeleton)
        seen.removedAt = performance.now();
      if (seen.drawnAt === null && document.querySelector(selector)) seen.drawnAt = performance.now();
      if (seen.drawnAt === null || seen.removedAt === null) requestAnimationFrame(() => look(true));
    };
    new MutationObserver(() => look(false)).observe(document, { childList: true, subtree: true });
    requestAnimationFrame(() => look(true));
  }, drawn);
}
type Seen = { loadingSeen: string[]; skeleton: boolean; startAt: number | null; shownAt: number | null; removedAt: number | null;
  drawnAt: number | null; looks: { at: number; opacity: number; sweep: string }[] };
const CLEAR = "rgba(0, 0, 0, 0)";
const seen = (page: Page) => page.evaluate(() => Reflect.get(window, "__seen") as Seen);

for (const kind of PAGES) {
  test(`a hosted ${kind.kind} page draws with no data request first and shows no loading words`, async ({ page }) => {
    const id = await publish(kind.body(), kind.renderer, kind.key);
    const data: string[] = [];
    page.on("request", (request) => {
      const path = new URL(request.url()).pathname;
      if (/\/(current|snapshots\/[a-f0-9]{64})$/.test(path)) data.push(path);
    });
    await watch(page, kind.drawn);
    await page.goto(`${origin}/${kind.path}/${id}`);
    await expect(page.locator(kind.drawn).first()).toBeVisible();
    await expect(page.locator("#app")).toContainText(kind.words);
    expect(data).toEqual([]);
    const result = await seen(page);
    expect(result.loadingSeen).toEqual([]);
    // Drawn this soon, the pending bar never showed: never seen above nothing.
    await expect(page.locator(".hosted-pending")).toHaveCount(0);
    expect(result.shownAt).toBeNull();
    expect(result.looks.filter((look) => look.opacity > 0)).toEqual([]);
  });

  test(`a hosted ${kind.kind} page served without its cut shows its skeleton, and its bar only after 300ms`, async ({ page }) => {
    const id = await publish(kind.body(), kind.renderer, kind.key);
    const address = `${origin}/${kind.path}/${id}`;
    // Served as a page whose snapshot couldn't be read: no block. The snapshot itself is held back.
    await page.route(address, async (route) => {
      const response = await route.fetch();
      const text = (await response.text()).replace(/<script type="application\/json" id="hosted-cut">[\s\S]*?<\/script>/, "");
      await route.fulfill({ response, body: text });
    });
    // The snapshot is held inside the page, not by the runner: the page's own fetch answers only once the bar has said
    // it showed, on the next task, so the page draws right after the bar shows however loaded the runner is. A hold the
    // runner released once it had polled the bar shown could release late, and a late draw kept the bar up by itself,
    // so the 400ms minimum went unmeasured and a viewer that dropped the bar at 300ms passed.
    await page.addInitScript(() => {
      let release!: () => void;
      const shown = new Promise<void>((resolve) => { release = resolve; });
      document.addEventListener("animationstart", (event) => {
        if (event.animationName === "hosted-pending-show") setTimeout(release, 0);
      }, true);
      const real = window.fetch.bind(window);
      window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
        const response = await real(input, init);
        if (/\/snapshots\/[a-f0-9]{64}$/.test(new URL(String(input instanceof Request ? input.url : input), location.href).pathname)) await shown;
        return response;
      };
    });
    await watch(page, kind.drawn);
    await page.goto(address, { waitUntil: "commit" });
    await expect(page.locator(".hosted-skeleton")).toBeVisible();
    // Its bones are painted, not just laid out.
    const bone = page.locator(".hosted-skeleton .bone").first();
    await expect(bone).toBeVisible();
    expect(await bone.evaluate((node) => getComputedStyle(node).backgroundColor)).not.toBe(CLEAR);
    // The words are there for assistive technology only.
    await expect(page.locator("#hosting-status")).toHaveClass(/hosted-announce/);
    await expect(page.locator(kind.drawn).first()).toBeVisible();
    await expect(page.locator(".hosted-pending")).toHaveCount(0);
    await expect(page.locator(".hosted-skeleton")).toHaveCount(0);
    await expect.poll(async () => (await seen(page)).removedAt).not.toBeNull();
    const result = await seen(page);
    expect(result.loadingSeen).toEqual([]);
    expect(result.skeleton).toBe(true);
    expect(result.shownAt).not.toBeNull();
    expect(result.startAt).not.toBeNull();
    // Shown no sooner than 300ms into its own animation, and kept at least 400ms once shown, though drawn sooner.
    // Guards against a viewer that ends the bar before its 400ms minimum, such as one that drops it at 300ms: the page
    // drew before the bar had stayed 395ms, so the minimum is what kept it up, and every run measures it.
    expect(result.shownAt! - result.startAt!).toBeGreaterThanOrEqual(295);
    expect(result.drawnAt! - result.shownAt!, "the page drew before the minimum ran out, so the minimum was measured").toBeLessThan(395);
    expect(result.removedAt! - result.shownAt!).toBeGreaterThanOrEqual(395);
    // Unseen through its first 300ms, then seen: fully opaque, with a coloured sweep, until it leaves.
    const before = result.looks.filter((look) => look.at < result.startAt! + 290);
    const after = result.looks.filter((look) => look.at > result.shownAt! + 20);
    expect(before.length).toBeGreaterThan(0);
    expect(before.filter((look) => look.opacity !== 0)).toEqual([]);
    expect(after.length).toBeGreaterThan(0);
    expect(after.filter((look) => look.opacity !== 1 || look.sweep === CLEAR)).toEqual([]);
    expect(result.drawnAt).not.toBeNull();
  });
}
