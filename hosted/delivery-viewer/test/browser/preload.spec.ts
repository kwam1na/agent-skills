import { test, expect, type BrowserContext, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";
import { createHash, randomBytes } from "node:crypto";
import { credentials, startServer } from "../launcher.mjs";

// Preloading on intent, in Chromium. A current hub or delivery page's response names the speculation rules, which
// prerender a same-origin hub or delivery link once the reader points at it.
//
// Chromium refuses to prerender while a DevTools client is attached ("PrerenderingDisabledByDevTools"), so no automated
// run can activate a prerendered page. What these rows check instead:
// - Chromium lists the page's hub and delivery links as prerender candidates from the served rules, and pointing at one
//   makes it attempt that page's prerender (refused here only because DevTools is attached);
// - a page loaded as a prerender (document.prerendering true) draws from its cut and reads nothing until it is shown.
// Real activation is checked by hand on a deployed viewer.
//
// Hub and delivery pages link to each other only at an https address with no port, so the pages are served here at
// that address, routed to the local server: a link is then on the page's own origin, as on a deployed viewer.

const [{ repository, token }] = credentials;
const SITE = "https://deliveries.test";
const hash = (value: string) => createHash("sha256").update(value).digest("hex");
const fixture = (name: string) =>
  JSON.parse(readFileSync(new URL(`../../../../tests/fixtures/delivery-views/hosted/${name}`, import.meta.url), "utf8"));
const legacy = () => JSON.parse(readFileSync(new URL("../fixtures/snapshot-v2.json", import.meta.url), "utf8"));

test.skip(({ isMobile }) => isMobile, "pointing at a link is a desktop intent");

let runtime: Awaited<ReturnType<typeof startServer>> | undefined, origin: string;
test.beforeAll(async () => {
  runtime = await startServer();
  origin = runtime.origin;
});
test.afterAll(async () => {
  await runtime?.dispose();
});

async function publish(id: string, value: unknown, deliveryKey: string, renderer: string) {
  const route = (action: string) => `${origin}/api/v1/repos/${repository}/deliveries/${id}/${action}`;
  const headers = { Authorization: `Bearer ${token}`, "Content-Type": "application/json" };
  const opened = await fetch(route("session"), { method: "POST", headers,
    body: JSON.stringify({ mode: "acquire", deliveryKey, ownerId: randomBytes(32).toString("hex") }) });
  expect(opened.status).toBe(200);
  const body = JSON.stringify(value);
  const sent = await fetch(route("snapshots"), { method: "POST", body, headers: { ...headers, "X-Writer-Epoch": "1",
    "X-Snapshot-Sequence": "1", "X-Snapshot-Digest": hash(body), "X-Renderer-Version": renderer } });
  expect(sent.status).toBe(200);
}

/** A hub whose first line opens a current delivery and whose third opens a v2 one; the current delivery's crumb opens the hub. */
async function publishHub() {
  const [hubId, deliveryId, legacyId] = [0, 1, 2].map(() => randomBytes(32).toString("hex"));
  const program = fixture("program/valid-releasing.json");
  program.lines[0].href = `${SITE}/d/${deliveryId}`;
  program.lines[2].href = `${SITE}/d/${legacyId}`;
  await publish(hubId, program, "program.admin", "program-hub/1");
  const line = fixture("valid-program-link.json");
  line.view.program.href = `${SITE}/p/${hubId}`;
  await publish(deliveryId, line, "APP-1", "delivery-line-map/3");
  await publish(legacyId, legacy(), "APP-2", "delivery-line-map/2");
  return { hub: `${SITE}/p/${hubId}`, delivery: `${SITE}/d/${deliveryId}`, legacy: `${SITE}/d/${legacyId}` };
}

/** Serves the site's pages from the local server, noting each request's path. */
async function serveSite(context: BrowserContext) {
  const paths: string[] = [];
  await context.route(`${SITE}/**`, async (route) => {
    const url = new URL(route.request().url());
    paths.push(url.pathname);
    await route.fulfill({ response: await route.fetch({ url: `${origin}${url.pathname}` }) });
  });
  return paths;
}

/**
 * What Chromium makes of `page`'s rules: the pages it lists as prerender candidates, and, by page, why each prerender it
 * attempted ended.
 */
async function candidates(context: BrowserContext, page: Page) {
  const listed = new Set<string>();
  const attempted = new Map<string, string>();
  const rules: string[] = [];
  const cdp = await context.newCDPSession(page);
  cdp.on("Preload.ruleSetUpdated" as never, (event: { ruleSet: { url?: string; errorType?: string } }) => {
    rules.push(`${event.ruleSet.url ?? "inline"} ${event.ruleSet.errorType ?? "ok"}`);
  });
  cdp.on("Preload.preloadingAttemptSourcesUpdated" as never, (event: { preloadingAttemptSources: { key: { action: string; url: string } }[] }) => {
    for (const { key } of event.preloadingAttemptSources) if (key.action === "Prerender") listed.add(key.url);
  });
  cdp.on("Preload.prerenderStatusUpdated" as never, (event: { key: { url: string }; status: string; prerenderStatus?: string }) => {
    if (event.status === "Failure" || event.status === "Ready" || event.status === "Success")
      attempted.set(event.key.url, event.prerenderStatus ?? event.status);
  });
  await cdp.send("Preload.enable" as never);
  return { listed, attempted, rules };
}
type Seen = Awaited<ReturnType<typeof candidates>>;

/**
 * `url` is a candidate from the rules, not attempted while the reader hasn't pointed at it; pointing at `selector`
 * makes Chromium attempt it, and refuse only because DevTools is attached.
 */
async function pointAt(page: Page, seen: Seen, selector: string, url: string) {
  await expect.poll(() => seen.listed.has(url)).toBe(true);
  await page.waitForTimeout(400);
  expect(seen.attempted.has(url)).toBe(false);
  await page.hover(selector);
  await expect.poll(() => seen.attempted.get(url)).toBe("PrerenderingDisabledByDevTools");
}

test("pointing at a hub row, a delivery's crumb up or a Go to entry lists its page as a prerender candidate", async ({ page, context }) => {
  const { hub, delivery, legacy: other } = await publishHub();
  await serveSite(context);
  const seen = await candidates(context, page);
  await page.goto(hub);
  // The hub's closed lines fold into one row: show them first, then take the pointer off the rows they open under it,
  // so nothing is pointed at before the test points.
  await page.locator(".fold-show").click();
  await page.mouse.move(1, 1);
  await expect(page.locator("#line-1 .line-open")).toBeVisible();
  // The rules came from the response's header: one external rule set, parsed with no error.
  await expect.poll(() => seen.rules).toEqual([expect.stringMatching(new RegExp(`^${SITE}/assets/[a-f0-9]{64}\\.json ok$`))]);
  await pointAt(page, seen, "#line-1 .line-open", delivery);
  // A Go to entry for a delivery is a link the rules match too: here, the hub's other linked delivery, not yet pointed at.
  await page.locator("#line-1 .line-open").blur();
  await page.mouse.move(1, 1);
  await page.keyboard.press("/");
  const entry = page.locator(`.launcher a.launcher-item[href="${other}"]`);
  await expect(entry).toBeVisible();
  // Styled as the row it was, not as a link: the hosted page's policy lets the launcher set its own style.
  expect(await entry.evaluate((node) => getComputedStyle(node).textDecorationLine)).toBe("none");
  await pointAt(page, seen, `.launcher a.launcher-item[href="${other}"]`, other);
  // The delivery's crumb back up to its hub.
  await page.keyboard.press("Escape");
  await page.goto(delivery);
  await expect(page.locator(".crumb a.crumb-program")).toBeVisible();
  await pointAt(page, seen, ".crumb a.crumb-program", hub);
});

test("pointing at a v2 delivery's row reads nothing of it until the reader opens it", async ({ page, context }) => {
  const { hub, legacy: v2 } = await publishHub();
  const paths = await serveSite(context);
  const seen = await candidates(context, page);
  await page.goto(hub);
  // The hub's closed lines fold into one row: show them first, then take the pointer off the rows they open under it,
  // so nothing is pointed at before the test points.
  await page.locator(".fold-show").click();
  await page.mouse.move(1, 1);
  await expect(page.locator("#line-3 .line-open")).toBeVisible();
  // Its page is a candidate like any other: the service refuses a prerender request for it (a route test pins the 503).
  await pointAt(page, seen, "#line-3 .line-open", v2);
  await page.waitForTimeout(1000);
  const id = new URL(v2).pathname;
  expect(paths.filter((path) => path.startsWith(id))).toEqual([]);
  // Opened, it loads as it always has: its frozen viewer reads its cut.
  await page.goto(v2);
  await expect.poll(() => paths.includes(`${id}/current`)).toBe(true);
});

for (const kind of [
  { name: "hub", path: "p", drawn: ".map-line" },
  { name: "delivery", path: "d", drawn: "#app .chapter-now" },
] as const) {
  test(`a ${kind.name} page loaded as a prerender draws from its cut, and reads only once it is shown`, async ({ page }) => {
    const id = randomBytes(32).toString("hex");
    if (kind.name === "hub") await publish(id, fixture("program/valid-releasing.json"), "program.admin", "program-hub/1");
    else await publish(id, fixture("valid-program-link.json"), "APP-1", "delivery-line-map/3");
    const address = `${origin}/${kind.path}/${id}`;
    const reads: string[] = [];
    page.on("request", (request) => {
      const path = new URL(request.url()).pathname;
      if (path.startsWith(`/${kind.path}/${id}/`)) reads.push(path);
    });
    // The page loads as a prerender: document.prerendering is true until the test shows it, as a reader opening it would.
    await page.addInitScript(() => {
      const scope = window as unknown as { prerendered: boolean };
      scope.prerendered = true;
      Object.defineProperty(Document.prototype, "prerendering", { configurable: true, get: () => scope.prerendered });
    });
    await page.clock.install();
    await page.goto(address);
    await expect(page.locator(kind.drawn).first()).toBeVisible();
    // Drawn before it is shown, and its five-second read never comes due: no timer is set.
    await page.clock.runFor(12000);
    expect(reads).toEqual([]);
    await page.evaluate(() => {
      (window as unknown as { prerendered: boolean }).prerendered = false;
      document.dispatchEvent(new Event("prerenderingchange"));
    });
    // Shown, it reads at once: its cut may be as old as the prerender.
    await expect.poll(() => reads).toEqual([`/${kind.path}/${id}/current`]);
  });
}
